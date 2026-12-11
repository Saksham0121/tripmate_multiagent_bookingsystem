"""The hot payment queries can use an index instead of reading the whole table (they grow with every booking)."""

import asyncio

import psycopg
import pytest

from tripmate.orchestrator.sweeper import CLAIM
from tripmate.shared import db

QUERIES = {
    "payments_booking_key_idx": ("SELECT * FROM payments WHERE booking_key = 'k'", {}),
    "payments_user_idx": ("SELECT * FROM payments WHERE user_id = 'u' ORDER BY created_at DESC LIMIT 50", {}),
    "refunds_payment_idx": ("SELECT * FROM refunds r JOIN payments p ON p.payment_id = r.payment_id WHERE p.user_id = 'u'",
                            {}),
    "payments_sweep_idx": (CLAIM, {"max": 3, "stale": 60, "every": 30, "batch": 10}),
}


@pytest.mark.db
@pytest.mark.parametrize("index", QUERIES)
async def test_hot_payment_queries_use_their_index(pool, index):
    sql, params = QUERIES[index]
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SET LOCAL enable_seqscan = off")  # tiny test tables: ask "can it use an index?"
        plan = "\n".join(r["QUERY PLAN"] for r in await (await conn.execute("EXPLAIN " + sql, params)).fetchall())
    assert index in plan, plan


class FlakySetup:
    """Stands in for LangGraph's saver: the first `fail` setups lose the startup race."""

    def __init__(self, fail: int):
        self.fail, self.calls = fail, 0

    async def setup(self):
        self.calls += 1
        if self.calls <= self.fail:
            raise psycopg.errors.UniqueViolation("duplicate key value violates unique constraint")


@pytest.mark.parametrize("fail,ok", [(0, True), (2, True), (5, False)])
async def test_checkpoint_setup_retries_a_lost_startup_race(monkeypatch, fail, ok):
    real_sleep = asyncio.sleep
    monkeypatch.setattr(db.asyncio, "sleep", lambda s: real_sleep(0))
    cp = FlakySetup(fail)
    if ok:
        await db.setup_checkpointer(cp)
        assert cp.calls == fail + 1
    else:
        with pytest.raises(psycopg.errors.UniqueViolation):
            await db.setup_checkpointer(cp)
        assert cp.calls == 5


@pytest.mark.db
async def test_memory_recall_never_uses_an_approximate_index(pool):
    """An HNSW index filters AFTER picking its nearest rows of all users: with one busy user (40k memories) a recall
    of their 3 past stays returned 0 (2026-12-11). Recall must stay an exact search within the user's own rows."""
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE tablename = 'user_memory' AND indexdef ILIKE '%%hnsw%%'")).fetchall()
    assert rows == []
