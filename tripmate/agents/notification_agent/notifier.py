"""Notification Agent: booking events -> in-app notification + [DEMO] email via Resend. No LLM (templates).

Idempotent per event_id: one notification row; the email is sent with `Idempotency-Key: event_id` and marked
`emailed_at`, so a redelivered event neither duplicates the notification nor re-sends a sent email.
"""

import logging

import httpx
from psycopg_pool import AsyncConnectionPool

from tripmate.shared import metrics, resilience
from tripmate.shared.config import get_settings
from tripmate.shared.schemas import Money

RESEND_URL = "https://api.resend.com/emails"
# shortcut: Resend's test sender only delivers to the Resend account owner; use our domain once it is verified
FROM = "TripMate <onboarding@resend.dev>"
log = logging.getLogger(__name__)


class EmailError(RuntimeError):
    pass


def render(event: dict) -> tuple[str, str]:
    """(title, body) for an event. Provider text in the payload is shown as plain text only."""
    p, kind = event["payload"], event["type"]
    if kind == "booking_confirmed":
        item = p.get("item", {})
        what = (f"{item.get('airline', '')} {', '.join(item.get('flight_numbers', []))}".strip()
                if p.get("kind") == "flight" else item.get("name", "Hotel"))
        amount = Money(amount_minor=p["amount_minor"], currency=p.get("currency", "INR")).display()
        return (f"Booking confirmed: {p['booking_ref']}",
                f"{what} is booked (DEMO, no real ticket). Paid {amount}. Reference {p['booking_ref']}.")
    if kind == "booking_cancelled":
        refund = Money(amount_minor=p.get("refund_minor") or 0).display()
        return (f"Booking cancelled: {p['booking_ref']}",
                f"{p['booking_ref']} is cancelled (DEMO). Refund: {refund}.")
    return kind.replace("_", " ").capitalize(), "Update on your TripMate trip (DEMO)."


async def send_email(to: str, subject: str, text: str, idempotency_key: str) -> None:
    key = get_settings().resend_api_key
    if not key:
        log.info("RESEND_API_KEY not set; email skipped")
        return
    try:
        async with resilience.breaker("resend").guard(), \
                metrics.timed("provider_latency_ms", errors="notifications_failed_total", provider="resend"), \
                httpx.AsyncClient(timeout=10) as client:
            res = await client.post(RESEND_URL, json={"from": FROM, "to": [to], "subject": subject, "text": text},
                                    headers={"Authorization": f"Bearer {key}", "Idempotency-Key": idempotency_key})
    except resilience.BreakerOpen as e:
        raise EmailError("Resend circuit open") from e  # transient: the event is redelivered later
    if res.status_code >= 400:
        await metrics.inc("notifications_failed_total", provider="resend")
    if res.status_code >= 500 or res.status_code == 429:
        raise EmailError(f"Resend {res.status_code}")  # transient: redelivered later
    if res.status_code >= 400:  # e.g. test sender to a non-owner address: retrying won't help
        log.warning("Resend refused email (%s)", res.status_code)  # body can contain addresses (RULES.md #20)
    else:
        log.info("email accepted by Resend (id %s)", res.json().get("id"))


async def _email_of(pool: AsyncConnectionPool, user_id: str) -> str | None:
    async with pool.connection() as conn:
        row = await (await conn.execute('SELECT email FROM "user" WHERE id=%s', (user_id,))).fetchone()
    return row and row["email"]


async def handle_event(pool: AsyncConnectionPool, event: dict) -> None:
    title, body = render(event)
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO notifications (event_id, user_id, title, body) VALUES (%s, %s, %s, %s)
               ON CONFLICT (event_id) DO NOTHING""", (event["event_id"], event["user_id"], title, body))
        row = await (await conn.execute("SELECT emailed_at FROM notifications WHERE event_id=%s",
                                        (event["event_id"],))).fetchone()
    if row["emailed_at"]:
        return
    to = await _email_of(pool, event["user_id"])
    if to:
        await send_email(to, f"[DEMO] {title}", body, event["event_id"])  # raises -> not acked -> retried
    async with pool.connection() as conn:
        await conn.execute("UPDATE notifications SET emailed_at=now() WHERE event_id=%s", (event["event_id"],))


async def list_notifications(pool: AsyncConnectionPool, user_id: str) -> dict:
    async with pool.connection() as conn:
        items = await (await conn.execute(
            """SELECT id, title, body, read_at, created_at FROM notifications WHERE user_id=%s
               ORDER BY created_at DESC, id DESC LIMIT 20""", (user_id,))).fetchall()
        unread = await (await conn.execute(
            "SELECT count(*) n FROM notifications WHERE user_id=%s AND read_at IS NULL", (user_id,))).fetchone()
    return {"items": items, "unread": unread["n"]}


async def mark_read(pool: AsyncConnectionPool, user_id: str) -> None:
    async with pool.connection() as conn:
        await conn.execute("UPDATE notifications SET read_at=now() WHERE user_id=%s AND read_at IS NULL",
                           (user_id,))
