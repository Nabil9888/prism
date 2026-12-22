"""robots.txt fetch, parse and cache per origin."""
from __future__ import annotations

import asyncio
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from .config import Config
from .fetcher import Fetcher, FetchError


class RobotsCache:
    def __init__(self, cfg: Config, fetcher: Fetcher) -> None:
        self.cfg = cfg
        self.fetcher = fetcher
        self._cache: dict[str, tuple[float, RobotFileParser, float | None]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def check(self, url: str) -> tuple[bool, float | None]:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        now = asyncio.get_running_loop().time()
        entry = self._cache.get(origin)
        if entry is None or entry[0] <= now:
            lock = self._locks.setdefault(origin, asyncio.Lock())
            async with lock:
                entry = self._cache.get(origin)
                now = asyncio.get_running_loop().time()
                if entry is None or entry[0] <= now:
                    parser, delay, ttl = await self._load(origin)
                    entry = (now + ttl, parser, delay)
                    self._cache[origin] = entry
        parser, delay = entry[1], entry[2]
        return parser.can_fetch(self.cfg.robot_token, url), delay

    async def _load(self, origin: str) -> tuple[RobotFileParser, float | None, float]:
        token = self.cfg.robot_token
        try:
            resp = await self.fetcher.raw_get(origin + "/robots.txt", timeout=self.cfg.robots_timeout)
        except FetchError:
            return self._disallow(), None, min(300.0, self.cfg.robots_ttl)
        if 200 <= resp.status < 300:
            parser = RobotFileParser()
            parser.parse(resp.body.decode("utf-8", "replace").splitlines())
            parser.last_checked = time.time()
            delay: float | None = None
            crawl = parser.crawl_delay(token)
            if crawl:
                delay = float(crawl)
            else:
                rate = parser.request_rate(token)
                if rate and rate.requests:
                    delay = rate.seconds / rate.requests
            return parser, delay, self.cfg.robots_ttl
        if resp.status in (401, 403) or resp.status >= 500:
            return self._disallow(), None, min(300.0, self.cfg.robots_ttl)
        return self._allow(), None, self.cfg.robots_ttl

    @staticmethod
    def _allow() -> RobotFileParser:
        parser = RobotFileParser()
        parser.allow_all = True
        return parser

    @staticmethod
    def _disallow() -> RobotFileParser:
        parser = RobotFileParser()
        parser.disallow_all = True
        return parser
