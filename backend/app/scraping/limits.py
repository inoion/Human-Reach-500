"""Concurrency control for ScrapeOps requests.

- AdaptiveLimiter: a global limit that starts low (20) and grows while the
  success rate stays healthy, halving on throttling (429). Hard cap = plan
  concurrency (200).
- DomainLimiter: at most N in-flight requests per target domain.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import AsyncIterator

log = logging.getLogger("humanreach.limits")


class AdaptiveLimiter:
    def __init__(self, start: int = 200, maximum: int = 200, minimum: int = 2,
                 step: int = 5, window: int = 20, healthy_ratio: float = 0.9):
        self.maximum = max(1, maximum)
        self.minimum = max(1, min(minimum, self.maximum))
        self.limit = max(self.minimum, min(start, self.maximum))
        self.step = step
        self.window = window
        self.healthy_ratio = healthy_ratio
        self.active = 0
        self.peak_active = 0
        self.peak_limit = self.limit
        self._outcomes: deque[bool] = deque(maxlen=window)
        self._since_change = 0
        self._cond = asyncio.Condition()

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        async with self._cond:
            await self._cond.wait_for(lambda: self.active < self.limit)
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
        try:
            yield
        finally:
            async with self._cond:
                self.active -= 1
                self._cond.notify_all()

    def record(self, success: bool, throttled: bool = False) -> None:
        """Feed request outcomes; adjusts the limit."""
        if throttled:
            new = max(self.minimum, self.limit // 2)
            if new != self.limit:
                log.warning("throttled (429): concurrency %s -> %s", self.limit, new)
            self.limit = new
            self._outcomes.clear()
            self._since_change = 0
            return
        self._outcomes.append(success)
        self._since_change += 1
        if (len(self._outcomes) == self.window and self._since_change >= self.window
                and sum(self._outcomes) / self.window >= self.healthy_ratio
                and self.limit < self.maximum):
            self.limit = min(self.maximum, self.limit + self.step)
            self.peak_limit = max(self.peak_limit, self.limit)
            self._since_change = 0
            log.info("healthy success rate: concurrency raised to %s", self.limit)
            # wake waiters for the new capacity
            asyncio.get_event_loop().create_task(self._notify())

    async def _notify(self) -> None:
        async with self._cond:
            self._cond.notify_all()


class AdaptiveBrandGate:
    """Brand-level concurrency (an async context manager, drop-in for a Semaphore) that adapts to the
    machine: it grows by `step` while free memory is comfortable, request failures are low and every
    slot is busy; it shrinks by a quarter when free memory falls below `reduce_below_mb` and by `step`
    when the recent request failure rate is high. (Below MIN_FREE_MEMORY_MB the MemoryGuard stops new
    work entirely.) Browser sessions are limited separately and are not affected."""

    def __init__(self, start: int, maximum: int, minimum: int = 2, *, reduce_below_mb: int = 1500,
                 grow_above_mb: int | None = None, probe=None, failure_rate=None, step: int = 2,
                 interval: float = 10.0, clock=time.monotonic):
        self.maximum = max(1, maximum)
        self.minimum = max(1, min(minimum, self.maximum))
        self.limit = max(self.minimum, min(start, self.maximum))
        self.reduce_below_mb = reduce_below_mb
        self.grow_above_mb = grow_above_mb if grow_above_mb is not None else reduce_below_mb + 1000
        self._probe = probe
        self._failure_rate = failure_rate
        self.step, self.interval, self._clock = step, interval, clock
        self._last_change = clock()
        self.active = self.peak_active = 0
        self.peak_limit = self.limit
        self.min_free_mb: int | None = None
        self.changes: list[str] = []

    def adapt(self) -> None:
        free = self._probe() if self._probe else None
        if free is not None:
            self.min_free_mb = free if self.min_free_mb is None else min(self.min_free_mb, free)
        now = self._clock()
        if now - self._last_change < self.interval:
            return
        rate = self._failure_rate() if self._failure_rate else 0.0
        if free is not None and free < self.reduce_below_mb:
            new, why = max(self.minimum, (self.limit * 3) // 4), f"free memory {free} MB"
        elif rate > 0.3:
            new, why = max(self.minimum, self.limit - self.step), f"request failure rate {rate:.0%}"
        elif (free is None or free >= self.grow_above_mb) and rate <= 0.1 and self.active >= self.limit:
            new, why = min(self.maximum, self.limit + self.step), "healthy memory and requests"
        else:
            return
        if new != self.limit:
            self.changes.append(f"{self.limit}->{new} ({why})")
            log.info("brand concurrency %s -> %s (%s)", self.limit, new, why)
            self.limit = new
            self.peak_limit = max(self.peak_limit, new)
            self._last_change = now

    async def __aenter__(self):
        while True:
            self.adapt()
            if self.active < self.limit:
                break
            await asyncio.sleep(0.5)
        self.active += 1            # no await between the check and the increment
        self.peak_active = max(self.peak_active, self.active)
        return self

    async def __aexit__(self, *exc) -> None:
        self.active -= 1


class DomainLimiter:
    def __init__(self, per_domain: int = 2):
        self.per_domain = max(1, per_domain)
        self._sems: dict[str, asyncio.Semaphore] = {}

    @staticmethod
    def key(host: str) -> str:
        # Group subdomains under the registrable domain (www.x.com, help.x.com -> x.com).
        parts = host.lower().split(":")[0].split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else host.lower()

    def sem(self, host: str) -> asyncio.Semaphore:
        k = self.key(host)
        if k not in self._sems:
            self._sems[k] = asyncio.Semaphore(self.per_domain)
        return self._sems[k]
