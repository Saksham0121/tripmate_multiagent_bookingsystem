"""Checkpoint retention and message trimming (2026-12-11): checkpoints and chat history stop growing forever."""

import operator
import uuid
from typing import Annotated, TypedDict

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from tripmate.orchestrator import retention
from tripmate.orchestrator.nodes.common import MAX_MESSAGES, done


def test_done_drops_the_oldest_messages_and_keeps_turn_start_right():
    msgs = [HumanMessage(f"m{i}", id=f"id{i}") for i in range(MAX_MESSAGES + 4)]
    out = done({"messages": msgs}, "bye", "done")
    after = add_messages(msgs, out["messages"])
    assert len(after) == MAX_MESSAGES and after[0].content == "m5" and after[-1].content == "bye"
    assert out["turn_start"] == len(after)  # the next user message starts the next request


def test_done_keeps_short_chats_whole():
    msgs = [HumanMessage("hi", id="a")]
    out = done({"messages": msgs}, "hello", "done")
    assert [type(m) for m in out["messages"]] == [AIMessage] and out["turn_start"] == 2


class S(TypedDict):
    n: Annotated[int, operator.add]


@pytest.fixture
async def saver(pool):
    s = AsyncPostgresSaver(pool)
    await s.setup()
    return s


async def _thread(pool, graph, steps: int, age_s: int = 0) -> str:
    tid = f"ret-{uuid.uuid4()}"
    for _ in range(steps):
        await graph.ainvoke({"n": 1}, {"configurable": {"thread_id": tid}})
    if age_s:  # make the thread look idle: every checkpoint's timestamp moved back
        async with pool.connection() as conn:
            await conn.execute("""UPDATE checkpoints SET checkpoint = jsonb_set(checkpoint, '{ts}',
                                  to_jsonb((now() - make_interval(secs => %s))::text)) WHERE thread_id = %s""",
                               (age_s, tid))
    return tid


async def _rows(pool, tid: str) -> int:
    async with pool.connection() as conn:
        return (await (await conn.execute("SELECT count(*) AS n FROM checkpoints WHERE thread_id = %s",
                                          (tid,))).fetchone())["n"]


@pytest.mark.db
async def test_retention_prunes_idle_threads_and_deletes_abandoned_ones(pool, saver, monkeypatch):
    only_ours = " AND thread_id LIKE 'ret-%%'"  # the shared test database holds other tests' threads too
    monkeypatch.setattr(retention, "OLD", retention.OLD + only_ours)
    monkeypatch.setattr(retention, "NO_OPEN_PAYMENT", retention.NO_OPEN_PAYMENT + only_ours)
    g = StateGraph(S)
    g.add_node("step", lambda s: {"n": 1})
    g.add_edge(START, "step")
    g.add_edge("step", END)
    graph = g.compile(checkpointer=saver)
    day = 24 * 3600
    active = await _thread(pool, graph, 3)
    idle = await _thread(pool, graph, 3, age_s=2 * 3600)
    abandoned = await _thread(pool, graph, 3, age_s=40 * day)
    paid = await _thread(pool, graph, 3, age_s=40 * day)
    async with pool.connection() as conn:  # a captured payment the sweeper hasn't finished: never deleted
        await conn.execute("""INSERT INTO payments (order_id, receipt, booking_key, user_id, provider, amount_minor,
                                                    currency, status, thread_id)
                              VALUES (%s, %s, 'k', 'u', 'sandbox', 100, 'INR', 'CAPTURED', %s)""",
                           (f"order-{paid}", f"r-{paid}"[:40], paid))
    before = {t: await _rows(pool, t) for t in (active, idle, paid)}
    idle_state = (await graph.aget_state({"configurable": {"thread_id": idle}})).values
    assert all(n >= 3 for n in before.values())

    for _ in range(10):  # bounded batches (earlier runs may have left ret- threads too)
        counts = await retention.retain_once(pool, saver)
        if not counts["deleted"] and not counts["pruned"]:
            break

    assert await _rows(pool, active) == before[active]                  # recent: untouched
    assert await _rows(pool, idle) == 1                                 # idle: latest checkpoint only
    assert (await graph.aget_state({"configurable": {"thread_id": idle}})).values == idle_state  # same state
    assert await _rows(pool, abandoned) == 0                            # a month idle: gone
    assert await _rows(pool, paid) == 1                                 # money pending: pruned, never deleted
