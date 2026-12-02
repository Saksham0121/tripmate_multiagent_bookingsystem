"""P2.11: one end-to-end conversation per request_type (router faked with a fixed TripRequest, fixtures only), plus a
live router check per type (`-m live`) that the real LLM classifies a sample sentence the same way."""

from datetime import date

import pytest

from tests.test_graph import ITEM, PACKAGE, STAY, approve_and_pay, card_of, cfg, graph, start
from tests.test_manage import CANCEL_DELHI_HOTEL, FLIGHT, HOTEL, MOVE_TO_16, card, paid_booking
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.booking_agent import sandbox_pay as gw
from tripmate.orchestrator import router
from tripmate.shared.schemas import FlightItem, TripRequest

BACK = FlightItem(item_id="leg2", origin="DEL", destination="BOM", depart_date=date(2026, 12, 16))
LEG3 = FlightItem(item_id="leg3", origin="BOM", destination="DEL", depart_date=date(2026, 12, 16))


async def book(fakes, req):
    fakes["set_request"](req)
    g, c = graph(), cfg()
    return await approve_and_pay(g, c, card_of(await start(g, c)))


async def show(fakes, req):
    fakes["set_request"](req)
    out = await start(graph(), cfg())
    assert "__interrupt__" not in out  # search-only: never an approval or payment
    return out


# --- search only ---

async def test_search_flights(fakes):
    out = await show(fakes, TripRequest(request_type="search_flights", items=[ITEM]))
    assert out["status"] == "results_shown" and "BOM → DEL" in out["messages"][-1].content


async def test_search_hotels(fakes):
    out = await show(fakes, TripRequest(request_type="search_hotels", items=[STAY]))
    assert out["status"] == "results_shown" and "/night" in out["messages"][-1].content


async def test_fare_question(fakes):
    flex = ITEM.model_copy(update={"flexible_days": 1, "budget": None})
    out = await show(fakes, TripRequest(request_type="fare_question", items=[flex]))
    assert out["status"] == "results_shown" and "Cheapest:" in out["messages"][-1].content


# --- booking: approval -> payment -> DEMO refs ---

@pytest.mark.parametrize("req, items", [
    (TripRequest(request_type="book_flight", items=[ITEM]), ["leg1"]),
    (TripRequest(request_type="book_round_trip", items=[ITEM, BACK]), ["leg1", "leg2"]),
    (TripRequest(request_type="book_multi_city", items=[ITEM, BACK, LEG3]), ["leg1", "leg2", "leg3"]),
    (TripRequest(request_type="book_hotel", items=[STAY]), ["stay1"]),
    (PACKAGE, ["leg1", "stay1"]),
], ids=["book_flight", "book_round_trip", "book_multi_city", "book_hotel", "book_package"])
async def test_booking_types(fakes, req, items):
    out = await book(fakes, req)
    assert out["status"] == "booked" and list(out["booking_refs"]) == items
    assert all(r.startswith("DEMO-") for r in out["booking_refs"].values())


# --- manage existing bookings (real ledger) ---

async def test_booking_status(setup):
    ref, _ = await paid_booking(setup["pool"], setup["user"], FLIGHT)
    out = await setup["say"](TripRequest(request_type="booking_status", booking_ref=ref))
    assert out["status"] == "trips_shown" and ref in out["messages"][-1].content


async def test_list_trips(setup):
    refs = [(await paid_booking(setup["pool"], setup["user"], o))[0] for o in (FLIGHT, HOTEL)]
    out = await setup["say"](TripRequest(request_type="list_trips"))
    assert out["status"] == "trips_shown" and all(r in out["messages"][-1].content for r in refs)


async def test_cancel_booking(setup):
    ref, _ = await paid_booking(setup["pool"], setup["user"], HOTEL)
    assert card(await setup["say"](CANCEL_DELHI_HOTEL))["type"] == "approve_cancel"
    assert (await setup["resume"]({"action": "approve"}))["status"] == "booking_cancelled"
    assert (await sandbox.get_booking(setup["pool"], setup["user"], ref)).status == "CANCELLED"


async def test_modify_booking(setup):
    old, _ = await paid_booking(setup["pool"], setup["user"], FLIGHT)
    c = card(await setup["say"](MOVE_TO_16))
    out = await setup["resume"]({"action": "approve", "selections": {"leg1": c["items"][0]["options"][0]["offer_id"]}})
    if "__interrupt__" in out:  # something to pay for the change
        out = await setup["resume"](await gw.checkout(setup["pool"], card(out)["order_id"], "upi", "success"))
    assert out["status"] == "changed"
    assert (await sandbox.get_booking(setup["pool"], setup["user"], old)).status == "CHANGED"


# --- not booking help / later phases ---

@pytest.mark.parametrize("kind, status", [("out_of_scope", "out_of_scope")])
async def test_polite_replies(fakes, kind, status):
    out = await show(fakes, TripRequest(request_type=kind))
    assert out["status"] == status and fakes["searches"] == []


async def test_update_preferences(setup):
    from tripmate.shared.schemas import Preference, PreferenceHints
    req = TripRequest(request_type="update_preferences",
                      preferences=[Preference(text="Aisle seats please", hints=PreferenceHints())])
    out = await setup["say"](req)
    assert out["status"] == "preferences_saved" and "Aisle seats please" in out["messages"][-1].content


async def test_policy_question(setup, monkeypatch):
    from tripmate.agents.policy_agent import policy

    async def fake_answer(question, chunks):
        return policy.PolicyAnswer(covered=True, answer="Domestic flights are economy only.", section_ids=["2.2"])
    monkeypatch.setattr(policy, "_answer", fake_answer)
    out = await setup["say"](TripRequest(request_type="policy_question", question="Can I fly business class?"))
    assert out["status"] == "policy_answered" and "§2.2" in out["messages"][-1].content


# --- live: the real router classifies one sample sentence per type ---

SAMPLES = {
    "search_flights": "Show me flights from Mumbai to Delhi on 15 December",
    "book_flight": "Book a non-stop flight from Mumbai to Delhi on 15 December",
    "book_round_trip": "Book Delhi to Goa on 20 December and back on 24 December",
    "book_multi_city": "Book Mumbai to Delhi on 10 Jan, Delhi to Bengaluru on 12 Jan, then Bengaluru to Mumbai on 15 Jan",
    "search_hotels": "Show me hotels near Delhi airport for 15 December, 1 night",
    "book_hotel": "Book a 4-star hotel near Delhi airport on 15 December for 2 nights",
    "book_package": "Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000, plus a hotel "
                    "near the airport for 1 night. I prefer IndiGo or Air India and no layovers.",
    "fare_question": "Is it cheaper to fly Mumbai to Delhi on the 16th instead of the 15th of December?",
    "modify_booking": "Move my Delhi flight to the 16th",
    "cancel_booking": "Cancel my Delhi hotel",
    "booking_status": "What's my PNR?",
    "list_trips": "Show my upcoming trips",
    "policy_question": "Can I book business class for a 2-hour flight under company policy?",
    "update_preferences": "From now on I prefer window seats and no red-eye flights",
    "out_of_scope": "Write me a poem about the sea",
}


@pytest.mark.live
@pytest.mark.asyncio(loop_scope="session")  # the LLM client is cached per process; keep its connections on one loop
@pytest.mark.parametrize("kind", list(SAMPLES))
async def test_live_router_classifies(kind):
    req = await router.route(f"Message 1: {SAMPLES[kind]}", date(2026, 12, 2))
    assert req.request_type == kind
