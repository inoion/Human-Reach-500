import asyncio

from app.scraping.limits import AdaptiveLimiter, DomainLimiter


async def test_limiter_caps_concurrency_and_grows_then_halves():
    lim = AdaptiveLimiter(start=3, maximum=8, step=2, window=4)
    active = {"n": 0, "peak": 0}

    async def job():
        async with lim.slot():
            active["n"] += 1
            active["peak"] = max(active["peak"], active["n"])
            await asyncio.sleep(0.01)
            active["n"] -= 1

    await asyncio.gather(*(job() for _ in range(12)))
    assert active["peak"] <= 3
    for _ in range(4):
        lim.record(True)
    assert lim.limit == 5
    for _ in range(40):
        lim.record(True)
    assert lim.limit == 8  # never above maximum
    lim.record(False, throttled=True)
    assert lim.limit == 4


async def test_unhealthy_window_does_not_grow():
    lim = AdaptiveLimiter(start=20, maximum=200, window=10)
    for i in range(30):
        lim.record(i % 3 != 0)  # ~67% success
    assert lim.limit == 20


def test_domain_key_groups_subdomains():
    d = DomainLimiter(2)
    assert d.sem("www.target.com") is d.sem("help.target.com")
    assert d.sem("www.target.com") is not d.sem("www.walmart.com")
