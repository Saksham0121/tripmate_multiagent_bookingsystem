"""P2.8 manage bookings: status, list, cancel with refund, change flight date. Real Postgres + sandbox + gateway."""

import json
import uuid
from datetime import date, datetime

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.test_flight_agent import FIXTURE as FLIGHT_FIXTURE
from tests.test_flight_agent import ITEM as LEG
from tests.test_graph import FLIGHT_FIXTURES, receipt_of
from tests.test_hotel_agent import HOTELS
from tripmate.agents.booking_agent import payments, sandbox
from tripmate.agents.booking_agent import sandbox_pay as gw
from tripmate.agents.flight_agent import serpapi
from tripmate.agents.preference_agent import memory
from tripmate.agents.price_agent.pricing import offer_price
from tripmate.orchestrator import router
from tripmate.orchestrator.agents import directory
from tripmate.orchestrator.graph import build_graph
from tripmate.orchestrator.nodes import intake, manage
from tripmate.shared.schemas import FlightItem, HotelItem, Money, TripRequest

pytestmark = pytest.mark.db
FLIGHT = serpapi.parse_flights(FLIGHT_FIXTURE, LEG)[0]  # BOM→DEL 15 Dec, morning, non-stop
HOTEL, HOTEL2 = HOTELS[0], HOTELS[1]                    # near DEL airport, 15 Dec


class Today(date):
    @classmethod
    def today(cls):
        return date(2026, 12, 2)


class Now(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 2, 10, 0)


@pytest.fixture
def setup(pool, monkeypatch):
    monkeypatch.setattr(manage, "date", Today)
    monkeypatch.setattr(manage, "datetime", Now)
    reqs = {}

    async def fake_route(text, today):
        return reqs["req"].model_copy(deep=True)

    async def fake_flights(item):
        return serpapi.parse_flights(json.loads(FLIGHT_FIXTURES[(f"{item.origin}_{item.destination}",
                                                                  str(item.depart_date))].read_text()), item)
    monkeypatch.setattr(router, "route", fake_route)
    monkeypatch.setattr(serpapi, "search_flights", fake_flights)
    user = f"u-{uuid.uuid4()}"
    g = build_graph(InMemorySaver(), pool)
    c = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": user}, "recursion_limit": 25}

    async def say(req: TripRequest, text="hi"):
        reqs["req"] = req
        return await g.ainvoke({"messages": [HumanMessage(text)]}, c)

    async def resume(value):
        return await g.ainvoke(Command(resume=value), c)
    return {"pool": pool, "user": user, "say": say, "resume": resume}


async def pay(pool, user, amount: Money, key: str) -> None:
    order = await payments.create_order(pool, amount, key, user)
    res = await gw.checkout(pool, order["order_id"], "upi", "success")
    await payments.confirm_payment(pool, order["order_id"], amount, res)


async def paid_booking(pool, user, offer) -> tuple[str, str]:
    """A booking as the book node makes it: paid first, then confirmed with the payment's key."""
    key, amount = f"bk-{uuid.uuid4()}", offer_price(offer)
    await pay(pool, user, amount, key)
    ref = await sandbox.confirm(pool, offer, user, f"{key}:item", amount, payment_keys=[key])
    return ref, key


async def one(pool, sql, *args):
    async with pool.connection() as c:
        return await (await c.execute(sql, args)).fetchone()


def card(result):
    return result["__interrupt__"][0].value


def text(result):
    return result["messages"][-1].content


# --- status / list ---

async def test_whats_my_pnr_lists_only_my_bookings(setup):
    pool, me = setup["pool"], setup["user"]
    mine = [(await paid_booking(pool, me, o))[0] for o in (FLIGHT, HOTEL)]
    other, _ = await paid_booking(pool, f"u-{uuid.uuid4()}", HOTEL2)
    out = text(await setup["say"](TripRequest(request_type="booking_status")))
    assert all(r in out for r in mine) and other not in out
    assert "BOM→DEL" in out  # flight title shows the route


async def test_status_of_someone_elses_ref_is_not_found(setup):
    other, _ = await paid_booking(setup["pool"], f"u-{uuid.uuid4()}", HOTEL)
    out = await setup["say"](TripRequest(request_type="booking_status", booking_ref=other))
    assert out["status"] == "not_found" and other in text(out)


MY_HOTEL = TripRequest(request_type="booking_status", items=[HotelItem(item_id="stay1", nights=0)])
MUMBAI_HOTEL = HOTEL2.model_copy(update={"name": "Sea View Inn", "lat": 19.11, "lon": 72.87})


async def test_which_city_is_my_hotel_in_groups_my_confirmed_hotels_by_city(setup):
    pool, me = setup["pool"], setup["user"]
    delhi, _ = await paid_booking(pool, me, HOTEL)
    mumbai, _ = await paid_booking(pool, me, MUMBAI_HOTEL)
    flight, _ = await paid_booking(pool, me, FLIGHT)      # a flight is not "my hotel"
    other, _ = await paid_booking(pool, f"u-{uuid.uuid4()}", HOTEL2)
    out = text(await setup["say"](MY_HOTEL, "in which city is my hotel booked in?"))
    assert "**Delhi**" in out and "**Mumbai**" in out
    assert out.index("**Delhi**") < out.index(delhi) and out.index("**Mumbai**") < out.index(mumbai)
    assert flight not in out and other not in out
    card = receipt_of(out)  # the web chat draws this as a trips card, grouped by city
    assert card["kind"] == "trips" and card["headline"] == "2 hotels in 2 cities · 2 upcoming"
    assert {i["ref"]: i["city"] for i in card["items"]} == {delhi: "Delhi", mumbai: "Mumbai"}
    assert all(i["kind"] == "hotel" and i["status"] == "CONFIRMED" and "description" not in i["offer"]
               for i in card["items"])
    only_delhi = TripRequest(request_type="list_trips", items=[HotelItem(item_id="stay1", near="Delhi", nights=0)])
    out = text(await setup["say"](only_delhi, "show my hotels in Delhi"))
    assert delhi in out and mumbai not in out


async def test_my_hotel_means_the_one_just_booked_in_this_conversation(setup):
    pool, me = setup["pool"], setup["user"]
    await paid_booking(pool, me, HOTEL)
    mumbai, _ = await paid_booking(pool, me, MUMBAI_HOTEL)
    trips = manage.make_trips(directory(pool))
    state = {"messages": [HumanMessage("in which city is my hotel booked in?")], "last_booked": [mumbai],
             "request": MY_HOTEL.model_dump(mode="json")}
    out = (await trips(state, {"configurable": {"user_id": me}}))["messages"][-1].content
    assert out.startswith(f"Your hotel **{MUMBAI_HOTEL.name}** is in **Mumbai**") and "Delhi" not in out
    assert receipt_of(out)["headline"] == f"Your hotel {MUMBAI_HOTEL.name} is in Mumbai"


async def test_my_hotel_with_no_hotel_booked_says_so(setup):
    await paid_booking(setup["pool"], setup["user"], FLIGHT)
    out = text(await setup["say"](MY_HOTEL, "which city is my hotel in?"))
    assert "You have no confirmed hotel bookings" in out


def listing(kind="any", scope="all"):
    return TripRequest(request_type="list_trips", trip_kind=kind, trip_scope=scope)


async def test_list_hotels_or_flights_by_scope(setup):
    pool, me = setup["pool"], setup["user"]
    hotel, _ = await paid_booking(pool, me, HOTEL)                                    # upcoming
    gone, _ = await paid_booking(pool, me, HOTEL2)                                    # cancelled below
    await sandbox.cancel(pool, me, gone, Money.from_rupees(0), "cancel:test")
    past, _ = await paid_booking(pool, me, HOTEL.model_copy(update={"check_in": date(2026, 11, 20)}))
    flight, _ = await paid_booking(pool, me, FLIGHT)
    past_flight, _ = await paid_booking(pool, me, FLIGHT.model_copy(update={
        "departs_at": datetime(2026, 11, 1, 8), "arrives_at": datetime(2026, 11, 1, 10)}))

    async def refs(req):
        out = text(await setup["say"](req))
        return {r for r in (hotel, gone, past, flight, past_flight) if r in out}, out
    got, out = await refs(listing("hotel"))                       # "list all my hotel bookings"
    assert got == {hotel, gone, past} and out.startswith("Your hotel bookings")
    got, out = await refs(listing("hotel", "upcoming"))           # "list all my confirmed hotel bookings"
    assert got == {hotel} and "upcoming confirmed hotel" in out
    assert (await refs(listing("hotel", "past")))[0] == {past}
    assert (await refs(listing("hotel", "cancelled")))[0] == {gone}
    assert (await refs(listing("flight")))[0] == {flight, past_flight}
    assert (await refs(listing("flight", "upcoming")))[0] == {flight}
    assert (await refs(listing()))[0] == {hotel, gone, past, flight, past_flight}
    assert (await refs(listing(scope="upcoming")))[0] == {hotel, flight}
    out = text(await setup["say"](listing("flight", "cancelled")))
    assert out == "You have no cancelled flight bookings."


def test_last_booked_carries_until_the_next_booking():
    assert intake._last_booked({"status": "booked", "booking_refs": {"stay1": "DEMO-AAAAAA"}}) == ["DEMO-AAAAAA"]
    assert intake._last_booked({"status": "trips_shown", "last_booked": ["DEMO-AAAAAA"]}) == ["DEMO-AAAAAA"]
    assert intake._last_booked({"status": "results_shown"}) == []


# --- cancel ---

CANCEL_DELHI_HOTEL = TripRequest(request_type="cancel_booking",
                                 items=[HotelItem(item_id="stay1", near="Delhi", nights=0)])


async def test_cancel_my_delhi_hotel_refunds_once(setup):
    pool, me = setup["pool"], setup["user"]
    ref, key = await paid_booking(pool, me, HOTEL)
    flight_ref, _ = await paid_booking(pool, me, FLIGHT)  # a flight must not match "hotel"
    q = card(await setup["say"](CANCEL_DELHI_HOTEL))
    assert q["type"] == "approve_cancel" and q["booking"]["booking_ref"] == ref
    assert Money(**q["refund"]) == HOTEL.total  # 13 days before check-in: free cancellation
    out = await setup["resume"]({"action": "approve"})
    assert out["status"] == "booking_cancelled" and ref in text(out)
    r = receipt_of(text(out))
    assert r["kind"] == "cancelled" and r["items"][0]["ref"] == ref and r["items"][0]["status"] == "CANCELLED"
    assert Money(**r["refund"]) == HOTEL.total and Money(**r["fee"]) == Money(amount_minor=0)
    assert (await sandbox.get_booking(pool, me, ref)).status == "CANCELLED"
    assert (await sandbox.get_booking(pool, me, flight_ref)).status == "CONFIRMED"
    assert (await payments.payment_for(pool, key))["refunded_minor"] == HOTEL.total.amount_minor
    # Cancelling the same booking again: nothing matches, no second refund.
    again = await setup["say"](CANCEL_DELHI_HOTEL)
    assert again["status"] == "not_found"
    assert (await one(pool, "SELECT count(*) n FROM refunds WHERE idempotency_key LIKE %s", f"cancel:{ref}%"))["n"] == 1


async def test_cancelled_hotel_is_no_longer_a_past_stay(setup):
    pool, me = setup["pool"], setup["user"]
    ref, _ = await paid_booking(pool, me, HOTEL)
    kept, _ = await paid_booking(pool, me, HOTEL2)
    other = f"u-{uuid.uuid4()}"
    for user, r, offer in ((me, ref, HOTEL), (me, kept, HOTEL2), (other, ref, HOTEL)):  # same ref, another user
        await memory.save_hotel_stay(pool, user, r, offer, "Delhi")
    assert card(await setup["say"](CANCEL_DELHI_HOTEL))["type"] == "choose_booking"  # two Delhi hotels
    assert card(await setup["resume"]({"booking_ref": ref}))["type"] == "approve_cancel"
    assert (await setup["resume"]({"action": "approve"}))["status"] == "booking_cancelled"
    assert [m.source_ref for m in await memory.list_memories(pool, me)] == [kept]
    assert len(await memory.list_memories(pool, other)) == 1


async def test_flight_cancel_keeps_the_fee(setup):
    pool, me = setup["pool"], setup["user"]
    ref, key = await paid_booking(pool, me, FLIGHT)
    q = card(await setup["say"](TripRequest(request_type="cancel_booking", booking_ref=ref.lower())))
    assert Money(**q["refund"]) == FLIGHT.price - Money.from_rupees(3000)
    out = await setup["resume"]({"action": "approve"})
    assert (await payments.payment_for(pool, key))["refunded_minor"] == q["refund"]["amount_minor"]
    assert Money(**receipt_of(text(out))["fee"]) == Money.from_rupees(3000)


async def package(pool, user, offers) -> tuple[list[str], str]:
    """Flight + hotel paid in one payment, as the book node does for book_package."""
    key = f"bk-{uuid.uuid4()}"
    total = sum((offer_price(o) for o in offers[1:]), offer_price(offers[0]))
    await pay(pool, user, total, key)
    refs = [await sandbox.confirm(pool, o, user, f"{key}:{i}", offer_price(o), payment_keys=[key])
            for i, o in enumerate(offers)]
    return refs, key


async def test_cancelling_a_package_flight_offers_its_hotel(setup):
    pool, me = setup["pool"], setup["user"]
    (flight, hotel), _ = await package(pool, me, [FLIGHT, HOTEL])
    other_hotel, _ = await paid_booking(pool, me, MUMBAI_HOTEL)          # another trip: never offered
    await setup["say"](TripRequest(request_type="cancel_booking", booking_ref=flight))
    out = await setup["resume"]({"action": "approve"})
    assert f"Cancelled **{flight}**" in out["messages"][-1].content and "cancel it too?" in out["messages"][-1].content
    q = card(out)
    assert q["type"] == "approve_cancel" and q["booking"]["booking_ref"] == hotel and q["linked_to"] == flight
    assert Money(**q["refund"]) == HOTEL.total and "same trip" in q["reason"]
    out = await setup["resume"]({"action": "approve"})
    assert out["status"] == "booking_cancelled" and hotel in text(out) and "__interrupt__" not in out
    assert (await sandbox.get_booking(pool, me, hotel)).status == "CANCELLED"
    assert (await sandbox.get_booking(pool, me, other_hotel)).status == "CONFIRMED"


async def test_keeping_the_linked_hotel_leaves_it_booked(setup):
    pool, me = setup["pool"], setup["user"]
    (flight, hotel), _ = await package(pool, me, [FLIGHT, HOTEL])
    await setup["say"](TripRequest(request_type="cancel_booking", booking_ref=flight))
    await setup["resume"]({"action": "approve"})
    out = await setup["resume"]({"action": "cancel"})
    assert out["status"] == "cancelled" and f"{hotel} stays booked" in text(out)
    assert (await sandbox.get_booking(pool, me, hotel)).status == "CONFIRMED"
    assert (await sandbox.get_booking(pool, me, flight)).status == "CANCELLED"


async def test_hotel_booked_apart_for_the_same_trip_is_offered_but_not_one_elsewhere(setup):
    pool, me = setup["pool"], setup["user"]
    flight, _ = await paid_booking(pool, me, FLIGHT)
    rows = [b for b in [await sandbox.get_booking(pool, me, (await paid_booking(pool, me, o))[0])
                        for o in (MUMBAI_HOTEL, HOTEL)]]
    f = await sandbox.get_booking(pool, me, flight)
    assert manage.linked_hotel(f, rows, date(2026, 12, 2)).title == HOTEL.name   # lands in Delhi, checks in that day
    assert manage.linked_hotel(f, rows[:1], date(2026, 12, 2)) is None         # Mumbai hotel: not this trip


async def test_cancelling_a_hotel_offers_nothing_more(setup):
    pool, me = setup["pool"], setup["user"]
    (_, hotel), _ = await package(pool, me, [FLIGHT, HOTEL])
    await setup["say"](TripRequest(request_type="cancel_booking", booking_ref=hotel))
    out = await setup["resume"]({"action": "approve"})
    assert out["status"] == "booking_cancelled" and "__interrupt__" not in out


async def test_declining_cancel_changes_nothing(setup):
    pool, me = setup["pool"], setup["user"]
    ref, key = await paid_booking(pool, me, HOTEL)
    await setup["say"](CANCEL_DELHI_HOTEL)
    out = await setup["resume"]({"action": "cancel"})
    assert out["status"] == "cancelled"
    assert (await sandbox.get_booking(pool, me, ref)).status == "CONFIRMED"
    assert (await payments.payment_for(pool, key))["refunded_minor"] == 0


async def test_two_matches_ask_which_one(setup):
    pool, me = setup["pool"], setup["user"]
    a, _ = await paid_booking(pool, me, HOTEL)
    b, _ = await paid_booking(pool, me, HOTEL2)
    q = card(await setup["say"](CANCEL_DELHI_HOTEL))
    assert q["type"] == "choose_booking" and {o["booking_ref"] for o in q["options"]} == {a, b}
    q2 = card(await setup["resume"]({"booking_ref": b}))
    assert q2["type"] == "approve_cancel" and q2["booking"]["booking_ref"] == b


async def test_choosing_a_ref_that_was_not_offered_does_nothing(setup):
    pool, me = setup["pool"], setup["user"]
    await paid_booking(pool, me, HOTEL)
    await paid_booking(pool, me, HOTEL2)
    other_user = f"u-{uuid.uuid4()}"
    other, _ = await paid_booking(pool, other_user, HOTEL)
    await setup["say"](CANCEL_DELHI_HOTEL)
    out = await setup["resume"]({"booking_ref": other})
    assert out["status"] == "cancelled" and "__interrupt__" not in out
    assert (await sandbox.get_booking(pool, other_user, other)).status == "CONFIRMED"


async def test_cannot_cancel_someone_elses_booking(setup):
    pool = setup["pool"]
    other_user = f"u-{uuid.uuid4()}"
    other, _ = await paid_booking(pool, other_user, HOTEL)
    out = await setup["say"](TripRequest(request_type="cancel_booking", booking_ref=other))
    assert out["status"] == "not_found"
    assert (await sandbox.get_booking(pool, other_user, other)).status == "CONFIRMED"


# --- change flight date ---

MOVE_TO_16 = TripRequest(request_type="modify_booking",
                         items=[FlightItem(item_id="leg1", destination="DEL", depart_date=date(2026, 12, 16))])


async def test_change_flight_shows_quote_then_changes(setup):
    pool, me = setup["pool"], setup["user"]
    old_ref, old_key = await paid_booking(pool, me, FLIGHT)
    c = card(await setup["say"](MOVE_TO_16))
    assert c["type"] == "approve_trip" and c["change"]["booking"]["booking_ref"] == old_ref
    opts = c["items"][0]["options"]
    assert opts and all(o["departs_at"].startswith("2026-12-16") and o["stops"] == 0 for o in opts)
    pick = opts[0]
    q = c["change"]["quotes"][pick["offer_id"]]
    diff = pick["price"]["amount_minor"] - FLIGHT.price.amount_minor
    assert q["fare_difference"]["amount_minor"] == diff and q["change_fee"]["amount_minor"] == 250000
    out = await setup["resume"]({"action": "approve", "selections": {"leg1": pick["offer_id"]}})
    if q["to_pay"]["amount_minor"]:
        assert card(out)["type"] == "payment" and Money(**card(out)["amount"]) == Money(**q["to_pay"])
        order_id = card(out)["order_id"]
        out = await setup["resume"](await gw.checkout(pool, order_id, "upi", "success"))
    assert out["status"] == "changed"
    new_ref = out["booking_refs"]["leg1"]
    assert (await sandbox.get_booking(pool, me, old_ref)).status == "CHANGED"
    new = await sandbox.get_booking(pool, me, new_ref)
    assert new.status == "CONFIRMED" and new.starts_on == date(2026, 12, 16) and old_key in new.payment_keys
    assert (await one(pool, "SELECT changed_from FROM bookings WHERE booking_ref=%s", new_ref))["changed_from"] == old_ref


async def test_change_without_date_asks_for_it(setup):
    pool, me = setup["pool"], setup["user"]
    ref, _ = await paid_booking(pool, me, FLIGHT)
    out = await setup["say"](TripRequest(request_type="modify_booking",
                                         items=[FlightItem(item_id="leg1", destination="DEL")]))
    assert out["status"] == "needs_info" and ref in text(out)


async def test_hotel_change_says_cancel_and_rebook(setup):
    pool, me = setup["pool"], setup["user"]
    ref, _ = await paid_booking(pool, me, HOTEL)
    out = await setup["say"](TripRequest(request_type="modify_booking", booking_ref=ref))
    assert out["status"] == "unsupported" and f"cancel {ref}" in text(out)


async def test_refund_from_two_payments_once(pool):
    """A changed flight paid twice (original + change fee): a later refund draws on both, once."""
    user = f"u-{uuid.uuid4()}"
    k1, k2 = f"p1-{uuid.uuid4()}", f"p2-{uuid.uuid4()}"
    await pay(pool, user, Money.from_rupees(5000), k1)
    await pay(pool, user, Money.from_rupees(3000), k2)
    ids = await payments.refund_from(pool, [k1, k2], Money.from_rupees(6000), "cancel:DEMO-TEST")
    again = await payments.refund_from(pool, [k1, k2], Money.from_rupees(6000), "cancel:DEMO-TEST")
    assert ids == again and len(ids) == 2
    assert (await payments.payment_for(pool, k1))["refunded_minor"] == 500000
    assert (await payments.payment_for(pool, k2))["refunded_minor"] == 100000
    with pytest.raises(payments.PaymentError):
        await payments.refund_from(pool, [k1, k2], Money.from_rupees(9000), "cancel:DEMO-TOO-MUCH")


def test_negative_money_display():
    assert Money(amount_minor=-50050).display() == "-₹500.50"


def test_city_of_an_old_flight_without_a_route_in_its_snapshot_comes_from_its_title():
    old = manage.BookingView(booking_ref="DEMO-AAAAAA", kind="flight", status="CONFIRMED", title="IndiGo 6E 333 BOM→DEL",
                             starts_on=date(2026, 12, 15), price=Money(amount_minor=658400), refund=None,
                             item={"airline": "IndiGo"}, created_at=datetime(2026, 12, 1))
    assert manage.city_of(old) == "Delhi"
