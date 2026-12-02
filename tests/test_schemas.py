import pytest
from pydantic import ValidationError

from tripmate.shared.schemas import FlightItem, Money, TripRequest


def test_money_from_rupees_is_paise():
    assert Money.from_rupees(6000).amount_minor == 600000


def test_money_rejects_float():
    with pytest.raises(ValidationError):
        Money(amount_minor=5420.5)


def test_money_display():
    assert Money(amount_minor=658400).display() == "₹6,584"


def test_money_arithmetic_stays_int():
    gap = Money.from_rupees(6584) - Money.from_rupees(6000)
    assert gap == Money(amount_minor=58400)


def test_money_currency_mismatch():
    with pytest.raises(ValueError):
        Money.from_rupees(1) - Money(amount_minor=100, currency="USD")


def test_trip_request_items_discriminated():
    req = TripRequest(
        request_type="book_flight",
        items=[{"kind": "flight", "item_id": "leg1", "origin": "BOM", "destination": "DEL",
                "depart_date": "2026-12-15"}],
    )
    assert isinstance(req.items[0], FlightItem)
