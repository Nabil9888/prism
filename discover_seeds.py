#!/usr/bin/env python3
"""Discover new seed URLs from public internet sources and add them to seeds.txt.

This is a small, dependency-free worker. It reads the current seeds, fetches a
few public feeds, extracts page URLs, removes duplicates and already-indexed
pages, and appends the remaining URLs to seeds.txt. The weekly index rebuild
then crawls and indexes those pages.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_SEEDS = ROOT / "seeds.txt"
DEFAULT_INDEX = ROOT / "prism-index.json"
USER_AGENT = "PrismSeedDiscovery/1.0 (https://github.com/Nabil9888/prism; seed worker)"
TIMEOUT = 12
MAX_BYTES = 2_000_000

HACKERNEWS_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HACKERNEWS_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{story_id}.json"
WIKIPEDIA_TOP_URL = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/{day}"
REDDIT_TOP_URL = "https://www.reddit.com/top.json?limit=25&t=day"
NEWSAPI_TOP_URL = "https://newsapi.org/v2/top-headlines?country={country}&pageSize=30"
MASTODON_STATUSES_URL = "https://mastodon.social/api/v1/trends/statuses?limit=20"

SKIP_EXTENSIONS = re.compile(
    r"\.(?:jpg|jpeg|png|gif|svg|webp|ico|bmp|tif|tiff|pdf|zip|gz|tgz|bz2|xz|tar|7z|rar|iso|"
    r"mp3|mp4|m4a|avi|mov|webm|ogg|wav|flac|woff2?|ttf|otf|eot|"
    r"exe|dmg|msi|apk|deb|rpm|docx?|xlsx?|pptx?|odt|ods|odp|csv|"
    r"css|js|mjs|json|xml|rss|atom)$",
    re.I,
)

TRACKING_PARAMS = re.compile(
    r"^(?:utm_[a-z0-9_]+|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|ref_src|ref_url|"
    r"igshid|yclid|_hsenc|_hsmi|mkt_tok|vero_id|wickedid|oly_anon_id|oly_enc_id|"
    r"s_cid|spm|scm)$",
    re.I,
)

LOW_VALUE_SEGMENTS = {
    "login", "signin", "sign-in", "signup", "sign-up", "register", "logout",
    "account", "profile", "settings", "preferences", "cart", "checkout",
    "search", "subscribe", "newsletter", "privacy", "terms", "cookies", "legal",
    "contact", "about", "help", "faq", "tag", "tags", "category", "categories",
    "archive", "archives",
}

LOW_VALUE_QUERY_KEYS = {"q", "s", "search", "query", "replytocom", "share", "print"}


def fetch_text(url, extra_headers=None):
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, */*",
        **(extra_headers or {}),
    })
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Response is too large.")
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, "replace")


def fetch_json(url, extra_headers=None):
    return json.loads(fetch_text(url, extra_headers))


def normalize_url(value, base=None):
    """Return a clean http(s) URL with tracking parameters removed."""
    try:
        text = str(value or "").strip()
        if not text:
            return ""
        if base:
            text = urllib.parse.urljoin(base, text)
        parsed = urllib.parse.urlsplit(text)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.hostname:
            return ""
        host = parsed.hostname.lower().rstrip(".")
        if not host:
            return ""
        try:
            port = parsed.port
        except ValueError:
            port = None
        netloc = host if port in (None, 80, 443) else host + ":" + str(port)
        path = parsed.path or "/"
        if len(path) > 1:
            path = path.rstrip("/")
        if SKIP_EXTENSIONS.search(path):
            return ""
        pairs = []
        for key, value_part in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            if TRACKING_PARAMS.match(key):
                continue
            pairs.append((key, value_part))
        pairs.sort()
        query = urllib.parse.urlencode(pairs)
        return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    except (ValueError, TypeError):
        return ""


def is_html_url(url):
    """True when the URL does not point at a known non-HTML resource."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return not bool(SKIP_EXTENSIONS.search(path))


def is_article_url(url):
    """True when the URL looks like one article page, not a listing or utility page."""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if not is_html_url(url):
        return False
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    if path == "/":
        return False
    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        return False
    for index, segment in enumerate(segments):
        if segment.lower() in LOW_VALUE_SEGMENTS:
            return False
        if segment.lower() == "page" and index + 1 < len(segments) and segments[index + 1].isdigit():
            return False
    host = parsed.hostname.lower()
    if host.endswith("wikipedia.org"):
        if not path.startswith("/wiki/"):
            return False
        rest = path[len("/wiki/"):]
        if ":" in rest or rest.lower() == "main_page" or "(disambiguation)" in rest.lower():
            return False
    query_keys = {key.lower() for key, _ in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)}
    if query_keys & LOW_VALUE_QUERY_KEYS:
        return False
    return True


def is_low_value_url(url):
    """True when the URL is not a useful article page."""
    return not is_article_url(url)


def read_seeds(path):
    seeds = []
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                seeds.append(line)
    except FileNotFoundError:
        pass
    return seeds


def load_index_urls(path):
    if not path:
        return set()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return set()
    urls = set()
    for doc in data.get("docs", []) if isinstance(data, dict) else []:
        if isinstance(doc, dict):
            url = normalize_url(doc.get("url"))
            if url:
                urls.add(url)
    return urls


def interleave(groups):
    ordered = []
    queues = {source: list(values or []) for source, values in (groups or {}).items()}
    while any(queues.values()):
        for source in list(queues):
            if queues[source]:
                ordered.append((queues[source].pop(0), source))
    return ordered


def collect_candidates(fetchers):
    groups = {}
    for source, loader in (fetchers or {}).items():
        try:
            values = loader()
            cleaned = []
            for value in values or []:
                url = normalize_url(value)
                if url and is_article_url(url):
                    cleaned.append(url)
            groups[source] = cleaned
        except Exception as exc:  # Keep other sources working.
            print("Seed source failed: " + source + ": " + type(exc).__name__, file=sys.stderr)
            groups[source] = []
    return groups


def domain_of(url):
    return urllib.parse.urlsplit(url).netloc.lower()


def discover_seeds(
    seeds_path=DEFAULT_SEEDS,
    index_path=DEFAULT_INDEX,
    fetchers=None,
    limit=20,
    max_per_domain=3,
    dry_run=False,
    now=None,
):
    """Return the list of seed URLs added (or that would be added when dry)."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    existing_urls = read_seeds(seeds_path)
    existing_keys = {normalize_url(url) for url in existing_urls}
    existing_keys.discard("")
    indexed_keys = load_index_urls(index_path)

    groups = collect_candidates(fetchers if fetchers is not None else default_fetchers())
    candidates = []
    seen = set()
    domain_counts = {}

    for url, _source in interleave(groups):
        if not is_article_url(url):
            continue
        if url in seen or url in existing_keys or url in indexed_keys:
            continue
        seen.add(url)
        domain = domain_of(url)
        if domain_counts.get(domain, 0) >= max_per_domain:
            continue
        domain_counts[domain] = domain_counts.get(domain, 0) + 1
        candidates.append(url)
        if len(candidates) >= limit:
            break

    if candidates and not dry_run:
        path = Path(seeds_path)
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        text += "\n# Auto-discovered seeds (" + stamp + ")\n"
        text += "\n".join(candidates) + "\n"
        path.write_text(text, encoding="utf-8")

    return candidates


def fetch_hackernews_urls(limit=20):
    ids = fetch_json(HACKERNEWS_TOP_URL)
    urls = []
    for story_id in (ids if isinstance(ids, list) else [])[: limit * 2]:
        try:
            item = fetch_json(HACKERNEWS_ITEM_URL.format(story_id=story_id))
        except Exception:
            continue
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not url:
            url = "https://news.ycombinator.com/item?id=" + str(story_id)
        url = normalize_url(url)
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_wikipedia_urls(limit=20, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    yesterday = (now.astimezone(timezone.utc) - timedelta(days=1)).strftime("%Y/%m/%d")
    payload = fetch_json(WIKIPEDIA_TOP_URL.format(day=yesterday))
    items = payload.get("items") if isinstance(payload, dict) else None
    articles = []
    if isinstance(items, list) and items and isinstance(items[0], dict):
        articles = items[0].get("articles") or []
    urls = []
    for article in articles:
        if not isinstance(article, dict):
            continue
        title = str(article.get("article") or article.get("title") or "").strip()
        if not title:
            continue
        low = title.lower()
        if low == "main_page" or low.startswith(("special:", "wikipedia:", "file:", "portal:", "help:", "talk:")):
            continue
        page = title.replace(" ", "_")
        url = normalize_url("https://en.wikipedia.org/wiki/" + urllib.parse.quote(page, safe="/"))
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_reddit_urls(limit=20):
    payload = fetch_json(REDDIT_TOP_URL, {"Accept": "application/json"})
    children = []
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict):
            children = data.get("children") or []
    urls = []
    for child in children:
        if not isinstance(child, dict):
            continue
        data = child.get("data")
        if not isinstance(data, dict):
            continue
        url = data.get("url")
        if not url:
            permalink = data.get("permalink")
            if permalink:
                url = "https://www.reddit.com" + str(permalink)
        url = normalize_url(url)
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_newsapi_urls(limit=20, geo="US"):
    key = os.environ.get("NEWSAPI_KEY", "").strip()
    if not key:
        return []
    country = geo.lower() if re.fullmatch(r"[a-z]{2}", geo.lower()) else "us"
    payload = fetch_json(NEWSAPI_TOP_URL.format(country=country), {"X-Api-Key": key})
    urls = []
    for article in (payload.get("articles") if isinstance(payload, dict) else []) or []:
        if not isinstance(article, dict):
            continue
        url = normalize_url(article.get("url"))
        if url and is_article_url(url):
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def fetch_mastodon_urls(limit=20):
    payload = fetch_json(MASTODON_STATUSES_URL)
    items = payload if isinstance(payload, list) else []
    urls = []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = normalize_url(item.get("url") or item.get("uri"))
        if url and is_article_url(url):
            urls.append(url)
        content = str(item.get("content") or "")
        for href in re.findall(r'href="([^"]+)"', content):
            url = normalize_url(href)
            if url and is_article_url(url):
                urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def default_fetchers(geo="US", now=None):
    now = now or datetime.now(timezone.utc)
    return {
        "hackernews": lambda: fetch_hackernews_urls(),
        "wikipedia": lambda: fetch_wikipedia_urls(now=now),
        "reddit": fetch_reddit_urls,
        "newsapi": lambda: fetch_newsapi_urls(geo=geo),
        "mastodon": fetch_mastodon_urls,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Discover new Prism seed URLs.")
    parser.add_argument("--seeds", default=str(DEFAULT_SEEDS), help="Path to seeds.txt.")
    parser.add_argument("--index", default=str(DEFAULT_INDEX), help="Path to prism-index.json.")
    parser.add_argument("--limit", type=int, default=20, help="Maximum URLs to add.")
    parser.add_argument("--max-per-domain", type=int, default=3, help="Maximum URLs per domain.")
    parser.add_argument("--geo", default=os.environ.get("TRENDS_GEO", "US"), help="Country code for NewsAPI.")
    parser.add_argument("--dry-run", action="store_true", help="Print URLs without changing seeds.txt.")
    args = parser.parse_args(argv)

    added = discover_seeds(
        seeds_path=args.seeds,
        index_path=args.index,
        fetchers=default_fetchers(geo=args.geo.strip().upper() or "US"),
        limit=max(1, args.limit),
        max_per_domain=max(1, args.max_per_domain),
        dry_run=args.dry_run,
    )
    print("Added " + str(len(added)) + " seed URL(s)." + (" (dry run)" if args.dry_run else ""))
    for url in added:
        print(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
