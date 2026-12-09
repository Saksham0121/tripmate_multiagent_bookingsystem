"""The hot payment queries can use an index instead of reading the whole table (they grow with every booking)."""

import pytest

from tripmate.orchestrator.sweeper import CLAIM

pytestmark = pytest.mark.db

QUERIES = {
    "payments_booking_key_idx": ("SELECT * FROM payments WHERE booking_key = 'k'", {}),
    "payments_user_idx": ("SELECT * FROM payments WHERE user_id = 'u' ORDER BY created_at DESC LIMIT 50", {}),
    "refunds_payment_idx": ("SELECT * FROM refunds r JOIN payments p ON p.payment_id = r.payment_id WHERE p.user_id = 'u'",
                            {}),
    "payments_sweep_idx": (CLAIM, {"max": 3, "stale": 60, "every": 30, "batch": 10}),
}


@pytest.mark.parametrize("index", QUERIES)
async def test_hot_payment_queries_use_their_index(pool, index):
    sql, params = QUERIES[index]
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SET LOCAL enable_seqscan = off")  # tiny test tables: ask "can it use an index?"
        plan = "\n".join(r["QUERY PLAN"] for r in await (await conn.execute("EXPLAIN " + sql, params)).fetchall())
    assert index in plan, plan
