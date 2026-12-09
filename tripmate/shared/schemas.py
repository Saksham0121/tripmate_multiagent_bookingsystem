"""Shared Pydantic models. Money is always integer paise (RULES.md #7)."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictInt

TimeWindow = Literal["early_morning", "morning", "afternoon", "evening", "night", "any"]

RequestType = Literal[
    "search_flights", "book_flight", "book_round_trip", "book_multi_city",
    "search_hotels", "book_hotel", "book_package",
    "modify_booking", "cancel_booking", "booking_status", "list_trips",
    "fare_question", "policy_question", "update_preferences", "out_of_scope",
]


class Money(BaseModel, frozen=True):
    amount_minor: StrictInt
    currency: str = "INR"

    @classmethod
    def from_rupees(cls, rupees: int, currency: str = "INR") -> "Money":
        return cls(amount_minor=rupees * 100, currency=currency)

    def _check(self, other: "Money") -> None:
        if other.currency != self.currency:
            raise ValueError(f"currency mismatch {self.currency} vs {other.currency}")

    def __sub__(self, other: "Money") -> "Money":
        self._check(other)
        return Money(amount_minor=self.amount_minor - other.amount_minor, currency=self.currency)

    def __add__(self, other: "Money") -> "Money":
        self._check(other)
        return Money(amount_minor=self.amount_minor + other.amount_minor, currency=self.currency)

    def display(self) -> str:
        rupees, paise = divmod(abs(self.amount_minor), 100)
        sym = "₹" if self.currency == "INR" else f"{self.currency} "
        return ("-" if self.amount_minor < 0 else "") + f"{sym}{rupees:,}" + (f".{paise:02d}" if paise else "")


class FlightItem(BaseModel):
    kind: Literal["flight"] = "flight"
    item_id: str
    origin: str | None = None          # IATA
    destination: str | None = None
    depart_date: date | None = None
    flexible_days: int = 0
    time_window: TimeWindow = "any"
    max_stops: int | None = None
    cabin: Literal["economy", "premium_economy", "business", "first"] = "economy"
    budget: Money | None = None
    preferred_airlines: list[str] = []  # IATA codes


class HotelItem(BaseModel):
    kind: Literal["hotel"] = "hotel"
    item_id: str
    near: str | None = None
    check_in: date | None = None
    nights: int = 1
    rooms: int = 1
    min_stars: int | None = None
    budget_per_night: Money | None = None
    like_trip: str | None = None
    free_breakfast: bool = False  # "only ones with free breakfast": a hard filter


TripItem = Annotated[FlightItem | HotelItem, Field(discriminator="kind")]


class PreferenceHints(BaseModel):
    """The machine-usable part of a preference. Ranking uses only these (soft), never the free text."""
    preferred_airlines: list[str] = []  # IATA
    avoid_red_eye: bool = False
    time_window: TimeWindow = "any"
    hotel_min_stars: int | None = None
    hotel_extras: list[str] = []  # "breakfast" / "free_cancellation": answers the Hotel Agent's tie-break question


class Preference(BaseModel):
    text: str
    hints: PreferenceHints = PreferenceHints()


class TripRequest(BaseModel):
    request_type: RequestType
    items: list[TripItem] = []
    passengers: int = 1
    total_budget: Money | None = None
    sort_by: Literal["price", "duration", "departure", "rating"] = "price"
    booking_ref: str | None = None
    question: str | None = None
    preferences: list[Preference] = []  # update_preferences
    sub_requests: list[str] = []        # multi-intent: each a self-contained sentence, in order (P3.10)
    pick_option: int | None = None      # follow-up "the second one" -> 2 (code maps it to an offer id)
    # list_trips / booking_status: which bookings ("my confirmed hotels" -> hotel + upcoming)
    trip_kind: Literal["any", "flight", "hotel"] = "any"
    trip_scope: Literal["all", "upcoming", "past", "cancelled"] = "all"
    missing_fields: list[str] = []


class HotelOffer(BaseModel):
    offer_id: str
    item_id: str
    provider: Literal["serpapi", "sandbox"]
    name: str
    kind: Literal["hotel", "vacation_rental"]
    check_in: date
    nights: int
    stars: int | None
    rating: float | None
    price_per_night: Money
    total: Money
    lat: float | None
    lon: float | None
    distance_km: float | None
    amenities: list[str]
    description: str  # untrusted provider text: sanitised, never put in an LLM prompt (RULES.md #15)
    property_token: str | None = None  # Google Hotels id, for the address lookup at booking time
    address: str | None = None         # short address, looked up only for the hotel being booked


class BookingView(BaseModel):
    booking_ref: str
    kind: Literal["flight", "hotel"]
    status: Literal["CONFIRMED", "CANCELLED", "CHANGED", "FAILED", "PENDING"]
    title: str
    starts_on: date
    price: Money
    refund: Money | None
    item: dict          # offer snapshot (FlightOffer / HotelOffer as JSON)
    created_at: datetime
    payment_keys: list[str] = []  # booking keys of the payments that paid for it (a changed flight can have two)
    partial: bool = False  # paid together with an item that failed to book (list_bookings only)


class FlightOffer(BaseModel):
    offer_id: str          # the only handle the LLM/UI may reference (RULES.md #12)
    item_id: str
    provider: Literal["serpapi", "duffel", "sandbox"]
    airline: str
    airline_iata: str
    flight_numbers: list[str]
    # shortcut: airport-local naive times (fine for India domestic); store tz-aware when going international
    departs_at: datetime
    arrives_at: datetime
    stops: int
    duration_min: int
    price: Money
    origin: str | None = None       # IATA; None in snapshots saved before P2.8
    destination: str | None = None
    # Google Flights extras (None/False in snapshots saved before they were added)
    legroom: str | None = None             # e.g. "28 in" (first segment)
    often_delayed: bool = False            # a segment is often delayed by over 30 min
    co2_kg: int | None = None
    co2_vs_typical_pct: int | None = None  # e.g. -17: 17% below typical for this route
    typical_low: Money | None = None       # the route's usual price range for that date (Google price insights)
    typical_high: Money | None = None

    def price_level(self) -> str | None:
        """'low' / 'typical' / 'high' against the route's usual range."""
        if not (self.typical_low and self.typical_high):
            return None
        a = self.price.amount_minor
        return "low" if a < self.typical_low.amount_minor else "high" if a > self.typical_high.amount_minor else "typical"
