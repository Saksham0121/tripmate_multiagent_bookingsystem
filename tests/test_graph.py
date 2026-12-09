import json
import re
import uuid
from datetime import date
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command

from tests.test_flight_agent import ITEM
from tests.test_hotel_agent import FIXTURE as HOTEL_FIXTURE
from tests.test_hotel_agent import ITEM as STAY
from tripmate.agents.booking_agent import payments, sandbox
from tripmate.agents.booking_agent import sandbox_pay as gw
from tripmate.agents.flight_agent import serpapi
from tripmate.agents.hotel_agent import serpapi_hotels
from tripmate.orchestrator import router
from tripmate.orchestrator.graph import build_graph
from tripmate.shared import geo
from tripmate.shared.config import get_settings
from tripmate.shared.schemas import FlightItem, Money, TripRequest
from tripmate.shared.serpapi_client import SearchError

FIX = Path(__file__).parent / "fixtures/serpapi"
FLIGHT_FIXTURES = {(f"{p.stem.split('_')[1]}_{p.stem.split('_')[2]}".upper(), p.stem.split("_")[3]): p
                   for p in FIX.glob("flights_*.json")}
CALENDAR = FIX / "calendar_bom_del_2026-12-12_2026-12-20.json"
REQ = TripRequest(request_type="book_flight", items=[ITEM])
PACKAGE = TripRequest(request_type="book_package", items=[ITEM, STAY])
ORIGINAL_CONFIRM = sandbox.confirm


@pytest.fixture
def fakes(monkeypatch):
    calls = {"route": [], "confirm": [], "searches": []}

    def set_request(req: TripRequest):
        async def fake_route(text, today):
            calls["route"].append(text)
            return req.model_copy(deep=True)
        monkeypatch.setattr(router, "route", fake_route)

    async def fake_flights(item):
        calls["searches"].append(item.item_id)
        path = FLIGHT_FIXTURES.get((f"{item.origin}_{item.destination}", str(item.depart_date)))
        if not path:
            raise SearchError(f"no fixture for {item.item_id}")
        return serpapi.parse_flights(json.loads(path.read_text()), item)

    async def fake_calendar(item, start, end, airlines):
        calls["calendar"].append((item.item_id, str(start), str(end), airlines))
        if calls["calendar_fail"]:
            raise SearchError("flight price calendar search failed: ReadTimeout")
        return serpapi.parse_calendar(json.loads(CALENDAR.read_text()), start, end)

    async def fake_hotels(item):
        calls["searches"].append(item.item_id)
        return serpapi_hotels.parse_hotels(HOTEL_FIXTURE, item, geo.resolve_near(item.near))

    async def fake_confirm(pool, offer, user_id, key, amount=None, payment_keys=None):
        kind = "flight" if hasattr(offer, "flight_numbers") else "hotel"
        if kind in calls["fail"]:
            raise sandbox.ProviderError(f"{kind} provider rejected the booking")
        if key not in calls["refs"]:  # same key -> same ref, like the real sandbox
            calls["confirm"].append(key)
            calls["refs"][key] = f"DEMO-T{len(calls['confirm']):05d}"
        return calls["refs"][key]

    async def fake_cancel(pool, user_id, ref, refund, key):
        calls["cancels"].setdefault(key, (ref, refund))

    async def fake_refund(pool, booking_key, amount, key):
        calls["refunds"].setdefault(key, amount)
        return f"rfnd_{len(calls['refunds'])}"

    async def no_payment(pool, key):
        return calls["paid"].get(key)

    async def fake_order(pool, amount, key, user_id, thread_id=None):
        calls["orders"].append(key)
        return {"order_id": f"order_{len(calls['orders'])}", "amount": amount.amount_minor, "currency": "INR"}

    async def fake_confirm_payment(pool, order_id, expected, result):
        if result.get("signature") != "good":
            raise payments.PaymentError("Payment could not be verified")
        return "pay_test"

    calls.update(orders=[], paid={}, fail=set(), refs={}, cancels={}, refunds={}, calendar=[], calendar_fail=False)
    monkeypatch.setattr(serpapi, "price_calendar", fake_calendar)
    monkeypatch.setattr(sandbox, "cancel", fake_cancel)
    monkeypatch.setattr(payments, "refund", fake_refund)
    monkeypatch.setattr(payments, "payment_for", no_payment)
    monkeypatch.setattr(payments, "create_order", fake_order)
    monkeypatch.setattr(payments, "confirm_payment", fake_confirm_payment)
    monkeypatch.setattr(serpapi, "search_flights", fake_flights)
    monkeypatch.setattr(serpapi_hotels, "search_hotels", fake_hotels)
    monkeypatch.setattr(sandbox, "confirm", fake_confirm)

    async def fake_address(offer):
        return "Plot 5, Mahipalpur, New Delhi"
    monkeypatch.setattr(serpapi_hotels, "hotel_address", fake_address)
    set_request(REQ)
    calls["set_request"] = set_request
    return calls


def receipt_of(text: str) -> dict:
    m = re.search(r"<!--tripmate-receipt (.*?)-->", text, re.DOTALL)
    assert m, text
    return json.loads(m.group(1))


def cfg():
    return {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 25}


async def run(g, inp, c):
    return await g.ainvoke(inp, c)


def card_of(result):
    return result["__interrupt__"][0].value


def first_picks(card):
    return {i["item_id"]: i["options"][0]["offer_id"] for i in card["items"]}


def graph():
    return build_graph(InMemorySaver(), pool=None)


async def start(g, c, text="book"):
    return await run(g, {"messages": [HumanMessage(text)]}, c)


PAID = {"payment_id": "pay_test", "order_id": "order_1", "signature": "good"}


async def approve_and_pay(g, c, card, picks=None):
    pay = await run(g, Command(resume={"action": "approve", "selections": picks or first_picks(card)}), c)
    assert card_of(pay)["type"] == "payment"
    return await run(g, Command(resume=PAID), c)


# --- one-way flight (Phase 1 behaviour, multi-item card) ---

async def test_example_reaches_approval_over_budget(fakes):
    card = card_of(await start(graph(), cfg()))
    leg = card["items"][0]
    assert card["type"] == "approve_trip" and card["mode"] == "demo" and leg["item_id"] == "leg1"
    assert len(leg["options"]) == 5 and all(o["airline_iata"] in {"6E", "AI"} for o in leg["options"])
    assert leg["budget"]["status"] == "over" and Money(**leg["budget"]["gap"]) == Money.from_rupees(584)


async def test_approve_books_demo_pnr(fakes):
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    out = await approve_and_pay(g, c, card)
    assert out["status"] == "booked" and out["booking_refs"] == {"leg1": "DEMO-T00001"}
    assert "DEMO" in out["messages"][-1].content and len(fakes["confirm"]) == 1
    r = receipt_of(out["messages"][-1].content)  # the chat draws this as a booking card
    assert r["kind"] == "booked" and Money(**r["total_paid"]) == Money(**out["approved_total"])
    assert [(i["ref"], i["status"], i["offer"]["flight_numbers"]) for i in r["items"]] == [
        ("DEMO-T00001", "CONFIRMED", out["selected"]["leg1"]["flight_numbers"])]


def test_receipt_cannot_be_closed_by_provider_text():
    from tripmate.orchestrator.nodes.common import receipt
    text = receipt("booked", [{"offer": {"name": "Evil --> <script>"}}])
    assert text.count("-->") == 1 and receipt_of(text)["items"][0]["offer"]["name"] == "Evil --> <script>"


async def test_hotel_address_lookup_is_off_by_default(fakes):
    fakes["set_request"](PACKAGE)
    g, c = graph(), cfg()
    out = await approve_and_pay(g, c, card_of(await start(g, c)))
    hotel = receipt_of(out["messages"][-1].content)["items"][1]["offer"]
    assert out["status"] == "booked" and hotel.get("address") is None  # no extra SerpApi search


async def test_booked_hotel_carries_its_short_address(fakes, monkeypatch):
    monkeypatch.setattr(get_settings(), "hotel_address_lookup", True)  # restored after the test
    fakes["set_request"](PACKAGE)
    g, c = graph(), cfg()
    out = await approve_and_pay(g, c, card_of(await start(g, c)))
    hotel = receipt_of(out["messages"][-1].content)["items"][1]["offer"]
    assert out["status"] == "booked" and hotel["address"] == "Plot 5, Mahipalpur, New Delhi"
    assert out["selected"]["stay1"]["address"] == "Plot 5, Mahipalpur, New Delhi"  # saved with the booking too


async def test_hotel_after_a_booked_flight_offers_only_the_hotel(fakes):
    """"also book a hotel" after a booked flight: the router may repeat the flight; it must not be offered again."""
    g, c = graph(), cfg()
    await approve_and_pay(g, c, card_of(await start(g, c)))
    fakes["set_request"](PACKAGE)  # the LLM read it as flight + hotel
    card = card_of(await start(g, c, "also book a hotel for 2 nights"))
    assert [i["item_id"] for i in card["items"]] == ["stay1"]
    assert '"already_booked": ["leg1"]' in fakes["route"][-1]  # the router is told what is booked


async def test_unknown_offer_id_is_rejected(fakes):
    g, c = graph(), cfg()
    await start(g, c)
    out = await run(g, Command(resume={"action": "approve", "selections": {"leg1": "srp_made_up"}}), c)
    assert card_of(out)["error"] and fakes["confirm"] == []


async def test_cancel_and_agui_cancel_book_nothing(fakes):
    for resume in ({"action": "cancel"}, {"__agui_cancelled__": True, "interrupt_id": "x"}):
        g, c = graph(), cfg()
        await start(g, c)
        out = await run(g, Command(resume=resume), c)
        assert out["status"] == "cancelled"
    assert fakes["confirm"] == []


async def test_price_rise_goes_back_to_approval(fakes, monkeypatch):
    async def higher(offer):
        return Money(amount_minor=offer.price.amount_minor + 68000)
    monkeypatch.setattr(sandbox, "reprice", higher)
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    first = card["items"][0]["options"][0]
    again = card_of(await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c))
    assert "changed" in again["error"] and fakes["confirm"] == [] and fakes["orders"] == []  # no order created
    same = next(o for o in again["items"][0]["options"] if o["offer_id"] == first["offer_id"])
    assert same["price"]["amount_minor"] == first["price"]["amount_minor"] + 68000


async def test_missing_date_asks_and_keeps_context(fakes):
    req = REQ.model_copy(deep=True)
    req.missing_fields = ["leg1.depart_date"]
    fakes["set_request"](req)
    g, c = graph(), cfg()
    out = await start(g, c, "Book a flight Mumbai to Delhi")
    assert out["status"] == "needs_info" and "travel date" in out["messages"][-1].content
    fakes["set_request"](REQ)
    out = await start(g, c, "15 December")
    assert "Mumbai to Delhi" in fakes["route"][-1] and "15 December" in fakes["route"][-1]
    assert "__interrupt__" in out
    # The router sees what was asked, so "15 December" is read as the answer to that question.
    assert "TripMate asked: Could you tell me the travel date?" in fakes["route"][-1]


async def test_search_failure_is_graceful(fakes, monkeypatch):
    async def down(item):
        raise SearchError("timeout")
    monkeypatch.setattr(serpapi, "search_flights", down)
    out = await start(graph(), cfg())
    assert out["status"] == "search_failed"


async def test_out_of_scope(fakes):
    fakes["set_request"](TripRequest(request_type="out_of_scope"))
    assert (await start(graph(), cfg()))["status"] == "out_of_scope"


# --- multi-item ---

async def test_package_one_card_flight_and_hotel(fakes):
    fakes["set_request"](PACKAGE)
    card = card_of(await start(graph(), cfg()))
    assert [i["item_id"] for i in card["items"]] == ["leg1", "stay1"]
    assert all(len(i["options"]) == 5 for i in card["items"])
    hotel = card["items"][1]["options"][0]
    assert hotel["distance_km"] <= 5 and "total" in hotel
    assert sorted(fakes["searches"]) == ["leg1", "stay1"]  # both searched (in parallel)


async def test_package_books_flight_then_hotel(fakes):
    fakes["set_request"](PACKAGE)
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    out = await approve_and_pay(g, c, card)
    assert out["status"] == "booked" and list(out["booking_refs"]) == ["leg1", "stay1"]
    assert fakes["confirm"][0].endswith(":leg1") and fakes["confirm"][1].endswith(":stay1")
    assert Money(**out["approved_total"]) == Money(amount_minor=sum(
        (card["items"][0]["options"][0]["price"]["amount_minor"], card["items"][1]["options"][0]["total"]["amount_minor"])))


async def test_package_missing_one_pick_is_rejected(fakes):
    fakes["set_request"](PACKAGE)
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    picks = first_picks(card)
    picks.pop("stay1")
    out = await run(g, Command(resume={"action": "approve", "selections": picks}), c)
    assert card_of(out)["error"] and fakes["confirm"] == []


async def test_round_trip_two_legs(fakes):
    back = FlightItem(item_id="leg2", origin="DEL", destination="BOM", depart_date=date(2026, 12, 16))
    fakes["set_request"](TripRequest(request_type="book_round_trip", items=[ITEM, back]))
    card = card_of(await start(graph(), cfg()))
    assert [i["label"].split(" · ")[0] for i in card["items"]] == ["BOM → DEL", "DEL → BOM"]
    assert card["items"][1]["options"][0]["flight_numbers"]


async def test_hotel_radius_relaxed_then_bounded(fakes):
    far = STAY.model_copy(update={"near": "BOM airport"})  # fixture hotels are all in Delhi, ~1,150 km away
    fakes["set_request"](TripRequest(request_type="book_hotel", items=[far]))
    out = await start(graph(), cfg())
    assert out["status"] == "no_results" and out["retry_count"] == 2
    assert out["radius_km"] == {"stay1": 20}
    assert fakes["searches"] == ["stay1"]  # relaxation re-filters; no extra searches spent


async def test_hotel_radius_relax_finds_hotels(fakes, monkeypatch):
    from tripmate.orchestrator.nodes import search
    monkeypatch.setattr(search, "RADII_KM", [-1, 5, 20])  # test-only start below any distance; one widening finds hotels
    fakes["set_request"](TripRequest(request_type="search_hotels", items=[STAY]))
    out = await start(graph(), cfg())
    assert out["status"] == "results_shown" and out["retry_count"] == 1 and out["radius_km"] == {"stay1": 5}
    assert "stay1:radius_5km" in out["relaxations_applied"]


async def test_flight_results_show_price_level_delays_legroom_and_co2(fakes):
    leg = ITEM.model_copy(update={"depart_date": date(2026, 12, 16), "budget": None})
    fakes["set_request"](TripRequest(request_type="search_flights", items=[leg]))
    out = await start(graph(), cfg())
    text = out["messages"][-1].content
    assert out["status"] == "results_shown"
    assert "Usual price for this route and date: ₹6,000–₹7,000." in text
    assert "(typical price · often delayed 30+ min · 28 in legroom · 86 kg CO₂, 17% below typical)" in text


async def test_fare_question_prices_the_whole_range_in_one_calendar_search(fakes):
    flex = ITEM.model_copy(update={"flexible_days": 3, "budget": None})
    fakes["set_request"](TripRequest(request_type="fare_question", items=[flex]))
    out = await start(graph(), cfg())
    text = out["messages"][-1].content
    assert out["status"] == "results_shown"
    assert fakes["calendar"] == [("leg1", "2026-12-12", "2026-12-18", ["6E", "AI"])] and fakes["searches"] == []
    assert "**BOM → DEL**" in text and "- Sat 12 Dec: ₹6,584\n" in text and "- Fri 18 Dec: ₹8,206\n" in text
    assert "- Sun 13 Dec: ₹6,518 ← cheapest" in text and "- Tue 15 Dec: ₹6,518 ← cheapest" in text
    assert "Cheapest: Sun 13 Dec and Tue 15 Dec at ₹6,518." in text and 'show flights on 13 Dec' in text


async def test_fare_question_falls_back_to_one_search_per_date_when_the_calendar_fails(fakes):
    flex = ITEM.model_copy(update={"flexible_days": 5, "budget": None})  # fallback compares at most ±2 days
    fakes["calendar_fail"] = True
    fakes["set_request"](TripRequest(request_type="fare_question", items=[flex]))
    out = await start(graph(), cfg())
    assert out["status"] == "results_shown" and len(fakes["calendar"]) == 1
    assert sorted(fakes["searches"]) == [f"leg1@2026-12-{d}" for d in range(13, 18)]
    assert "Cheapest:" in out["messages"][-1].content


async def test_fare_question_compares_three_dates(fakes):
    flex = ITEM.model_copy(update={"flexible_days": 1, "budget": None})
    fakes["calendar_fail"] = True  # the per-date path
    fakes["set_request"](TripRequest(request_type="fare_question", items=[flex]))
    out = await start(graph(), cfg())
    text = out["messages"][-1].content
    assert out["status"] == "results_shown"
    assert sorted(fakes["searches"]) == ["leg1@2026-12-14", "leg1@2026-12-15", "leg1@2026-12-16"]
    assert "Mon 14 Dec" in text and "Tue 15 Dec" in text and "Wed 16 Dec" in text and "Cheapest:" in text


async def test_fare_question_reports_a_date_without_flights_instead_of_giving_up(fakes):
    """Live bug: one empty date turned the whole comparison into "couldn't find flights"."""
    flex = ITEM.model_copy(update={"flexible_days": 2, "budget": None})  # 13 and 17 Dec have no recording
    fakes["calendar_fail"] = True  # the per-date path
    fakes["set_request"](TripRequest(request_type="fare_question", items=[flex]))
    out = await start(graph(), cfg())
    text = out["messages"][-1].content
    assert out["status"] == "results_shown" and "Sun 13 Dec: no matching flights" in text and "Cheapest:" in text


async def test_search_and_reprice_act_as_the_user_so_demo_switches_apply(fakes, monkeypatch):
    """Live bug: search/reprice reached the agents without the user, so price_jump, policy_akasa, inject_text and
    provider_timeout never fired from the chat."""
    from tripmate.shared.a2a_client import AgentDirectory
    seen, real_call = [], AgentDirectory.call

    async def spy(self, skill, payload=None, **kw):
        seen.append((skill, kw.get("user_id")))
        return await real_call(self, skill, payload, **kw)
    monkeypatch.setattr(AgentDirectory, "call", spy)
    fakes["set_request"](PACKAGE)
    g, c, user = graph(), cfg(), f"u-{uuid.uuid4().hex[:8]}"
    c["configurable"]["user_id"] = user
    await approve_and_pay(g, c, (await start(g, c))["__interrupt__"][0].value)
    for skill in ("search_flights", "search_hotels", "reprice_flight", "reprice_hotel"):
        assert (skill, user) in seen, skill


async def test_one_item_search_fails_other_still_reported(fakes, monkeypatch):
    async def down(item):
        raise SearchError("hotel provider down")
    monkeypatch.setattr(serpapi_hotels, "search_hotels", down)
    fakes["set_request"](PACKAGE)
    out = await start(graph(), cfg())
    assert out["status"] == "search_failed" and out["ranked"]["leg1"]


async def test_search_hotels_lists_cheapest_first(fakes):
    fakes["set_request"](TripRequest(request_type="search_hotels", items=[STAY]))
    out = await start(graph(), cfg())
    text = out["messages"][-1].content
    assert out["status"] == "results_shown" and "Hotel near DEL airport" in text and text.count("/night") == 5


# --- persistence ---

@pytest.mark.db
async def test_crash_resume_with_postgres_books_once(fakes, pool, monkeypatch):
    """Lose the process while the approval card is open, resume later, pay, book exactly once per item."""
    _use_real_payments(monkeypatch)
    fakes["set_request"](PACKAGE)
    c = cfg()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    card = card_of(await run(build_graph(saver, pool), {"messages": [HumanMessage("book")]}, c))

    fresh = build_graph(AsyncPostgresSaver(pool), pool)  # "restart": new graph + checkpointer, same thread_id
    pay = card_of(await run(fresh, Command(resume={"action": "approve", "selections": first_picks(card)}), c))
    result = await gw.checkout(pool, pay["order_id"], "upi", "success")
    out = await run(fresh, Command(resume=result), c)
    assert out["status"] == "booked" and len(out["booking_refs"]) == 2
    assert all(r.startswith("DEMO-") for r in out["booking_refs"].values())


@pytest.mark.db
async def test_crash_after_payment_books_once_and_charges_once(fakes, pool, monkeypatch):
    """Review focus 3: payment captured, process dies before booking; resume books once, no second order."""
    _use_real_payments(monkeypatch)
    calls = {"n": 0}

    async def dies_once(pool_, offer, user_id, key, amount=None, payment_keys=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("process killed")
        return await ORIGINAL_CONFIRM(pool_, offer, user_id, key, amount, payment_keys=payment_keys)
    monkeypatch.setattr(sandbox, "confirm", dies_once)
    c = cfg()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    g = build_graph(saver, pool)
    card = card_of(await run(g, {"messages": [HumanMessage("book")]}, c))
    pay = card_of(await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c))
    result = await gw.checkout(pool, pay["order_id"], "card", "success")
    with pytest.raises(RuntimeError):
        await run(g, Command(resume=result), c)

    out = await run(build_graph(AsyncPostgresSaver(pool), pool), None, c)  # resume after "restart"
    assert out["status"] == "booked" and out["booking_refs"]["leg1"].startswith("DEMO-")
    key = (await g.aget_state(c)).values["booking_key"]
    async with pool.connection() as conn:
        orders = await (await conn.execute("SELECT count(*) AS n FROM gw_orders WHERE receipt=%s",
                                           (key[:40],))).fetchone()
    assert orders["n"] == 1


@pytest.mark.db
async def test_failed_payment_then_retry(fakes, pool, monkeypatch):
    _use_real_payments(monkeypatch)
    g, c = build_graph(InMemorySaver(), pool), cfg()
    card = card_of(await start(g, c))
    pay = card_of(await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c))
    failed = await gw.checkout(pool, pay["order_id"], "card", "failure")
    again = card_of(await run(g, Command(resume=failed), c))
    assert again["type"] == "payment" and "declined" in again["error"] and again["order_id"] == pay["order_id"]
    ok = await gw.checkout(pool, pay["order_id"], "upi", "success")
    out = await run(g, Command(resume=ok), c)
    assert out["status"] == "booked"


async def test_forged_payment_books_nothing(fakes):
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c)
    again = card_of(await run(g, Command(resume={**PAID, "signature": "forged"}), c))
    assert again["type"] == "payment" and "verified" in again["error"] and fakes["confirm"] == []


async def test_cancel_at_payment_books_nothing(fakes):
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c)
    out = await run(g, Command(resume={"__agui_cancelled__": True}), c)
    assert out["status"] == "cancelled" and fakes["confirm"] == []


def _use_real_payments(monkeypatch):
    monkeypatch.setattr(sandbox, "cancel", ORIGINAL_CANCEL)
    for name in ("payment_for", "create_order", "confirm_payment", "refund"):
        monkeypatch.setattr(payments, name, ORIGINAL_PAYMENTS[name])
    monkeypatch.setattr(sandbox, "confirm", ORIGINAL_CONFIRM)


ORIGINAL_PAYMENTS = {n: getattr(payments, n) for n in ("payment_for", "create_order", "confirm_payment", "refund")}
ORIGINAL_CANCEL = sandbox.cancel


async def test_same_approval_same_keys(fakes):
    """Approving the same picks again in a fresh run of the same thread/turn reuses the idempotency keys."""
    c = cfg()
    for _ in range(2):
        g = graph()
        card = card_of(await start(g, c))
        await approve_and_pay(g, c, card)
    assert len(fakes["confirm"]) == 1  # second run reused the same idempotency key -> same booking


# --- saga: partial failure + compensation (P2.7) ---

async def book_package_with_failure(fakes, kind="hotel"):
    fakes["set_request"](PACKAGE)
    fakes["fail"].add(kind)
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    return g, c, card, await approve_and_pay(g, c, card)


def amount(o):
    return Money(**(o.get("price") if "flight_numbers" in o else o["total"]))


async def test_hotel_failure_asks_before_undoing(fakes):
    _, _, card, out = await book_package_with_failure(fakes)
    pf = card_of(out)
    hotel = card["items"][1]["options"][0]
    assert pf["type"] == "partial_failure"
    assert [b["item_id"] for b in pf["booked"]] == ["leg1"] and pf["booked"][0]["booking_ref"].startswith("DEMO-")
    assert pf["failed"]["item_id"] == "stay1" and "rejected" in pf["failed"]["reason"]
    assert Money(**pf["refund_if_keep"]) == amount(hotel)
    assert Money(**pf["refund_if_cancel_all"]) == Money(**out["approved_total"])
    assert fakes["cancels"] == {} and fakes["refunds"] == {}  # nothing undone yet


async def test_keep_booked_refunds_only_the_failed_item(fakes):
    g, c, card, _ = await book_package_with_failure(fakes)
    out = await run(g, Command(resume={"action": "keep_booked"}), c)
    assert out["status"] == "partially_booked" and list(out["booking_refs"]) == ["leg1"]
    r = receipt_of(out["messages"][-1].content)
    assert r["kind"] == "partially_booked" and [i["status"] for i in r["items"]] == ["CONFIRMED", "FAILED"]
    assert Money(**r["refund"]) == amount(card["items"][1]["options"][0])
    assert list(fakes["refunds"]) == [f"{out['booking_key']}:refund:stay1"]
    assert fakes["refunds"][f"{out['booking_key']}:refund:stay1"] == amount(card["items"][1]["options"][0])
    assert fakes["cancels"] == {}


async def test_cancel_all_cancels_flight_and_refunds_everything(fakes):
    g, c, card, _ = await book_package_with_failure(fakes)
    out = await run(g, Command(resume={"action": "cancel_all"}), c)
    bk = out["booking_key"]
    assert out["status"] == "refunded" and "hotel near DEL airport" in out["messages"][-1].content
    r = receipt_of(out["messages"][-1].content)
    assert r["kind"] == "refunded" and [i["status"] for i in r["items"]] == ["CANCELLED", "FAILED"]
    assert Money(**r["refund"]) == Money(**out["approved_total"])
    assert "stay1" not in out["messages"][-1].content.split("<!--tripmate-receipt")[0]  # visible text only
    assert list(fakes["cancels"]) == [f"{bk}:cancel:leg1"]
    assert fakes["cancels"][f"{bk}:cancel:leg1"][1] == amount(card["items"][0]["options"][0])  # our fault: full refund
    assert sorted(fakes["refunds"]) == [f"{bk}:refund:leg1", f"{bk}:refund:stay1"]
    total = fakes["refunds"][f"{bk}:refund:leg1"] + fakes["refunds"][f"{bk}:refund:stay1"]
    assert total == Money(**out["approved_total"])


async def failed_on_second_hotel(fakes):
    """The traveller picked the 2nd-cheapest hotel, so a cheaper ranked hotel fits what they already paid."""
    fakes["set_request"](PACKAGE)
    fakes["fail"].add("hotel")
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    hotels = card["items"][1]["options"]
    assert amount(hotels[0]).amount_minor < amount(hotels[1]).amount_minor
    picks = {**first_picks(card), "stay1": hotels[1]["offer_id"]}
    return g, c, hotels, card_of(await approve_and_pay(g, c, card, picks))


async def test_hotel_failure_offers_a_ranked_hotel_within_what_was_paid(fakes):
    _, _, hotels, pf = await failed_on_second_hotel(fakes)
    alt = pf["alternative"]
    assert alt["offer"]["offer_id"] == hotels[0]["offer_id"] and alt["name"] in pf["message"]
    assert Money(**alt["price"]) == amount(hotels[0])
    assert Money(**alt["refund"]) == amount(hotels[1]) - amount(hotels[0])
    assert fakes["refunds"] == {} and fakes["cancels"] == {}  # still nothing undone before the answer


async def test_no_alternative_when_every_other_hotel_costs_more(fakes):
    *_, out = await book_package_with_failure(fakes)  # cheapest hotel picked
    assert card_of(out)["alternative"] is None


async def test_book_alternative_books_it_and_refunds_the_difference(fakes):
    g, c, hotels, _ = await failed_on_second_hotel(fakes)
    fakes["fail"].clear()
    out = await run(g, Command(resume={"action": "book_alternative"}), c)
    bk = out["booking_key"]
    assert out["status"] == "booked" and sorted(out["booking_refs"]) == ["leg1", "stay1"]
    assert fakes["confirm"][-1] == f"{bk}:stay1:alt"  # its own idempotency key, not the failed one
    assert out["selected"]["stay1"]["offer_id"] == hotels[0]["offer_id"]
    assert fakes["refunds"] == {f"{bk}:refund:stay1:diff": amount(hotels[1]) - amount(hotels[0])}
    assert hotels[0]["name"] in out["messages"][-1].content and fakes["cancels"] == {}


async def test_alternative_that_also_fails_asks_again_without_one(fakes):
    g, c, hotels, _ = await failed_on_second_hotel(fakes)
    pf = card_of(await run(g, Command(resume={"action": "book_alternative"}), c))
    assert pf["type"] == "partial_failure" and pf["alternative"] is None  # one swap per item (bounded)
    out = await run(g, Command(resume={"action": "keep_booked"}), c)
    bk = out["booking_key"]
    assert out["status"] == "partially_booked"
    refunded = fakes["refunds"][f"{bk}:refund:stay1:diff"] + fakes["refunds"][f"{bk}:refund:stay1"]
    assert refunded == amount(hotels[1])  # exactly what was paid for the hotel, never more


async def test_book_alternative_without_an_offer_keeps_bookings(fakes):
    g, c, _, _ = await book_package_with_failure(fakes)
    out = await run(g, Command(resume={"action": "book_alternative"}), c)
    assert out["status"] == "partially_booked" and fakes["cancels"] == {}


async def test_transient_booking_error_is_retried_with_the_same_key(fakes, monkeypatch):
    from tripmate.orchestrator.nodes import book
    from tripmate.shared.a2a_client import AgentDirectory
    monkeypatch.setattr(book, "RETRY_BACKOFF_S", 0)
    real, seen = AgentDirectory._call_once, []

    async def flaky(self, skill, payload, *a):
        if skill == "book_item" and payload["key"].endswith("stay1") and not seen:
            seen.append(payload["key"])
            raise httpx.ReadTimeout("hotel provider slow")
        return await real(self, skill, payload, *a)
    monkeypatch.setattr(AgentDirectory, "_call_once", flaky)
    fakes["set_request"](PACKAGE)
    g, c = graph(), cfg()
    out = await approve_and_pay(g, c, card_of(await start(g, c)))
    assert seen and out["status"] == "booked" and len(fakes["confirm"]) == 2


async def test_dismissing_the_question_keeps_bookings(fakes):
    g, c, _, _ = await book_package_with_failure(fakes)
    out = await run(g, Command(resume={"__agui_cancelled__": True}), c)
    assert out["status"] == "partially_booked" and fakes["cancels"] == {}


async def test_first_item_fails_refunds_all_without_asking(fakes):
    *_, out = await book_package_with_failure(fakes, kind="flight")
    assert "__interrupt__" not in out and out["status"] == "refunded"
    assert out["booking_refs"] == {} and len(fakes["refunds"]) == 2


@pytest.mark.db
async def test_saga_with_real_gateway_refunds_exactly_once(fakes, pool, monkeypatch):
    """cancel_all against the real sandbox + gateway; re-running compensation changes nothing."""
    _use_real_payments(monkeypatch)
    fakes["set_request"](PACKAGE)
    c = cfg()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    g = build_graph(saver, pool)
    card = card_of(await run(g, {"messages": [HumanMessage("book")]}, c))
    pay = card_of(await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c))
    sandbox.FAIL_NEXT.add("hotel")
    pf = card_of(await run(g, Command(resume=await gw.checkout(pool, pay["order_id"], "upi", "success")), c))
    out = await run(g, Command(resume={"action": "cancel_all"}), c)
    assert out["status"] == "refunded"

    from tripmate.orchestrator.agents import directory
    from tripmate.orchestrator.nodes.book import make_compensate  # re-run compensation (crash/retry)
    await make_compensate(directory(pool))((await g.aget_state(c)).values, {"configurable": {**c["configurable"],
                                                                                "user_id": "demo-user"}})
    flight_ref = pf["booked"][0]["booking_ref"]
    assert (await sandbox.get_booking(pool, "demo-user", flight_ref)).status == "CANCELLED"
    p = await gw.fetch_payment(pool, (await payments.payment_for(pool, out["booking_key"]))["payment_id"])
    assert p["amount_refunded"] == p["amount"] and p["status"] == "refunded"
