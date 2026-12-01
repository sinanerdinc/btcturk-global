"""Client-side sliding-window rate limiter.

The server counts 3 requests per 500 ms and 60 per 10 s per IP and API key. This
limiter is per process: other processes using the same key or IP share the
server quota but not this limiter.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence

DEFAULT_WINDOWS: tuple[tuple[int, float], ...] = ((3, 0.5), (60, 10.0))


class RateLimiter:
    def __init__(
        self,
        windows: Sequence[tuple[int, float]] = DEFAULT_WINDOWS,
        *,
        enabled: bool = True,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if any(limit < 1 or period <= 0 for limit, period in windows):
            raise ValueError("each window needs a positive limit and period")
        self._windows = tuple(windows)
        self._enabled = enabled and bool(self._windows)
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[float] = deque(maxlen=max((limit for limit, _ in self._windows), default=1))
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until one more request fits in every window, then record it."""
        if not self._enabled:
            return
        async with self._lock:
            while True:
                now = self._clock()
                wait = self._wait_time(now)
                if wait <= 0:
                    self._sent.append(now)
                    return
                await self._sleep(wait)

    def _wait_time(self, now: float) -> float:
        wait = 0.0
        for limit, period in self._windows:
            if len(self._sent) >= limit:
                oldest_in_window = self._sent[-limit]
                wait = max(wait, oldest_in_window + period - now)
        return wait
