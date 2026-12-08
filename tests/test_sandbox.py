import asyncio
import uuid

import pytest

from tests.test_flight_agent import FIXTURE, ITEM
from tests.test_hotel_agent import HOTELS
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent.serpapi import parse_flights
from tripmate.shared.schemas import Money

FLIGHTS = parse_flights(FIXTURE, ITEM)
OFFER = FLIGHTS[0]
HOTEL = HOTELS[0]
pytestmark = pytest.mark.db


def k() -> str:
    return f"k-{uuid.uuid4()}"


def user() -> str:
    return f"u-{uuid.uuid4()}"


async def count(pool, sql, *args) -> int:
    async with pool.connection() as c:
        return (await (await c.execute(sql, args)).fetchone())["n"]


async def test_reprice_returns_search_price(pool):
    assert await sandbox.reprice(OFFER) == OFFER.price
    assert await sandbox.reprice(HOTEL) == HOTEL.total


async def test_confirm_returns_demo_ref(pool):
    ref = await sandbox.confirm(pool, OFFER, user(), k())
    assert ref.startswith("DEMO-") and len(ref) == 11


async def test_confirm_is_idempotent(pool):
    key = k()
    u = user()
    assert await sandbox.confirm(pool, OFFER, u, key) == await sandbox.confirm(pool, OFFER, u, key)
    assert await count(pool, "SELECT count(*) AS n FROM bookings WHERE idempotency_key=%s", key) == 1


async def test_concurrent_confirms_same_key_one_booking(pool):
    key, u = k(), user()
    refs = await asyncio.gather(*[sandbox.confirm(pool, OFFER, u, key) for _ in range(5)])
    assert len(set(refs)) == 1


async def test_different_keys_different_refs(pool):
    u = user()
    assert await sandbox.confirm(pool, OFFER, u, k()) != await sandbox.confirm(pool, OFFER, u, k())


async def test_booking_row_is_demo_mode_with_amount(pool):
    u = user()
    ref = await sandbox.confirm(pool, OFFER, u, k(), Money(amount_minor=OFFER.price.amount_minor * 2))
    view = await sandbox.get_booking(pool, u, ref)
    assert view.status == "CONFIRMED" and view.kind == "flight"
    assert view.price.amount_minor == 2 * OFFER.price.amount_minor
    assert view.starts_on == OFFER.departs_at.date() and "6E" in view.title or OFFER.airline in view.title


async def test_hotel_confirm(pool):
    u = user()
    ref = await sandbox.confirm(pool, HOTEL, u, k())
    view = await sandbox.get_booking(pool, u, ref)
    assert view.kind == "hotel" and view.title == HOTEL.name and view.starts_on == HOTEL.check_in
    assert view.price == HOTEL.total


async def test_confirm_writes_outbox_event_once(pool):
    u, key = user(), k()
    await sandbox.confirm(pool, OFFER, u, key)
    await sandbox.confirm(pool, OFFER, u, key)
    assert await count(pool, "SELECT count(*) AS n FROM outbox WHERE user_id=%s AND type='booking_confirmed'", u) == 1


async def test_confirm_and_outbox_are_atomic(pool, monkeypatch):
    async def boom(*a, **kw):
        raise RuntimeError("outbox down")
    monkeypatch.setattr(sandbox, "_outbox", boom)
    u = user()
    with pytest.raises(RuntimeError):
        await sandbox.confirm(pool, OFFER, u, k())
    assert await count(pool, "SELECT count(*) AS n FROM bookings WHERE user_id=%s", u) == 0


async def test_provider_failure_marks_failed(pool):
    u, key = user(), k()
    sandbox.FAIL_NEXT.add("hotel")
    with pytest.raises(sandbox.ProviderError):
        await sandbox.confirm(pool, HOTEL, u, key)
    assert "hotel" not in sandbox.FAIL_NEXT
    assert await count(pool, "SELECT count(*) AS n FROM bookings WHERE idempotency_key=%s AND status='FAILED'",
                       key) == 1
    with pytest.raises(sandbox.ProviderError):  # same key stays failed, never silently books later
        await sandbox.confirm(pool, HOTEL, u, key)


async def test_cancel_is_idempotent_and_records_refund(pool):
    u = user()
    ref = await sandbox.confirm(pool, OFFER, u, k())
    key = k()
    a = await sandbox.cancel(pool, u, ref, Money.from_rupees(3584), key)
    b = await sandbox.cancel(pool, u, ref, Money.from_rupees(3584), key)
    assert a.status == b.status == "CANCELLED" and a.refund == Money.from_rupees(3584)
    assert await count(pool, "SELECT count(*) AS n FROM outbox WHERE user_id=%s AND type='booking_cancelled'", u) == 1


async def test_other_user_cannot_see_or_cancel(pool):
    a, b = user(), user()
    ref = await sandbox.confirm(pool, OFFER, a, k())
    assert await sandbox.get_booking(pool, b, ref) is None
    assert ref not in [v.booking_ref for v in await sandbox.list_bookings(pool, b)]
    with pytest.raises(sandbox.BookingNotFound):
        await sandbox.cancel(pool, b, ref, Money(amount_minor=0), k())
    assert (await sandbox.get_booking(pool, a, ref)).status == "CONFIRMED"


async def test_change_flight(pool):
    u = user()
    old = await sandbox.confirm(pool, OFFER, u, k())
    key = k()
    new = await sandbox.change(pool, u, old, FLIGHTS[1], key)
    again = await sandbox.change(pool, u, old, FLIGHTS[1], key)
    assert new.booking_ref == again.booking_ref != old and new.status == "CONFIRMED"
    assert (await sandbox.get_booking(pool, u, old)).status == "CHANGED"


async def test_list_bookings_newest_first(pool):
    u = user()
    first = await sandbox.confirm(pool, OFFER, u, k())
    second = await sandbox.confirm(pool, HOTEL, u, k())
    assert [v.booking_ref for v in await sandbox.list_bookings(pool, u)] == [second, first]


async def test_list_bookings_marks_partly_booked_trips(pool):
    """Hotel fails after the flight: keeping the flight is partly booked; a swapped-in hotel or cancel-all is not."""
    u = user()

    async def trip(outcome: str) -> str:
        key = k()
        flight = await sandbox.confirm(pool, OFFER, u, f"{key}:leg1", payment_keys=[key])
        sandbox.FAIL_NEXT.add("hotel")
        with pytest.raises(sandbox.ProviderError):
            await sandbox.confirm(pool, HOTEL, u, f"{key}:stay1", payment_keys=[key])
        if outcome == "swap":
            await sandbox.confirm(pool, HOTEL, u, f"{key}:stay1:alt", payment_keys=[key])
        if outcome == "cancel_all":  # compensate refunds every item, the booked flight included
            async with pool.connection() as c:
                await c.execute("INSERT INTO refunds (idempotency_key, payment_id, refund_id, amount_minor) "
                                "VALUES (%s, 'pay_x', %s, 1)", (f"{key}:refund:leg1", k()))
        return flight

    kept, swapped, cancelled = await trip("keep"), await trip("swap"), await trip("cancel_all")
    partial = {v.booking_ref: v.partial for v in await sandbox.list_bookings(pool, u) if v.kind == "flight"}
    assert partial == {kept: True, swapped: False, cancelled: False}
