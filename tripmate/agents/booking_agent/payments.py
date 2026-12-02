"""TripMate's side of payments (the merchant): orders, verification, refunds, webhooks.

Card/UPI data never reaches TripMate or the LLM (RULES.md #10): the gateway's checkout collects it and returns only
ids + a signature. Before anything is booked we verify the signature AND fetch the payment from the gateway to check
order, amount and status. Gateway today: the demo simulator; a Razorpay adapter can replace it (same contract).
"""

import hashlib
import hmac
import json
import time

from psycopg_pool import AsyncConnectionPool

from tripmate.agents.booking_agent import sandbox_pay
from tripmate.shared.config import get_settings
from tripmate.shared.schemas import Money


class PaymentError(RuntimeError):
    pass


class InvalidSignature(PaymentError):
    pass


def gateway():
    if get_settings().payment_provider != "sandbox":
        raise NotImplementedError("Only the demo gateway exists until Razorpay test keys are available")
    return sandbox_pay


def verify_payment_signature(order_id: str, payment_id: str, signature: str) -> bool:
    expected = hmac.new(get_settings().sandbox_pay_key_secret.encode(), f"{order_id}|{payment_id}".encode(),
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


async def payment_for(pool: AsyncConnectionPool, booking_key: str) -> dict | None:
    async with pool.connection() as conn:
        return await (await conn.execute("SELECT * FROM payments WHERE booking_key=%s", (booking_key,))).fetchone()


async def create_order(pool: AsyncConnectionPool, amount: Money, booking_key: str, user_id: str,
                       thread_id: str | None = None) -> dict:
    """One order per approval: the receipt is derived from the booking key, so retries reuse it."""
    receipt = booking_key[:40]  # Razorpay's receipt limit
    existing = await payment_for(pool, booking_key)
    if existing:
        return {"order_id": existing["order_id"], "amount": existing["amount_minor"],
                "currency": existing["currency"], "status": existing["status"]}
    order = await gateway().create_order(pool, amount, receipt)
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO payments (order_id, receipt, booking_key, user_id, provider, amount_minor, currency, status,
                                     thread_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'CREATED', %s) ON CONFLICT (receipt) DO NOTHING""",
            (order["id"], receipt, booking_key, user_id, get_settings().payment_provider, order["amount"],
             order["currency"], thread_id))
    return {"order_id": order["id"], "amount": order["amount"], "currency": order["currency"], "status": "CREATED"}


async def confirm_payment(pool: AsyncConnectionPool, order_id: str, expected: Money, result: dict) -> str:
    """Checkout result -> captured payment id, or PaymentError. Nothing here trusts the browser."""
    if result.get("error"):
        raise PaymentError(result["error"].get("description") or "Payment failed")
    payment_id = result.get("payment_id", "")
    if result.get("order_id") != order_id or not verify_payment_signature(order_id, payment_id,
                                                                          result.get("signature", "")):
        raise PaymentError("Payment could not be verified")
    p = await gateway().fetch_payment(pool, payment_id)
    if p["order_id"] != order_id or p["amount"] != expected.amount_minor or p["currency"] != expected.currency:
        raise PaymentError("Payment does not match this booking")
    if p["status"] != "captured":
        raise PaymentError(f"Payment is {p['status']}")
    async with pool.connection() as conn:
        await conn.execute(
            """UPDATE payments SET status='CAPTURED', payment_id=%s, updated_at=now()
               WHERE order_id=%s AND status <> 'CAPTURED'""", (payment_id, order_id))
    return payment_id


async def refund(pool: AsyncConnectionPool, booking_key: str, amount: Money, idempotency_key: str) -> str:
    """Refund part of an approval's payment. Same key -> same refund (RULES.md #9)."""
    async with pool.connection() as conn:
        done = await (await conn.execute("SELECT refund_id FROM refunds WHERE idempotency_key=%s",
                                         (idempotency_key,))).fetchone()
    if done:
        return done["refund_id"]
    pay = await payment_for(pool, booking_key)
    if pay is None or pay["status"] != "CAPTURED":
        raise PaymentError("Nothing was paid for this booking")
    r = await gateway().refund(pool, pay["payment_id"], amount, idempotency_key)
    async with pool.connection() as conn, conn.transaction():
        inserted = await (await conn.execute(
            """INSERT INTO refunds (idempotency_key, payment_id, refund_id, amount_minor) VALUES (%s, %s, %s, %s)
               ON CONFLICT (idempotency_key) DO NOTHING RETURNING refund_id""",
            (idempotency_key, pay["payment_id"], r["id"], amount.amount_minor))).fetchone()
        if inserted:
            await conn.execute("UPDATE payments SET refunded_minor = refunded_minor + %s, updated_at=now() "
                               "WHERE booking_key=%s", (amount.amount_minor, booking_key))
    return r["id"]


async def refund_from(pool: AsyncConnectionPool, booking_keys: list[str], amount: Money,
                      idempotency_key: str) -> list[str]:
    """Refund `amount` from the payments that paid for a booking, oldest first (a changed flight can have two).
    Safe to re-run: each part has its own key, and a part already refunded counts at its recorded amount."""
    left, ids = amount.amount_minor, []
    for booking_key in booking_keys:
        if left <= 0:
            break
        key = f"{idempotency_key}:{booking_key[:16]}"
        async with pool.connection() as conn:
            prior = await (await conn.execute("SELECT amount_minor FROM refunds WHERE idempotency_key=%s",
                                              (key,))).fetchone()
        pay = await payment_for(pool, booking_key)
        if prior:
            take = prior["amount_minor"]
        elif pay and pay["status"] == "CAPTURED":
            take = min(left, pay["amount_minor"] - pay["refunded_minor"])
        else:
            continue
        if take > 0:
            ids.append(await refund(pool, booking_key, Money(amount_minor=take, currency=amount.currency), key))
            left -= take
    if left > 0:
        raise PaymentError(f"Only part of the refund could be paid back ({left} paise left)")
    return ids


WEBHOOK_TOLERANCE_S = 300


def verify_webhook_signature(body: bytes, signature: str) -> bool:
    expected = hmac.new(get_settings().payment_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


async def handle_webhook(pool: AsyncConnectionPool, body: bytes, signature: str, event_id: str) -> str:
    """Verify before parsing; process each event id once (gateways deliver at least once)."""
    if not verify_webhook_signature(body, signature):
        raise InvalidSignature("bad webhook signature")
    event = json.loads(body)
    # The event-id header isn't signed, so a captured body could be replayed under a new id: only fresh events count.
    if not isinstance(event.get("created_at"), int) or abs(time.time() - event["created_at"]) > WEBHOOK_TOLERANCE_S:
        raise InvalidSignature("stale or undated webhook")
    async with pool.connection() as conn, conn.transaction():
        new = await (await conn.execute(
            "INSERT INTO webhook_events (event_id, type) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING event_id",
            (event_id, event["event"]))).fetchone()
        if not new:
            return "duplicate"
        if event["event"] == "payment.captured":
            # Backstop for a checkout whose browser callback never arrived.
            await conn.execute(
                """UPDATE payments SET status='CAPTURED', payment_id=%s, updated_at=now()
                   WHERE order_id=%s AND status='CREATED'""",
                (event["payload"]["payment_id"], event["payload"]["order_id"]))
    return "processed"
