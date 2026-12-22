"""Crawler orchestration: workers, retries, storage, resume and CLI."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import random
import signal
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

from .config import Config
from .fetcher import Fetcher, FetchError, Response, RobotsDisallowed
from .frontier import Frontier, FrontierItem
from .htmlparse import parse_html, parse_sitemap
from .log import log, logger, setup_logging
from .robots import RobotsCache
from .state import StateStore
from .storage import JsonlWriter
from .textutil import decode_html, simhash
from .urls import is_trap, normalize, origin

HTML_TYPES = {"text/html", "application/xhtml+xml"}
XML_TYPES = {"application/xml", "text/xml"}


@dataclass
class Stats:
    fetched: int = 0
    stored: int = 0
    duplicates: int = 0
    robots_blocked: int = 0
    skipped: int = 0
    http_errors: int = 0
    errors: int = 0
    throttled: int = 0
    enqueued: int = 0


@dataclass
class Context:
    cfg: Config
    frontier: Frontier
    state: StateStore
    fetcher: Fetcher
    robots: RobotsCache
    writer: JsonlWriter
    stats: Stats = field(default_factory=Stats)
    fetched_before: int = 0


class FetchFailed(Exception):
    def __init__(self, message: str, throttled: bool = False) -> None:
        super().__init__(message)
        self.throttled = throttled


def _backoff(cfg: Config, attempt: int) -> float:
    base = min(cfg.backoff_cap, cfg.backoff_base * (2 ** attempt))
    return base * (0.5 + random.random() * 0.5)


def _retry_after(headers: dict[str, str], cap: float) -> float:
    value = headers.get("retry-after")
    if not value:
        return 0.0
    try:
        seconds = float(value.strip())
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return 0.0
        if when.tzinfo is None:
            return 0.0
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, min(seconds, cap))


async def enqueue(ctx: Context, url: str | None, depth: int, kind: int = 1) -> bool:
    cfg = ctx.cfg
    if not url or depth > cfg.max_depth or ctx.frontier.stopped:
        return False
    parts = urlsplit(url)
    host = parts.hostname
    if not host or parts.scheme not in ("http", "https"):
        return False
    if cfg.allowed_hosts and not any(
        host == allowed or host.endswith("." + allowed) for allowed in cfg.allowed_hosts
    ):
        return False
    if is_trap(url, cfg):
        return False
    if ctx.state.host_count(host) >= cfg.max_pages_per_host:
        return False
    if not ctx.state.add_url(url, host, depth, kind):
        return False
    await ctx.frontier.add(FrontierItem(url=url, host=host, depth=depth), kind=kind)
    ctx.stats.enqueued += 1
    return True


def _checker(ctx: Context):
    async def check(url: str) -> tuple[bool, float | None]:
        allowed, delay = await ctx.robots.check(url)
        if delay:
            host = urlsplit(url).hostname or ""
            if host:
                await ctx.frontier.set_base_delay(host, delay)
        return allowed, delay
    return check


async def _note_fetch(ctx: Context) -> None:
    ctx.stats.fetched += 1
    if ctx.fetched_before + ctx.stats.fetched >= ctx.cfg.max_pages:
        await ctx.frontier.stop()


async def fetch_with_retries(ctx: Context, item: FrontierItem) -> Response:
    cfg = ctx.cfg
    check = _checker(ctx)
    last_error = "unknown error"
    throttled = False
    for attempt in range(cfg.max_retries + 1):
        try:
            resp = await ctx.fetcher.fetch(item.url, check=check)
        except RobotsDisallowed:
            raise
        except FetchError as exc:
            last_error = str(exc)
            throttled = False
            logger.warning("fetch error", extra={"ctx": {"url": item.url, "attempt": attempt + 1, "error": last_error}})
            if attempt < cfg.max_retries:
                await asyncio.sleep(_backoff(cfg, attempt))
            continue
        if resp.status in (429, 503):
            wait = _retry_after(resp.headers, cfg.backoff_cap)
            await ctx.frontier.throttle(item.host, wait or cfg.backoff_base)
            ctx.stats.throttled += 1
            last_error = f"http {resp.status}"
            throttled = True
            logger.warning(
                "throttled",
                extra={"ctx": {"url": item.url, "status": resp.status, "wait": wait, "attempt": attempt + 1}},
            )
            if attempt < cfg.max_retries:
                await asyncio.sleep(wait if wait else _backoff(cfg, attempt))
            continue
        if 500 <= resp.status < 600:
            last_error = f"http {resp.status}"
            throttled = False
            logger.warning(
                "server error",
                extra={"ctx": {"url": item.url, "status": resp.status, "attempt": attempt + 1}},
            )
            if attempt < cfg.max_retries:
                await asyncio.sleep(_backoff(cfg, attempt))
            continue
        return resp
    raise FetchFailed(last_error, throttled=throttled)


def _looks_like_sitemap(ctype: str, url: str) -> bool:
    if ctype in XML_TYPES:
        return True
    return not ctype and url.endswith(".xml")


async def process(item: FrontierItem, ctx: Context) -> None:
    cfg = ctx.cfg
    host = item.host
    ctx.state.mark(item.url, "processing")
    try:
        resp = await fetch_with_retries(ctx, item)
    except RobotsDisallowed:
        ctx.state.mark(item.url, "skipped", error="robots")
        ctx.stats.robots_blocked += 1
        await ctx.frontier.done(host, "ok")
        return
    except FetchFailed as exc:
        ctx.state.mark(item.url, "failed", error=str(exc)[:300])
        ctx.stats.errors += 1
        await ctx.frontier.done(host, "throttled" if exc.throttled else "error")
        return

    await _note_fetch(ctx)
    if resp.status >= 400:
        ctx.state.mark(item.url, "failed", status=resp.status, error=f"http {resp.status}")
        ctx.stats.http_errors += 1
        await ctx.frontier.done(host, "ok")
        return
    if not (200 <= resp.status < 300):
        ctx.state.mark(item.url, "skipped", status=resp.status, error=f"http {resp.status}")
        ctx.stats.skipped += 1
        await ctx.frontier.done(host, "ok")
        return

    final_url = resp.url
    if final_url != item.url:
        final_host = urlsplit(final_url).hostname or host
        if ctx.state.add_url(final_url, final_host, item.depth, 1):
            ctx.stats.enqueued += 1
            ctx.state.mark(final_url, "done", status=resp.status, error="redirect target")

    ctype = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    body = resp.body

    if _looks_like_sitemap(ctype, final_url):
        parsed = parse_sitemap(body)
        if parsed is not None:
            locs, is_index = parsed
            added = 0
            for loc in locs[: cfg.max_sitemap_urls]:
                if await enqueue(ctx, normalize(loc), item.depth + 1, 0 if is_index else 1):
                    added += 1
            ctx.state.mark(item.url, "done", status=resp.status, error=f"sitemap+{added}")
            await ctx.frontier.done(host, "ok")
            return

    is_html = ctype in HTML_TYPES or (not ctype and b"<html" in body[:1024].lower())
    if not is_html:
        ctx.state.mark(item.url, "skipped", status=resp.status, error=f"content-type {ctype or 'unknown'}")
        ctx.stats.skipped += 1
        await ctx.frontier.done(host, "ok")
        return

    page = parse_html(decode_html(body, resp.headers.get("content-type", "")), final_url)

    if page.canonical:
        canonical = normalize(page.canonical)
        if canonical and canonical not in (item.url, final_url):
            ctx.state.mark(item.url, "skipped", status=resp.status, error="canonical")
            ctx.stats.skipped += 1
            await enqueue(ctx, canonical, item.depth, 1)
            await ctx.frontier.done(host, "ok")
            return

    text = page.text
    note: str | None = None
    if page.noindex:
        note = "noindex"
        ctx.stats.skipped += 1
    elif len(text) < 20:
        note = "empty"
        ctx.stats.skipped += 1
    else:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        fingerprint = simhash(text)
        if ctx.state.add_content(digest, fingerprint, final_url, max_distance=cfg.simhash_distance):
            record = {
                "url": final_url,
                "requested_url": item.url,
                "host": host,
                "title": page.title,
                "description": page.description,
                "text": text,
                "canonical": page.canonical,
                "depth": item.depth,
                "status": resp.status,
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "elapsed_ms": round(resp.elapsed * 1000),
                "sha256": digest,
                "simhash": fingerprint,
                "links": [target for target, _ in page.links][:500],
            }
            ctx.writer.write(record)
            ctx.stats.stored += 1
        else:
            note = "duplicate"
            ctx.stats.duplicates += 1
    ctx.state.mark(item.url, "done", status=resp.status, error=note)

    if not page.nofollow_all:
        for raw_target, nofollow in page.links:
            if nofollow:
                continue
            await enqueue(ctx, normalize(raw_target), item.depth + 1, 1)
    await ctx.frontier.done(host, "ok")


async def worker(ctx: Context) -> None:
    while True:
        item = await ctx.frontier.next()
        if item is None:
            return
        try:
            await process(item, ctx)
        except Exception:
            logger.exception("worker failure", extra={"ctx": {"url": item.url}})
            ctx.stats.errors += 1
            try:
                ctx.state.mark(item.url, "failed", error="internal error")
            except Exception:
                pass
            await ctx.frontier.done(item.host, "error")


async def monitor(ctx: Context, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=ctx.cfg.checkpoint_every_seconds)
        except asyncio.TimeoutError:
            pass
        try:
            ctx.state.checkpoint()
            ctx.writer.flush(fsync=True)
        except Exception:
            logger.exception("checkpoint failed")
        log(
            "progress",
            stats=asdict(ctx.stats),
            pending=ctx.frontier.pending,
            hosts=ctx.frontier.host_count,
        )


async def run(cfg: Config, reset: bool = False) -> int:
    data_dir = Path(cfg.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    state_path = data_dir / "state.sqlite3"
    if reset:
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(state_path) + suffix)
            if target.exists():
                target.unlink()
    state = StateStore(state_path)
    writer = JsonlWriter(data_dir / "pages.jsonl")
    frontier = Frontier(cfg)
    fetcher = Fetcher(cfg)
    robots = RobotsCache(cfg, fetcher)
    ctx = Context(
        cfg=cfg,
        frontier=frontier,
        state=state,
        fetcher=fetcher,
        robots=robots,
        writer=writer,
        fetched_before=state.count_fetched(),
    )
    resumed = 0
    for row in state.pending_rows():
        added = await frontier.add(
            FrontierItem(url=str(row["url"]), host=str(row["host"]), depth=int(row["depth"])),
            kind=int(row["kind"]),
        )
        if added:
            resumed += 1
    for seed in cfg.seeds:
        await enqueue(ctx, normalize(seed), 0, 1)
    if cfg.seed_sitemaps:
        for seed in cfg.seeds:
            normalized = normalize(seed)
            if normalized:
                await enqueue(ctx, origin(normalized).rstrip("/") + "/sitemap.xml", 0, 0)
    log(
        "start",
        seeds=len(cfg.seeds),
        resumed=resumed,
        pending=frontier.pending,
        fetched_before=ctx.fetched_before,
        max_pages=cfg.max_pages,
    )
    if ctx.fetched_before >= cfg.max_pages:
        log("limit reached", fetched=ctx.fetched_before, max_pages=cfg.max_pages)
        await frontier.stop()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop(*_args: object) -> None:
        log("shutdown requested")
        asyncio.ensure_future(frontier.stop())

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, RuntimeError):
            try:
                signal.signal(sig, lambda *_a: loop.call_soon_threadsafe(request_stop))
            except (ValueError, OSError):
                pass

    monitor_task = asyncio.create_task(monitor(ctx, stop))
    workers = [asyncio.create_task(worker(ctx)) for _ in range(cfg.max_workers)]
    try:
        await asyncio.gather(*workers)
    finally:
        stop.set()
        monitor_task.cancel()
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("monitor failed")
        ctx.writer.close()
        state.checkpoint()
        log("finish", stats=asdict(ctx.stats), pending=frontier.pending)
        state.close()
    return 0


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m spider",
        description="Resilient asyncio web crawler for Prism Search.",
    )
    parser.add_argument("--config", default="spider/config.json", help="path to JSON config")
    parser.add_argument("--reset", action="store_true", help="delete saved crawl state before starting")
    parser.add_argument("--seeds", nargs="+", help="override seed URLs from the config")
    parser.add_argument("--max-pages", type=int, help="override max_pages")
    args = parser.parse_args(argv)
    cfg = Config.load(args.config)
    if args.seeds:
        cfg.seeds = args.seeds
    if args.max_pages is not None:
        if args.max_pages < 1:
            raise SystemExit("--max-pages must be >= 1")
        cfg.max_pages = args.max_pages
    cfg.validate()
    setup_logging(cfg.log_level)
    try:
        return asyncio.run(run(cfg, reset=args.reset))
    except KeyboardInterrupt:
        return 130
