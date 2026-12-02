"""P4.2: the reply check itself catches invented flight numbers, refs and prices (so the suite isn't vacuous)."""

from tests.conversations.conftest import invented

STATE = {"ranked": {"leg1": [{"flight_numbers": ["6E 333"], "price": {"amount_minor": 658400, "currency": "INR"}}]},
         "booking_refs": {"leg1": "DEMO-K87NXA"}}


def test_values_from_state_pass():
    assert invented("Booked **DEMO-K87NXA** · IndiGo 6E 333 · ₹6,584.", STATE) == []


def test_invented_values_caught():
    assert invented("Booked DEMO-ZZZZZZ on 6E 999 for ₹1,234.", STATE) == ["6E 999", "DEMO-ZZZZZZ", "₹1,234"]
