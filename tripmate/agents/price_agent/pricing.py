"""Money logic: totals, budgets, refunds, change quotes. Integer paise only (RULES.md #7, #11)."""

from datetime import datetime, time, timedelta
from typing import Literal

from pydantic import BaseModel

from tripmate.shared.schemas import BookingView, FlightItem, FlightOffer, HotelItem, HotelOffer, Money

Status = Literal["within", "over", "unknown"]
ZERO = Money(amount_minor=0)
# Demo fare rules for the Sandbox Provider.
FLIGHT_CANCEL_FEE = Money.from_rupees(3000)
FLIGHT_CHANGE_FEE = Money.from_rupees(2500)
HOTEL_FREE_CANCEL_BEFORE = timedelta(hours=24)
HOTEL_CHECK_IN_TIME = time(14, 0)


class ItemBudget(BaseModel):
    status: Status
    gap: Money | None = None
    cheapest: Money | None = None


class BudgetReport(BaseModel):
    items: dict[str, ItemBudget]
    total_status: Status
    total_gap: Money | None = None


class ChangeQuote(BaseModel):
    change_fee: Money
    fare_difference: Money  # signed: negative = new flight is cheaper
    to_pay: Money
    to_refund: Money


def offer_price(offer: FlightOffer | HotelOffer, passengers: int = 1) -> Money:
    if isinstance(offer, FlightOffer):
        return Money(amount_minor=offer.price.amount_minor * passengers, currency=offer.price.currency)
    return offer.total


def trip_total(selected: dict[str, FlightOffer | HotelOffer], passengers: int = 1) -> Money:
    total = ZERO
    for offer in selected.values():
        total = total + offer_price(offer, passengers)
    return total


def _item_budget(item: FlightItem | HotelItem) -> Money | None:
    if isinstance(item, FlightItem):
        return item.budget
    if item.budget_per_night:
        return Money(amount_minor=item.budget_per_night.amount_minor * item.nights,
                     currency=item.budget_per_night.currency)
    return None


def budget_status(amount: Money, budget: Money | None) -> tuple[Status, Money | None]:
    if budget is None:
        return "unknown", None
    if amount.amount_minor <= budget.amount_minor:
        return "within", None
    return "over", amount - budget


def check_budgets(items: list[FlightItem | HotelItem], ranked: dict[str, list[FlightOffer | HotelOffer]],
                  total_budget: Money | None, passengers: int = 1) -> BudgetReport:
    report, cheapest_sum, complete = {}, ZERO, True
    for item in items:
        offers = ranked.get(item.item_id) or []
        if not offers:
            report[item.item_id], complete = ItemBudget(status="unknown"), False
            continue
        cheapest = min((offer_price(o, passengers) for o in offers), key=lambda m: m.amount_minor)
        cheapest_sum = cheapest_sum + cheapest
        status, gap = budget_status(cheapest, _item_budget(item))
        report[item.item_id] = ItemBudget(status=status, gap=gap, cheapest=cheapest)
    total_status, total_gap = budget_status(cheapest_sum, total_budget) if complete else ("unknown", None)
    return BudgetReport(items=report, total_status=total_status, total_gap=total_gap)


def refund_quote(booking: BookingView, now: datetime) -> Money:
    if booking.kind == "flight":
        if now.date() >= booking.starts_on:
            return ZERO
        return max(booking.price - FLIGHT_CANCEL_FEE, ZERO, key=lambda m: m.amount_minor)
    check_in = datetime.combine(booking.starts_on, HOTEL_CHECK_IN_TIME)
    if now >= check_in:
        return ZERO
    if now <= check_in - HOTEL_FREE_CANCEL_BEFORE:
        return booking.price
    one_night = Money.model_validate(booking.item["price_per_night"])
    return max(booking.price - one_night, ZERO, key=lambda m: m.amount_minor)


def change_quote(old: FlightOffer, new: FlightOffer, passengers: int = 1) -> ChangeQuote:
    per_fare = new.price - old.price  # checks currency
    diff = Money(amount_minor=per_fare.amount_minor * passengers, currency=per_fare.currency)
    net = diff.amount_minor + FLIGHT_CHANGE_FEE.amount_minor  # what the traveller owes overall
    return ChangeQuote(change_fee=FLIGHT_CHANGE_FEE, fare_difference=diff,
                       to_pay=Money(amount_minor=max(net, 0)), to_refund=Money(amount_minor=max(-net, 0)))
