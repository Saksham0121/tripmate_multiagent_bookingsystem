"""Read-only money views of one user's own ledger: what they spent (and got back), and their payment history.

Every query is fixed SQL filtered by the verified user (RULES.md #18); callers choose only dates, kind and a booking ref.
Totals come from the payments ledger (exact). The per-kind / city / month breakdown uses each booking's price and
refund; what's left over (change fees, fare differences) is reported as `adjustments`, so the parts add up.
"""

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from psycopg_pool import AsyncConnectionPool

from tripmate.agents.booking_agent import sandbox
from tripmate.orchestrator.nodes.manage import city_of
from tripmate.shared.schemas import BookingView, Money

MAX_PAYMENTS = 50
IST = ZoneInfo("Asia/Kolkata")  # dates the user names are Indian dates
COUNTED = ("CONFIRMED", "CANCELLED")  # a CHANGED flight was replaced: its money lives on in the new booking


def _bounds(since: date | None, until: date | None) -> tuple[datetime, datetime]:
    """[since 00:00, until+1 00:00) in India time; open ends are unbounded."""
    start = datetime.combine(since, time(), IST) if since else datetime.min.replace(tzinfo=UTC)
    end = datetime.combine(until + timedelta(days=1), time(), IST) if until else datetime.max.replace(tzinfo=UTC)
    return start, end


def _in(b: BookingView, start: datetime, end: datetime) -> bool:
    return start <= b.created_at < end


def _part() -> dict:
    return {"bookings": 0, "paid_minor": 0, "refunded_minor": 0}


def _money(part: dict) -> dict:
    return {"bookings": part["bookings"], "paid": Money(amount_minor=part["paid_minor"]).display(),
            "refunded": Money(amount_minor=part["refunded_minor"]).display(),
            "net": Money(amount_minor=part["paid_minor"] - part["refunded_minor"]).display()}


async def spend_summary(pool: AsyncConnectionPool, user_id: str, since: date | None = None, until: date | None = None,
                        kind: str | None = None, city: str | None = None) -> dict:
    start, end = _bounds(since, until)
    # shortcut: list_bookings returns the newest 100; sum in SQL if a demo user ever has more
    rows = [b for b in await sandbox.list_bookings(pool, user_id)
            if b.status in COUNTED and _in(b, start, end) and (not kind or b.kind == kind)
            and (not city or (city_of(b) or "").lower() == city.lower())]
    by_kind, by_city, by_month, total = defaultdict(_part), defaultdict(_part), defaultdict(_part), _part()
    for b in rows:
        refunded = b.refund.amount_minor if b.refund else 0
        for part in (by_kind[b.kind], by_city[city_of(b) or "Other"], by_month[f"{b.created_at.astimezone(IST):%Y-%m}"], total):
            part["bookings"] += 1
            part["paid_minor"] += b.price.amount_minor
            part["refunded_minor"] += refunded
    out = {"bookings": _money(total), "by_kind": {k: _money(v) for k, v in by_kind.items()},
           "by_city": {k: _money(v) for k, v in by_city.items()},
           "by_month": {k: _money(v) for k, v in sorted(by_month.items())}}
    if kind or city:  # one payment can cover a flight and a hotel, so the ledger can't be split by kind or city
        return out
    async with pool.connection() as conn:
        led = await (await conn.execute(
            """SELECT count(*) AS n, coalesce(sum(amount_minor), 0)::bigint AS paid,
                      coalesce(sum(refunded_minor), 0)::bigint AS back
               FROM payments WHERE user_id = %s AND status = 'CAPTURED' AND created_at >= %s AND created_at < %s""",
            (user_id, start, end))).fetchone()
    adjust = (led["paid"] - led["back"]) - (total["paid_minor"] - total["refunded_minor"])
    out["ledger"] = {"payments": led["n"], "paid": Money(amount_minor=led["paid"]).display(),
                     "refunded": Money(amount_minor=led["back"]).display(),
                     "net": Money(amount_minor=led["paid"] - led["back"]).display(),
                     "adjustments": Money(amount_minor=adjust).display()}
    return out


async def payment_history(pool: AsyncConnectionPool, user_id: str, booking_ref: str | None = None) -> dict:
    """The user's payments, newest first, each with the bookings it paid for and the refunds sent back from it."""
    bookings = await sandbox.list_bookings(pool, user_id)
    keys = None
    if booking_ref:
        b = next((b for b in bookings if b.booking_ref == booking_ref.upper()), None)
        if b is None:
            return {"payments": [], "found": False}
        keys = b.payment_keys
    async with pool.connection() as conn:
        pays = await (await conn.execute(
            """SELECT order_id, payment_id, booking_key, provider, amount_minor, currency, status, refunded_minor,
                      created_at
               FROM payments WHERE user_id = %s AND (%s::text[] IS NULL OR booking_key = ANY(%s::text[]))
               ORDER BY created_at DESC, id DESC LIMIT %s""", (user_id, keys, keys, MAX_PAYMENTS))).fetchall()
        refunds = await (await conn.execute(
            """SELECT r.refund_id, r.payment_id, r.amount_minor, r.created_at
               FROM refunds r JOIN payments p ON p.payment_id = r.payment_id
               WHERE p.user_id = %s ORDER BY r.created_at""", (user_id,))).fetchall()
    by_payment = defaultdict(list)
    for r in refunds:
        by_payment[r["payment_id"]].append({"refund_id": r["refund_id"], "at": r["created_at"],
                                            "amount": Money(amount_minor=r["amount_minor"]).display()})
    paid_for = defaultdict(list)
    for b in bookings:
        for k in b.payment_keys:
            paid_for[k].append({"booking_ref": b.booking_ref, "kind": b.kind, "title": b.title, "status": b.status})
    return {"found": True, "payments": [{
        "order_id": p["order_id"], "payment_id": p["payment_id"], "status": p["status"], "provider": p["provider"],
        "at": p["created_at"], "amount": Money(amount_minor=p["amount_minor"], currency=p["currency"]).display(),
        "refunded": Money(amount_minor=p["refunded_minor"], currency=p["currency"]).display(),
        "bookings": paid_for[p["booking_key"]], "refunds": by_payment[p["payment_id"]] if p["payment_id"] else [],
    } for p in pays]}
