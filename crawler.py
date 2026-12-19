#!/usr/bin/env python3
"""Prism crawler: URL frontier, robots.txt, per-host politeness, link discovery.

Usage:
    python3 crawler.py --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0

Writes crawl-data.json (pages with title, description, readable text and links).
Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import heapq
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone
from pathlib import Path

import page_parser

ROOT = Path(__file__).resolve().parent
USER_AGENT = "PrismCrawler/1.0 (+https://github.com/Nabil9888/search-engine)"
UA_TOKEN = "PrismCrawler"
TIMEOUT = 15
MAX_BYTES = 1_500_000
UTILITY_PATH = re.compile(r"/(?:bugs|copyright|changelog|contents|genindex|glossary|search|sitemap)(?:\.html?)?/?$", re.I)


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
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(robots_url)
        try:
            request = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read(500_000).decode("utf-8", "replace")
            parser.parse(raw.splitlines())
        except Exception:
            parser = None  # No robots.txt or fetch failed: allow crawling.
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
        self._cond = threading.Condition()

    def push(self, url: str, depth: int, priority: int = 0) -> bool:
        with self._cond:
            if url in self._seen or len(self._seen) >= self.max_pages:
                return False
            self._seen.add(url)
            self._counter += 1
            heapq.heappush(self._heap, (priority + depth * 10, self._counter, depth, url))
            self._cond.notify()
            return True

    def pop(self):
        with self._cond:
            while not self._heap and self._active > 0:
                self._cond.wait(timeout=0.5)
            if not self._heap:
                return None
            _, _, depth, url = heapq.heappop(self._heap)
            self._active += 1
            return depth, url

    def done(self) -> None:
        with self._cond:
            self._active -= 1
            self._cond.notify_all()

    @property
    def queued(self) -> int:
        with self._cond:
            return len(self._seen)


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


def crawl(seeds: list[str], depth: int = 0, max_pages: int = 200, workers: int = 6,
          delay: float = 1.0, max_links: int = 6, same_host: bool = True,
          page_timeout: float = 15.0, log=print) -> dict:
    frontier = URLFrontier(max_pages=max_pages)
    robots = RobotsCache()
    throttler = HostThrottler(delay)
    pages: list[dict] = []
    failures: list[dict] = []
    results_lock = threading.Lock()
    redirects = 0

    for seed in seeds:
        frontier.push(seed, 0, 0)

    def process(level: int, url: str) -> None:
        nonlocal redirects
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not robots.can_fetch(url):
            with results_lock:
                failures.append({"url": url, "reason": "blocked by robots.txt"})
            return
        try:
            extra = robots.crawl_delay(url)
        except Exception:
            extra = 0.0
        html_text, final_url = "", url
        for attempt in range(2):
            throttler.wait(host, extra)
            try:
                html_text, final_url = fetch_html(url)
                break
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 503) and attempt == 0:
                    throttler.penalize(host, 5.0)
                    continue
                raise
            except Exception as exc:
                if attempt == 0 and "timed out" in str(exc).lower():
                    throttler.penalize(host, 1.0)
                    continue
                raise
        final_url = page_parser.canonicalize_url(final_url) or url
        if final_url != url:
            redirects += 1
        doc = page_parser.extract_doc(html_text, final_url)
        if not doc:
            with results_lock:
                failures.append({"url": url, "reason": "no readable text"})
            return
        links = doc.get("links") or []
        with results_lock:
            pages.append(doc)
            if len(pages) % 25 == 0:
                log(f"  crawled {len(pages)} pages (queue {frontier.queued})")
        if level < depth:
            host_name = (urllib.parse.urlsplit(final_url).hostname or "").lower()
            same_host_links = [link for link in links
                               if not UTILITY_PATH.search(urllib.parse.urlsplit(link).path)
                               and (not same_host or (urllib.parse.urlsplit(link).hostname or "").lower() == host_name)]
            for link in same_host_links[:max_links]:
                frontier.push(link, level + 1, 1)

    def worker() -> None:
        while True:
            item = frontier.pop()
            if item is None:
                return
            level, url = item
            try:
                process(level, url)
            except Exception as exc:
                with results_lock:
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
    return {
        "started_at": started_at,
        "finished_at": finished_at,
        "user_agent": USER_AGENT,
        "pages": pages,
        "failures": failures,
        "stats": {"crawled": len(pages), "failed": len(failures), "redirects": redirects, "queued": frontier.queued},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Crawl seed pages with robots.txt and per-host delay.")
    ap.add_argument("--seeds", default=str(ROOT / "seeds.txt"))
    ap.add_argument("--out", default=str(ROOT / "crawl-data.json"))
    ap.add_argument("--depth", type=int, default=0, help="Link levels to follow after each seed.")
    ap.add_argument("--max-pages", type=int, default=200)
    ap.add_argument("--max-links", type=int, default=6, help="Links to follow per page.")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--delay", type=float, default=1.0, help="Minimum seconds between requests to one host.")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--any-host", action="store_true", help="Follow links to other hosts too.")
    args = ap.parse_args()

    seeds = read_seeds(Path(args.seeds))
    if not seeds:
        print("No seed URLs found.")
        return 1
    print(f"Crawling {len(seeds)} seeds | depth {args.depth} | max {args.max_pages} pages | delay {args.delay}s/host")
    result = crawl(seeds, depth=max(0, args.depth), max_pages=max(1, args.max_pages),
                   workers=max(1, min(args.workers, 16)), delay=max(0.0, args.delay),
                   max_links=max(0, args.max_links), same_host=not args.any_host,
                   page_timeout=args.timeout)
    out = Path(args.out)
    out.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    stats = result["stats"]
    print(f"Crawled {stats['crawled']} pages, {stats['failed']} failed, {stats['redirects']} redirects → {out} ({out.stat().st_size / 1024:.0f} KB)")
    for failure in result["failures"][:10]:
        print(f"  - {failure['url']}: {failure['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
