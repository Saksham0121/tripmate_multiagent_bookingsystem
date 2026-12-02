import json
from datetime import date, datetime
from pathlib import Path

from tests.test_flight_agent import FIXTURE as FLIGHTS
from tests.test_flight_agent import ITEM as LEG
from tests.test_hotel_agent import HOTELS
from tests.test_hotel_agent import ITEM as STAY
from tripmate.agents.flight_agent.serpapi import parse_flights
from tripmate.agents.price_agent import fx, pricing
from tripmate.shared.schemas import BookingView, Money

FX = json.loads((Path(__file__).parent / "fixtures/frankfurter/usd_inr.json").read_text())
FLIGHT = next(o for o in parse_flights(FLIGHTS, LEG) if o.flight_numbers == ["6E 333"])   # ₹6,584
HOTEL = next(h for h in HOTELS if h.name == "Centaur Hotel New Delhi Airport")             # ₹2,805


async def test_fx_converts_exact_paise(monkeypatch):
    async def rate(a, b):
        return FX["rate"]
    monkeypatch.setattr(fx, "_fetch_rate", rate)
    out = await fx.convert(Money(amount_minor=10000, currency="USD"), "INR")  # $100.00
    assert out.currency == "INR" and isinstance(out.amount_minor, int)
    assert out.amount_minor == round(10000 * FX["rate"])


async def test_fx_same_currency_untouched():
    m = Money.from_rupees(5)
    assert await fx.convert(m, "INR") is m


def test_trip_total():
    assert pricing.trip_total({"leg1": FLIGHT, "stay1": HOTEL}) == Money.from_rupees(6584 + 2805)


def test_trip_total_counts_passengers_for_flights_only():
    assert pricing.trip_total({"leg1": FLIGHT, "stay1": HOTEL}, passengers=2) == Money.from_rupees(2 * 6584 + 2805)


def test_budget_report_package():
    report = pricing.check_budgets([LEG, STAY], {"leg1": [FLIGHT], "stay1": [HOTEL]}, total_budget=None)
    assert report.items["leg1"].status == "over" and report.items["leg1"].gap == Money.from_rupees(584)
    assert report.items["stay1"].status == "unknown"
    assert report.total_status == "unknown"


def test_budget_report_total_and_hotel_budget():
    stay = STAY.model_copy(update={"budget_per_night": Money.from_rupees(3000)})
    report = pricing.check_budgets([LEG, stay], {"leg1": [FLIGHT], "stay1": [HOTEL]},
                                   total_budget=Money.from_rupees(9000))
    assert report.items["stay1"].status == "within"
    assert report.total_status == "over" and report.total_gap == Money.from_rupees(389)


def booking(kind, price, starts_on, item=None):
    return BookingView(booking_ref="DEMO-ABC123", kind=kind, status="CONFIRMED", title="x", starts_on=starts_on,
                       price=price, refund=None, item=item or {}, created_at=datetime(2026, 12, 2))


def test_refund_flight_minus_fee():
    b = booking("flight", Money.from_rupees(6584), date(2026, 12, 15))
    assert pricing.refund_quote(b, datetime(2026, 12, 2, 10)) == Money.from_rupees(3584)


def test_refund_flight_never_negative():
    b = booking("flight", Money.from_rupees(2000), date(2026, 12, 15))
    assert pricing.refund_quote(b, datetime(2026, 12, 2)) == Money(amount_minor=0)


def test_refund_hotel_free_until_24h_before_checkin():
    b = booking("hotel", Money.from_rupees(5610), date(2026, 12, 15),
                {"price_per_night": Money.from_rupees(2805).model_dump()})
    assert pricing.refund_quote(b, datetime(2026, 12, 14, 13, 59)) == Money.from_rupees(5610)
    assert pricing.refund_quote(b, datetime(2026, 12, 15, 4, 0)) == Money.from_rupees(2805)  # 10 h before 14:00


def test_no_refund_after_start():
    b = booking("flight", Money.from_rupees(6584), date(2026, 12, 15))
    assert pricing.refund_quote(b, datetime(2026, 12, 16)) == Money(amount_minor=0)


def test_change_quote_more_expensive():
    new = FLIGHT.model_copy(update={"price": Money.from_rupees(7000)})
    q = pricing.change_quote(FLIGHT, new)
    assert q.fare_difference == Money.from_rupees(416) and q.to_pay == Money.from_rupees(416 + 2500)
    assert q.to_refund == Money(amount_minor=0)


def test_change_quote_much_cheaper_refunds_net():
    new = FLIGHT.model_copy(update={"price": Money.from_rupees(3584)})  # ₹3,000 cheaper
    q = pricing.change_quote(FLIGHT, new)
    assert q.to_pay == Money(amount_minor=0) and q.to_refund == Money.from_rupees(500)


def test_change_quote_slightly_cheaper_still_pays_fee_difference():
    new = FLIGHT.model_copy(update={"price": Money.from_rupees(5584)})  # ₹1,000 cheaper
    q = pricing.change_quote(FLIGHT, new)
    assert q.to_pay == Money.from_rupees(1500) and q.to_refund == Money(amount_minor=0)
