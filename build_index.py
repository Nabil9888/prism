#!/usr/bin/env python3
"""Build Prism Index: crawl seed pages and write prism-index.json.

Usage:
    python3 build_index.py                 # crawl seeds.txt (depth 0)
    python3 build_index.py --depth 1       # also follow a few links per page
    python3 build_index.py --max-pages 400

Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import prism_engine

ROOT = Path(__file__).resolve().parent
USER_AGENT = "PrismIndexCrawler/1.0 (https://github.com/Nabil9888/search-engine)"
TIMEOUT = 15
MAX_BYTES = 1_500_000
MAX_TEXT = 1100
MAX_DESCRIPTION = 700
MAX_LINKS_PER_PAGE = 3

SKIP_TAGS = {
    "script", "style", "noscript", "svg", "nav", "header", "footer", "form", "aside",
    "template", "iframe", "table", "figure", "sup", "button", "select", "canvas",
}
SKIP_CLASS = re.compile(
    r"infobox|navbox|sidebar|hatnote|mw-editsection|reflist|reference|metadata|catlinks|"
    r"printfooter|noprint|ambox|vertical-navbox|breadcrumb|cookie|advert|siteSub|shortdescription",
    re.I,
)
BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "blockquote", "dd"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP_EXTENSIONS = re.compile(r"\.(?:jpg|jpeg|png|gif|svg|webp|ico|pdf|zip|gz|tar|mp3|mp4|webm|ogg|wav|woff2?|ttf|exe|dmg)$", re.I)
TITLE_SUFFIX = re.compile(r"\s*(?:[-|–—]\s*)(?:Wikipedia|MDN Web Docs|MDN|Python documentation|Python Software Foundation)\s*$", re.I)
CITATION_RE = re.compile(r"\[\d+\]|\[note \d+\]|\[citation needed\]|\[edit\]|\[[a-z]\]", re.I)


class PageExtractor(HTMLParser):
    """Pull the title, description, readable paragraphs and links out of an HTML page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.og_title = ""
        self.description = ""
        self.parts: list[str] = []
        self.links: list[str] = []
        self._skip_depth = 0
        self._in_title = False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            content = (attrs.get("content") or "").strip()
            if name == "description" and content:
                self.description = content
            elif name == "og:description" and content and not self.description:
                self.description = content
            elif name == "og:title" and content:
                self.og_title = content
        if tag == "title":
            self._in_title = True
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        if self._skip_depth:
            if tag not in VOID_TAGS:
                self._skip_depth += 1
            return
        marker = (attrs.get("class") or "") + " " + (attrs.get("id") or "")
        if tag in SKIP_TAGS or SKIP_CLASS.search(marker):
            self._skip_depth = 1
            return
        if tag in BLOCK_TAGS:
            self._buf = []

    def handle_startendtag(self, tag, attrs):
        if tag == "meta":
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if self._skip_depth:
            if tag not in VOID_TAGS:
                self._skip_depth -= 1
            return
        if tag in BLOCK_TAGS:
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if len(text) > 25:
                self.parts.append(text)
            self._buf = []

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if not self._skip_depth:
            self._buf.append(data)


def clean_text(value: str) -> str:
    text = CITATION_RE.sub("", value or "")
    return re.sub(r"\s+", " ", text).strip()


def trim_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    boundary = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if boundary >= limit * 0.6:
        return cut[: boundary + 1].strip()
    return cut.rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def canonical_url(raw: str, base: str) -> str | None:
    try:
        url = urllib.parse.urljoin(base, raw)
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        return None
    if SKIP_EXTENSIONS.search(parts.path):
        return None
    return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def fetch_html(url: str) -> tuple[str, str]:
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9",
    })
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        content_type = response.headers.get_content_type()
        if content_type not in {"text/html", "application/xhtml+xml"}:
            raise ValueError(f"Not an HTML page ({content_type}).")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raw = raw[:MAX_BYTES]
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, "replace"), response.geturl()


def extract_doc(html_text: str, url: str) -> dict | None:
    parser = PageExtractor()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass
    title = clean_text(parser.og_title or parser.title)
    title = TITLE_SUFFIX.sub("", title).strip()
    if not title:
        return None
    body = clean_text(" ".join(parser.parts))
    description = clean_text(parser.description)
    if len(description) < 40:
        sentences = re.split(r"(?<=[.!?])\s+", body)
        description = " ".join(sentences[:2]).strip()
    if len(body) < 120 and len(description) < 60:
        return None
    description = trim_text(description, MAX_DESCRIPTION)
    body = trim_text(body, MAX_TEXT)
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    links = []
    for raw in parser.links:
        target = canonical_url(raw, url)
        if not target:
            continue
        target_parts = urllib.parse.urlsplit(target)
        if (target_parts.hostname or "").lower().removeprefix("www.") != host:
            continue
        if host.endswith("wikipedia.org"):
            if not target_parts.path.startswith("/wiki/") or ":" in target_parts.path:
                continue
            if target_parts.path in {"/wiki/Main_Page"}:
                continue
        if target != url and target not in links:
            links.append(target)
    return {
        "url": url,
        "domain": host,
        "title": title[:300],
        "description": description,
        "text": body,
        "published": "",
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": "Prism Index",
        "links": links,
    }


def read_seeds(path: Path) -> list[str]:
    seeds = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and line not in seeds:
            seeds.append(line)
    return seeds


def crawl(seeds: list[str], depth: int, max_pages: int, workers: int) -> tuple[list[dict], list[tuple[str, str]]]:
    queue = deque((url, 0) for url in seeds)
    visited: set[str] = set()
    docs: list[dict] = []
    failures: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while queue and len(docs) < max_pages:
            batch = []
            while queue and len(batch) < workers * 2 and len(docs) + len(batch) < max_pages:
                url, level = queue.popleft()
                if url in visited:
                    continue
                visited.add(url)
                batch.append((url, level))
            if not batch:
                break
            futures = [(url, level, pool.submit(fetch_html, url)) for url, level in batch]
            for url, level, future in futures:
                try:
                    html_text, final_url = future.result()
                    doc = extract_doc(html_text, url)
                    if not doc:
                        failures.append((url, "no readable text"))
                        continue
                    links = doc.pop("links")
                    docs.append(doc)
                    if level < depth:
                        for link in links[:MAX_LINKS_PER_PAGE]:
                            if link not in visited:
                                queue.append((link, level + 1))
                except Exception as exc:
                    failures.append((url, f"{exc.__class__.__name__}: {str(exc)[:100]}"))
    return docs, failures


def build_postings(docs: list[dict]) -> tuple[dict, list[int]]:
    postings: dict[str, list[list[int]]] = {}
    lengths: list[int] = []
    for doc_id, doc in enumerate(docs):
        title_counts = Counter(prism_engine.tokenize(doc["title"]))
        body_counts = Counter(prism_engine.tokenize((doc.get("description") or "") + " " + (doc.get("text") or "")))
        lengths.append(len(title_counts) + len(body_counts))
        for term in set(title_counts) | set(body_counts):
            postings.setdefault(term, []).append([doc_id, title_counts.get(term, 0), body_counts.get(term, 0)])
    return postings, lengths


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Prism Index from seed pages.")
    parser.add_argument("--seeds", default=str(ROOT / "seeds.txt"))
    parser.add_argument("--out", default=str(ROOT / "prism-index.json"))
    parser.add_argument("--depth", type=int, default=0, help="How many link levels to follow (default 0).")
    parser.add_argument("--max-pages", type=int, default=500)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    seeds = read_seeds(Path(args.seeds))
    if not seeds:
        print("No seed URLs found.", file=sys.stderr)
        return 1
    print(f"Crawling {len(seeds)} seeds (depth {args.depth}, max {args.max_pages} pages)…", flush=True)
    docs, failures = crawl(seeds, max(0, args.depth), max(1, args.max_pages), max(1, min(args.workers, 12)))
    if not docs:
        print("No pages could be indexed.", file=sys.stderr)
        return 1
    postings, lengths = build_postings(docs)
    payload = {
        "name": "Prism Index",
        "version": 1,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "doc_count": len(docs),
        "term_count": len(postings),
        "docs": docs,
        "lengths": lengths,
        "postings": postings,
    }
    out = Path(args.out)
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Indexed {len(docs)} pages, {len(postings)} terms → {out} ({out.stat().st_size / 1024:.0f} KB)")
    if failures:
        print(f"Skipped {len(failures)} URLs:")
        for url, reason in failures[:20]:
            print(f"  - {url}: {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
