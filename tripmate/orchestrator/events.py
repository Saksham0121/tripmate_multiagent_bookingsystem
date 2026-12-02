"""Async events: outbox relay (Postgres -> Redis Stream `trip.events`) and the Notification Agent's consumer.

Delivery is at least once: the relay can publish a row twice (crash between XADD and marking it published) and a
message stays pending until handled, so the handler dedupes on event_id. A booking never waits for any of this.
# shortcut: relay + consumer run as asyncio tasks inside the API process; separate worker when agents split (Phase 3)
"""

import asyncio
import json
import logging

import redis.asyncio as aioredis
from psycopg_pool import AsyncConnectionPool

from tripmate.agents.notification_agent import notifier
from tripmate.shared.tracing import agent_span

STREAM = "trip.events"
GROUP = "notifier"
REDELIVER_AFTER_MS = 30_000  # a message unacked this long is re-claimed (consumer crashed or email failed)
log = logging.getLogger(__name__)


async def relay_outbox(pool: AsyncConnectionPool, r: aioredis.Redis, batch: int = 50) -> int:
    async with pool.connection() as conn, conn.transaction():
        rows = await (await conn.execute(
            """SELECT id, event_id, type, user_id, payload FROM outbox WHERE published_at IS NULL
               ORDER BY id FOR UPDATE SKIP LOCKED LIMIT %s""", (batch,))).fetchall()
        for row in rows:
            event = {"event_id": str(row["event_id"]), "type": row["type"], "user_id": row["user_id"],
                     "payload": row["payload"]}
            await r.xadd(STREAM, {"event": json.dumps(event)})
            await conn.execute("UPDATE outbox SET published_at=now() WHERE id=%s", (row["id"],))
    return len(rows)


async def ensure_group(r: aioredis.Redis) -> None:
    try:
        await r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except aioredis.ResponseError as e:
        if "BUSYGROUP" not in str(e):
            raise


async def _handle(pool, r, msg_id, fields) -> bool:
    event = json.loads(fields["event"])
    try:
        with agent_span("agent.notification-agent.handle_event", (event.get("payload") or {}).get("trace")):
            await notifier.handle_event(pool, event)
    except Exception:  # leave it pending; it is re-claimed and retried later
        log.exception("event %s not handled yet", msg_id)
        return False
    await r.xack(STREAM, GROUP, msg_id)
    return True


async def consume_once(pool: AsyncConnectionPool, r: aioredis.Redis, consumer: str,
                       min_idle_ms: int = REDELIVER_AFTER_MS, block_ms: int | None = None) -> int:
    """One round: retry stale pending messages, then read new ones. Returns how many were handled."""
    handled = 0
    _, stale, _ = await r.xautoclaim(STREAM, GROUP, consumer, min_idle_time=min_idle_ms, start_id="0-0", count=20)
    for msg_id, fields in stale:
        handled += await _handle(pool, r, msg_id, fields)
    for _, messages in await r.xreadgroup(GROUP, consumer, {STREAM: ">"}, count=20, block=block_ms) or []:
        for msg_id, fields in messages:
            handled += await _handle(pool, r, msg_id, fields)
    return handled


async def run_forever(pool: AsyncConnectionPool, redis_url: str) -> None:
    """Background loop for the API process: relay, then consume; never raises."""
    r = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=10)
    while True:
        try:
            await ensure_group(r)
            await relay_outbox(pool, r)
            await consume_once(pool, r, "api-1", block_ms=1000)
        except asyncio.CancelledError:
            await r.aclose()
            raise
        except Exception:  # Redis/DB down: retry after a pause, bookings are unaffected
            log.exception("event loop error")
            await asyncio.sleep(5)
