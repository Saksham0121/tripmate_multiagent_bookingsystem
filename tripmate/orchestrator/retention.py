"""Checkpoint retention: LangGraph keeps every checkpoint of every thread forever, and each new one stores the grown
message list again, so the checkpoint tables grow with the square of a chat's length and never shrink.

Once an hour (one API worker, chosen by a Redis lock), in bounded batches:
- threads idle for PRUNE_IDLE_S keep only their latest checkpoint (what aget_state and a resume read; LangGraph's
  `keep_latest` also keeps its pending writes, e.g. an approval waiting for the user, and is safe next to a run);
- threads idle for DELETE_IDLE_S are deleted, unless a captured payment still waits on them (the sweeper's work).
Nothing reads older checkpoints: there is no time travel or replay in TripMate.
"""

import logging

from tripmate.shared import metrics, redis_client

log = logging.getLogger("tripmate.retention")

EVERY_S = 3600
PRUNE_IDLE_S = 3600               # an hour after its last step a thread is quiet enough to compact
DELETE_IDLE_S = 30 * 24 * 3600    # a month: past every trip's approval, payment and recovery window
BATCH = 200

IDLE = """
SELECT thread_id FROM checkpoints WHERE checkpoint_ns = ''
 GROUP BY thread_id
HAVING max((checkpoint->>'ts')::timestamptz) < now() - make_interval(secs => %(idle)s) {extra}
 LIMIT %(batch)s"""
OLD = "AND count(*) > 1"  # something to prune
NO_OPEN_PAYMENT = """AND thread_id NOT IN (SELECT thread_id FROM payments WHERE thread_id IS NOT NULL
                                            AND status = 'CAPTURED' AND NOT sweep_done)"""


async def _threads(pool, idle_s: int, extra: str) -> list[str]:
    async with pool.connection() as conn:
        rows = await (await conn.execute(IDLE.format(extra=extra), {"idle": idle_s, "batch": BATCH})).fetchall()
    return [r["thread_id"] for r in rows]


async def retain_once(pool, checkpointer, prune_idle_s: int = PRUNE_IDLE_S,
                      delete_idle_s: int = DELETE_IDLE_S) -> dict[str, int]:
    """One bounded pass; returns how many threads were deleted and pruned."""
    old = await _threads(pool, delete_idle_s, NO_OPEN_PAYMENT)
    if old:
        await checkpointer.aprune(old, strategy="delete")
    busy = await _threads(pool, prune_idle_s, OLD)
    if busy:
        await checkpointer.aprune(busy, strategy="keep_latest")
    counts = {"deleted": len(old), "pruned": len(busy)}
    for outcome, n in counts.items():
        if n:
            await metrics.inc("checkpoint_threads_total", n, outcome=outcome)
    return counts


async def maybe_retain(pool, checkpointer) -> dict[str, int] | None:
    """Runs a pass if no worker ran one in the last EVERY_S (Redis lock); called from the sweeper's loop."""
    try:
        mine = await redis_client.get().set(redis_client.key("lock", "retention"), "1", nx=True, ex=EVERY_S)
    except Exception:  # noqa: BLE001 - Redis down: skip, retention can wait an hour
        return None
    if not mine:
        return None
    try:
        return await retain_once(pool, checkpointer)
    except Exception:
        log.exception("checkpoint retention pass failed")
        return None
