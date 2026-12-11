"""SerpApi HTTP + Redis cache shared by the flight and hotel adapters.

Resilience (P4.3): identical in-flight searches share one call, calls are rate-limited across processes, and a
circuit breaker answers "search is down" fast instead of piling up timeouts.
"""

import asyncio
import hashlib
import json
import logging
import time

import httpx

from tripmate.shared import metrics, redis_client, resilience, scenarios
from tripmate.shared.config import get_settings

log = logging.getLogger(__name__)
URL = "https://serpapi.com/search.json"
PROVIDER_RPS = 1          # SerpApi calls per second across all processes
MAX_WAIT_S = 2            # wait at most this long for a rate-limit slot, then fail fast
COALESCE_WAIT_S = 15      # followers wait this long for the leader's result
NO_RESULTS = "Google Flights hasn't returned any results for this query."


class SearchError(RuntimeError):
    pass


async def _fetch(params: dict) -> dict:
    async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=3)) as c:
        r = await c.get(URL, params=params)
        r.raise_for_status()
        return r.json()


async def _cache_get(key: str) -> dict | None:
    try:
        v = await redis_client.get().get(key)
        return json.loads(v) if v else None
    except Exception as e:  # noqa: BLE001 - cache is an optimisation; never fail a search because Redis is down
        log.warning("cache get failed: %s", e)
        return None


async def _cache_set(key: str, value: dict, ttl: int) -> None:
    try:
        await redis_client.get().set(key, json.dumps(value), ex=ttl)
    except Exception as e:  # noqa: BLE001 - cache must never fail a search
        log.warning("cache set failed: %s", e)


async def _call_provider(params: dict, what: str) -> dict:
    if not await resilience.wait_for_slot("serpapi", PROVIDER_RPS, 1, MAX_WAIT_S):
        raise SearchError(f"{what} search failed: busy")
    try:
        async with resilience.breaker("serpapi").guard(), \
                metrics.timed("provider_latency_ms", errors="provider_errors_total", provider="serpapi"):
            return await _fetch({**params, "api_key": get_settings().serpapi_api_key})
    except resilience.BreakerOpen as e:
        raise SearchError(f"{what} search is down right now (circuit open)") from e
    except httpx.HTTPError as e:
        raise SearchError(f"{what} search failed: {type(e).__name__}") from e


async def _simulated(params: dict, what: str, user: str) -> dict:
    """Demo switch `provider_timeout`: this user's next searches time out and trip a breaker that is theirs alone."""
    timeout = await scenarios.take(user, "provider_timeout")
    try:
        async with resilience.breaker(f"serpapi-sim-{user}").guard():
            if timeout:
                await asyncio.sleep(0.2)
                raise httpx.ReadTimeout("simulated provider timeout")
            return await _call_provider(params, what)
    except resilience.BreakerOpen as e:
        raise SearchError(f"{what} search is down right now (circuit open)") from e
    except httpx.HTTPError as e:
        raise SearchError(f"{what} search failed: {type(e).__name__}") from e


async def search(params: dict, what: str) -> dict:
    """Cached SerpApi call; `params` without api_key. Raises SearchError on transport or provider errors."""
    user = scenarios.acting_user.get()
    if await scenarios.sim_breaker(user):
        return _checked(await _simulated(params, what, user), what)
    # Namespaced like every other key: test runs and the dev stack must never read each other's cached results.
    key = redis_client.key("serpapi", hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest())
    raw = await _cache_get(key)
    if raw is not None:
        return _checked(raw, what)
    # longer than the worst leader: 2 s slot wait + 15 s call + 15 s no_cache retry; the lock is released early anyway
    async with resilience.single_flight(key, timeout_s=40) as leader:
        if not leader:  # someone is already fetching exactly this: wait for their result in the cache
            deadline = time.monotonic() + COALESCE_WAIT_S
            while time.monotonic() < deadline:
                await asyncio.sleep(0.1)
                if (raw := await _cache_get(key)) is not None:
                    return _checked(raw, what)
        try:
            raw = await _call_provider(params, what)
            # SerpApi can keep serving a cached empty flight result; ask once for a fresh one (costs one search).
            if params.get("engine") == "google_flights" and raw.get("error") == NO_RESULTS:
                raw = await _call_provider({**params, "no_cache": "true"}, what)
        except SearchError as e:  # followers see the failure at once instead of waiting it out
            await _cache_set(key, {"error": str(e), "__transient__": True}, ttl=5)
            raise
        await _cache_set(key, raw, ttl=get_settings().serpapi_cache_ttl_s if "error" not in raw else 60)
    return _checked(raw, what)


def _checked(raw: dict, what: str) -> dict:
    if raw.get("__transient__"):
        raise SearchError(raw["error"])
    if "hasn't returned any results" in raw.get("error", ""):
        return {}  # an empty answer, not an outage: callers show "no results", not "search is down"
    if "error" in raw:
        raise SearchError(f"{what} search failed: {raw['error']}")
    return raw
