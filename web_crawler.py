#!/usr/bin/env python3
"""Prism web crawler: fetches pages with Crawl4AI or Crawlee.

Two crawl engines are supported, each with a headless browser, so pages that
need JavaScript are indexed too:

- crawl4ai (default): https://github.com/unclecode/crawl4ai
- crawlee: https://github.com/apify/crawlee (Python package crawlee, from
  https://github.com/apify/crawlee-python)

This module adds the Prism crawl rules on top: same-host breadth-first
discovery up to a depth, seed files, robots.txt checks, a page cap and a time
limit. Output is crawl-data.json for indexer.py.

Usage:
    python3 web_crawler.py --seeds seeds.txt --depth 1 --max-pages 800 --delay 1.0
    python3 web_crawler.py --engine crawlee --seeds seeds.txt --depth 1 --max-pages 200
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import page_parser

ROOT = Path(__file__).resolve().parent
USER_AGENT = "PrismCrawler/3.0 (+https://github.com/Nabil9888/search-engine)"
CC_INDEX_BASE = "https://index.commoncrawl.org"
CC_DATA_BASE = "https://data.commoncrawl.org"
CC_COLLINFO_URL = CC_INDEX_BASE + "/collinfo.json"


def browser_channel() -> str | None:
    """Browser channel to use, or None for Playwright's bundled Chromium.

    PRISM_BROWSER_CHANNEL (e.g. chromium, msedge, chrome) picks one. On Windows,
    an installed Edge or Chrome is used when the variable is not set, so a
    browser download is not needed.
    """
    chosen = os.environ.get("PRISM_BROWSER_CHANNEL", "").strip()
    if chosen:
        return chosen
    if os.name == "nt":
        for channel, paths in (
            ("msedge", (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                         r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")),
            ("chrome", (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe")),
        ):
            if any(Path(path).exists() for path in paths):
                return channel
    return None


def _sitemap_urls(url: str, seen: set[str] | None = None) -> list[str]:
    """Return URLs listed in a sitemap (or sitemap index)."""
    if seen is None:
        seen = set()
    if url in seen:
        return []
    seen.add(url)
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as response:
            text = response.read().decode("utf-8", errors="replace")
    except Exception:
        return []
    import re
    urls: list[str] = []
    for loc in re.findall(r"<loc>\s*(.*?)\s*</loc>", text, re.I):
        loc = loc.strip()
        if not loc:
            continue
        if loc.lower().endswith(".xml"):
            urls.extend(_sitemap_urls(loc, seen))
        else:
            urls.append(loc)
    return urls


def read_seeds(path: Path) -> list[str]:
    seeds: list[str] = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            seeds.append(line)
    return seeds


def expand_sitemaps(seeds: list[str]) -> list[str]:
    """Expand sitemap URLs and auto-discover /sitemap.xml for each host."""
    expanded: list[str] = []
    seen: set[str] = set()
    for seed in seeds:
        if seed.lower().endswith(".xml"):
            for url in _sitemap_urls(seed):
                if url not in seen:
                    seen.add(url)
                    expanded.append(url)
            continue
        expanded.append(seed)
        seen.add(seed)
        import urllib.parse
        parsed = urllib.parse.urlsplit(seed)
        if parsed.scheme and parsed.netloc:
            sitemap_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/sitemap.xml", "", ""))
            for url in _sitemap_urls(sitemap_url):
                if url not in seen:
                    seen.add(url)
                    expanded.append(url)
    return expanded


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")


def commoncrawl_latest_index(timeout: float = 30.0) -> str:
    """Return the CDX API URL for the newest Common Crawl index."""
    request = urllib.request.Request(CC_COLLINFO_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("cdx-api"):
                return str(item["cdx-api"])
    raise ValueError("Common Crawl collection list is empty.")


def commoncrawl_index_url(cdx_api: str, seed: str) -> str:
    """Build one Common Crawl index query URL for a seed page."""
    parsed = urllib.parse.urlsplit(seed)
    target = (parsed.hostname or "") + (parsed.path or "/")
    if parsed.query:
        target += "?" + parsed.query
    params = urllib.parse.urlencode([
        ("url", target),
        ("output", "json"),
        ("matchType", "exact"),
        ("filter", "status:200"),
        ("filter", "mime:text/html"),
    ])
    return cdx_api + "?" + params


def parse_commoncrawl_index(text: str) -> list[dict]:
    """Parse newline-delimited JSON from a Common Crawl CDX response."""
    records = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("url") and item.get("filename"):
            records.append(item)
    return records


def commoncrawl_search(cdx_api: str, seed: str, timeout: float = 30.0) -> list[dict]:
    """Find archived HTML records for one seed URL in the Common Crawl index."""
    request = urllib.request.Request(commoncrawl_index_url(cdx_api, seed),
                                     headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(2_000_000).decode("utf-8", "replace")
    except Exception:
        return []
    return parse_commoncrawl_index(raw)


def commoncrawl_wet_url(filename: str, offset, length) -> str:
    """Return the WET data URL for a WARC record listed in the index."""
    path = str(filename or "")
    if "/warc/" in path:
        path = path.replace("/warc/", "/wet/")
    if path.endswith(".warc.gz"):
        path = path[:-len(".warc.gz")] + ".wet.gz"
    return CC_DATA_BASE + "/" + path.lstrip("/")


def parse_wet_record(raw: bytes, fallback_url: str = "") -> dict | None:
    """Turn one Common Crawl WET record (gzip or text) into a page record."""
    if not raw:
        return None
    data = raw
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            return None
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    if "\n\n" not in text:
        return None
    headers_text, content = text.split("\n\n", 1)
    headers = {}
    for line in headers_text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            headers[key.strip().lower()] = value.strip()
    if headers.get("warc-type") and headers["warc-type"].lower() != "conversion":
        return None
    url = headers.get("warc-target-uri") or fallback_url
    if not url:
        return None
    content = content.rstrip()
    if not content:
        return None
    lines = content.splitlines()
    title = lines[0].strip()[:300]
    body = "\n".join(lines[1:]).strip()
    flat = " ".join(body.split())
    description = flat[:240]
    language = headers.get("warc-identified-content-language") or ""
    if len(language) == 3 and language.isalpha():
        language = language.lower()[:2] if language.lower() != "eng" else "en"
    published = (headers.get("warc-date") or "")[:10]
    return {
        "url": url,
        "domain": _host(url),
        "title": title,
        "description": description,
        "text": flat[:2400],
        "headings": "",
        "published": published,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": "Common Crawl",
        "links": [],
        "language": language,
        "site_name": "",
        "favicon": "",
    }


def commoncrawl_fetch_page(record: dict, timeout: float = 60.0) -> dict | None:
    """Download one indexed WET record with an HTTP Range request."""
    try:
        offset = int(record.get("offset"))
        length = int(record.get("length"))
    except (TypeError, ValueError):
        return None
    if offset < 0 or length <= 0:
        return None
    url = commoncrawl_wet_url(record.get("filename") or "", offset, length)
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Range": f"bytes={offset}-{offset + length - 1}",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(length + 1024)
    except Exception:
        return None
    page = parse_wet_record(raw, record.get("url") or "")
    if page is None:
        return None
    canonical = page_parser.canonicalize_url(page["url"])
    if canonical:
        page["url"] = canonical
        page["domain"] = _host(canonical)
    return page


def _crawl_commoncrawl(seeds: list[str], max_pages: int, workers: int, timeout: float,
                       log) -> dict:
    """Fetch archived pages from Common Crawl WET files (no browser needed)."""
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    started = time.monotonic()
    failures: list[dict] = []
    pages: list[dict] = []
    status_codes: dict[str, int] = {}
    try:
        cdx_api = commoncrawl_latest_index(timeout=timeout)
    except Exception as exc:
        failures.append({"url": "", "reason": "Common Crawl index unavailable: " + str(exc)[:120],
                         "status": None})
        return _crawl_data(started_at, started, pages, failures, status_codes, 0, False,
                           "commoncrawl")
    seeds = _seed_urls(seeds)
    # Index lookups are slow. Look at only the seeds needed for this page cap.
    seeds = seeds[:max(1, max_pages * 3)] if max_pages else seeds[:50]
    seen: set[str] = set()
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(seeds), 8))) as pool:
        records = []
        for found in pool.map(lambda seed: commoncrawl_search(cdx_api, seed, timeout), seeds):
            for record in found:
                url = page_parser.canonicalize_url(record.get("url") or "")
                if not url or url in seen:
                    continue
                seen.add(url)
                records.append(record)
        if not records:
            failures.append({"url": ", ".join(seeds)[:200], "reason": "no Common Crawl records found",
                             "status": None})
        if max_pages:
            records = records[:max_pages]
        for page in pool.map(lambda record: commoncrawl_fetch_page(record, timeout), records):
            if max_pages and len(pages) >= max_pages:
                break
            if page is None:
                failures.append({"url": "", "reason": "WET record unavailable", "status": None})
                continue
            pages.append(page)
            status_codes["200"] = status_codes.get("200", 0) + 1
            log(f"  commoncrawl: kept {len(pages)} pages, {len(failures)} failed")
    return _crawl_data(started_at, started, pages, failures, status_codes, 0, False,
                       "commoncrawl")


def _seed_urls(seeds: list[str]) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for seed in seeds:
        url = page_parser.canonicalize_url(seed)
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def page_from_result(url: str, html: str) -> dict | None:
    """Turn one crawled HTML page into an indexable page record."""
    doc = page_parser.extract_doc(html or "", url)
    if doc is None:
        return None
    if "noindex" in (doc.get("robots") or "").lower():
        return None
    canonical = doc.get("canonical") or ""
    if canonical and _host(canonical) == _host(url):
        doc["url"] = canonical
        doc["domain"] = _host(canonical)
    doc.pop("robots", None)
    doc.pop("canonical", None)
    return doc


def _crawl_data(started_at: str, started: float, pages: list[dict], failures: list[dict],
                status_codes: dict[str, int], robots_blocked: int, stopped: bool,
                engine: str) -> dict:
    return {
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "user_agent": USER_AGENT,
        "crawler": engine,
        "pages": pages,
        "failures": failures,
        "stats": {
            "crawled": len(pages),
            "failed": len(failures),
            "robots_blocked": robots_blocked,
            "status_codes": status_codes,
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "stopped_by_time_limit": stopped,
        },
    }


async def _crawl_crawl4ai(seeds: list[str], depth: int, max_pages: int, max_links: int,
                          workers: int, delay: float, same_host: bool, time_limit: float,
                          timeout: float, log, state_path=None, resume: bool = False) -> dict:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig, RateLimiter
    from crawl4ai.async_dispatcher import MemoryAdaptiveDispatcher

    channel = browser_channel()
    browser = BrowserConfig(headless=True, user_agent=USER_AGENT, verbose=False,
                            **({"channel": channel, "chrome_channel": channel} if channel else {}))
    dispatcher = MemoryAdaptiveDispatcher(
        max_session_permit=max(1, workers),
        rate_limiter=RateLimiter(base_delay=(max(0.0, delay), max(0.0, delay)),
                                 max_delay=max(1.0, delay * 5), max_retries=2),
    )
    run = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        check_robots_txt=True,
        user_agent=USER_AGENT,
        page_timeout=int(timeout * 1000),
        stream=False,
        verbose=False,
    )

    if resume and state_path and Path(state_path).exists():
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
        started_at = state.get("started_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")
        started_epoch = float(state.get("started_epoch") or time.time())
        started = time.monotonic() - max(0.0, time.time() - started_epoch)
        level = int(state.get("level") or 0)
        pending = list(state.get("pending") or [])
        next_level_urls = list(state.get("next_level") or [])
        seen = set(state.get("seen") or [])
        pages = list(state.get("pages") or [])
        failures = list(state.get("failures") or [])
        status_codes = dict(state.get("status_codes") or {})
        robots_blocked = int(state.get("robots_blocked") or 0)
        stopped_by_time_limit = bool(state.get("stopped") or False)
    else:
        started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        started_epoch = time.time()
        started = time.monotonic()
        level = 0
        pending = _seed_urls(seeds)
        next_level_urls = []
        seen = set(pending)
        pages = []
        failures = []
        status_codes = {}
        robots_blocked = 0
        stopped_by_time_limit = False

    def save_state() -> None:
        if not state_path:
            return
        payload = {
            "engine": "crawl4ai", "started_at": started_at, "started_epoch": started_epoch,
            "level": level, "pending": pending, "next_level": next_level_urls,
            "seen": sorted(seen), "pages": pages, "failures": failures,
            "status_codes": status_codes, "robots_blocked": robots_blocked,
            "stopped": stopped_by_time_limit, "completed": False,
        }
        Path(state_path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    async with AsyncWebCrawler(config=browser) as crawler:
        while level <= depth and (not max_pages or len(pages) < max_pages):
            if time_limit and time.monotonic() - started >= time_limit:
                stopped_by_time_limit = True
                save_state()
                break
            if not pending:
                # current level is done; move to the next one
                pending = next_level_urls
                next_level_urls = []
                level += 1
                save_state()
                continue
            if level > depth:
                break
            left = max_pages - len(pages) if max_pages else 20
            chunk_size = min(20, max(1, left), len(pending))
            chunk = pending[:chunk_size]
            pending = pending[chunk_size:]
            results = await crawler.arun_many(chunk, config=run, dispatcher=dispatcher)
            fetched = len(chunk)
            for result in results:
                url = getattr(result, "url", "") or ""
                code = getattr(result, "status_code", None)
                if code is not None:
                    key = str(code)
                    status_codes[key] = status_codes.get(key, 0) + 1
                if not getattr(result, "success", False):
                    reason = str(getattr(result, "error_message", "") or "fetch failed")[:160]
                    if "robots" in reason.lower():
                        robots_blocked += 1
                    failures.append({"url": url, "reason": reason, "status": code})
                    continue
                page = page_from_result(url, getattr(result, "html", "") or "")
                if page is None:
                    failures.append({"url": url, "reason": "no usable text", "status": code})
                    continue
                pages.append(page)
                if level < depth:
                    host = _host(page["url"])
                    taken = 0
                    for link in page.get("links") or []:
                        if same_host and _host(link) != host:
                            continue
                        if link in seen:
                            continue
                        if taken >= max_links:
                            break
                        seen.add(link)
                        next_level_urls.append(link)
                        taken += 1
                if max_pages and len(pages) >= max_pages:
                    break
            log(f"  depth {level}: fetched {fetched}, kept {len(pages)} pages, {len(failures)} failed")
            save_state()

    if state_path:
        payload = {
            "engine": "crawl4ai", "started_at": started_at, "started_epoch": started_epoch,
            "level": depth + 1, "pending": [], "next_level": [],
            "seen": sorted(seen), "pages": pages, "failures": failures,
            "status_codes": status_codes, "robots_blocked": robots_blocked,
            "stopped": stopped_by_time_limit, "completed": True,
        }
        Path(state_path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    return _crawl_data(started_at, started, pages, failures, status_codes, robots_blocked,
                       stopped_by_time_limit, "crawl4ai")


async def _crawl_crawlee(seeds: list[str], depth: int, max_pages: int, max_links: int,
                         workers: int, delay: float, same_host: bool, time_limit: float,
                         timeout: float, log, state_path=None, resume: bool = False) -> dict:
    import tempfile
    from datetime import timedelta

    from crawlee import ConcurrencySettings
    from crawlee.configuration import Configuration
    from crawlee.crawlers import PlaywrightCrawler, PlaywrightCrawlingContext

    if resume and state_path and Path(state_path).exists():
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
        started_at = state.get("started_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")
        started = time.monotonic() - max(0.0, time.time() - float(state.get("started_epoch") or time.time()))
        pages = list(state.get("pages") or [])
        failures = list(state.get("failures") or [])
        seen_pages = set(state.get("seen_pages") or [])
        started_epoch = float(state.get("started_epoch") or time.time())
    else:
        started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        started_epoch = time.time()
        started = time.monotonic()
        pages = []
        failures = []
        seen_pages = set()

    def save_state() -> None:
        if not state_path:
            return
        Path(state_path).write_text(json.dumps({
            "engine": "crawlee", "started_at": started_at, "started_epoch": started_epoch,
            "pages": pages, "failures": failures, "seen_pages": sorted(seen_pages),
            "completed": False,
        }, ensure_ascii=False), encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix="prism-crawlee-") as storage:
        channel = browser_channel()
        crawler = PlaywrightCrawler(
            configuration=Configuration(storage_dir=storage, purge_on_start=True),
            headless=True,
            browser_launch_options={"channel": channel} if channel else None,
            max_crawl_depth=depth,
            max_requests_per_crawl=max_pages or None,
            respect_robots_txt_file=True,
            navigation_timeout=timedelta(seconds=timeout),
            request_handler_timeout=timedelta(seconds=max(5.0, timeout)),
            max_request_retries=2,
            concurrency_settings=ConcurrencySettings(max_concurrency=max(1, workers)),
            configure_logging=False,
        )

        @crawler.router.default_handler
        async def handle(context: PlaywrightCrawlingContext) -> None:
            url = context.request.loaded_url or context.request.url
            if url in seen_pages:
                return
            seen_pages.add(url)
            html = await context.page.content()
            page = page_from_result(url, html)
            if page is None:
                failures.append({"url": url, "reason": "no usable text", "status": None})
                save_state()
                return
            pages.append(page)
            await context.enqueue_links(
                strategy="same-hostname" if same_host else "all",
                limit=max_links,
            )
            save_state()

        urls = _seed_urls(seeds)
        if time_limit:
            run_task = asyncio.create_task(crawler.run(urls))
            done, _ = await asyncio.wait({run_task}, timeout=time_limit)
            if run_task not in done:
                await crawler.stop("time limit reached")
                await run_task
        else:
            await crawler.run(urls)

    if state_path:
        Path(state_path).write_text(json.dumps({
            "engine": "crawlee", "started_at": started_at, "started_epoch": started_epoch,
            "pages": pages, "failures": failures, "seen_pages": sorted(seen_pages),
            "completed": True,
        }, ensure_ascii=False), encoding="utf-8")
    log(f"  crawlee: kept {len(pages)} pages, {len(failures)} failed")
    return _crawl_data(started_at, started, pages, failures, {}, 0, False, "crawlee")


def crawl(seeds: list[str], depth: int = 0, max_pages: int = 0, max_links: int = 20,
          workers: int = 5, delay: float = 1.0, same_host: bool = True,
          time_limit: float = 0.0, timeout: float = 30.0, engine: str = "crawl4ai",
          log=print, state_path=None, resume: bool = False) -> dict:
    """Crawl seeds with Crawl4AI, Crawlee or Common Crawl and return crawl-data shaped pages and stats."""
    if engine == "commoncrawl":
        return _crawl_commoncrawl(seeds, max(0, max_pages), max(1, workers),
                                  max(1.0, timeout), log)
    seeds = expand_sitemaps(seeds)
    args = (seeds, max(0, depth), max(0, max_pages), max(0, max_links), max(1, workers),
            max(0.0, delay), same_host, max(0.0, time_limit), max(1.0, timeout), log,
            state_path, resume)
    if engine == "crawlee":
        try:
            import crawlee  # noqa: F401
        except ImportError as exc:
            raise RuntimeError("Crawlee is not installed. Run: pip install -r requirements.txt") from exc
        return asyncio.run(_crawl_crawlee(*args))
    if engine == "crawl4ai":
        try:
            import crawl4ai  # noqa: F401
        except ImportError as exc:
            raise RuntimeError("Crawl4AI is not installed. Run: pip install -r requirements.txt") from exc
        return asyncio.run(_crawl_crawl4ai(*args))
    raise ValueError(f"Unknown engine: {engine}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Crawl pages with Crawl4AI, Crawlee or Common Crawl archives.")
    ap.add_argument("--engine", choices=("crawl4ai", "crawlee", "commoncrawl"), default="crawl4ai")
    ap.add_argument("--seeds", default=str(ROOT / "seeds.txt"))
    ap.add_argument("--out", default=str(ROOT / "crawl-data.json"))
    ap.add_argument("--depth", type=int, default=0, help="Link levels to follow after each seed.")
    ap.add_argument("--max-pages", type=int, default=0, help="Page limit (0 = no limit).")
    ap.add_argument("--max-links", type=int, default=20, help="Links to follow per page.")
    ap.add_argument("--workers", type=int, default=5, help="Pages crawled at the same time.")
    ap.add_argument("--delay", type=float, default=1.0, help="Minimum seconds between requests to one host (crawl4ai).")
    ap.add_argument("--timeout", type=float, default=30.0, help="Page timeout in seconds.")
    ap.add_argument("--any-host", action="store_true", help="Follow links to other hosts too.")
    ap.add_argument("--time-limit", type=float, default=0.0, help="Stop after this many seconds (0 = no limit).")
    ap.add_argument("--state", default=None, help="Checkpoint file for resumable crawls.")
    ap.add_argument("--resume", action="store_true", help="Resume from --state.")
    args = ap.parse_args()

    seeds = read_seeds(Path(args.seeds))
    if not seeds:
        print("No seed URLs found.")
        return 1
    limit_text = f"max {args.max_pages} pages" if args.max_pages else "no page limit"
    print(f"Crawling {len(seeds)} seeds with {args.engine} | depth {args.depth} | {limit_text}")
    result = crawl(seeds, depth=args.depth, max_pages=args.max_pages, max_links=args.max_links,
                   workers=args.workers, delay=args.delay, same_host=not args.any_host,
                   time_limit=args.time_limit, timeout=args.timeout, engine=args.engine,
                   state_path=args.state, resume=args.resume)
    out = Path(args.out)
    out.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    stats = result["stats"]
    print(f"Crawled {stats['crawled']} pages, {stats['failed']} failed, "
          f"{stats['robots_blocked']} robots-blocked → {out} "
          f"({out.stat().st_size / 1024:.0f} KB, {stats['elapsed_seconds']}s)")
    for failure in result["failures"][:10]:
        print(f"  - {failure['url']}: {failure['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
