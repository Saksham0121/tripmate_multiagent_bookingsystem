import json
import uuid
from datetime import date
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command

from tests.test_flight_agent import ITEM
from tests.test_hotel_agent import FIXTURE as HOTEL_FIXTURE
from tests.test_hotel_agent import ITEM as STAY
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent import serpapi
from tripmate.agents.hotel_agent import serpapi_hotels
from tripmate.orchestrator import router
from tripmate.orchestrator.graph import build_graph
from tripmate.shared import geo
from tripmate.shared.schemas import FlightItem, Money, TripRequest
from tripmate.shared.serpapi_client import SearchError

FIX = Path(__file__).parent / "fixtures/serpapi"
FLIGHT_FIXTURES = {(f"{p.stem.split('_')[1]}_{p.stem.split('_')[2]}".upper(), p.stem.split("_")[3]): p
                   for p in FIX.glob("flights_*.json")}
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

    async def fake_hotels(item):
        calls["searches"].append(item.item_id)
        return serpapi_hotels.parse_hotels(HOTEL_FIXTURE, item, geo.resolve_near(item.near))

    async def fake_confirm(pool, offer, user_id, key, amount=None):
        calls["confirm"].append(key)
        return f"DEMO-T{len(calls['confirm']):05d}"

    monkeypatch.setattr(serpapi, "search_flights", fake_flights)
    monkeypatch.setattr(serpapi_hotels, "search_hotels", fake_hotels)
    monkeypatch.setattr(sandbox, "confirm", fake_confirm)
    set_request(REQ)
    calls["set_request"] = set_request
    return calls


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
    out = await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c)
    assert out["status"] == "booked" and out["booking_refs"] == {"leg1": "DEMO-T00001"}
    assert "DEMO" in out["messages"][-1].content and len(fakes["confirm"]) == 1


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
    assert "changed" in again["error"] and fakes["confirm"] == []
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


async def test_search_failure_is_graceful(fakes, monkeypatch):
    async def down(item):
        raise SearchError("timeout")
    monkeypatch.setattr(serpapi, "search_flights", down)
    out = await start(graph(), cfg())
    assert out["status"] == "search_failed"


async def test_out_of_scope_and_unsupported(fakes):
    fakes["set_request"](TripRequest(request_type="out_of_scope"))
    assert (await start(graph(), cfg()))["status"] == "out_of_scope"
    fakes["set_request"](TripRequest(request_type="policy_question"))
    assert (await start(graph(), cfg()))["status"] == "unsupported"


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
    out = await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c)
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


async def test_fare_question_compares_three_dates(fakes):
    flex = ITEM.model_copy(update={"flexible_days": 1, "budget": None})
    fakes["set_request"](TripRequest(request_type="fare_question", items=[flex]))
    out = await start(graph(), cfg())
    text = out["messages"][-1].content
    assert out["status"] == "results_shown"
    assert sorted(fakes["searches"]) == ["leg1@2026-12-14", "leg1@2026-12-15", "leg1@2026-12-16"]
    assert "Mon 14 Dec" in text and "Tue 15 Dec" in text and "Wed 16 Dec" in text and "Cheapest:" in text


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
    """Lose the process while the approval card is open, resume later, book exactly once per item."""
    monkeypatch.setattr(sandbox, "confirm", ORIGINAL_CONFIRM)
    fakes["set_request"](PACKAGE)
    c = cfg()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    card = card_of(await run(build_graph(saver, pool), {"messages": [HumanMessage("book")]}, c))

    fresh = build_graph(AsyncPostgresSaver(pool), pool)  # "restart": new graph + checkpointer, same thread_id
    out = await run(fresh, Command(resume={"action": "approve", "selections": first_picks(card)}), c)
    assert all(r.startswith("DEMO-") for r in out["booking_refs"].values()) and len(out["booking_refs"]) == 2

    state = (await fresh.aget_state(c)).values
    from tripmate.orchestrator.nodes.common import offer_of
    again = await ORIGINAL_CONFIRM(pool, offer_of(state["selected"]["stay1"]), "demo-user",
                                   f"{state['booking_key']}:stay1")
    assert again == out["booking_refs"]["stay1"]


async def test_same_approval_same_keys(fakes):
    """Approving the same picks again in a fresh run of the same thread/turn reuses the idempotency keys."""
    c = cfg()
    for _ in range(2):
        g = graph()
        card = card_of(await start(g, c))
        await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c)
    assert fakes["confirm"][0] == fakes["confirm"][1]
