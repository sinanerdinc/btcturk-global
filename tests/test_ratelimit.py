import asyncio

import pytest

from btcturk_global.ratelimit import RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


async def test_short_window_blocks_fourth_request() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)

    for _ in range(3):
        await limiter.acquire()
    assert clock.sleeps == []

    await limiter.acquire()

    assert clock.sleeps == [pytest.approx(0.5)]
    assert clock.now == pytest.approx(0.5)


async def test_long_window_blocks_sixty_first_request() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)

    for _ in range(60):
        await limiter.acquire()
        clock.now += 0.1

    await limiter.acquire()

    # 60 requests sent at t=0.0..5.9; the 61st must wait for t=10.0.
    assert clock.now == pytest.approx(10.0)


async def test_no_wait_when_spaced() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)

    for _ in range(20):
        await limiter.acquire()
        clock.now += 0.2

    assert clock.sleeps == []


async def test_disabled_never_waits() -> None:
    clock = FakeClock()
    limiter = RateLimiter(enabled=False, clock=clock, sleep=clock.sleep)

    for _ in range(100):
        await limiter.acquire()

    assert clock.sleeps == []


async def test_custom_windows() -> None:
    clock = FakeClock()
    limiter = RateLimiter(windows=[(1, 0.2)], clock=clock, sleep=clock.sleep)

    await limiter.acquire()
    await limiter.acquire()

    assert clock.sleeps == [pytest.approx(0.2)]


async def test_concurrent_callers_respect_limit() -> None:
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)
    times: list[float] = []

    async def call() -> None:
        await limiter.acquire()
        times.append(clock.now)

    await asyncio.gather(*(call() for _ in range(7)))

    assert sorted(times) == pytest.approx([0, 0, 0, 0.5, 0.5, 0.5, 1.0])


def test_invalid_window_rejected() -> None:
    with pytest.raises(ValueError):
        RateLimiter(windows=[(0, 1.0)])
