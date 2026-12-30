#!/usr/bin/env python3
"""Add website URLs to Prism.

Fetches each page, checks robots.txt, appends the URL to seeds.txt and
merges the page into prism-index.json (without rebuilding the whole index).

Usage:
    python3 site_adder.py https://example.com/page
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.robotparser import RobotFileParser

import indexer
import page_parser
import prism_engine
import stemmer
import web_crawler

ROOT = Path(__file__).resolve().parent
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
ROBOTS_USER_AGENT = web_crawler.USER_AGENT
ROBOTS_MAX_BYTES = 512_000
MAX_BYTES = 2_000_000
NEW_DOC_AUTHORITY = 0.2
MAX_BATCH = 50
FETCH_WORKERS = 6
WRITE_LOCK = threading.Lock()


class AddSiteError(Exception):
    """Raised when a website cannot be added. The message is safe to show."""


def _content_hash(title: str, description: str, text: str) -> str:
    return hashlib.md5(
        (title.lower() + "\n" + description.lower() + "\n" + text.lower()).encode("utf-8")
    ).hexdigest()


def normalize_url(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise AddSiteError("Enter a website URL.")
    if not re.match(r"^[a-z][a-z0-9+.-]*://", text, re.I):
        text = "https://" + text
    if not text.lower().startswith(("http://", "https://")):
        raise AddSiteError("Use an http or https URL.")
    url = page_parser.canonicalize_url(text)
    if not url:
        raise AddSiteError("Use a full http or https URL, for example https://example.com/page.")
    host = urllib.parse.urlsplit(url).hostname or ""
    if "." not in host and host != "localhost":
        raise AddSiteError("Use a full http or https URL, for example https://example.com/page.")
    return url


def robots_allowed(url: str, timeout: float = 10.0) -> bool:
    """Check the site's robots.txt for this URL with the crawler's user agent.

    A missing robots.txt (404) allows the page. A robots.txt that refuses
    access (401 or 403) blocks it. Network errors do not block the page.
    """
    parts = urllib.parse.urlsplit(url)
    robots_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
    request = urllib.request.Request(robots_url, headers={
        "User-Agent": ROBOTS_USER_AGENT,
        "Accept": "text/plain,*/*;q=0.5",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200) or 200
            raw = response.read(ROBOTS_MAX_BYTES).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code not in (401, 403)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return True
    if status in (401, 403):
        return False
    if status >= 400:
        return True
    parser = RobotFileParser()
    parser.set_url(robots_url)
    parser.parse(raw.splitlines())
    return parser.can_fetch(ROBOTS_USER_AGENT, url)


def fetch_page(url: str, timeout: float = 20.0) -> dict:
    """Download one HTML page and turn it into an indexable page record."""
    if not robots_allowed(url, timeout=min(timeout, 10.0)):
        raise AddSiteError("robots.txt on this site does not allow Prism to fetch this page.")
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = response.geturl() or url
            content_type = response.headers.get_content_type()
            charset = response.headers.get_content_charset() or "utf-8"
            raw = response.read(MAX_BYTES)
    except urllib.error.HTTPError as exc:
        raise AddSiteError(
            f"The site returned HTTP {exc.code}. It may block automated access."
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise AddSiteError("Could not reach the site.") from exc
    if content_type not in ("text/html", "application/xhtml+xml"):
        raise AddSiteError("The URL is not an HTML page.")
    try:
        html_text = raw.decode(charset, "replace")
    except LookupError:
        html_text = raw.decode("utf-8", "replace")
    page = web_crawler.page_from_result(final_url, html_text)
    if page is None:
        raise AddSiteError("The page has no usable text, or it is marked noindex.")
    return page


def merge_page(index: dict, page: dict) -> tuple[bool, str]:
    """Add one page to an existing index dict. Returns (added, message)."""
    docs = index.setdefault("docs", [])
    postings = index.setdefault("postings", {})
    lengths = index.setdefault("lengths", [])
    lexicon = index.setdefault("lexicon", {})
    url = page.get("url") or ""
    if not url:
        return False, "The page has no usable URL."
    title = (page.get("title") or "").strip()
    description = page.get("description") or ""
    text = page.get("text") or ""
    if len(description) + len(text) < 40:
        return False, "The page has too little text to index."
    if indexer.LOW_VALUE_TITLE.match(title):
        return False, "The page has a low-value title and was skipped."
    if any(doc.get("url") == url for doc in docs):
        return False, "This URL is already in the index."
    domain = (page.get("domain") or "").lower()
    if any((doc.get("domain") or "").lower() == domain
           and (doc.get("title") or "").strip().lower() == title.lower() for doc in docs):
        return False, "A page with this title from the same site is already in the index."
    digest = _content_hash(title, description, text)
    for doc in docs:
        if _content_hash(doc.get("title") or "", doc.get("description") or "",
                         doc.get("text") or "") == digest:
            return False, "A page with the same content is already in the index."

    doc_id = len(docs)
    body = description + " " + text
    title_raw = [token for token in prism_engine.words(title) if token not in prism_engine.STOP_WORDS]
    body_raw = [token for token in prism_engine.words(body) if token not in prism_engine.STOP_WORDS]
    title_counts = Counter(stemmer.stem(token) for token in title_raw)
    body_counts = Counter(stemmer.stem(token) for token in body_raw)
    for token in title_raw + body_raw:
        stem = stemmer.stem(token)
        if not lexicon.get(stem):
            lexicon[stem] = token
    lengths.append(sum(title_counts.values()) + sum(body_counts.values()))
    for term in set(title_counts) | set(body_counts):
        postings.setdefault(term, []).append(
            [doc_id, title_counts.get(term, 0), body_counts.get(term, 0)]
        )
    docs.append({
        "url": url,
        "domain": page.get("domain") or "",
        "title": title,
        "headings": page.get("headings") or "",
        "description": description,
        "text": text,
        "published": page.get("published") or "",
        "fetched_at": page.get("fetched_at") or "",
        "provider": "Prism",
        "language": page.get("language") or "",
        "site_name": page.get("site_name") or "",
        "favicon": page.get("favicon") or "",
        "authority": NEW_DOC_AUTHORITY,
    })
    index["doc_count"] = len(docs)
    index["term_count"] = len(postings)
    index["built_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return True, "Added to the index."


def append_seeds(seeds_path: Path, urls) -> list[str]:
    """Add URL lines to seeds.txt if they are not there yet (CRLF safe)."""
    path = Path(seeds_path)
    existing = set()
    if path.exists():
        existing = {
            line.strip()
            for line in path.read_text(encoding="utf-8-sig").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
    added: list[str] = []
    for url in urls:
        if url and url not in existing and url not in added:
            added.append(url)
    if not added:
        return []
    prefix = ""
    if path.exists() and path.stat().st_size:
        with path.open("rb") as fh:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                prefix = "\r\n"
    with path.open("a", encoding="utf-8", newline="") as fh:
        fh.write(prefix + "".join(url + "\r\n" for url in added))
    return added


def append_seed(seeds_path: Path, url: str) -> bool:
    """Add one URL line to seeds.txt if it is not there yet (CRLF safe)."""
    return bool(append_seeds(seeds_path, [url]))


def split_urls(raw_urls) -> list[str]:
    """Turn a string or a list of strings into URL lines (one per line)."""
    if isinstance(raw_urls, str):
        raw_urls = [raw_urls]
    urls: list[str] = []
    for item in raw_urls or []:
        for line in str(item).splitlines():
            line = line.strip()
            if line:
                urls.append(line)
    return urls


def add_sites(raw_urls, index_path: Path | None = None, seeds_path: Path | None = None,
              fetch=fetch_page) -> dict:
    """Fetch URLs (one per line), add them to seeds.txt and merge them into the index."""
    urls = split_urls(raw_urls)
    if not urls:
        raise AddSiteError("Enter at least one website URL.")
    if len(urls) > MAX_BATCH:
        raise AddSiteError(f"Add up to {MAX_BATCH} URLs at a time.")
    index_path = Path(index_path or ROOT / "prism-index.json")
    seeds_path = Path(seeds_path or ROOT / "seeds.txt")

    def fetch_one(raw: str):
        try:
            url = normalize_url(raw)
            return raw, fetch(url), ""
        except AddSiteError as exc:
            return raw, None, str(exc) or "Could not add this URL."
        except Exception:
            return raw, None, "Could not fetch this URL."

    # Fetch pages before taking the write lock, so other requests are not blocked.
    if len(urls) == 1:
        fetched = [fetch_one(urls[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(FETCH_WORKERS, len(urls))) as pool:
            fetched = list(pool.map(fetch_one, urls))

    with WRITE_LOCK:
        if not index_path.exists():
            raise AddSiteError("No prism-index.json file found. Build the index first.")
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AddSiteError("Could not read prism-index.json.") from exc
        if not isinstance(index, dict):
            raise AddSiteError("Could not read prism-index.json.")
        results: list[dict] = []
        added_urls: list[str] = []
        for raw, page, error in fetched:
            if error:
                results.append({"ok": False, "url": raw, "title": "", "message": error})
                continue
            added, message = merge_page(index, page)
            if added:
                added_urls.append(page["url"])
            results.append({
                "ok": added,
                "url": page["url"],
                "title": page.get("title") or "",
                "message": message,
            })
        if added_urls:
            append_seeds(seeds_path, added_urls)
            tmp = index_path.with_name(index_path.name + ".tmp")
            tmp.write_text(
                json.dumps(index, ensure_ascii=False, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, index_path)
            cache = getattr(prism_engine, "_cache", None)
            if isinstance(cache, dict):
                cache["mtime"] = None
                cache["data"] = None
        added_count = len(added_urls)
        message = results[0]["message"] if len(results) == 1 else f"Added {added_count} of {len(results)} URLs."
        return {
            "ok": added_count > 0,
            "added": added_count,
            "failed": len(results) - added_count,
            "results": results,
            "message": message,
            "doc_count": index.get("doc_count", 0),
            "term_count": index.get("term_count", 0),
        }


def add_site(raw_url: str, index_path: Path | None = None, seeds_path: Path | None = None,
             fetch=fetch_page) -> dict:
    """Fetch one URL, add its URL to seeds.txt and merge the page into the index."""
    summary = add_sites([raw_url], index_path=index_path, seeds_path=seeds_path, fetch=fetch)
    first = summary["results"][0]
    return {
        "ok": first["ok"],
        "url": first["url"],
        "title": first["title"],
        "message": first["message"],
        "doc_count": summary["doc_count"],
        "term_count": summary["term_count"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Add website URLs to the Prism index.")
    ap.add_argument("url", nargs="+", help="Page URLs to fetch and index.")
    ap.add_argument("--index", default=str(ROOT / "prism-index.json"))
    ap.add_argument("--seeds", default=str(ROOT / "seeds.txt"))
    args = ap.parse_args()
    try:
        result = add_sites(args.url, index_path=Path(args.index), seeds_path=Path(args.seeds))
    except AddSiteError as exc:
        print(f"Not added: {exc}")
        return 1
    for item in result["results"]:
        label = item["url"] if item["ok"] else f"{item['url']} ({item['message']})"
        print(f"{'Added' if item['ok'] else 'Not added'}: {label}")
    print(f"{result['message']} {result['doc_count']} pages, {result['term_count']} terms")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
