"""Recovery sweeper (P4.8): resume threads the process lost after money moved.

Every minute, a bounded batch of CAPTURED payments older than 2 minutes whose thread hasn't finished is checked:
- the thread's next step is payment (paid, not booked), book (died mid-booking) or compensate (died mid-refund)
  → resume it with `ainvoke(None)`. Every step is idempotent (booking/refund keys), and the payment node sees
  CAPTURED and goes straight to booking, so a resume never charges or books twice.
- the thread is waiting for the user (approval, partial-failure question, …) → left alone, except a partial-failure
  question unanswered for ANSWER_TIMEOUT_S: then the trip is cancelled and refunded (ARCHITECTURE §10.2).
- the thread has finished → marked done and never checked again.
At most 3 resumes per payment, then it's logged for a human. Rows are claimed with SKIP LOCKED, so several API
replicas can run the sweeper without resuming the same thread twice.
"""

import asyncio
import logging

from langgraph.types import Command

from tripmate.orchestrator import retention
from tripmate.shared import metrics

log = logging.getLogger("tripmate.sweeper")

EVERY_S = 60
STALE_S = 120
BATCH = 20
MAX_ATTEMPTS = 3
ANSWER_TIMEOUT_S = 15 * 60  # partial-failure question left unanswered this long -> cancel everything, refund
RESUMABLE = {"payment", "book", "swap", "compensate"}

CLAIM = """
UPDATE payments SET sweep_checked_at = now()
 WHERE id IN (SELECT id FROM payments
               WHERE status = 'CAPTURED' AND thread_id IS NOT NULL AND NOT sweep_done
                 AND sweep_attempts < %(max)s AND updated_at < now() - make_interval(secs => %(stale)s)
                 AND created_at > now() - interval '2 days'
                 AND (sweep_checked_at IS NULL OR sweep_checked_at < now() - make_interval(secs => %(every)s))
               ORDER BY sweep_checked_at NULLS FIRST, updated_at
               LIMIT %(batch)s FOR UPDATE SKIP LOCKED)
RETURNING id, thread_id, user_id, sweep_attempts, extract(epoch FROM now() - updated_at) AS idle_s"""


async def _mark(pool, pid: int, sql: str) -> None:
    async with pool.connection() as conn:
        await conn.execute(f"UPDATE payments SET {sql} WHERE id = %s", (pid,))


async def sweep_once(pool, graph, stale_s: int = STALE_S, every_s: int = EVERY_S,
                     answer_timeout_s: int = ANSWER_TIMEOUT_S) -> dict[str, int]:
    """One bounded pass. Returns counts per outcome (resumed / waiting / done / gave_up / failed / timed_out)."""
    async with pool.connection() as conn:
        rows = await (await conn.execute(CLAIM, {"max": MAX_ATTEMPTS, "stale": stale_s, "every": every_s,
                                                 "batch": BATCH})).fetchall()
    counts = dict.fromkeys(("resumed", "waiting", "done", "gave_up", "failed", "timed_out"), 0)
    for row in rows:  # dict rows (pool row factory)
        pid, thread_id, user_id, attempts = row["id"], row["thread_id"], row["user_id"], row["sweep_attempts"]
        cfg = {"configurable": {"thread_id": thread_id, "user_id": user_id}, "recursion_limit": 25}
        snap = await graph.aget_state(cfg)
        names = {t.name for t in snap.tasks}
        waiting_on_user = {t.name for t in snap.tasks if t.interrupts} - {"payment"}  # payment: already CAPTURED
        if not snap.next:
            await _mark(pool, pid, "sweep_done = true")
            counts["done"] += 1
            continue
        if waiting_on_user == {"partial_failure"} and row["idle_s"] >= answer_timeout_s:
            try:
                await graph.ainvoke(Command(resume={"action": "cancel_all", "timed_out": True}), cfg)
            except Exception:
                log.exception("sweeper: timeout cancel failed for thread %s", thread_id)
                counts["failed"] += 1
                continue
            log.warning("sweeper: partial-failure question unanswered, cancelled thread %s", thread_id)
            counts["timed_out"] += 1
            continue
        if waiting_on_user or not names <= RESUMABLE:
            counts["waiting"] += 1
            continue
        await _mark(pool, pid, "sweep_attempts = sweep_attempts + 1")
        try:
            await graph.ainvoke(None, cfg)
        except Exception:  # one bad thread or pass must not stop the sweeper
            log.exception("sweeper: resume failed for thread %s (attempt %d)", thread_id, attempts + 1)
            if attempts + 1 >= MAX_ATTEMPTS:
                log.error("sweeper: giving up on thread %s after %d attempts; needs a human", thread_id, MAX_ATTEMPTS)
                counts["gave_up"] += 1
            else:
                counts["failed"] += 1
            continue
        if not (await graph.aget_state(cfg)).next:
            await _mark(pool, pid, "sweep_done = true")
        log.warning("sweeper: resumed thread %s after a lost run", thread_id)
        counts["resumed"] += 1
    for outcome, n in counts.items():
        if n:
            await metrics.inc("sweeper_total", n, outcome=outcome)
    return counts


async def run_forever(pool, graph) -> None:
    while True:
        try:
            await sweep_once(pool, graph)
        except Exception:  # one bad thread or pass must not stop the sweeper
            log.exception("sweeper pass failed")
        await retention.maybe_retain(pool, graph.checkpointer)  # hourly, one worker; never raises
        await asyncio.sleep(EVERY_S)
