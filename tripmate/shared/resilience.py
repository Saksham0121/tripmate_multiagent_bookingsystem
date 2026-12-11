"""Circuit breakers, rate limits and request coalescing for provider calls (P4.3).

State lives in Redis so every process (API + agent containers) sees the same breaker and the same limits; if Redis is
unreachable, breakers fall back to in-process state and rate limits fail open (a missing limit beats a failed search).
Breakers wrap search/LLM/embedding/email providers only, never booking or payment calls (RULES.md #9).
"""

import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager

from tripmate.shared import metrics, redis_client

log = logging.getLogger(__name__)


class BreakerOpen(RuntimeError):
    def __init__(self, name: str):
        super().__init__(f"{name} is down (circuit open)")
        self.name = name


class CircuitBreaker:
    """closed -> open after `fail_threshold` failures within `window_s` -> after `open_s` one probe (half-open)
    -> closed on success / open again on failure."""

    def __init__(self, name: str, fail_threshold: int = 5, window_s: float = 60, open_s: float = 30):
        self.name, self.fail_threshold, self.window_s, self.open_s = name, fail_threshold, window_s, open_s
        self._local = {"fails": [], "open_until": 0.0, "probe": False}  # used only while Redis is down

    def _k(self, part: str) -> str:
        return redis_client.key("breaker", self.name, part)

    async def state(self) -> str:
        until = await self._open_until()
        return "closed" if not until else ("open" if time.time() < until else "half_open")

    async def _open_until(self) -> float:
        try:
            v = await redis_client.get().get(self._k("open"))
            return float(v) if v else 0.0
        except Exception:  # noqa: BLE001 - Redis down: in-process fallback
            return self._local["open_until"]

    async def allow(self) -> bool:
        until = await self._open_until()
        if not until:
            return True
        if time.time() < until:
            return False
        try:  # half-open: exactly one caller gets the probe
            return bool(await redis_client.get().set(self._k("probe"), "1", nx=True, ex=max(int(self.open_s), 5)))
        except Exception:  # noqa: BLE001
            if self._local["probe"]:
                return False
            self._local["probe"] = True
            return True

    async def _open(self) -> None:
        until = time.time() + self.open_s
        await metrics.inc("breaker_open_total", name=self.name)
        log.warning("circuit %s open for %ss", self.name, self.open_s)
        try:
            r = redis_client.get()
            await r.set(self._k("open"), str(until), ex=int(self.open_s + self.window_s + 60))
            await r.delete(self._k("fails"), self._k("probe"))
        except Exception:  # noqa: BLE001
            self._local.update(open_until=until, fails=[], probe=False)

    async def success(self) -> None:
        try:
            await redis_client.get().delete(self._k("fails"), self._k("open"), self._k("probe"))
        except Exception:  # noqa: BLE001
            self._local.update(open_until=0.0, fails=[], probe=False)

    async def failure(self) -> None:
        if await self._open_until():  # the half-open probe failed
            return await self._open()
        try:
            n = await _count(self._k("fails"), int(self.window_s))
        except Exception:  # noqa: BLE001
            now = time.time()
            self._local["fails"] = [t for t in self._local["fails"] if now - t < self.window_s] + [now]
            n = len(self._local["fails"])
        if n >= self.fail_threshold:
            await self._open()

    async def reset(self) -> None:
        await self.success()

    @asynccontextmanager
    async def guard(self):
        if not await self.allow():
            raise BreakerOpen(self.name)
        try:
            yield
        except Exception:
            await self.failure()
            raise
        await self.success()


_breakers: dict[str, CircuitBreaker] = {}


async def _count(key: str, ttl_s: int) -> int:
    """INCR and set the expiry in one transaction: as two calls, a process dying between them left a counter that
    never expired (a breaker then counted failures forever and opened on ones spread over hours)."""
    async with redis_client.get().pipeline(transaction=True) as pipe:
        n, _ = await pipe.incr(key).expire(key, ttl_s, nx=True).execute()
    return n


def breaker(name: str) -> CircuitBreaker:
    """Shared breaker per provider name ("serpapi", "llm-groq", "llm-gemini", "embeddings", "resend")."""
    return _breakers.setdefault(name, CircuitBreaker(name))


async def rate_limit(name: str, limit: int, window_s: int) -> float:
    """Fixed-window limit. 0 = allowed (and counted); otherwise seconds until the window resets."""
    now = time.time()
    window = int(now // window_s)
    try:
        n = await _count(redis_client.key("rate", name, str(window)), window_s + 1)
    except Exception:  # noqa: BLE001 - fail open: a missing limit is better than a failed request
        return 0
    return 0 if n <= limit else (window + 1) * window_s - now


async def wait_for_slot(name: str, limit: int, window_s: int, max_wait_s: float) -> bool:
    """Wait (bounded) for a rate-limit slot; False if none within `max_wait_s`."""
    deadline = time.monotonic() + max_wait_s
    while (retry := await rate_limit(name, limit, window_s)) > 0:
        if time.monotonic() + retry > deadline:
            return False
        await asyncio.sleep(retry)
    return True


@asynccontextmanager
async def single_flight(key: str, timeout_s: float = 20):
    """Yields True for the one caller that should do the work; the others get False and should wait for its result.
    If Redis is down everyone does the work (correct, just not merged)."""
    lock, mine = redis_client.key("lock", key), secrets.token_hex(8)
    try:
        leader = bool(await redis_client.get().set(lock, mine, nx=True, ex=int(timeout_s)))
    except Exception:  # noqa: BLE001
        yield True
        return
    try:
        yield leader
    finally:
        if leader:
            try:  # only our own lock: if we outlived it, another leader holds it now and must keep it
                await redis_client.get().eval(_RELEASE, 1, lock, mine)
            except Exception:  # noqa: BLE001
                log.debug("lock %s not released (expires on its own)", key)


_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
