import asyncio
import uuid

import pytest

from tests.test_flight_agent import FIXTURE, ITEM
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent.serpapi import parse_flights

OFFER = parse_flights(FIXTURE, ITEM)[0]
pytestmark = pytest.mark.db


async def test_reprice_returns_search_price(pool):
    assert await sandbox.reprice(OFFER) == OFFER.price


async def test_confirm_returns_demo_ref(pool):
    ref = await sandbox.confirm(pool, OFFER, "u1", f"k-{uuid.uuid4()}")
    assert ref.startswith("DEMO-") and len(ref) == 11


async def test_confirm_is_idempotent(pool):
    key = f"k-{uuid.uuid4()}"
    a = await sandbox.confirm(pool, OFFER, "u1", key)
    b = await sandbox.confirm(pool, OFFER, "u1", key)
    assert a == b
    async with pool.connection() as c:
        n = await (await c.execute("SELECT count(*) AS n FROM bookings WHERE idempotency_key=%s", (key,))).fetchone()
    assert n["n"] == 1


async def test_concurrent_confirms_same_key_one_booking(pool):
    key = f"k-{uuid.uuid4()}"
    refs = await asyncio.gather(*[sandbox.confirm(pool, OFFER, "u1", key) for _ in range(5)])
    assert len(set(refs)) == 1


async def test_different_keys_different_refs(pool):
    a = await sandbox.confirm(pool, OFFER, "u1", f"k-{uuid.uuid4()}")
    b = await sandbox.confirm(pool, OFFER, "u1", f"k-{uuid.uuid4()}")
    assert a != b


async def test_booking_row_is_demo_mode(pool):
    ref = await sandbox.confirm(pool, OFFER, "u1", f"k-{uuid.uuid4()}")
    async with pool.connection() as c:
        row = await (await c.execute("SELECT * FROM bookings WHERE booking_ref=%s", (ref,))).fetchone()
    assert row["mode"] == "demo" and row["status"] == "CONFIRMED" and row["price_minor"] == OFFER.price.amount_minor
