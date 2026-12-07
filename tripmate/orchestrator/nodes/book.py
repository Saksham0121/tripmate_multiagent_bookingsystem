"""Booking saga: book items in order (flights first), ask before undoing anything, compensate idempotently.

book -> (all booked) END
     (a network error or timeout is retried with the same idempotency key, so a retry can never book twice)
     -> (an item failed) partial_failure: nothing booked yet -> refund all, no question
                         else interrupt: book_alternative (the next ranked option that costs no more than what was
                         paid for the failed item, offered once per item) | keep_booked | cancel_all
                         (dismiss = keep_booked; no answer within the sweeper's timeout = cancel_all)
     -> swap: refund the price difference, then book again with the replacement under its own key
     -> compensate: cancels + refunds, each with its own idempotency key, safe to re-run after a crash.
"""

import asyncio
import logging

import httpx
from langgraph.graph import END
from langgraph.types import Command, interrupt

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.price_agent.pricing import ZERO, offer_price
from tripmate.orchestrator.nodes import intake
from tripmate.orchestrator.nodes.common import (
    done,
    forget_stay,
    item_label,
    offer_line,
    offer_of,
    receipt,
    receipt_item,
    request_of,
)
from tripmate.orchestrator.nodes.manage import apply_change
from tripmate.orchestrator.state import TripState
from tripmate.shared import metrics
from tripmate.shared.config import get_settings
from tripmate.shared.embeddings import EmbeddingError
from tripmate.shared.schemas import HotelItem, HotelOffer, Money

log = logging.getLogger(__name__)
BOOK_ATTEMPTS = 3       # transient errors only (network, timeouts); a provider rejection is never retried
RETRY_BACKOFF_S = 0.5   # doubles each attempt


def booking_order(state: TripState) -> list[str]:
    ids = [i.item_id for i in request_of(state).items]
    return [i for i in ids if i.startswith("leg")] + [i for i in ids if not i.startswith("leg")]


def _amount(state: TripState, item_id: str) -> Money:
    return offer_price(offer_of(state["selected"][item_id]), request_of(state).passengers)


def _sum(amounts: list[Money]) -> Money:
    total = ZERO
    for m in amounts:
        total = total + m
    return total


async def _remember_stay(agents, state: TripState, user_id: str, item_id: str, ref: str) -> None:
    """Trip summary for "like my X trip" later (Preference Agent). Best effort: never fails a booking."""
    item = next(i for i in request_of(state).items if i.item_id == item_id)
    offer = offer_of(state["selected"][item_id])
    if not isinstance(item, HotelItem) or not isinstance(offer, HotelOffer):
        return
    try:
        await agents.call("save_hotel_stay", {"booking_ref": ref, "offer": offer.model_dump(mode="json"),
                                              "near": item.near}, user_id=user_id)
    except EmbeddingError:
        log.warning("stay %s not remembered (embeddings unavailable)", ref)


def _key(state: TripState, item_id: str) -> str:
    """Per-item idempotency key; a replacement gets its own, since the failed one is recorded as FAILED."""
    return f"{state['booking_key']}:{item_id}" + (":alt" if item_id in (state.get("swapped") or {}) else "")


async def _with_address(agents, offer: dict, user_id: str) -> dict:
    """The booked hotel's short address, saved in the booking snapshot. Best effort: never blocks a booking."""
    if not get_settings().hotel_address_lookup or "flight_numbers" in offer or offer.get("address"):
        return offer
    try:
        address = (await agents.call("hotel_address", {"offer": offer}, user_id=user_id))["address"]
    except Exception as e:  # noqa: BLE001 - an address is nice to have; the booking must go ahead without it
        log.warning("hotel address lookup failed: %s", type(e).__name__)
        return offer
    return {**offer, "address": address} if address else offer


async def _book_item(agents, state: TripState, item_id: str, user_id: str) -> str:
    payload = {"offer": state["selected"][item_id], "key": _key(state, item_id),
               "amount": _amount(state, item_id).model_dump(), "payment_keys": [state["booking_key"]]}
    for attempt in range(BOOK_ATTEMPTS):
        try:
            return (await agents.call("book_item", payload, user_id=user_id))["booking_ref"]
        except httpx.TransportError as e:  # same key: the booking agent returns the first result, never a second booking
            if attempt + 1 == BOOK_ATTEMPTS:
                raise  # still unknown: the sweeper resumes this step later with the same key
            log.warning("book_item %s: %s, retrying", item_id, type(e).__name__)
            await asyncio.sleep(RETRY_BACKOFF_S * 2 ** attempt)
    raise AssertionError("unreachable")


def _alternative(state: TripState, item_id: str) -> dict | None:
    """Next ranked option for a failed item that costs no more than what was paid for it (no new charge)."""
    if item_id in (state.get("swapped") or {}):
        return None  # one replacement per item: bounded (RULES.md #25)
    paid, pax = _amount(state, item_id), request_of(state).passengers
    failed_id = state["selected"][item_id]["offer_id"]
    for o in (state.get("ranked") or {}).get(item_id, []):
        if o["offer_id"] != failed_id and offer_price(offer_of(o), pax).amount_minor <= paid.amount_minor:
            return o
    return None


def user_of(config) -> str:
    return config["configurable"].get("user_id", "demo-user")


def make_book(agents, remember: bool = True):
    async def book(state: TripState, config) -> dict | Command:
        if request_of(state).request_type == "modify_booking":
            return await apply_change(agents, state, config)
        user_id = user_of(config)
        refs = dict(state.get("booking_refs") or {})
        state = {**state, "selected": dict(state["selected"])}  # local copy: addresses are added below
        for item_id in booking_order(state):
            if item_id in refs:
                continue  # already booked before a crash/resume
            state["selected"][item_id] = await _with_address(agents, state["selected"][item_id], user_id)
            try:
                refs[item_id] = await _book_item(agents, state, item_id, user_id)
            except sandbox.ProviderError as e:
                return Command(goto="partial_failure",
                               update={"booking_refs": refs, "selected": state["selected"], "failed_item": {"item_id": item_id, "reason": str(e)}})
            if remember:
                await _remember_stay(agents, state, user_id, item_id, refs[item_id])
        lines = [f"- **{refs[i]}** · {offer_line(offer_of(state['selected'][i]))}" for i in booking_order(state)]
        text = "Booked:\n\n" + "\n".join(lines)
        for item_id, swap in (state.get("swapped") or {}).items():
            refund = Money.model_validate(swap["refund"])
            text += "\n\nYour first choice couldn't be booked, so the option above was booked instead"
            text += f"; {refund.display()} has been refunded for the difference." if refund.amount_minor else "."
        order = booking_order(state)
        text += receipt("booked", [receipt_item(refs[i], "CONFIRMED", state["selected"][i], _amount(state, i)) for i in order],
                        total_paid=_sum([_amount(state, i) for i in order]).model_dump(),
                        passengers=request_of(state).passengers,
                        payment_id=(state.get("payment") or {}).get("payment_id"))
        update = {**done(state, text, "booked"), "booking_refs": refs, "selected": state["selected"]}
        nxt = intake.after_done({**state, **update})  # multi-intent: next sub-request, if any
        return Command(goto=END if nxt == "end" else nxt, update=update)
    return book


async def partial_failure(state: TripState) -> Command:
    refs = state.get("booking_refs") or {}
    if not refs:  # nothing booked: nothing to undo, just return the money
        return Command(goto="compensate", update={"compensation": "cancel_all"})
    items = {i.item_id: i for i in request_of(state).items}
    unbooked = [i for i in booking_order(state) if i not in refs]
    failed = state["failed_item"]
    alt = _alternative(state, failed["item_id"])
    message = "Part of your trip couldn't be booked. Keep what's booked, or cancel everything?"
    alternative = None
    if alt:
        price = offer_price(offer_of(alt), request_of(state).passengers)
        name = alt.get("name") or offer_line(offer_of(alt))
        alternative = {"offer": alt, "name": name, "line": offer_line(offer_of(alt)), "price": price.model_dump(),
                       "refund": (_amount(state, failed["item_id"]) - price).model_dump()}
        message = (f"{item_label(items[failed['item_id']])} couldn't be booked. Book {name} at {price.display()} "
                   f"instead, keep only what's booked, or cancel everything?")
    decision = interrupt({
        "type": "partial_failure", "mode": "demo", "alternative": alternative,
        "booked": [{"item_id": i, "label": item_label(items[i]), "booking_ref": refs[i],
                    "offer": state["selected"][i]} for i in booking_order(state) if i in refs],
        "failed": {"item_id": failed["item_id"], "label": item_label(items[failed["item_id"]]),
                   "reason": failed["reason"]},
        "unbooked": unbooked,
        "refund_if_keep": _sum([_amount(state, i) for i in unbooked]).model_dump(),
        "refund_if_cancel_all": _sum([_amount(state, i) for i in booking_order(state)]).model_dump(),
        "message": message,
    })
    decision = decision if isinstance(decision, dict) else {}
    if decision.get("action") == "book_alternative" and alternative:
        return Command(goto="swap", update={"failed_item": {**failed, "alternative": alt}})
    # Dismissing the question must never undo bookings (ask before undo); only an explicit answer or the timeout does.
    action = "cancel_all" if decision.get("action") == "cancel_all" else "keep_booked"
    timed_out = action == "cancel_all" and decision.get("timed_out") is True
    return Command(goto="compensate", update={"compensation": action, "failed_item": {**failed, "timed_out": timed_out}})


def make_swap(agents):
    async def swap(state: TripState, config) -> dict:
        """Replace the failed item with the offered alternative: refund the difference first, then `book` again."""
        item_id, alt = state["failed_item"]["item_id"], state["failed_item"]["alternative"]
        diff = _amount(state, item_id) - offer_price(offer_of(alt), request_of(state).passengers)
        if diff.amount_minor > 0:  # idempotent by key: safe if the sweeper re-runs this step
            await agents.call("refund", {"booking_key": state["booking_key"], "amount": diff.model_dump(),
                                         "key": f"{state['booking_key']}:refund:{item_id}:diff"}, user_id=user_of(config))
        return {"selected": {**state["selected"], item_id: alt},
                "swapped": {**(state.get("swapped") or {}), item_id: {"offer_id": alt["offer_id"],
                                                                      "refund": diff.model_dump()}},
                "compensations_done": [*(state.get("compensations_done") or []), f"refunded {item_id} difference"]}
    return swap


def make_compensate(agents):
    async def compensate(state: TripState, config) -> dict:
        user_id = user_of(config)
        key, refs = state["booking_key"], dict(state.get("booking_refs") or {})
        cancel_all = state.get("compensation") == "cancel_all"
        await metrics.inc("compensations_total", action=state.get("compensation") or "none")
        done_steps = list(state.get("compensations_done") or [])
        if cancel_all:
            for item_id, ref in refs.items():
                # The provider failure is ours, so the traveller gets the full price back (no fare-rule fee).
                await agents.call("cancel_booking", {"booking_ref": ref, "refund": _amount(state, item_id).model_dump(),
                                                     "key": f"{key}:cancel:{item_id}"}, user_id=user_id)
                await forget_stay(agents, ref, user_id)
                done_steps.append(f"cancelled {ref}")
        to_refund = booking_order(state) if cancel_all else [i for i in booking_order(state) if i not in refs]
        for item_id in to_refund:
            await agents.call("refund", {"booking_key": key, "amount": _amount(state, item_id).model_dump(),
                                         "key": f"{key}:refund:{item_id}"}, user_id=user_id)
            done_steps.append(f"refunded {item_id}")
        refunded = _sum([_amount(state, i) for i in to_refund])
        items = {i.item_id: i for i in request_of(state).items}
        failed = item_label(items[state["failed_item"]["item_id"]])
        failed_id = state["failed_item"]["item_id"]
        reason = f"{failed} couldn't be booked ({state['failed_item']['reason']})."

        def items(booked_status: str) -> list[dict]:
            return [receipt_item(refs.get(i), booked_status if i in refs else ("FAILED" if i == failed_id else "NOT_BOOKED"),
                                 state["selected"][i], _amount(state, i)) for i in booking_order(state)]
        if cancel_all:
            text = (f"I couldn't book the {failed[:1].lower()}{failed[1:]}, so nothing is booked now. "
                    f"{refunded.display()} has been refunded.")
            if state["failed_item"].get("timed_out"):
                text = "I didn't hear back about the booking that failed, so I cancelled the trip. " + text
            text += receipt("refunded", items("CANCELLED"), refund=refunded.model_dump(), reason=reason,
                            timed_out=bool(state["failed_item"].get("timed_out")))
            return {**done(state, text, "refunded"), "booking_refs": {}, "compensations_done": done_steps}
        kept = "\n".join(f"- **{refs[i]}** · {offer_line(offer_of(state['selected'][i]))}" for i in refs)
        text = (f"Kept your booking:\n\n{kept}\n\nI couldn't book {failed}; "
                f"{refunded.display()} has been refunded for it.")
        text += receipt("partially_booked", items("CONFIRMED"), refund=refunded.model_dump(), reason=reason)
        return {**done(state, text, "partially_booked"), "compensations_done": done_steps}
    return compensate
