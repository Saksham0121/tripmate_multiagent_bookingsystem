"""P4.3: circuit breaker, rate limits, request coalescing (real Redis, test-only key prefix)."""

import asyncio
import time
import uuid
from pathlib import Path

import httpx
import pytest

from tripmate.shared import resilience, serpapi_client
from tripmate.shared.config import get_settings


def name() -> str:
    return f"t-{uuid.uuid4().hex[:8]}"


async def fail(b: resilience.CircuitBreaker):
    with pytest.raises(RuntimeError):
        async with b.guard():
            raise RuntimeError("provider down")


async def test_breaker_opens_after_threshold_then_fails_fast():
    b = resilience.CircuitBreaker(name(), fail_threshold=5, window_s=60, open_s=30)
    for _ in range(5):
        await fail(b)
    start = time.perf_counter()
    with pytest.raises(resilience.BreakerOpen):
        async with b.guard():
            raise AssertionError("must not run while open")
    assert time.perf_counter() - start < 0.05


async def test_half_open_probe_closes_on_success_and_reopens_on_failure():
    b = resilience.CircuitBreaker(name(), fail_threshold=2, window_s=60, open_s=0.2)
    await fail(b)
    await fail(b)
    await asyncio.sleep(0.25)
    await fail(b)  # the single probe fails -> open again
    with pytest.raises(resilience.BreakerOpen):
        async with b.guard():
            pass
    await asyncio.sleep(0.25)
    async with b.guard():  # probe succeeds -> closed
        pass
    async with b.guard():
        pass
    assert await b.state() == "closed"


async def test_only_one_probe_while_half_open():
    b = resilience.CircuitBreaker(name(), fail_threshold=1, window_s=60, open_s=0.1)
    await fail(b)
    await asyncio.sleep(0.15)
    assert [await b.allow() for _ in range(3)] == [True, False, False]


async def test_rate_limiter_window():
    key = name()
    waits = [await resilience.rate_limit(key, limit=3, window_s=60) for _ in range(4)]
    assert waits[:3] == [0, 0, 0] and 0 < waits[3] <= 60


@pytest.fixture
async def serpapi_breaker():
    await resilience.breaker("serpapi").reset()
    yield
    await resilience.breaker("serpapi").reset()


async def test_serpapi_breaker_opens_and_skips_http(monkeypatch, serpapi_breaker):
    calls = []

    async def timeout(params):
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    async def no_cache(k):
        return None
    monkeypatch.setattr(serpapi_client, "_fetch", timeout)
    monkeypatch.setattr(serpapi_client, "_cache_get", no_cache)
    monkeypatch.setattr(serpapi_client, "PROVIDER_RPS", 1000)
    for i in range(5):
        with pytest.raises(serpapi_client.SearchError):
            await serpapi_client.search({"q": f"x{i}"}, "flight")
    start = time.perf_counter()
    with pytest.raises(serpapi_client.SearchError, match="down"):
        await serpapi_client.search({"q": "y"}, "flight")
    assert time.perf_counter() - start < 0.05 and len(calls) == 5


async def test_identical_concurrent_searches_make_one_call(monkeypatch, serpapi_breaker):
    calls = []

    async def slow(params):
        calls.append(1)
        await asyncio.sleep(0.3)
        return {"best_flights": []}
    monkeypatch.setattr(serpapi_client, "_fetch", slow)
    params = {"q": f"coalesce-{uuid.uuid4()}"}
    results = await asyncio.gather(*[serpapi_client.search(params, "flight") for _ in range(20)])
    assert len(calls) == 1 and all(r == {"best_flights": []} for r in results)


async def test_groq_breaker_open_goes_straight_to_gemini(monkeypatch):
    from pydantic import BaseModel

    from tripmate.shared import llm

    class Out(BaseModel):
        city: str
    called = []

    async def groq(*a):
        called.append("groq")
        return Out(city="X")

    async def gemini(*a):
        called.append("gemini")
        return Out(city="DEL")
    b = resilience.breaker("llm-groq")
    await b.reset()
    for _ in range(5):
        await fail(b)
    monkeypatch.setattr(llm, "_providers", lambda: [("groq", groq, llm.get_settings().llm_primary_model), ("gemini", gemini, "g")])
    try:
        assert (await llm.structured_call(Out, "s", "u")).city == "DEL" and called == ["gemini"]
    finally:
        await b.reset()


def test_booking_and_payment_code_never_uses_a_breaker():
    root = Path(__file__).resolve().parents[1] / "tripmate/agents/booking_agent"
    for f in root.glob("*.py"):
        text = f.read_text()
        assert "resilience" not in text and "CircuitBreaker" not in text, f.name  # ledger idempotency instead


async def test_redis_down_falls_back_to_in_process(monkeypatch):
    def down():
        raise ConnectionError("redis down")
    monkeypatch.setattr(resilience.redis_client, "get", down)
    b = resilience.CircuitBreaker(name(), fail_threshold=2, window_s=60, open_s=30)
    await fail(b)
    await fail(b)
    with pytest.raises(resilience.BreakerOpen):
        async with b.guard():
            pass
    assert await resilience.rate_limit(name(), limit=1, window_s=60) == 0  # limits fail open without Redis


async def test_search_cache_is_namespaced(monkeypatch):
    """Regression: an unprefixed cache key let a test's fake 'Invalid API key' answer leak into the dev stack."""
    keys = []

    async def cache_get(k):
        keys.append(k)
        return {"best_flights": []}
    monkeypatch.setattr(serpapi_client, "_cache_get", cache_get)
    await serpapi_client.search({"q": "namespaced"}, "flight")
    assert keys and keys[0].startswith(get_settings().redis_prefix + "serpapi:")


async def test_empty_flight_result_is_retried_without_serpapi_cache(monkeypatch, serpapi_breaker):
    """SerpApi can keep serving a cached 'no results' for a query that has flights."""
    calls = []

    async def fetch(params):
        calls.append(params.get("no_cache"))
        return {"best_flights": [1]} if params.get("no_cache") else {"error": serpapi_client.NO_RESULTS}
    monkeypatch.setattr(serpapi_client, "_fetch", fetch)
    monkeypatch.setattr(serpapi_client, "PROVIDER_RPS", 1000)
    params = {"engine": "google_flights", "q": f"retry-{uuid.uuid4()}"}
    assert await serpapi_client.search(params, "flight") == {"best_flights": [1]}
    assert await serpapi_client.search(params, "flight") == {"best_flights": [1]}  # cached under the original query
    assert calls == [None, "true"]


async def test_flight_route_with_no_results_is_empty_not_search_down(monkeypatch, serpapi_breaker):
    """A real 'no results' (even after the uncached retry) must reach the graph as no flights, not SearchError."""
    async def fetch(params):
        return {"error": serpapi_client.NO_RESULTS}
    monkeypatch.setattr(serpapi_client, "_fetch", fetch)
    monkeypatch.setattr(serpapi_client, "PROVIDER_RPS", 1000)
    assert await serpapi_client.search({"engine": "google_flights", "q": f"empty-{uuid.uuid4()}"}, "flight") == {}


# --- 2026-12-11: lock release and counter expiry ---

async def test_leader_that_outlived_its_lock_leaves_the_new_leaders_lock_alone():
    from tripmate.shared import redis_client
    key = name()
    lock = redis_client.key("lock", key)
    async with resilience.single_flight(key, timeout_s=1) as first:
        assert first
        await redis_client.get().delete(lock)                    # the first leader's lock expired...
        await redis_client.get().set(lock, "other-leader", ex=30)  # ...and another request is leading now
    # the first leader finishes while the other one still works: its lock must stay
    assert await redis_client.get().get(lock) == "other-leader"
    await redis_client.get().delete(lock)


async def test_counters_always_expire():
    from tripmate.shared import redis_client
    b = resilience.CircuitBreaker(name(), fail_threshold=100, window_s=60)
    await fail(b)
    await fail(b)
    assert 0 < await redis_client.get().ttl(b._k("fails")) <= 60  # set with the first INCR, not reset by later ones
    key = name()
    await resilience.rate_limit(key, limit=5, window_s=60)
    [k] = [k async for k in redis_client.get().scan_iter(redis_client.key("rate", key, "*"))]
    assert 0 < await redis_client.get().ttl(k) <= 61
