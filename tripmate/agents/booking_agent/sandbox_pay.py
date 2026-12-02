"""Simulated payment gateway (demo mode only): a stand-in for Razorpay's servers.

Same shape as Razorpay Standard Checkout: the merchant creates an order (unique receipt), the customer pays in the
gateway's checkout, the gateway returns payment_id + order_id + HMAC-SHA256(order_id|payment_id, key_secret),
payments auto-capture, refunds take an idempotency key, and events are delivered as signed webhooks.
No card or UPI details are ever collected; the demo checkout only chooses a method and an outcome.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time

import httpx
from psycopg_pool import AsyncConnectionPool

from tripmate.shared.config import get_settings
from tripmate.shared.schemas import Money

log = logging.getLogger(__name__)


class GatewayError(RuntimeError):
    pass


def _id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(7)}"


def sign(order_id: str, payment_id: str) -> str:
    key = get_settings().sandbox_pay_key_secret.encode()
    return hmac.new(key, f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()


def _payment(row: dict) -> dict:
    return {"id": row["payment_id"], "order_id": row["order_id"], "amount": row["amount_minor"],
            "currency": row["currency"], "status": row["status"], "method": row["method"],
            "amount_refunded": row["refunded_minor"]}


async def create_order(pool: AsyncConnectionPool, amount: Money, receipt: str) -> dict:
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO gw_orders (order_id, receipt, amount_minor, currency, status) VALUES (%s, %s, %s, %s,
               'created') ON CONFLICT (receipt) DO NOTHING""",
            (_id("order"), receipt, amount.amount_minor, amount.currency))
        row = await (await conn.execute("SELECT * FROM gw_orders WHERE receipt=%s", (receipt,))).fetchone()
    return {"id": row["order_id"], "amount": row["amount_minor"], "currency": row["currency"],
            "receipt": row["receipt"], "status": row["status"]}


async def checkout(pool: AsyncConnectionPool, order_id: str, method: str, outcome: str) -> dict:
    """What the customer does in the gateway's checkout. Success is idempotent per order (double click)."""
    async with pool.connection() as conn, conn.transaction():
        order = await (await conn.execute("SELECT * FROM gw_orders WHERE order_id=%s FOR UPDATE",
                                          (order_id,))).fetchone()
        if order is None:
            raise GatewayError("unknown order")
        paid = await (await conn.execute(
            "SELECT payment_id FROM gw_payments WHERE order_id=%s AND status IN ('captured','refunded')",
            (order_id,))).fetchone()
        if paid:
            return {"payment_id": paid["payment_id"], "order_id": order_id,
                    "signature": sign(order_id, paid["payment_id"])}
        status = "captured" if outcome == "success" else "failed"  # auto-capture, like Razorpay's default
        pid = _id("pay")
        await conn.execute(
            """INSERT INTO gw_payments (payment_id, order_id, amount_minor, currency, method, status)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (pid, order_id, order["amount_minor"], order["currency"], method, status))
        if status == "captured":
            await conn.execute("UPDATE gw_orders SET status='paid' WHERE order_id=%s", (order_id,))
    if status == "failed":
        return {"payment_id": pid, "order_id": order_id,
                "error": {"reason": "payment_failed", "description": "Payment declined by the (simulated) bank"}}
    return {"payment_id": pid, "order_id": order_id, "signature": sign(order_id, pid)}


async def fetch_payment(pool: AsyncConnectionPool, payment_id: str) -> dict:
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT * FROM gw_payments WHERE payment_id=%s", (payment_id,))).fetchone()
    if row is None:
        raise GatewayError("unknown payment")
    return _payment(row)


async def refund(pool: AsyncConnectionPool, payment_id: str, amount: Money, idempotency_key: str) -> dict:
    async with pool.connection() as conn, conn.transaction():
        done = await (await conn.execute("SELECT * FROM gw_refunds WHERE idempotency_key=%s",
                                         (idempotency_key,))).fetchone()
        if done:
            return {"id": done["refund_id"], "payment_id": payment_id, "amount": done["amount_minor"]}
        p = await (await conn.execute("SELECT * FROM gw_payments WHERE payment_id=%s FOR UPDATE",
                                      (payment_id,))).fetchone()
        if p is None or p["status"] not in ("captured", "refunded"):
            raise GatewayError("payment is not refundable")
        if amount.amount_minor <= 0 or p["refunded_minor"] + amount.amount_minor > p["amount_minor"]:
            raise GatewayError("refund exceeds the captured amount")
        rid = _id("rfnd")
        await conn.execute(
            "INSERT INTO gw_refunds (refund_id, payment_id, amount_minor, idempotency_key) VALUES (%s, %s, %s, %s)",
            (rid, payment_id, amount.amount_minor, idempotency_key))
        await conn.execute(
            """UPDATE gw_payments SET refunded_minor = refunded_minor + %s,
               status = CASE WHEN refunded_minor + %s >= amount_minor THEN 'refunded' ELSE status END
               WHERE payment_id=%s""", (amount.amount_minor, amount.amount_minor, payment_id))
    return {"id": rid, "payment_id": payment_id, "amount": amount.amount_minor}


def build_webhook(event: str, payload: dict) -> tuple[bytes, str, str]:
    """Signed webhook body, like Razorpay's X-Razorpay-Signature = HMAC-SHA256(raw_body, webhook_secret)."""
    event_id = _id("evt")
    body = json.dumps({"event": event, "payload": payload, "created_at": int(time.time())}).encode()
    sig = hmac.new(get_settings().payment_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    return body, sig, event_id


async def _deliver(event: str, payload: dict) -> None:
    body, sig, event_id = build_webhook(event, payload)
    url = f"{get_settings().tripmate_public_api_url}/webhooks/payments"
    for attempt in range(3):  # gateways retry webhooks; the receiver dedupes by event id
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.post(url, content=body, headers={
                    "content-type": "application/json", "x-webhook-signature": sig, "x-webhook-event-id": event_id})
            if r.status_code < 500:
                return
        except httpx.HTTPError as e:
            log.warning("webhook delivery failed: %s", e)
        await asyncio.sleep(2 ** attempt)


def emit_webhook(event: str, payload: dict) -> None:
    """Fire-and-forget delivery, like a real gateway (never blocks checkout)."""
    task = asyncio.get_running_loop().create_task(_deliver(event, payload))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


_pending: set[asyncio.Task] = set()
