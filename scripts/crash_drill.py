"""P4.8 crash drills: kill a real process at a named point, restart, recover, then prove the ledger is clean.

Each drill runs a booking in a child process that dies with os._exit(137) (no cleanup, no checkpoint write,
exactly like `kill -9`) at the drill point. A second process plays the restarted service: the sweeper (or the
event consumer) recovers, and ledger queries check for duplicates. Providers are fixtures (no SerpApi/LLM use);
Postgres, Redis, A2A, the payment simulator and checkpoints are real. Uses the test database and its own Redis
prefix and event stream, so a running dev stack is never touched.

    uv run python scripts/crash_drill.py --runs 2      # all 4 drills, twice; writes docs/test-results/crash-drills.json
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DEV_URL = os.environ.get("DATABASE_URL") or "postgresql://tripmate:tripmate@localhost:55432/tripmate"
os.environ.update({
    "DATABASE_URL": DEV_URL.rsplit("/", 1)[0] + "/tripmate_test", "LANGFUSE_PUBLIC_KEY": "", "RESEND_API_KEY": "",
    "AGENT_CARD_URLS": "", "RUN_SWEEPER": "false", "RUN_EVENT_WORKER": "false", "REDIS_PREFIX": "drill:",
    "INTERNAL_API_TOKEN": "drill-internal-token-0123456789abcdef", "PROVIDER_MODE": "real",
    "AGENT_JWT_SECRET": "drill-agent-jwt-secret-0123456789abcdef",
})
DRILLS = {
    "after_capture": "payment captured, process killed before booking",
    "between_flight_and_hotel": "flight confirmed, process killed before the hotel",
    "mid_compensation": "user chose cancel-all, process killed after the first refund",
    "notification_unacked": "email sent, consumer killed before marking it sent / acking",
}
STREAM = "drill.trip.events"
SENT_LOG = ROOT / ".drill-sent.jsonl"  # emails "sent" by the fake provider, across processes
RESULTS = ROOT / "docs/test-results/crash-drills.json"


def die():
    sys.stdout.flush()
    os._exit(137)


def offline(events_too=False):
    """Fixture providers (same fakes as the test suite), so drills spend no SerpApi/LLM quota."""
    from tests.conftest import bag_of_words_vector
    from tests.test_graph import FLIGHT_FIXTURES, HOTEL_FIXTURE, PACKAGE
    from tripmate.agents.flight_agent import serpapi
    from tripmate.agents.hotel_agent import serpapi_hotels
    from tripmate.agents.notification_agent import notifier
    from tripmate.agents.policy_agent import policy
    from tripmate.orchestrator import events, router
    from tripmate.shared import embeddings, geo

    async def route(text, today):
        return PACKAGE.model_copy(deep=True)

    async def flights(item):
        raw = json.loads(FLIGHT_FIXTURES[(f"{item.origin}_{item.destination}", str(item.depart_date))].read_text())
        return serpapi.parse_flights(raw, item)

    async def hotels(item):
        return serpapi_hotels.parse_hotels(HOTEL_FIXTURE, item, geo.resolve_near(item.near))

    async def embed(texts):
        return [bag_of_words_vector(t) for t in texts]

    async def extract(doc, secs):
        return policy.ExtractedRules(
            allowed_airlines_iata=["6E", "AI"], allowed_airlines_section="2.1", max_cabin="economy",
            max_cabin_section="2.2", hotel_cap_metro_inr=6000, hotel_cap_other_inr=4000, hotel_cap_section="3.2",
            min_advance_days=3, min_advance_section="2.3")

    async def email_of(pool, user_id):
        return "traveller@drill.test"

    async def send(to, subject, body, key):
        with SENT_LOG.open("a") as f:
            f.write(json.dumps({"key": key}) + "\n")
    router.route, serpapi.search_flights, serpapi_hotels.search_hotels = route, flights, hotels
    embeddings._call, policy._extract, events.STREAM = embed, extract, STREAM
    notifier._email_of, notifier.send_email = email_of, send


async def _graph(pool):
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from tripmate.orchestrator.graph import build_graph
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    return build_graph(saver, pool)


def kill_after(module, name, when=lambda *a, **kw: True):
    original = getattr(module, name)

    async def wrapped(*a, **kw):
        result = await original(*a, **kw)
        if when(*a, **kw):
            die()
        return result
    setattr(module, name, wrapped)


async def child(drill: str, thread: str, user: str) -> None:
    """Drive one booking to the drill point; the process dies there."""
    from langchain_core.messages import HumanMessage
    from langgraph.types import Command

    from tripmate.agents.booking_agent import payments, sandbox
    from tripmate.agents.booking_agent import sandbox_pay as gw
    from tripmate.orchestrator import events
    from tripmate.shared import redis_client
    from tripmate.shared.db import open_pool
    offline()
    pool = await open_pool()
    g, c = await _graph(pool), {"configurable": {"thread_id": thread, "user_id": user}, "recursion_limit": 25}
    card = (await g.ainvoke({"messages": [HumanMessage("book")]}, c))["__interrupt__"][0].value
    picks = {i["item_id"]: i["options"][0]["offer_id"] for i in card["items"]}
    pay = (await g.ainvoke(Command(resume={"action": "approve", "selections": picks}), c))["__interrupt__"][0].value
    checkout = await gw.checkout(pool, pay["order_id"], "upi", "success")
    if drill == "after_capture":
        kill_after(payments, "confirm_payment")
    elif drill == "between_flight_and_hotel":
        kill_after(sandbox, "confirm", lambda pool_, offer, *a, **kw: hasattr(offer, "flight_numbers"))
    elif drill == "mid_compensation":
        sandbox.FAIL_NEXT.add("hotel")
        out = await g.ainvoke(Command(resume=checkout), c)
        assert out["__interrupt__"][0].value["type"] == "partial_failure"
        kill_after(payments, "refund")
        await g.ainvoke(Command(resume={"action": "cancel_all"}), c)
        raise SystemExit("drill point never reached")
    out = await g.ainvoke(Command(resume=checkout), c)
    if drill == "notification_unacked":
        assert out["status"] == "booked"
        r = redis_client.get()
        events.STREAM = f"{STREAM}.{thread}"  # this drill's events only
        async with pool.connection() as conn:  # other users' unpublished test events stay out of this stream
            await conn.execute("UPDATE outbox SET published_at=now() WHERE published_at IS NULL AND user_id<>%s", (user,))
        await events.ensure_group(r)
        await events.relay_outbox(pool, r)
        from tripmate.agents.notification_agent import notifier
        kill_after(notifier, "send_email")
        await events.consume_once(pool, r, "drill-consumer-1")
    raise SystemExit("drill point never reached")


async def recover(drill: str, thread: str, user: str) -> dict:
    """The restarted process: recover, then return the ledger facts for this thread."""
    from tripmate.orchestrator import events, sweeper
    from tripmate.shared import redis_client
    from tripmate.shared.db import open_pool
    offline()
    pool = await open_pool()
    g = await _graph(pool)
    if drill == "notification_unacked":
        r = redis_client.get()
        events.STREAM = f"{STREAM}.{thread}"
        while await events.consume_once(pool, r, "drill-consumer-2", min_idle_ms=0):
            pass
        swept = {}
    else:
        swept = await sweeper.sweep_once(pool, g, stale_s=0, every_s=0)
    state = (await g.aget_state({"configurable": {"thread_id": thread}})).values
    key = state["booking_key"]
    async with pool.connection() as conn:
        q = lambda sql, *a: conn.execute(sql, a)
        bookings = await (await q("SELECT idempotency_key, status, booking_ref FROM bookings WHERE idempotency_key LIKE %s",
                                  f"{key}%")).fetchall()
        pays = await (await q("SELECT payment_id, amount_minor, refunded_minor FROM payments WHERE booking_key=%s",
                              key)).fetchall()
        refunds = await (await q("SELECT idempotency_key, amount_minor FROM refunds WHERE payment_id = ANY(%s)",
                                 [p["payment_id"] for p in pays])).fetchall()
        notes = await (await q("""SELECT event_id, count(*) n, bool_and(emailed_at IS NOT NULL) emailed FROM notifications
                                  WHERE user_id=%s GROUP BY event_id""", user)).fetchall()
    sent = [json.loads(line)["key"] for line in SENT_LOG.read_text().splitlines()] if SENT_LOG.exists() else []
    note_ids = {str(n["event_id"]) for n in notes}
    return {
        "status": state.get("status"), "sweeper": swept,
        "bookings": len(bookings), "confirmed": sum(b["status"] == "CONFIRMED" for b in bookings),
        "payment_orders": len(pays), "captured_minor": sum(p["amount_minor"] for p in pays),
        "refunded_minor": sum(p["refunded_minor"] for p in pays), "refund_rows": len(refunds),
        "refund_rows_minor": sum(r["amount_minor"] for r in refunds),
        "notifications": len(notes), "notification_rows_per_event": max((n["n"] for n in notes), default=0),
        "all_emailed": all(n["emailed"] for n in notes),
        "email_api_calls": sum(k in note_ids for k in sent), "distinct_email_keys": len(set(sent) & note_ids),
    }


EXPECT = {
    "after_capture": lambda f: f["status"] == "booked" and f["confirmed"] == 2 and f["refunded_minor"] == 0,
    "between_flight_and_hotel": lambda f: f["status"] == "booked" and f["confirmed"] == 2 and f["refunded_minor"] == 0,
    "mid_compensation": lambda f: f["status"] == "refunded" and f["confirmed"] == 0
                                  and f["refunded_minor"] == f["captured_minor"],
    "notification_unacked": lambda f: f["notifications"] >= 1 and f["notification_rows_per_event"] == 1
                                      and f["all_emailed"] and f["distinct_email_keys"] == f["notifications"]
                                      # the email in flight at the kill is re-sent once, with the same Idempotency-Key
                                      and f["email_api_calls"] == f["notifications"] + 1,
}


def ledger_clean(f: dict) -> bool:
    """Zero duplicates whatever the drill: one order, refunds never above the charge, refund rows add up."""
    return (f["payment_orders"] == 1 and f["bookings"] <= 2 and f["refunded_minor"] <= f["captured_minor"]
            and f["refund_rows_minor"] == f["refunded_minor"])


def run_drill(drill: str) -> dict:
    thread, user = f"drill-{uuid.uuid4()}", f"drill-user-{uuid.uuid4().hex[:8]}"
    me = [sys.executable, __file__]
    t0 = time.perf_counter()
    died = subprocess.run([*me, "child", drill, thread, user], cwd=ROOT, capture_output=True, text=True, check=False)
    rec = subprocess.run([*me, "recover", drill, thread, user], cwd=ROOT, capture_output=True, text=True, check=False)
    if rec.returncode:
        return {"drill": drill, "passed": False, "error": rec.stderr[-2000:], "child_exit": died.returncode}
    facts = json.loads(rec.stdout.strip().splitlines()[-1])
    ok = died.returncode == 137 and ledger_clean(facts) and EXPECT[drill](facts)
    return {"drill": drill, "what": DRILLS[drill], "child_exit": died.returncode, "passed": ok,
            "seconds": round(time.perf_counter() - t0, 1), **facts,
            **({} if died.returncode == 137 else {"child_error": died.stderr[-2000:]})}


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in ("child", "recover"):
        mode, drill, thread, user = sys.argv[1:5]
        if mode == "child":
            asyncio.run(child(drill, thread, user))
        else:
            print(json.dumps(asyncio.run(recover(drill, thread, user)), default=str))
        return
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--drill", choices=list(DRILLS))
    args = ap.parse_args()
    SENT_LOG.unlink(missing_ok=True)
    runs = []
    for n in range(1, args.runs + 1):
        for drill in [args.drill] if args.drill else DRILLS:
            r = {"run": n, **run_drill(drill)}
            runs.append(r)
            print(f"run {n} {drill:26} {'PASS' if r['passed'] else 'FAIL'}  "
                  f"exit={r['child_exit']} status={r.get('status')} bookings={r.get('confirmed')} "
                  f"orders={r.get('payment_orders')} refunded={r.get('refunded_minor')}/{r.get('captured_minor')}"
                  + (f" emails={r['email_api_calls']} keys={r['distinct_email_keys']}" if drill.startswith("notif") else ""))
    SENT_LOG.unlink(missing_ok=True)
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                   "all_passed": all(r["passed"] for r in runs), "runs": runs}, indent=2))
    print(f"{sum(r['passed'] for r in runs)}/{len(runs)} passed -> {RESULTS.relative_to(ROOT)}")
    sys.exit(0 if all(r["passed"] for r in runs) else 1)


if __name__ == "__main__":
    main()
