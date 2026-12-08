"""TripMate Sandbox Provider: simulated airline/hotel booking for demo mode. Nothing real is booked.

Idempotency (RULES.md #9): the ledger row is written PENDING before "calling the provider"; a repeated key returns
the existing result. Every state change writes its outbox event in the same transaction, so a booking is never
recorded without its notification (and vice versa).
"""

import secrets
import string
import uuid

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from tripmate.agents.price_agent.pricing import offer_price
from tripmate.shared import metrics, scenarios
from tripmate.shared.config import get_settings
from tripmate.shared.schemas import BookingView, FlightOffer, HotelOffer, Money
from tripmate.shared.tracing import inject_trace_headers

ALPHABET = string.ascii_uppercase + string.digits
FAIL_NEXT: set[str] = set()  # kinds whose next confirm fails (tests now; demo scenario switches in P4.4)
PRICE_JUMP = Money.from_rupees(680)
COLUMNS = "booking_ref, kind, status, item, price_minor, currency, refund_minor, created_at, payment_keys"


class ProviderError(RuntimeError):
    pass


class BookingNotFound(LookupError):
    pass


def _ref() -> str:
    return "DEMO-" + "".join(secrets.choice(ALPHABET) for _ in range(6))


def _view(row: dict) -> BookingView:
    item, kind = row["item"], row["kind"]
    if kind == "flight":
        route = f" {item['origin']}→{item['destination']}" if item.get("origin") else ""
        title = f"{item['airline']} {', '.join(item['flight_numbers'])}{route}"
        starts_on = item["departs_at"][:10]
    else:
        title, starts_on = item["name"], item["check_in"]
    refund = row["refund_minor"]
    return BookingView(
        booking_ref=row["booking_ref"], kind=kind, status=row["status"], title=title, starts_on=starts_on,
        price=Money(amount_minor=row["price_minor"], currency=row["currency"]),
        refund=Money(amount_minor=refund, currency=row["currency"]) if refund is not None else None,
        item=item, created_at=row["created_at"], payment_keys=row["payment_keys"], partial=row.get("partial", False),
    )


async def _outbox(conn: AsyncConnection, event_type: str, key: str, user_id: str, payload: dict) -> None:
    event_id = uuid.uuid5(uuid.NAMESPACE_URL, f"tripmate:{event_type}:{key}")  # same key -> same event
    trace_ctx: dict = {}
    inject_trace_headers(trace_ctx)  # the notification later joins this request's trace
    payload = {**payload, "trace": trace_ctx}
    await conn.execute(
        """INSERT INTO outbox (event_id, type, user_id, payload) VALUES (%s, %s, %s, %s)
           ON CONFLICT (event_id) DO NOTHING""",
        (event_id, event_type, user_id, Jsonb(payload)),
    )


async def reprice(offer: FlightOffer | HotelOffer) -> Money:
    # Sandbox prices don't move unless the demo switch `price_jump` is armed for this user (P4.4).
    price = offer_price(offer)
    if await scenarios.take(scenarios.acting_user.get(), "price_jump"):
        return price + PRICE_JUMP
    return price


async def confirm(pool: AsyncConnectionPool, offer: FlightOffer | HotelOffer, user_id: str, idempotency_key: str,
                  amount: Money | None = None, changed_from: str | None = None,
                  payment_keys: list[str] | None = None) -> str:
    """`amount` = what the traveller pays for this item (flights: fare x passengers); defaults to one fare."""
    kind, price = ("flight" if isinstance(offer, FlightOffer) else "hotel"), amount or offer_price(offer)
    async with pool.connection() as conn, conn.transaction():
        await conn.execute(
            """INSERT INTO bookings (idempotency_key, user_id, mode, status, provider, kind, item, price_minor,
                                     currency, changed_from, payment_keys)
               VALUES (%s, %s, %s, 'PENDING', 'sandbox', %s, %s, %s, %s, %s, %s)
               ON CONFLICT (idempotency_key) DO NOTHING""",
            (idempotency_key, user_id, get_settings().tripmate_mode, kind, Jsonb(offer.model_dump(mode="json")),
             price.amount_minor, price.currency, changed_from, payment_keys or []),
        )
        # Lock the row: concurrent callers with the same key wait here, then read the first caller's result.
        row = await (await conn.execute(
            "SELECT booking_ref, status FROM bookings WHERE idempotency_key=%s FOR UPDATE", (idempotency_key,)
        )).fetchone()
        transitioned = row["status"] == "PENDING"
        if transitioned:
            if kind in FAIL_NEXT or (kind == "hotel" and await scenarios.take(user_id, "hotel_fail")):
                FAIL_NEXT.discard(kind)
                await conn.execute("UPDATE bookings SET status='FAILED', updated_at=now() WHERE idempotency_key=%s",
                                   (idempotency_key,))
                row = {"status": "FAILED"}
            else:
                ref = _ref()
                await conn.execute(
                    """UPDATE bookings SET status='CONFIRMED', booking_ref=%s, updated_at=now()
                       WHERE idempotency_key=%s""", (ref, idempotency_key))
                await _outbox(conn, "booking_confirmed", idempotency_key, user_id,
                              {"booking_ref": ref, "kind": kind, "amount_minor": price.amount_minor,
                               "currency": price.currency, "item": offer.model_dump(mode="json")})
                row = {"booking_ref": ref, "status": "CONFIRMED"}
    if transitioned:  # count each booking once, not every idempotent repeat
        await metrics.inc("bookings_total", kind=kind, status=row["status"])
    if row["status"] == "FAILED":
        raise ProviderError(f"{kind} provider rejected the booking")
    if row["status"] != "CONFIRMED":
        raise ProviderError(f"booking is {row['status']}")
    return row["booking_ref"]


async def get_booking(pool: AsyncConnectionPool, user_id: str, booking_ref: str) -> BookingView | None:
    async with pool.connection() as conn:
        row = await (await conn.execute(
            f"SELECT {COLUMNS} FROM bookings WHERE booking_ref=%s AND user_id=%s", (booking_ref, user_id)
        )).fetchone()
    return _view(row) if row else None


async def list_bookings(pool: AsyncConnectionPool, user_id: str) -> list[BookingView]:
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            # partial = the trip was kept partly booked: an item paid with this one failed, no alternative was booked
            # for it (`{key}:{item}:alt`), and this item wasn't refunded by a cancel-all (`{key}:refund:{item}`).
            # Key formats come from orchestrator/nodes/book.py.
            f"""SELECT {COLUMNS},
                       EXISTS (SELECT 1 FROM bookings f WHERE f.user_id=b.user_id AND f.status='FAILED'
                                 AND f.payment_keys && b.payment_keys
                                 AND NOT EXISTS (SELECT 1 FROM bookings a WHERE a.status <> 'FAILED'
                                                   AND a.idempotency_key = f.idempotency_key || ':alt'))
                       AND NOT EXISTS (SELECT 1 FROM refunds r WHERE r.idempotency_key =
                             split_part(b.idempotency_key, ':', 1) || ':refund:' || split_part(b.idempotency_key, ':', 2))
                       AS partial
                FROM bookings b WHERE user_id=%s AND booking_ref IS NOT NULL
                ORDER BY created_at DESC, id DESC LIMIT 100""", (user_id,)
        )).fetchall()
    return [_view(r) for r in rows]


async def cancel(pool: AsyncConnectionPool, user_id: str, booking_ref: str, refund: Money, key: str) -> BookingView:
    """Idempotent: cancelling an already-cancelled booking returns it unchanged."""
    async with pool.connection() as conn, conn.transaction():
        row = await (await conn.execute(
            f"""UPDATE bookings SET status='CANCELLED', refund_minor=%s, updated_at=now()
                WHERE booking_ref=%s AND user_id=%s AND status='CONFIRMED' RETURNING {COLUMNS}""",
            (refund.amount_minor, booking_ref, user_id),
        )).fetchone()
        if row:
            await _outbox(conn, "booking_cancelled", key, user_id,
                          {"booking_ref": booking_ref, "refund_minor": refund.amount_minor})
            return _view(row)
    view = await get_booking(pool, user_id, booking_ref)
    if view is None:
        raise BookingNotFound(booking_ref)
    if view.status != "CANCELLED":
        raise ProviderError(f"{booking_ref} is {view.status} and can't be cancelled")
    return view


async def change(pool: AsyncConnectionPool, user_id: str, booking_ref: str, new_offer: FlightOffer, key: str,
                 amount: Money | None = None, payment_keys: list[str] | None = None) -> BookingView:
    """Replace a confirmed flight with a new one: old -> CHANGED, new row CONFIRMED (linked by changed_from).
    Same key again (retry after a crash) returns the same new booking."""
    old = await get_booking(pool, user_id, booking_ref)
    if old is None or old.kind != "flight":
        raise BookingNotFound(booking_ref)
    async with pool.connection() as conn:
        retry = await (await conn.execute("SELECT 1 FROM bookings WHERE idempotency_key=%s", (key,))).fetchone()
    if old.status != "CONFIRMED" and not retry:
        raise ProviderError(f"{booking_ref} is {old.status} and can't be changed")
    new_ref = await confirm(pool, new_offer, user_id, key, amount, changed_from=booking_ref, payment_keys=payment_keys)
    async with pool.connection() as conn:
        await conn.execute(
            """UPDATE bookings SET status='CHANGED', updated_at=now()
               WHERE booking_ref=%s AND user_id=%s AND status='CONFIRMED'""", (booking_ref, user_id))
    return await get_booking(pool, user_id, new_ref)
