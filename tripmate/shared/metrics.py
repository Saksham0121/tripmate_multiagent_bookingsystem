"""Counters and latency histograms in Redis, so every process (API + 7 agent containers) adds to one total.

Best effort: a metrics failure never breaks the request that records it. `snapshot()` backs GET /admin/metrics.
"""

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from tripmate.shared import redis_client

log = logging.getLogger(__name__)
BUCKETS_MS = [5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000]


def _name(metric: str, labels: dict) -> str:
    return metric + ("{" + ",".join(f"{k}={v}" for k, v in sorted(labels.items())) + "}" if labels else "")


async def inc(metric: str, n: int = 1, **labels) -> None:
    try:
        await redis_client.get().hincrby(redis_client.key("metrics", "counters"), _name(metric, labels), n)
    except Exception as e:  # noqa: BLE001 - observability must never fail the caller
        log.debug("metric %s not recorded: %s", metric, e)


async def observe(metric: str, ms: float, **labels) -> None:
    bucket = next((b for b in BUCKETS_MS if ms <= b), "inf")
    try:
        await redis_client.get().hincrby(redis_client.key("metrics", "hist"), f"{_name(metric, labels)}|{bucket}", 1)
    except Exception as e:  # noqa: BLE001
        log.debug("metric %s not recorded: %s", metric, e)


_background: set = set()


def inc_soon(metric: str, **labels) -> None:
    """inc() from synchronous code (parsers): scheduled on the running loop, never awaited, never raises."""
    try:
        task = asyncio.get_running_loop().create_task(inc(metric, **labels))
        _background.add(task)
        task.add_done_callback(_background.discard)
    except RuntimeError:  # no running loop (plain sync caller): skip
        pass


@asynccontextmanager
async def timed(metric: str, errors: str | None = None, **labels):
    """Latency of the block into `metric`; if it raises, also +1 on the `errors` counter."""
    start = time.perf_counter()
    try:
        yield
    except BaseException:
        if errors:
            await inc(errors, **labels)
        raise
    finally:
        await observe(metric, (time.perf_counter() - start) * 1000, **labels)


def _percentile(buckets: dict, q: float) -> float:
    total, seen = sum(buckets.values()), 0
    for b in sorted(buckets, key=lambda x: float("inf") if x == "inf" else int(x)):
        seen += buckets[b]
        if seen >= q * total:
            return float("inf") if b == "inf" else int(b)
    return 0


async def snapshot() -> dict:
    try:
        r = redis_client.get()
        counters = await r.hgetall(redis_client.key("metrics", "counters"))
        hist_raw = await r.hgetall(redis_client.key("metrics", "hist"))
    except Exception:  # noqa: BLE001
        return {"counters": {}, "histograms": {}, "error": "metrics store unavailable"}
    hists: dict[str, dict] = {}
    for field, n in hist_raw.items():
        name, bucket = field.rsplit("|", 1)
        hists.setdefault(name, {})[bucket] = int(n)
    return {
        "counters": {k: int(v) for k, v in sorted(counters.items())},
        "histograms": {name: {"count": sum(b.values()), "p50": _percentile(b, 0.5), "p95": _percentile(b, 0.95),
                              "max_bucket": max((float("inf") if k == "inf" else int(k)) for k in b)}
                       for name, b in sorted(hists.items())},
    }


async def reset() -> None:
    r = redis_client.get()
    await r.delete(redis_client.key("metrics", "counters"), redis_client.key("metrics", "hist"))
