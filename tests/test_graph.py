import uuid

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command

from tests.test_flight_agent import FIXTURE, ITEM
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent import serpapi
from tripmate.orchestrator import graph as graph_mod
from tripmate.orchestrator import router
from tripmate.orchestrator.graph import build_graph
from tripmate.shared.schemas import Money, TripRequest

REQ = TripRequest(request_type="book_flight", items=[ITEM])


@pytest.fixture
def fakes(monkeypatch):
    calls = {"route": [], "confirm": []}

    def set_request(req: TripRequest):
        async def fake_route(text, today):
            calls["route"].append(text)
            return req.model_copy(deep=True)
        monkeypatch.setattr(router, "route", fake_route)

    async def fake_search(item):
        return serpapi.parse_flights(FIXTURE, item)

    async def fake_confirm(pool, offer, user_id, key):
        calls["confirm"].append(key)
        return "DEMO-TEST01"

    monkeypatch.setattr(serpapi, "search_flights", fake_search)
    monkeypatch.setattr(sandbox, "confirm", fake_confirm)
    set_request(REQ)
    calls["set_request"] = set_request
    return calls


def cfg():
    return {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 25}


async def run(g, inp, c):
    return await g.ainvoke(inp, c)


def interrupt_of(result):
    return result["__interrupt__"][0].value


async def test_example_reaches_approval_over_budget(fakes):
    g = build_graph(InMemorySaver(), pool=None)
    out = await run(g, {"messages": [HumanMessage("book BOM DEL")]}, cfg())
    card = interrupt_of(out)
    assert card["type"] == "approve_flight" and card["mode"] == "demo"
    assert len(card["options"]) == 5
    assert card["budget_status"] == "over"
    assert Money(**card["budget_gap"]) == Money.from_rupees(584)
    assert all(o["airline_iata"] in {"6E", "AI"} for o in card["options"])


async def test_approve_books_demo_pnr(fakes):
    g, c = build_graph(InMemorySaver(), pool=None), cfg()
    card = interrupt_of(await run(g, {"messages": [HumanMessage("book")]}, c))
    out = await run(g, Command(resume={"action": "approve", "offer_id": card["options"][0]["offer_id"]}), c)
    assert out["booking_ref"] == "DEMO-TEST01" and out["status"] == "booked"
    assert "DEMO" in out["messages"][-1].content and len(fakes["confirm"]) == 1


async def test_unknown_offer_id_is_rejected(fakes):
    g, c = build_graph(InMemorySaver(), pool=None), cfg()
    await run(g, {"messages": [HumanMessage("book")]}, c)
    out = await run(g, Command(resume={"action": "approve", "offer_id": "srp_made_up"}), c)
    assert interrupt_of(out)["error"] and fakes["confirm"] == []


async def test_cancel_books_nothing(fakes):
    g, c = build_graph(InMemorySaver(), pool=None), cfg()
    await run(g, {"messages": [HumanMessage("book")]}, c)
    out = await run(g, Command(resume={"action": "cancel"}), c)
    assert out["status"] == "cancelled" and fakes["confirm"] == []


async def test_agui_cancel_sentinel_cancels(fakes):
    g, c = build_graph(InMemorySaver(), pool=None), cfg()
    await run(g, {"messages": [HumanMessage("book")]}, c)
    out = await run(g, Command(resume={"__agui_cancelled__": True, "interrupt_id": "x"}), c)
    assert out["status"] == "cancelled" and fakes["confirm"] == []


async def test_interrupt_has_message_for_ui(fakes):
    card = interrupt_of(await run(build_graph(InMemorySaver(), pool=None), {"messages": [HumanMessage("b")]}, cfg()))
    assert card["message"].startswith("Here are the best options")


async def test_price_rise_goes_back_to_approval(fakes, monkeypatch):
    async def higher(offer):
        return Money(amount_minor=offer.price.amount_minor + 68000)
    monkeypatch.setattr(sandbox, "reprice", higher)
    g, c = build_graph(InMemorySaver(), pool=None), cfg()
    card = interrupt_of(await run(g, {"messages": [HumanMessage("book")]}, c))
    first = card["options"][0]
    out = await run(g, Command(resume={"action": "approve", "offer_id": first["offer_id"]}), c)
    again = interrupt_of(out)
    assert "changed" in again["error"] and fakes["confirm"] == []
    assert next(o for o in again["options"] if o["offer_id"] == first["offer_id"])["price"]["amount_minor"] == \
        first["price"]["amount_minor"] + 68000


async def test_missing_date_asks_and_keeps_context(fakes):
    req = REQ.model_copy(deep=True)
    req.missing_fields = ["leg1.depart_date"]
    fakes["set_request"](req)
    g, c = build_graph(InMemorySaver(), pool=None), cfg()
    out = await run(g, {"messages": [HumanMessage("Book a flight Mumbai to Delhi")]}, c)
    assert out["status"] == "needs_info" and "travel date" in out["messages"][-1].content
    fakes["set_request"](REQ)
    out = await run(g, {"messages": [HumanMessage("15 December")]}, c)
    assert "Mumbai to Delhi" in fakes["route"][-1] and "15 December" in fakes["route"][-1]
    assert "__interrupt__" in out


async def test_search_only_shows_results(fakes):
    fakes["set_request"](TripRequest(request_type="search_flights", items=[ITEM]))
    out = await run(build_graph(InMemorySaver(), pool=None), {"messages": [HumanMessage("show")]}, cfg())
    assert out["status"] == "results_shown" and "6E 333" in out["messages"][-1].content


async def test_search_failure_is_graceful(fakes, monkeypatch):
    async def down(item):
        raise serpapi.SearchError("timeout")
    monkeypatch.setattr(serpapi, "search_flights", down)
    out = await run(build_graph(InMemorySaver(), pool=None), {"messages": [HumanMessage("book")]}, cfg())
    assert out["status"] == "search_failed"


async def test_out_of_scope(fakes):
    fakes["set_request"](TripRequest(request_type="out_of_scope"))
    out = await run(build_graph(InMemorySaver(), pool=None), {"messages": [HumanMessage("poem")]}, cfg())
    assert out["status"] == "out_of_scope"


@pytest.mark.db
async def test_crash_resume_with_postgres_books_once(fakes, pool, monkeypatch):
    """Exit criterion: lose the process while the approval card is open, resume later, book exactly once."""
    monkeypatch.setattr(sandbox, "confirm", ORIGINAL_CONFIRM)
    c = cfg()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    card = interrupt_of(await run(build_graph(saver, pool), {"messages": [HumanMessage("book")]}, c))

    # "restart": brand-new graph + checkpointer objects, same thread_id
    saver2 = AsyncPostgresSaver(pool)
    resume = Command(resume={"action": "approve", "offer_id": card["options"][0]["offer_id"]})
    out = await run(build_graph(saver2, pool), resume, c)
    assert out["booking_ref"].startswith("DEMO-")

    # Re-running the book step (as after a crash mid-node) must not create a second booking.
    state = await build_graph(saver2, pool).aget_state(c)
    again = await ORIGINAL_CONFIRM(pool, graph_mod.FlightOffer.model_validate(state.values["selected"]),
                                   "demo-user", state.values["booking_key"])
    assert again == out["booking_ref"]


async def test_double_approve_same_key(fakes):
    """Approving the same offer twice in one request yields the same idempotency key."""
    g, c = build_graph(InMemorySaver(), pool=None), cfg()
    card = interrupt_of(await run(g, {"messages": [HumanMessage("book")]}, c))
    oid = card["options"][0]["offer_id"]
    await run(g, Command(resume={"action": "approve", "offer_id": oid}), c)
    g2, c2 = build_graph(InMemorySaver(), pool=None), {**c}
    await run(g2, {"messages": [HumanMessage("book")]}, c2)
    await run(g2, Command(resume={"action": "approve", "offer_id": oid}), c2)
    assert fakes["confirm"][0] == fakes["confirm"][1]


ORIGINAL_CONFIRM = sandbox.confirm
