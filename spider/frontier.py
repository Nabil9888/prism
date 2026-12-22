"""Per-host URL frontier with priority queue, politeness delay and circuit breaker."""
from __future__ import annotations

import asyncio
import heapq
import itertools
import random
from dataclasses import dataclass, field

from .config import Config


@dataclass
class FrontierItem:
    url: str
    host: str
    depth: int


@dataclass
class HostState:
    name: str
    base_delay: float
    delay: float
    heap: list = field(default_factory=list)
    in_flight: int = 0
    next_allowed: float = 0.0
    last_used: float = 0.0
    failures: int = 0
    breaker_trips: int = 0
    open_until: float = 0.0
    half_open: bool = False


class Frontier:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._hosts: dict[str, HostState] = {}
        self._seq = itertools.count()
        self._pending = 0
        self._stopped = False
        self._cond = asyncio.Condition()

    @property
    def pending(self) -> int:
        return self._pending

    @property
    def host_count(self) -> int:
        return len(self._hosts)

    @property
    def stopped(self) -> bool:
        return self._stopped

    def _host(self, host: str) -> HostState:
        state = self._hosts.get(host)
        if state is None:
            state = HostState(name=host, base_delay=self.cfg.min_delay, delay=self.cfg.min_delay)
            self._hosts[host] = state
        return state

    async def add(self, item: FrontierItem, kind: int = 1) -> bool:
        async with self._cond:
            if self._stopped:
                return False
            state = self._host(item.host)
            heapq.heappush(state.heap, (kind, item.depth, next(self._seq), item))
            self._pending += 1
            self._cond.notify()
            return True

    async def stop(self) -> None:
        async with self._cond:
            self._stopped = True
            self._cond.notify_all()

    async def set_base_delay(self, host: str, delay: float) -> None:
        async with self._cond:
            state = self._host(host)
            state.base_delay = max(self.cfg.min_delay, delay)
            state.delay = max(state.delay, state.base_delay)
            self._cond.notify_all()

    async def throttle(self, host: str, wait_seconds: float) -> None:
        async with self._cond:
            state = self._hosts.get(host)
            if state is None:
                return
            now = asyncio.get_running_loop().time()
            wait = min(max(wait_seconds, 0.0), self.cfg.max_delay)
            state.delay = min(self.cfg.max_delay, max(state.delay * 2.0, state.base_delay, wait))
            state.next_allowed = max(state.next_allowed, now + wait)
            self._cond.notify_all()

    async def next(self) -> FrontierItem | None:
        loop = asyncio.get_running_loop()
        async with self._cond:
            while True:
                if self._stopped or self._pending == 0:
                    return None
                now = loop.time()
                best: HostState | None = None
                next_wake: float | None = None
                for state in self._hosts.values():
                    if not state.heap:
                        continue
                    if state.open_until:
                        if now < state.open_until:
                            next_wake = state.open_until if next_wake is None else min(next_wake, state.open_until)
                            continue
                        state.open_until = 0.0
                        state.half_open = True
                    limit = 1 if state.half_open else self.cfg.max_per_host
                    if state.in_flight >= limit:
                        continue
                    if now < state.next_allowed:
                        next_wake = state.next_allowed if next_wake is None else min(next_wake, state.next_allowed)
                        continue
                    if best is None or state.last_used < best.last_used:
                        best = state
                if best is not None:
                    _kind, _depth, _seq, item = heapq.heappop(best.heap)
                    best.in_flight += 1
                    best.last_used = now
                    best.next_allowed = now + best.delay * (1.0 + random.uniform(0.0, self.cfg.jitter))
                    return item
                if next_wake is None:
                    await self._cond.wait()
                else:
                    try:
                        await asyncio.wait_for(self._cond.wait(), timeout=max(0.01, next_wake - now))
                    except asyncio.TimeoutError:
                        pass

    async def done(self, host: str, outcome: str = "ok") -> None:
        loop = asyncio.get_running_loop()
        async with self._cond:
            state = self._hosts.get(host)
            if state is None:
                return
            state.in_flight = max(0, state.in_flight - 1)
            self._pending = max(0, self._pending - 1)
            now = loop.time()
            if outcome == "ok":
                state.failures = 0
                if state.half_open:
                    state.half_open = False
                    state.breaker_trips = 0
                state.delay = max(state.base_delay, state.delay * 0.9)
            elif outcome == "error":
                state.failures += 1
                if state.half_open or state.failures >= self.cfg.breaker_threshold:
                    state.breaker_trips += 1
                    cooldown = self.cfg.breaker_cooldown * (2 ** min(state.breaker_trips - 1, 6))
                    state.open_until = now + min(cooldown, self.cfg.breaker_max_cooldown)
                    state.half_open = False
                    state.failures = 0
            if state.next_allowed < now:
                state.next_allowed = now
            self._cond.notify_all()
