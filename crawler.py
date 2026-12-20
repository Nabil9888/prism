#!/usr/bin/env python3
"""Prism crawler: a polite, parallel web crawler with an incremental cache.

Features:
- URL frontier: priority queue (depth + link quality), seen set, stop/time limit.
- Politeness: robots.txt cache (401/403 blocks the host), Crawl-delay, per-host
  delay, retry with backoff on 429/503 and timeouts, HTML-only downloads.
- HTTP: gzip/deflate decoding, size cap, charset detection, ETag/Last-Modified
  conditional requests for incremental recrawls, redirect tracking.
- Discovery: follows page links and can seed from sitemap.xml / sitemap indexes
  listed in robots.txt.
- Quality: honors meta robots and X-Robots-Tag (noindex/nofollow, rel=nofollow),
  skips near-duplicate pages with a 64-bit SimHash filter, skips utility pages.
- Output: crawl-data.json with pages (text, links, etag, last_modified) and
  detailed stats. Only the Python standard library is used.

Usage:
    python3 crawler.py --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0
    python3 crawler.py --incremental --recrawl-after 24 --sitemaps
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import heapq
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import page_parser

ROOT = Path(__file__).resolve().parent
USER_AGENT = "PrismCrawler/2.0 (+https://github.com/Nabil9888/search-engine)"
UA_TOKEN = "PrismCrawler"
TIMEOUT = 15.0
MAX_BYTES = 1_500_000
MAX_SITEMAPS = 10
HTML_TYPES = {"text/html", "application/xhtml+xml"}
UTILITY_PATH = re.compile(r"/(?:bugs|copyright|changelog|contents|genindex|glossary|search|sitemap)(?:\.html?)?/?$", re.I)
META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?\s*([a-zA-Z0-9_-]+)""", re.I)
SHINGLE_WORDS = 3
SIMHASH_BITS = 64
SIMHASH_BAND_BITS = 8
SIMHASH_BANDS = SIMHASH_BITS // SIMHASH_BAND_BITS


class FetchError(Exception):
    """A failed fetch with a short reason and optional HTTP status."""

    def __init__(self, reason: str, status: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


@dataclass
class FetchResult:
    text: str = ""
    final_url: str = ""
    status: int = 200
    content_type: str = ""
    bytes_read: int = 0
    not_modified: bool = False
    etag: str = ""
    last_modified: str = ""
    x_robots: str = ""


class RobotsCache:
    """Fetch and cache robots.txt per host with urllib.robotparser."""

    def __init__(self, user_agent: str = UA_TOKEN) -> None:
        self.user_agent = user_agent
        self._parsers: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = threading.Lock()

    def _parser(self, url: str):
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        with self._lock:
            if host in self._parsers:
                return self._parsers[host]
        robots_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
        parser: urllib.robotparser.RobotFileParser | None
        try:
            request = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read(500_000).decode("utf-8", "replace")
            parser = urllib.robotparser.RobotFileParser()
            parser.set_url(robots_url)
            parser.parse(raw.splitlines())
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                # A protected robots.txt means the whole host is off limits.
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(["User-agent: *", "Disallow: /"])
            else:
                parser = None  # Missing robots.txt: allow crawling.
        except Exception:
            parser = None
        with self._lock:
            self._parsers[host] = parser
        return parser

    def can_fetch(self, url: str) -> bool:
        parser = self._parser(url)
        if parser is None:
            return True
        try:
            return parser.can_fetch(self.user_agent, url)
        except Exception:
            return True

    def crawl_delay(self, url: str) -> float:
        parser = self._parser(url)
        if parser is None:
            return 0.0
        try:
            delay = parser.crawl_delay(self.user_agent)
            return float(delay) if delay else 0.0
        except Exception:
            return 0.0

    def sitemaps(self, url: str) -> list[str]:
        parser = self._parser(url)
        if parser is None:
            return []
        try:
            return list(parser.site_maps() or [])
        except Exception:
            return []


class HostThrottler:
    """Reserve a time slot per host so requests stay below the chosen rate."""

    def __init__(self, delay: float = 1.0) -> None:
        self.delay = max(0.0, delay)
        self._next: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, host: str, extra_delay: float = 0.0) -> None:
        gap = max(self.delay, extra_delay)
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next.get(host, now))
            self._next[host] = start + gap
        pause = start - time.monotonic()
        if pause > 0:
            time.sleep(pause)

    def penalize(self, host: str, seconds: float) -> None:
        with self._lock:
            self._next[host] = max(self._next.get(host, 0.0), time.monotonic() + seconds)


class URLFrontier:
    """Priority queue of URLs to visit, with a seen set and worker coordination."""

    def __init__(self, max_pages: int) -> None:
        self.max_pages = max_pages
        self._heap: list[tuple[int, int, int, str]] = []
        self._seen: set[str] = set()
        self._counter = 0
        self._active = 0
        self._closed = False
        self._cond = threading.Condition()

    def push(self, url: str, depth: int, priority: int = 0) -> bool:
        with self._cond:
            if self._closed or url in self._seen or len(self._seen) >= self.max_pages:
                return False
            self._seen.add(url)
            self._counter += 1
            heapq.heappush(self._heap, (priority + depth * 10, self._counter, depth, url))
            self._cond.notify()
            return True

    def pop(self):
        with self._cond:
            if self._closed:
                return None
            while not self._heap and self._active > 0:
                self._cond.wait(timeout=0.5)
            if not self._heap or self._closed:
                return None
            _, _, depth, url = heapq.heappop(self._heap)
            self._active += 1
            return depth, url

    def done(self) -> None:
        with self._cond:
            self._active -= 1
            self._cond.notify_all()

    def stop(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    @property
    def queued(self) -> int:
        with self._cond:
            return len(self._seen)


class NearDuplicateFilter:
    """SimHash near-duplicate detector (Hamming distance on 64-bit fingerprints)."""

    def __init__(self, max_distance: int = 8) -> None:
        self.max_distance = max_distance
        self._buckets: dict[tuple[int, int], list[tuple[int, str]]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _words(text: str) -> list[str]:
        return re.findall(r"[a-z0-9]+", text.lower())

    @classmethod
    def fingerprint(cls, text: str) -> int:
        words = cls._words(text)
        if not words:
            return 0
        shingles = [" ".join(words[i:i + SHINGLE_WORDS]) for i in range(max(1, len(words) - SHINGLE_WORDS + 1))]
        vector = [0] * SIMHASH_BITS
        for shingle in shingles:
            digest = hashlib.blake2b(shingle.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            for bit in range(SIMHASH_BITS):
                vector[bit] += 1 if value & (1 << bit) else -1
        result = 0
        for bit in range(SIMHASH_BITS):
            if vector[bit] > 0:
                result |= 1 << bit
        return result

    @staticmethod
    def _bands(value: int) -> list[tuple[int, int]]:
        mask = (1 << SIMHASH_BAND_BITS) - 1
        return [(band, (value >> (band * SIMHASH_BAND_BITS)) & mask) for band in range(SIMHASH_BANDS)]

    def add(self, text: str, url: str) -> bool:
        """Return True when the text is new, False when it is a near duplicate."""
        value = self.fingerprint(text)
        # Short pages have few shingles: only drop them when the text is identical.
        allowed = self.max_distance if len(self._words(text)) >= 40 else 0
        keys = self._bands(value)
        with self._lock:
            for key in keys:
                for seen_value, seen_url in self._buckets.get(key, ()):
                    if seen_url != url and (seen_value ^ value).bit_count() <= allowed:
                        return False
            for key in keys:
                self._buckets.setdefault(key, []).append((value, url))
        return True


def _decode_body(raw: bytes, encoding: str, max_bytes: int) -> bytes:
    encoding = (encoding or "").lower().strip()
    data = raw
    if "gzip" in encoding:
        try:
            data = gzip.decompress(raw)
        except Exception:
            data = raw
    elif "deflate" in encoding:
        try:
            data = zlib.decompress(raw)
        except zlib.error:
            try:
                data = zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                data = raw
    return data[:max_bytes]


def fetch_html(url: str, etag: str | None = None, last_modified: str | None = None,
               timeout: float = TIMEOUT, max_bytes: int = MAX_BYTES) -> FetchResult:
    """Download one HTML page. Raises FetchError with a short reason on failure."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    request = urllib.request.Request(url, headers=headers)
    wire_limit = max_bytes * 4 + 4096
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return FetchResult(final_url=url, status=304, not_modified=True,
                               etag=exc.headers.get("ETag") or (etag or ""),
                               last_modified=exc.headers.get("Last-Modified") or (last_modified or ""))
        raise FetchError(f"HTTP {exc.code} {exc.reason}", status=exc.code) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise FetchError("timeout") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise FetchError("timeout") from exc
        raise FetchError(f"network error: {str(exc.reason)[:100]}") from exc
    except Exception as exc:
        raise FetchError(f"{exc.__class__.__name__}: {str(exc)[:100]}") from exc
    with response:
        content_type = response.headers.get_content_type()
        final_url = response.geturl()
        etag_value = response.headers.get("ETag") or ""
        modified_value = response.headers.get("Last-Modified") or ""
        x_robots = response.headers.get("X-Robots-Tag") or ""
        if content_type not in HTML_TYPES:
            raise FetchError(f"not HTML ({content_type or 'unknown type'})")
        length = response.headers.get("Content-Length")
        if length and length.isdigit() and int(length) > wire_limit:
            raise FetchError("page too large")
        raw = response.read(wire_limit)
        raw = _decode_body(raw, response.headers.get("Content-Encoding", ""), max_bytes)
        charset = response.headers.get_content_charset()
        if not charset:
            sniff = META_CHARSET.search(raw[:4096])
            charset = sniff.group(1).decode("ascii", "replace") if sniff else "utf-8"
        try:
            text = raw.decode(charset, "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
    return FetchResult(text=text, final_url=final_url, status=getattr(response, "status", 200),
                       content_type=content_type, bytes_read=len(raw), etag=etag_value,
                       last_modified=modified_value, x_robots=x_robots)


def parse_sitemap(xml_text: str, limit: int = 500) -> tuple[list[str], list[str]]:
    """Parse a sitemap or sitemap index. Returns (page URLs, child sitemap URLs)."""
    urls: list[str] = []
    children: list[str] = []
    text = xml_text.strip()
    if not text:
        return urls, children
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return urls, children

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower()

    def locs(node) -> list[str]:
        return [child.text.strip() for child in node if local(child.tag) == "loc" and child.text and child.text.strip()]

    for entry in root:
        kind = local(entry.tag)
        if kind == "url":
            for loc in locs(entry):
                url = page_parser.canonicalize_url(loc)
                if url and url not in urls:
                    urls.append(url)
                break
        elif kind == "sitemap":
            for loc in locs(entry):
                if loc not in children:
                    children.append(loc)
                break
        if len(urls) >= limit:
            break
    return urls[:limit], children[:100]


def fetch_sitemap(url: str, timeout: float = TIMEOUT, max_bytes: int = MAX_BYTES) -> str:
    """Fetch a sitemap, including .gz files, and return its XML text."""
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/xml,text/xml,*/*;q=0.5",
        "Accept-Encoding": "gzip, deflate",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(max_bytes + 1)
        raw = _decode_body(raw, response.headers.get("Content-Encoding", ""), max_bytes + 1)
    if raw[:2] == b"\x1f\x8b" or url.lower().endswith(".gz"):
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    return raw[:max_bytes].decode("utf-8", "replace")


def discover_sitemaps(robots: RobotsCache, seeds: list[str], explicit: list[str] | None = None,
                      max_sitemaps: int = MAX_SITEMAPS, max_urls: int = 500, log=print) -> list[str]:
    """Collect page URLs from sitemap indexes and sitemaps, with limits."""
    queue: list[str] = []
    seen_sitemaps: set[str] = set()
    for sitemap in explicit or []:
        if sitemap not in seen_sitemaps:
            seen_sitemaps.add(sitemap)
            queue.append(sitemap)
    hosts_done: set[str] = set()
    for seed in seeds:
        parts = urllib.parse.urlsplit(seed)
        host = (parts.hostname or "").lower()
        if not host or host in hosts_done:
            continue
        hosts_done.add(host)
        candidates = robots.sitemaps(seed)
        if not candidates:
            candidates = [urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/sitemap.xml", "", ""))]
        for sitemap in candidates:
            if sitemap not in seen_sitemaps:
                seen_sitemaps.add(sitemap)
                queue.append(sitemap)
    urls: list[str] = []
    fetched = 0
    while queue and fetched < max_sitemaps and len(urls) < max_urls:
        sitemap_url = queue.pop(0)
        if fetched >= max_sitemaps:
            break
        fetched += 1
        try:
            xml_text = fetch_sitemap(sitemap_url)
        except Exception as exc:
            log(f"  sitemap failed: {sitemap_url} ({exc.__class__.__name__})")
            continue
        page_urls, children = parse_sitemap(xml_text, limit=max_urls - len(urls))
        for url in page_urls:
            if url not in urls:
                urls.append(url)
        for child in children:
            if child not in seen_sitemaps and len(queue) < max_sitemaps:
                seen_sitemaps.add(child)
                queue.append(child)
        log(f"  sitemap {sitemap_url}: {len(page_urls)} URLs, {len(children)} child sitemaps")
    return urls[:max_urls]


def link_priority(url: str) -> int:
    """Lower is better: prefer clean, shallow links over query-heavy deep links."""
    parts = urllib.parse.urlsplit(url)
    score = 1
    if parts.query:
        score += 3
    segments = [segment for segment in parts.path.split("/") if segment]
    score += min(max(0, len(segments) - 1), 4)
    if re.search(r"/(?:login|logout|signup|register|cart|account)(?:/|$)", parts.path, re.I):
        score += 6
    return score


def read_seeds(path: Path) -> list[str]:
    seeds: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        url = page_parser.canonicalize_url(line)
        if url and url not in seeds:
            seeds.append(url)
    return seeds


def _is_fresh(page: dict, hours: float) -> bool:
    if hours <= 0:
        return False
    fetched = page.get("fetched_at") or ""
    try:
        when = datetime.fromisoformat(fetched)
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - when
    return 0 <= age.total_seconds() < hours * 3600


def crawl(seeds: list[str], depth: int = 0, max_pages: int = 200, workers: int = 6,
          delay: float = 1.0, max_links: int = 6, same_host: bool = True,
          page_timeout: float = 15.0, log=print, previous: list[dict] | None = None,
          recrawl_after_hours: float = 0.0, sitemaps: bool = False,
          max_sitemap_urls: int = 500, time_limit: float = 0.0,
          deny: re.Pattern | None = None) -> dict:
    frontier = URLFrontier(max_pages=max_pages)
    robots = RobotsCache()
    throttler = HostThrottler(delay)
    deduper = NearDuplicateFilter()
    pages: list[dict] = []
    failures: list[dict] = []
    previous_pages = [page for page in (previous or []) if page.get("url")]
    prev_by_url = {page["url"]: page for page in previous_pages}
    processed: set[str] = set()
    results_lock = threading.Lock()
    started = time.monotonic()
    stats: dict = {
        "crawled": 0, "failed": 0, "redirects": 0, "queued": 0, "not_modified": 0,
        "reused": 0, "robots_blocked": 0, "duplicates": 0, "noindex": 0, "bytes": 0,
        "sitemap_urls": 0, "sitemap_queued": 0, "status_codes": {}, "hosts": {},
    }
    stop_flag = {"hit": False}

    for seed in seeds:
        frontier.push(seed, 0, 0)

    if sitemaps:
        sitemap_urls = discover_sitemaps(robots, seeds, max_urls=max_sitemap_urls, log=log)
        added = 0
        for url in sitemap_urls:
            if deny and deny.search(url):
                continue
            if frontier.push(url, 0, 2):
                added += 1
        with results_lock:
            stats["sitemap_urls"] = len(sitemap_urls)
            stats["sitemap_queued"] = added
        log(f"  sitemap seeding queued {added} URLs")

    def time_is_up() -> bool:
        if time_limit <= 0:
            return False
        return time.monotonic() - started >= time_limit

    def note_status(code: int) -> None:
        key = str(code)
        stats["status_codes"][key] = stats["status_codes"].get(key, 0) + 1

    def queue_links(doc: dict, level: int, base_url: str) -> None:
        if level >= depth:
            return
        host_name = (urllib.parse.urlsplit(base_url).hostname or "").lower()
        chosen = 0
        for link in doc.get("links") or []:
            if chosen >= max_links:
                break
            if deny and deny.search(link):
                continue
            parts = urllib.parse.urlsplit(link)
            if UTILITY_PATH.search(parts.path):
                continue
            if same_host and (parts.hostname or "").lower() != host_name:
                continue
            if frontier.push(link, level + 1, link_priority(link)):
                chosen += 1

    def store_page(doc: dict, url: str, log_progress: bool = True) -> None:
        with results_lock:
            pages.append(doc)
            stats["crawled"] = len(pages)
            if log_progress and len(pages) % 25 == 0:
                log(f"  crawled {len(pages)} pages (queue {frontier.queued})")

    def process(level: int, url: str) -> None:
        with results_lock:
            if url in processed:
                return
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not robots.can_fetch(url):
            with results_lock:
                stats["robots_blocked"] += 1
                failures.append({"url": url, "reason": "blocked by robots.txt"})
                processed.add(url)
            return
        try:
            extra = robots.crawl_delay(url)
        except Exception:
            extra = 0.0
        prior = prev_by_url.get(url)
        if prior and _is_fresh(prior, recrawl_after_hours):
            reused = dict(prior)
            store_page(reused, url)
            with results_lock:
                stats["reused"] += 1
                processed.add(url)
            queue_links(reused, level, url)
            return

        result: FetchResult | None = None
        last_error: FetchError | None = None
        for attempt in range(3):
            throttler.wait(host, extra)
            try:
                result = fetch_html(url, etag=(prior or {}).get("etag"),
                                    last_modified=(prior or {}).get("last_modified"),
                                    timeout=page_timeout)
                last_error = None
                break
            except FetchError as exc:
                last_error = exc
                if exc.status in (429, 503) and attempt < 2:
                    throttler.penalize(host, 5.0 * (attempt + 1))
                    continue
                if exc.reason == "timeout" and attempt < 2:
                    throttler.penalize(host, 1.0)
                    continue
                break
        if last_error is not None or result is None:
            with results_lock:
                processed.add(url)
                note_status(last_error.status if last_error and last_error.status else 0)
                failures.append({"url": url, "reason": (last_error.reason if last_error else "unknown error")})
            return

        with results_lock:
            note_status(result.status)
        if result.not_modified:
            if prior:
                doc = dict(prior)
                doc["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                if result.etag:
                    doc["etag"] = result.etag
                if result.last_modified:
                    doc["last_modified"] = result.last_modified
                with results_lock:
                    stats["not_modified"] += 1
                    processed.add(url)
                store_page(doc, url)
                queue_links(doc, level, url)
            else:
                with results_lock:
                    processed.add(url)
                    failures.append({"url": url, "reason": "HTTP 304 without a cached copy"})
            return

        final_url = result.final_url or url
        canonical_final = page_parser.canonicalize_url(final_url) or final_url
        if canonical_final != url:
            with results_lock:
                stats["redirects"] += 1
                processed.add(url)
            final_url = canonical_final
        doc = page_parser.extract_doc(result.text, final_url)
        if not doc:
            with results_lock:
                processed.add(url)
                failures.append({"url": url, "reason": "no readable text"})
            return

        with results_lock:
            stats["bytes"] += result.bytes_read
            host_key = doc.get("domain") or host
            stats["hosts"][host_key] = stats["hosts"].get(host_key, 0) + 1

        robots_tags = f"{result.x_robots} {doc.get('robots', '')}".lower()
        noindex = "noindex" in robots_tags or "none" in robots_tags
        nofollow = "nofollow" in robots_tags or "none" in robots_tags

        content = (doc.get("description") or "") + " " + (doc.get("text") or "")
        if not deduper.add(content, final_url):
            with results_lock:
                processed.add(url)
                processed.add(final_url)
                stats["duplicates"] += 1
                failures.append({"url": url, "reason": "near duplicate"})
            return

        doc["etag"] = result.etag
        doc["last_modified"] = result.last_modified
        doc.pop("robots", None)
        with results_lock:
            processed.add(url)
            processed.add(final_url)
            if noindex:
                stats["noindex"] += 1
        if noindex:
            log(f"  noindex: {final_url}")
        else:
            store_page(doc, url, log_progress=not noindex)
        if not nofollow:
            queue_links(doc, level, final_url)

    def worker() -> None:
        while True:
            if time_is_up():
                stop_flag["hit"] = True
                frontier.stop()
                return
            item = frontier.pop()
            if item is None:
                return
            level, url = item
            try:
                process(level, url)
            except Exception as exc:
                with results_lock:
                    processed.add(url)
                    stats["failed"] = len(failures)
                    failures.append({"url": url, "reason": f"{exc.__class__.__name__}: {str(exc)[:120]}"})
            finally:
                frontier.done()

    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, workers))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Incremental crawl: keep old pages that were not visited in this run.
    if previous_pages:
        known = {page["url"] for page in pages}
        for old in previous_pages:
            if old["url"] not in processed and old["url"] not in known:
                pages.append(old)
                known.add(old["url"])
    for failure in failures:
        if "status" not in failure:
            failure["status"] = None

    stats.update({
        "crawled": len(pages),
        "failed": len(failures),
        "queued": frontier.queued,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "stopped_by_time_limit": stop_flag["hit"],
    })
    return {
        "started_at": started_at,
        "finished_at": finished_at,
        "user_agent": USER_AGENT,
        "pages": pages,
        "failures": failures,
        "stats": stats,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Crawl pages with robots.txt, sitemaps and per-host delay.")
    ap.add_argument("--seeds", default=str(ROOT / "seeds.txt"))
    ap.add_argument("--out", default=str(ROOT / "crawl-data.json"))
    ap.add_argument("--depth", type=int, default=0, help="Link levels to follow after each seed.")
    ap.add_argument("--max-pages", type=int, default=200)
    ap.add_argument("--max-links", type=int, default=6, help="Links to follow per page.")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--delay", type=float, default=1.0, help="Minimum seconds between requests to one host.")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--any-host", action="store_true", help="Follow links to other hosts too.")
    ap.add_argument("--sitemaps", action="store_true", help="Seed URLs from robots.txt sitemaps or /sitemap.xml.")
    ap.add_argument("--max-sitemap-urls", type=int, default=500, help="Maximum URLs taken from sitemaps.")
    ap.add_argument("--time-limit", type=float, default=0.0, help="Stop after this many seconds (0 = no limit).")
    ap.add_argument("--incremental", action="store_true",
                    help="Reuse fresh pages and send ETag/Last-Modified validators from the existing --out file.")
    ap.add_argument("--recrawl-after", type=float, default=24.0,
                    help="With --incremental, reuse pages fetched less than this many hours ago.")
    ap.add_argument("--deny", default="", help="Regex of URLs to skip.")
    args = ap.parse_args()

    seeds = read_seeds(Path(args.seeds))
    if not seeds:
        print("No seed URLs found.")
        return 1
    out = Path(args.out)
    previous = None
    if args.incremental and out.exists():
        try:
            old = json.loads(out.read_text(encoding="utf-8"))
            previous = old.get("pages") if isinstance(old, dict) else old
            print(f"Incremental crawl: {len(previous or [])} cached pages from {out}")
        except Exception as exc:
            print(f"Could not read previous crawl ({exc}); doing a full crawl.")
    deny = re.compile(args.deny, re.I) if args.deny else None
    print(f"Crawling {len(seeds)} seeds | depth {args.depth} | max {args.max_pages} pages | delay {args.delay}s/host")
    result = crawl(seeds, depth=max(0, args.depth), max_pages=max(1, args.max_pages),
                   workers=max(1, min(args.workers, 16)), delay=max(0.0, args.delay),
                   max_links=max(0, args.max_links), same_host=not args.any_host,
                   page_timeout=args.timeout, previous=previous,
                   recrawl_after_hours=max(0.0, args.recrawl_after), sitemaps=args.sitemaps,
                   max_sitemap_urls=max(0, args.max_sitemap_urls), time_limit=max(0.0, args.time_limit),
                   deny=deny)
    out.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    stats = result["stats"]
    print(f"Crawled {stats['crawled']} pages, {stats['failed']} failed, {stats['redirects']} redirects, "
          f"{stats['not_modified']} not modified, {stats['reused']} reused, {stats['duplicates']} near duplicates, "
          f"{stats['robots_blocked']} blocked → {out} ({out.stat().st_size / 1024:.0f} KB, {stats['elapsed_seconds']}s)")
    if stats["status_codes"]:
        print("  status codes: " + ", ".join(f"{code}: {count}" for code, count in sorted(stats["status_codes"].items())))
    for failure in result["failures"][:10]:
        print(f"  - {failure['url']}: {failure['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
