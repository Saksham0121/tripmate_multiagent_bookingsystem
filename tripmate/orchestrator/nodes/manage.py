"""Manage existing bookings: status / list (no LLM), cancel with a refund quote, change a flight's date.

Every read is filtered by user (RULES.md #18). Code picks the target from the user's own bookings, and a booking
ref the client sends back must be one of the listed options (RULES.md #12). Money moves only after approval.

find_booking -> (several match) interrupt choose_booking
             -> cancel: cancel_booking (interrupt approve_cancel) -> sandbox.cancel + refund
                -> a cancelled flight's same-trip hotel: cancel_booking again for it (the user approves or keeps it)
             -> change (flight): search the new date -> rank -> approval card with a change quote per option
                -> reprice -> payment (only if something is due) -> book: apply_change
"""

import re
from datetime import date, datetime

from langchain_core.messages import AIMessage
from langgraph.graph import END
from langgraph.types import Command, interrupt

from tripmate.agents.booking_agent import payments, sandbox
from tripmate.agents.price_agent import pricing
from tripmate.orchestrator.nodes import intake
from tripmate.orchestrator.nodes.common import done, forget_stay, receipt, receipt_item, request_of
from tripmate.orchestrator.ranking import TIME_WINDOWS
from tripmate.shared import geo
from tripmate.shared.schemas import BookingView, FlightItem, FlightOffer, Money, TripRequest

# shortcut: "my Delhi hotel" = a hotel within 50 km of the city's airport; match on the hotel's city when stored
NEAR_KM = 50


def _user(config) -> str:
    return config["configurable"].get("user_id", "demo-user")


def city_of(b: BookingView) -> str | None:
    """Hotel: the known city within NEAR_KM of it. Flight: its destination city."""
    if b.kind == "flight":
        # older bookings have no destination in the snapshot: the title ends with the route, "… BOM→DEL"
        dest = b.item.get("destination") or next(iter(re.findall(r"→([A-Z]{3})\b", b.title)), None)
        return geo.IATA_CITY[dest].title() if dest in geo.IATA_CITY else dest
    lat, lon = b.item.get("lat"), b.item.get("lon")
    return geo.city_near((lat, lon), NEAR_KM) if lat is not None and lon is not None else None


def booking_line(b: BookingView) -> str:
    refund = f" · refunded {b.refund.display()}" if b.refund else ""
    city = city_of(b) if b.kind == "hotel" else None
    where = f" · in {city}" if city else ""
    return (f"- **{b.booking_ref}** · {b.kind} · {b.title}{where} · {b.starts_on:%a %d %b} · {b.price.display()} · "
            f"{b.status}{refund}")


# list_trips scopes; "all" = every booking made (a failed or unpaid attempt was never a booking)
SCOPES = {
    "all": lambda b, today: b.status in ("CONFIRMED", "CANCELLED", "CHANGED"),
    "upcoming": lambda b, today: b.status == "CONFIRMED" and b.starts_on >= today,
    "past": lambda b, today: b.status == "CONFIRMED" and b.starts_on < today,
    "cancelled": lambda b, today: b.status == "CANCELLED",
}
SCOPE_WORD = {"all": "", "upcoming": "upcoming confirmed ", "past": "past ", "cancelled": "cancelled "}


def wanted(b: BookingView, req: TripRequest, today: date) -> bool:
    """Bookings that fit what the user said: kind, scope (list_trips; "my hotel" = a confirmed one), place, date."""
    same_kind = [i for i in req.items if i.kind == b.kind]
    if (req.items and not same_kind) or req.trip_kind not in ("any", b.kind):
        return False
    in_scope = b.status == "CONFIRMED" if req.request_type == "booking_status" else SCOPES[req.trip_scope](b, today)
    return in_scope and (not same_kind or any(_item_matches(b, i, False) for i in same_kind))


def what_of(req: TripRequest) -> str:
    """"upcoming confirmed hotel bookings", "bookings"."""
    kinds = {i.kind for i in req.items} or ({req.trip_kind} - {"any"})
    kind = f"{kinds.pop()} " if len(kinds) == 1 else ""
    scope = SCOPE_WORD[req.trip_scope] if req.request_type == "list_trips" else "confirmed "
    return f"{scope}{kind}bookings"


def _answer(rows: list[BookingView], kinds: set[str], what: str = "hotel bookings") -> str:
    if len(rows) == 1 and rows[0].kind == "hotel" and what == "confirmed hotel bookings":  # "which city is my hotel"
        b = rows[0]
        where = f"is in **{city_of(b)}**" if city_of(b) else "has no known city"
        return f"Your hotel **{b.title}** {where} (check-in {b.starts_on:%a %d %b}, {b.booking_ref}).\n\n" + booking_line(b)
    if kinds == {"hotel"}:
        by_city: dict[str, list[BookingView]] = {}
        for b in rows:
            by_city.setdefault(city_of(b) or "Other", []).append(b)
        return f"Your {what} by city:\n\n" + "\n\n".join(
            f"**{c}**\n" + "\n".join(map(booking_line, bs)) for c, bs in by_city.items())
    return f"Your {what}:\n\n" + "\n".join(map(booking_line, rows))


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def headline(rows: list[BookingView], today: date) -> str:
    """One-line answer on top of the trips card: "Your hotel X is in Mumbai", "4 hotels in 3 cities · 3 upcoming"."""
    if len(rows) == 1:
        b, city = rows[0], city_of(rows[0])
        if b.kind == "hotel":
            return f"Your hotel {b.title} is in {city}" if city else f"Your hotel {b.title}"
        return f"Your flight {b.title}"
    kinds = {b.kind for b in rows}
    what = _plural(len(rows), kinds.pop()) if len(kinds) == 1 else _plural(len(rows), "booking")
    cities = {city_of(b) for b in rows} - {None}
    upcoming = sum(b.status == "CONFIRMED" and b.starts_on >= today for b in rows)
    where = "1 city" if len(cities) == 1 else f"{len(cities)} cities"
    return f"{what} in {where} · {upcoming} upcoming"


def trips_card(rows: list[BookingView], today: date) -> str:
    """The web chat draws this as a trips card grouped by city; built from the ledger only (no LLM text)."""
    items = [{**receipt_item(b.booking_ref, b.status, b.item, b.price), "kind": b.kind, "city": city_of(b),
              "title": b.title, "starts_on": b.starts_on, "upcoming": b.starts_on >= today,
              "refund": b.refund.model_dump() if b.refund else None,
              "passengers": passengers_of(b) if b.kind == "flight" else None} for b in rows]
    # active upcoming trips first (soonest first), then past, cancelled and changed ones (latest first)
    items.sort(key=lambda i: (not (active := i["status"] == "CONFIRMED" and i["upcoming"]),
                              i["starts_on"].toordinal() * (1 if active else -1)))
    return receipt("trips", items, headline=headline(rows, today))


async def _bookings(agents, config) -> list[BookingView]:
    out = await agents.call("list_bookings", user_id=_user(config))
    return [BookingView.model_validate(b) for b in out["bookings"]]


def make_trips(agents):
    async def trips(state, config) -> dict:
        ref = request_of(state).booking_ref
        if ref:
            got = (await agents.call("get_booking", {"booking_ref": ref.upper()}, user_id=_user(config)))["booking"]
            b = BookingView.model_validate(got) if got else None
            if b is None:
                return done(state, f"I couldn't find booking {ref} in your trips.", "not_found")
            return done(state, "Your booking:\n\n" + booking_line(b) + trips_card([b], date.today()), "trips_shown")
        rows, req, today = await _bookings(agents, config), request_of(state), date.today()
        if not rows:
            return done(state, "You have no bookings yet.", "trips_shown")
        # "my Delhi hotel", "my confirmed flights": code filters the user's own bookings by what the router read
        rows, what = [b for b in rows if wanted(b, req, today)], what_of(req)
        if not rows:
            return done(state, f"You have no {what} matching that." if req.items else f"You have no {what}.",
                        "trips_shown")
        recent = [b for b in rows if b.booking_ref in (state.get("last_booked") or [])]
        if req.request_type == "booking_status" and req.items and recent:  # "my hotel" right after booking one
            rows = recent
        kinds = {b.kind for b in rows}
        return done(state, _answer(rows, kinds, what) + trips_card(rows, today), "trips_shown")
    return trips


def _item_matches(b: BookingView, item, change: bool) -> bool:
    if isinstance(item, FlightItem):
        if item.destination and b.item.get("destination") != item.destination:
            return False
        if item.origin and b.item.get("origin") != item.origin:
            return False
        # In a change request the date is the NEW date, not the booked one.
        return change or not item.depart_date or b.starts_on == item.depart_date
    if item.near:
        here = geo.resolve_near(item.near) or geo.resolve_near(f"{item.near} airport")
        lat, lon = b.item.get("lat"), b.item.get("lon")
        if here and (lat is None or geo.haversine_km(here, (lat, lon)) > NEAR_KM):
            return False
    return not item.check_in or b.starts_on == item.check_in


def matches(b: BookingView, req: TripRequest, today: date) -> bool:
    """Upcoming confirmed bookings the request could mean."""
    if b.status != "CONFIRMED" or b.starts_on < today:
        return False
    if req.booking_ref:
        return b.booking_ref == req.booking_ref.upper()
    same_kind = [i for i in req.items if i.kind == b.kind]
    if req.items and not same_kind:
        return False
    return not same_kind or any(_item_matches(b, i, req.request_type == "modify_booking") for i in same_kind)


def passengers_of(b: BookingView) -> int:
    fare = FlightOffer.model_validate(b.item).price.amount_minor
    return max(1, b.price.amount_minor // fare) if fare else 1


def change_item(b: BookingView, new_date: date) -> FlightItem | None:
    """Same route, stops and time of day as the booked flight, on the new date."""
    old = FlightOffer.model_validate(b.item)
    if not (old.origin and old.destination):
        return None
    t = old.departs_at.time().replace(second=0, microsecond=0)
    window = next((w for w, (start, end) in TIME_WINDOWS.items() if start <= t <= end), "any")
    return FlightItem(item_id="leg1", origin=old.origin, destination=old.destination, depart_date=new_date,
                      time_window=window, max_stops=old.stops)


def quote_for(target: dict, offer: dict) -> pricing.ChangeQuote:
    b = BookingView.model_validate(target)
    return pricing.change_quote(FlightOffer.model_validate(b.item), FlightOffer.model_validate(offer),
                                passengers_of(b))


def make_find_booking(agents):
    async def find_booking(state, config) -> Command:
        req, today = request_of(state), date.today()
        found = [b for b in await _bookings(agents, config) if matches(b, req, today)]
        if not found:
            return Command(goto=END, update=done(
                state, "I couldn't find an upcoming confirmed booking that matches. Say \"show my trips\" to see "
                       "all of them.", "not_found"))
        target = found[0]
        if len(found) > 1:
            choice = interrupt({"type": "choose_booking", "mode": "demo",
                                "options": [b.model_dump(mode="json") for b in found],
                                "message": "Which booking do you mean?"})
            choice = choice if isinstance(choice, dict) else {}
            target = next((b for b in found if b.booking_ref == choice.get("booking_ref")), None)
            if target is None:  # dismissed, or a ref that wasn't offered
                return Command(goto=END, update=done(state, "Okay, nothing changed.", "cancelled"))
        update = {"target_booking": target.model_dump(mode="json")}
        if req.request_type == "cancel_booking":
            # Quote now, so the amount approved is the amount refunded.
            refund = Money.model_validate((await agents.call("refund_quote", {
                "booking": target.model_dump(mode="json"), "now": datetime.now().isoformat()}))["refund"])
            return Command(goto="cancel_booking", update={**update, "cancel_refund": refund.model_dump(),
                                                          "cancel_linked_from": None})
        if target.kind == "hotel":
            return Command(goto=END, update={**update, **done(
                state, f"Hotel bookings can't be changed in place. Say \"cancel {target.booking_ref}\" and then "
                       "book a new stay.", "unsupported")})
        new_date = next((i.depart_date for i in req.items if isinstance(i, FlightItem) and i.depart_date), None)
        if not new_date or new_date < today:
            # Not done(): the answer belongs to this request.
            return Command(goto=END, update={**update, "status": "needs_info", "messages": [
                AIMessage(f"Which date would you like to move {target.booking_ref} to?")]})
        if new_date == target.starts_on:
            return Command(goto=END, update={**update, **done(
                state, f"{target.booking_ref} is already on {new_date:%a %d %b}.", "unsupported")})
        item = change_item(target, new_date)
        if item is None:
            return Command(goto=END, update={**update, **done(
                state, f"I can't change {target.booking_ref} here. Cancel it and book a new flight instead.",
                "unsupported")})
        new_req = req.model_copy(update={"items": [item], "passengers": passengers_of(target),
                                        "missing_fields": []})
        # Through `context`, so company policy applies to the new flight too.
        return Command(goto="context", update={**update, "request": new_req.model_dump(mode="json")})
    return find_booking


def linked_hotel(flight: BookingView, rows: list[BookingView], today: date) -> BookingView | None:
    """The upcoming confirmed hotel of the same trip: paid for together with the flight (a package), or else
    checking in on the day the flight leaves or lands (a red-eye lands the next day), in the city it flies to."""
    keys, city = set(flight.payment_keys), city_of(flight)
    arrives = flight.item.get("arrives_at")
    days = {flight.starts_on, date.fromisoformat(str(arrives)[:10]) if arrives else flight.starts_on}

    def together(h: BookingView) -> bool:
        return bool(keys & set(h.payment_keys))

    hotels = [h for h in rows if h.kind == "hotel" and h.status == "CONFIRMED" and h.starts_on >= today
              and (together(h) or (city is not None and h.starts_on in days and city_of(h) == city))]
    return min(hotels, key=lambda h: (not together(h), h.starts_on), default=None)


def make_cancel_booking(agents):
    async def cancel_booking(state, config) -> Command:
        b = BookingView.model_validate(state["target_booking"])
        refund = Money.model_validate(state["cancel_refund"])
        linked_from = state.get("cancel_linked_from")

        def finish(update: dict) -> Command:
            nxt = intake.after_done({**state, **update})
            return Command(goto=END if nxt == "end" else nxt, update=update)

        ask = {"type": "approve_cancel", "mode": "demo", "booking": b.model_dump(mode="json"),
               "refund": refund.model_dump(), "message": f"Cancel {b.booking_ref}? You'll get {refund.display()} back."}
        if linked_from:
            ask |= {"linked_to": linked_from,
                    "reason": f"This hotel was booked for the same trip as flight {linked_from}, which you just "
                              "cancelled."}
        decision = interrupt(ask)
        decision = decision if isinstance(decision, dict) else {}
        if decision.get("action") != "approve":
            return finish(done(state, f"Okay, {b.booking_ref} stays booked.", "cancelled"))
        key = f"cancel:{b.booking_ref}"  # one cancellation and one refund per booking, whatever re-runs
        await agents.call("cancel_booking", {"booking_ref": b.booking_ref, "refund": refund.model_dump(), "key": key},
                          user_id=_user(config))
        await forget_stay(agents, b.booking_ref, _user(config))
        fee = b.price - refund if refund.amount_minor < b.price.amount_minor else Money(amount_minor=0)

        # A flight's same-trip hotel: offer to cancel it too (only after a flight the user cancelled themselves).
        hotel = linked_hotel(b, await _bookings(agents, config), date.today()) if b.kind == "flight" else None
        hint = ""
        if hotel:
            where = f" in {city_of(hotel)}" if city_of(hotel) else ""
            hint = (f"\n\nYour hotel **{hotel.title}**{where} ({hotel.booking_ref}, from {hotel.starts_on:%a %d %b}) "
                    "was booked for the same trip. Do you want to cancel it too?")

        def card(note: str | None = None) -> str:
            return receipt("cancelled", [receipt_item(b.booking_ref, "CANCELLED", b.item, b.price)],
                           refund=refund.model_dump(), fee=fee.model_dump(), note=note)
        if not refund.amount_minor:
            update = done(state, f"Cancelled **{b.booking_ref}** ({b.title}). No refund is due under the fare rules."
                          + hint + card(), "booking_cancelled")
        else:
            try:
                await agents.call("refund_from", {"booking_keys": b.payment_keys, "amount": refund.model_dump(),
                                                  "key": key}, user_id=_user(config))
                update = done(state, f"Cancelled **{b.booking_ref}** ({b.title}). {refund.display()} has been "
                              "refunded." + hint + card(), "booking_cancelled")
            except payments.PaymentError as e:
                update = done(state, f"Cancelled **{b.booking_ref}**, but the refund of {refund.display()} couldn't "
                              f"be sent automatically ({e}). Support will follow up." + hint
                              + card("The refund couldn't be sent automatically. Support will follow up."),
                              "booking_cancelled")
        if not hotel:
            return finish(update)
        hotel_refund = Money.model_validate((await agents.call("refund_quote", {
            "booking": hotel.model_dump(mode="json"), "now": datetime.now().isoformat()}))["refund"])
        return Command(goto="cancel_booking", update={
            **update, "target_booking": hotel.model_dump(mode="json"), "cancel_refund": hotel_refund.model_dump(),
            "cancel_linked_from": b.booking_ref})
    return cancel_booking


async def apply_change(agents, state, config) -> dict:
    """Book step of a change: new flight replaces the old one, then any refund due. Called by `book`."""
    old = BookingView.model_validate(state["target_booking"])
    new = FlightOffer.model_validate(state["selected"]["leg1"])
    quote, key = quote_for(state["target_booking"], state["selected"]["leg1"]), state["booking_key"]
    paid = bool(quote.to_pay.amount_minor)
    try:
        view = BookingView.model_validate((await agents.call("change_booking", {
            "booking_ref": old.booking_ref, "offer": new.model_dump(mode="json"), "key": f"{key}:leg1",
            "amount": pricing.offer_price(new, passengers_of(old)).model_dump(),
            "payment_keys": old.payment_keys + ([key] if paid else [])}, user_id=_user(config)))["booking"])
    except (sandbox.ProviderError, sandbox.BookingNotFound) as e:
        back = ""
        if paid:  # the change fee was charged for nothing: return it
            await agents.call("refund", {"booking_key": key, "amount": quote.to_pay.model_dump(),
                                         "key": f"{key}:refund:leg1"}, user_id=_user(config))
            back = f" {quote.to_pay.display()} has been refunded."
        return done(state, f"I couldn't change {old.booking_ref} ({e}); it is still booked as before.{back}",
                    "change_failed")
    money = f"You paid {quote.to_pay.display()}." if paid else "Nothing to pay."
    if quote.to_refund.amount_minor:
        await agents.call("refund_from", {"booking_keys": old.payment_keys, "amount": quote.to_refund.model_dump(),
                                          "key": f"{key}:change_refund"}, user_id=_user(config))
        money = f"{quote.to_refund.display()} has been refunded."
    text = (f"Changed: **{old.booking_ref}** → **{view.booking_ref}** · {view.title} · "
            f"{view.starts_on:%a %d %b}. Fare difference {quote.fare_difference.display()}, change fee "
            f"{quote.change_fee.display()}. {money}")
    return {**done(state, text, "changed"), "booking_refs": {"leg1": view.booking_ref}}
