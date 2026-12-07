"""P4.8: the sweeper resumes threads lost after payment capture or mid-compensation, exactly once, and never
touches a thread that is waiting for the user. Crashes are simulated by raising inside the step (the run dies,
the checkpoint stays), then a fresh graph + checkpointer plays the restarted process."""

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command

from tests.test_graph import (
    ORIGINAL_CONFIRM,
    ORIGINAL_PAYMENTS,
    PACKAGE,
    _use_real_payments,
    card_of,
    cfg,
    fakes,  # noqa: F401 - fixture
    first_picks,
    run,
)
from tripmate.agents.booking_agent import payments, sandbox
from tripmate.agents.booking_agent import sandbox_pay as gw
from tripmate.orchestrator import sweeper
from tripmate.orchestrator.graph import build_graph

pytestmark = pytest.mark.db


@pytest.fixture
async def env(fakes, pool, monkeypatch):  # noqa: F811
    _use_real_payments(monkeypatch)
    fakes["set_request"](PACKAGE)
    async with pool.connection() as conn:  # only this test's payment is a candidate
        await conn.execute("UPDATE payments SET sweep_done = true")
    saver = AsyncPostgresSaver(pool)
    await saver.setup()

    def fresh():  # a restarted process: new graph + checkpointer, same database
        return build_graph(AsyncPostgresSaver(pool), pool)

    async def to_checkout(g, c):
        card = card_of(await run(g, {"messages": [HumanMessage("book")]}, c))
        pay = card_of(await run(g, Command(resume={"action": "approve", "selections": first_picks(card)}), c))
        return await gw.checkout(pool, pay["order_id"], "upi", "success")

    async def sweep():
        return await sweeper.sweep_once(pool, fresh(), stale_s=0, every_s=0)
    return {"pool": pool, "fresh": fresh, "to_checkout": to_checkout, "sweep": sweep, "c": cfg()}


async def ledger(pool, booking_key):
    async with pool.connection() as conn:
        bookings = await (await conn.execute(
            "SELECT idempotency_key, status FROM bookings WHERE idempotency_key LIKE %s", (f"{booking_key}%",))).fetchall()
        pays = await (await conn.execute(
            "SELECT amount_minor, refunded_minor, sweep_attempts, sweep_done FROM payments WHERE booking_key=%s",
            (booking_key,))).fetchall()
    return bookings, pays


def dies_once(fn):
    n = {"calls": 0}

    async def wrapped(*a, **kw):
        n["calls"] += 1
        result = await fn(*a, **kw)  # the work happens (money captured / booking made) …
        if n["calls"] == 1:
            raise RuntimeError("process killed")  # … then the process dies before the step is checkpointed
        return result
    return wrapped


@pytest.mark.parametrize("crash_in", ["payment", "book"])
async def test_paid_not_booked_is_resumed_once(env, monkeypatch, crash_in):
    if crash_in == "payment":  # captured, then killed before the payment node finished
        monkeypatch.setattr(payments, "confirm_payment", dies_once(ORIGINAL_PAYMENTS["confirm_payment"]))
    else:  # killed right after the flight was confirmed, before the hotel
        monkeypatch.setattr(sandbox, "confirm", dies_once(ORIGINAL_CONFIRM))
    g, c = env["fresh"](), env["c"]
    with pytest.raises(Exception, match="process killed"):
        await run(g, Command(resume=await env["to_checkout"](g, c)), c)

    assert (await env["sweep"]())["resumed"] == 1
    state = (await env["fresh"]().aget_state(c)).values
    assert state["status"] == "booked" and len(state["booking_refs"]) == 2
    bookings, pays = await ledger(env["pool"], state["booking_key"])
    assert len(bookings) == 2 and {b["status"] for b in bookings} == {"CONFIRMED"}  # one per item, no duplicates
    assert len(pays) == 1 and pays[0]["refunded_minor"] == 0 and pays[0]["sweep_done"] is True  # one charge, nothing refunded, swept
    assert (await env["sweep"]())["resumed"] == 0  # done: never resumed again


async def test_thread_waiting_for_the_user_is_left_alone(env):
    sandbox.FAIL_NEXT.add("hotel")
    g, c = env["fresh"](), env["c"]
    pf = card_of(await run(g, Command(resume=await env["to_checkout"](g, c)), c))
    assert pf["type"] == "partial_failure"
    before = await env["fresh"]().aget_state(c)
    assert (await env["sweep"]()) == {"resumed": 0, "waiting": 1, "done": 0, "gave_up": 0, "failed": 0, "timed_out": 0}
    after = await env["fresh"]().aget_state(c)
    assert after.next == before.next == ("partial_failure",) and after.values == before.values


async def test_unanswered_partial_failure_is_cancelled_after_the_timeout(env):
    sandbox.FAIL_NEXT.add("hotel")
    g, c = env["fresh"](), env["c"]
    assert card_of(await run(g, Command(resume=await env["to_checkout"](g, c)), c))["type"] == "partial_failure"
    swept = await sweeper.sweep_once(env["pool"], env["fresh"](), stale_s=0, every_s=0, answer_timeout_s=0)
    assert swept["timed_out"] == 1
    state = (await env["fresh"]().aget_state(c)).values
    assert state["status"] == "refunded" and "didn't hear back" in state["messages"][-1].content
    bookings, pays = await ledger(env["pool"], state["booking_key"])
    assert pays[0]["refunded_minor"] == pays[0]["amount_minor"]  # everything back, once
    assert "CANCELLED" in {b["status"] for b in bookings}  # the flight was cancelled


async def test_interrupted_compensation_is_finished_once(env, monkeypatch):
    sandbox.FAIL_NEXT.add("hotel")
    g, c = env["fresh"](), env["c"]
    await run(g, Command(resume=await env["to_checkout"](g, c)), c)
    monkeypatch.setattr(payments, "refund", dies_once(ORIGINAL_PAYMENTS["refund"]))
    with pytest.raises(Exception, match="process killed"):
        await run(g, Command(resume={"action": "cancel_all"}), c)

    assert (await env["sweep"]())["resumed"] == 1
    state = (await env["fresh"]().aget_state(c)).values
    assert state["status"] == "refunded"
    _, pays = await ledger(env["pool"], state["booking_key"])
    assert pays[0]["refunded_minor"] == pays[0]["amount_minor"]  # refunded exactly the amount captured, not twice
    p = await gw.fetch_payment(env["pool"], (await payments.payment_for(env["pool"], state["booking_key"]))["payment_id"])
    assert p["amount_refunded"] == p["amount"]


async def test_gives_up_after_three_attempts(env, monkeypatch):
    async def always_down(*a, **kw):
        raise RuntimeError("process killed")
    monkeypatch.setattr(sandbox, "confirm", always_down)
    g, c = env["fresh"](), env["c"]
    with pytest.raises(Exception, match="process killed"):
        await run(g, Command(resume=await env["to_checkout"](g, c)), c)
    outcomes = [await env["sweep"]() for _ in range(4)]
    assert [o["failed"] for o in outcomes] == [1, 1, 0, 0] and [o["gave_up"] for o in outcomes] == [0, 0, 1, 0]
    _, pays = await ledger(env["pool"], (await env["fresh"]().aget_state(c)).values["booking_key"])
    assert pays[0]["sweep_attempts"] == sweeper.MAX_ATTEMPTS and pays[0]["sweep_done"] is False  # left for a human
