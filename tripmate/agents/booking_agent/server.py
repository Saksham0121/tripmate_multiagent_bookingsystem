"""Booking Agent as an A2A service: the only holder of booking and payment powers (RULES.md #13, #19).

The user is always the verified token's `sub`, never a field in the payload, so one user can't act on another's
bookings even with a forged request body.
"""

from datetime import date

from tripmate.agents.booking_agent import ledger, payments, sandbox
from tripmate.orchestrator.nodes.common import offer_of
from tripmate.shared.a2a_server import Skill, SkillContext, make_agent_app
from tripmate.shared.schemas import FlightOffer, Money

NAME = "booking-agent"


def _user(ctx: SkillContext) -> str:
    if not ctx.user_id:
        raise PermissionError("booking skills need a user (token sub)")
    return ctx.user_id


def _money(d) -> Money | None:
    return Money.model_validate(d) if d else None


def app(pool, url: str):
    async def book_item(inp, ctx):
        ref = await sandbox.confirm(pool, offer_of(inp["offer"]), _user(ctx), inp["key"], _money(inp.get("amount")),
                                    payment_keys=inp.get("payment_keys"))
        return {"booking_ref": ref}

    async def cancel_booking(inp, ctx):
        view = await sandbox.cancel(pool, _user(ctx), inp["booking_ref"], Money.model_validate(inp["refund"]), inp["key"])
        return {"booking": view.model_dump(mode="json") if view else None}

    async def change_booking(inp, ctx):
        view = await sandbox.change(pool, _user(ctx), inp["booking_ref"], FlightOffer.model_validate(inp["offer"]),
                                    inp["key"], _money(inp.get("amount")), payment_keys=inp.get("payment_keys"))
        return {"booking": view.model_dump(mode="json")}

    async def get_booking(inp, ctx):
        view = await sandbox.get_booking(pool, _user(ctx), inp["booking_ref"])
        return {"booking": view.model_dump(mode="json") if view else None}

    async def list_bookings(inp, ctx):
        return {"bookings": [b.model_dump(mode="json") for b in await sandbox.list_bookings(pool, _user(ctx))]}

    async def payment_for(inp, ctx):
        row = await payments.payment_for(pool, inp["booking_key"])
        return {"payment": {k: row[k] for k in ("order_id", "payment_id", "status")} if row else None}

    async def create_order(inp, ctx):
        return await payments.create_order(pool, Money.model_validate(inp["amount"]), inp["booking_key"], _user(ctx),
                                           inp.get("thread_id"))

    async def confirm_payment(inp, ctx):
        pid = await payments.confirm_payment(pool, inp["order_id"], Money.model_validate(inp["amount"]), inp["result"])
        return {"payment_id": pid}

    async def refund(inp, ctx):
        return {"refund_id": await payments.refund(pool, inp["booking_key"], Money.model_validate(inp["amount"]),
                                                   inp["key"])}

    async def refund_from(inp, ctx):
        return {"refund_ids": await payments.refund_from(pool, inp["booking_keys"], Money.model_validate(inp["amount"]),
                                                         inp["key"])}
    async def spend_summary(inp, ctx):
        day = (lambda k: date.fromisoformat(inp[k]) if inp.get(k) else None)
        return await ledger.spend_summary(pool, _user(ctx), day("since"), day("until"), inp.get("kind"),
                                          inp.get("city"))

    async def payment_history(inp, ctx):
        return await ledger.payment_history(pool, _user(ctx), inp.get("booking_ref"))
    return make_agent_app(NAME, "Payments, bookings, changes, cancellations and refunds (demo: sandbox provider).", url, [
        Skill("book_item", "Confirm one approved offer (idempotent per key).", "bookings.create", book_item),
        Skill("cancel_booking", "Cancel a booking (idempotent).", "bookings.cancel", cancel_booking),
        Skill("change_booking", "Replace a confirmed flight with a new one.", "bookings.create", change_booking),
        Skill("get_booking", "One of the user's bookings.", "bookings.read", get_booking),
        Skill("list_bookings", "The user's bookings, newest first.", "bookings.read", list_bookings),
        # the user's own money, read-only: same scope as reading their bookings (MCP may hold it)
        Skill("spend_summary", "What the user paid and got back, by kind, city and month.", "bookings.read",
              spend_summary),
        Skill("payment_history", "The user's payments and refunds, optionally for one booking.", "bookings.read",
              payment_history),
        Skill("payment_for", "Payment ledger row for an approval.", "payments.read", payment_for),
        Skill("create_order", "Payment order for an approval (one per booking key).", "payments.create", create_order),
        Skill("confirm_payment", "Verify a checkout result (signature + gateway fetch).", "payments.create",
              confirm_payment),
        Skill("refund", "Refund part of an approval's payment (idempotent per key).", "payments.refund", refund),
        Skill("refund_from", "Refund across the payments that paid for a booking.", "payments.refund", refund_from),
    ])
