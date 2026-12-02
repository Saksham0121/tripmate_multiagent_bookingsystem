"""P2.9 notifications: outbox -> relay -> Redis Stream -> consumer -> notification + [DEMO] email.

Real Postgres (tripmate_test) and Redis from docker compose; Resend is faked (tests never call real APIs).
"""

import uuid

import pytest
import redis.asyncio as aioredis

from tests.test_hotel_agent import HOTELS
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.notification_agent import notifier
from tripmate.orchestrator import events
from tripmate.shared.config import get_settings
from tripmate.shared.schemas import Money

pytestmark = [pytest.mark.db, pytest.mark.redis]


@pytest.fixture
async def r():
    client = aioredis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=2)
    try:
        await client.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("Redis not running (make up)")
    yield client
    await client.aclose()


@pytest.fixture
async def env(pool, r, monkeypatch):
    stream = f"trip.events.test-{uuid.uuid4()}"
    monkeypatch.setattr(events, "STREAM", stream)
    sent = []

    async def fake_send(to, subject, text, idempotency_key):
        if env_state["fail"]:
            env_state["fail"] -= 1
            raise notifier.EmailError("Resend 500")
        sent.append({"to": to, "subject": subject, "text": text, "key": idempotency_key})
    env_state = {"fail": 0}
    monkeypatch.setattr(notifier, "send_email", fake_send)
    async with pool.connection() as c:  # Better Auth's user table lives in the dev DB; a minimal copy for tests
        await c.execute('CREATE TABLE IF NOT EXISTS "user" (id text PRIMARY KEY, email text NOT NULL)')
    user = f"u-{uuid.uuid4()}"
    async with pool.connection() as c:
        await c.execute('INSERT INTO "user" (id, email) VALUES (%s, %s)', (user, f"{user}@example.com"))
    await events.ensure_group(r)
    yield {"pool": pool, "r": r, "stream": stream, "sent": sent, "state": env_state, "user": user}
    await r.delete(stream)


async def relay_all(pool, r) -> int:
    n = 0
    while sent := await events.relay_outbox(pool, r):
        n += sent
    return n


async def consume_all(pool, r, consumer, **kw) -> int:
    n = 0
    while handled := await events.consume_once(pool, r, consumer, **kw):
        n += handled
    return n


def mine(env) -> list[dict]:
    return [m for m in env["sent"] if m["to"] == f"{env['user']}@example.com"]


async def notes(pool, user):
    async with pool.connection() as c:
        return await (await c.execute("SELECT * FROM notifications WHERE user_id=%s", (user,))).fetchall()


async def test_booking_becomes_one_notification_and_one_email(env):
    pool, r, user = env["pool"], env["r"], env["user"]
    ref = await sandbox.confirm(pool, HOTELS[0], user, f"k-{uuid.uuid4()}")
    assert await relay_all(pool, r) >= 1
    assert await consume_all(pool, r, "c1") >= 1
    [n] = await notes(pool, user)
    assert ref in n["title"] and n["read_at"] is None and n["emailed_at"] is not None
    [mail] = mine(env)
    assert mail["subject"].startswith("[DEMO]") and ref in mail["text"]
    assert mail["key"] == str(n["event_id"])
    # Published rows are not relayed again.
    async with pool.connection() as c:
        row = await (await c.execute("SELECT published_at FROM outbox WHERE event_id=%s", (n["event_id"],))).fetchone()
    assert row["published_at"] is not None


async def test_same_event_twice_is_handled_once(env):
    pool, r, user = env["pool"], env["r"], env["user"]
    await sandbox.confirm(pool, HOTELS[0], user, f"k-{uuid.uuid4()}")
    await relay_all(pool, r)
    async with pool.connection() as c:  # simulate a crash between XADD and marking the row published
        await c.execute("UPDATE outbox SET published_at=NULL WHERE user_id=%s", (user,))
    await relay_all(pool, r)
    assert await r.xlen(env["stream"]) == 2
    await consume_all(pool, r, "c1")
    assert len(await notes(pool, user)) == 1 and len(mine(env)) == 1


async def test_email_failure_is_redelivered_not_lost(env):
    pool, r, user = env["pool"], env["r"], env["user"]
    env["state"]["fail"] = 1
    await sandbox.confirm(pool, HOTELS[0], user, f"k-{uuid.uuid4()}")
    await relay_all(pool, r)
    await consume_all(pool, r, "c1")
    [n] = await notes(pool, user)
    assert n["emailed_at"] is None and mine(env) == []  # in-app notification kept, email pending
    assert (await r.xpending(env["stream"], events.GROUP))["pending"] == 1  # not acked
    await consume_all(pool, r, "c2", min_idle_ms=0)  # later: re-claimed and retried
    assert len(mine(env)) == 1 and (await r.xpending(env["stream"], events.GROUP))["pending"] == 0
    assert len(await notes(pool, user)) == 1


async def test_cancel_event_mentions_refund(env):
    pool, r, user = env["pool"], env["r"], env["user"]
    ref = await sandbox.confirm(pool, HOTELS[0], user, f"k-{uuid.uuid4()}")
    await sandbox.cancel(pool, user, ref, Money.from_rupees(2805), f"cancel:{ref}")
    await relay_all(pool, r)
    await consume_all(pool, r, "c1")
    titles = sorted(n["title"] for n in await notes(pool, user))
    assert any("cancelled" in t.lower() for t in titles)
    assert any("₹2,805" in m["text"] for m in env["sent"])


async def test_user_without_email_still_gets_in_app_notification(env):
    pool, r = env["pool"], env["r"]
    ghost = f"u-{uuid.uuid4()}"  # no row in "user"
    await sandbox.confirm(pool, HOTELS[0], ghost, f"k-{uuid.uuid4()}")
    await relay_all(pool, r)
    await consume_all(pool, r, "c1")
    assert len(await notes(pool, ghost)) == 1 and not any(ghost in m["to"] for m in env["sent"])
    assert (await r.xpending(env["stream"], events.GROUP))["pending"] == 0


async def test_list_and_mark_read_are_per_user(env):
    pool, r, user = env["pool"], env["r"], env["user"]
    other = f"u-{uuid.uuid4()}"
    await sandbox.confirm(pool, HOTELS[0], user, f"k-{uuid.uuid4()}")
    await sandbox.confirm(pool, HOTELS[1], other, f"k-{uuid.uuid4()}")
    await relay_all(pool, r)
    await consume_all(pool, r, "c1")
    mine = await notifier.list_notifications(pool, user)
    assert mine["unread"] == 1 and len(mine["items"]) == 1
    await notifier.mark_read(pool, user)
    assert (await notifier.list_notifications(pool, user))["unread"] == 0
    assert (await notifier.list_notifications(pool, other))["unread"] == 1
