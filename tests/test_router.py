from datetime import date

import pytest

from tripmate.orchestrator import router
from tripmate.orchestrator.router import RouterFlight, RouterHotel, RouterOutput
from tripmate.shared.schemas import FlightItem, HotelItem

TODAY = date(2026, 12, 2)
EXAMPLE = ("Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000. "
           "I prefer IndiGo or Air India and no layovers.")


def out(**flight):
    base = {"origin_iata": "BOM", "destination_iata": "DEL", "depart_date": "2026-12-15", "time_window": "morning",
                "max_stops": 0, "budget_inr": 6000, "preferred_airlines_iata": ["6E", "AI"], "cabin": "economy"}
    base.update(flight)
    return RouterOutput(request_type="book_flight", flights=[RouterFlight(**base)], hotels=[], passengers=1,
                        total_budget_inr=None, flexible_days=0, sort_by="price", booking_ref=None, question=None,
                        preferences=[], sub_requests=[], pick_option=None,
                        booking_kind="any", trip_scope="all")


@pytest.fixture
def llm_returns(monkeypatch):
    def install(result):
        async def fake(model_cls, system, user):
            assert "2026-12-02" in system  # today's date is given to the model
            return result
        monkeypatch.setattr(router, "structured_call", fake)
    return install


async def test_example_request(llm_returns):
    llm_returns(out())
    req = await router.route(EXAMPLE, TODAY)
    item = req.items[0]
    assert req.request_type == "book_flight" and isinstance(item, FlightItem)
    assert (item.origin, item.destination, str(item.depart_date)) == ("BOM", "DEL", "2026-12-15")
    assert item.time_window == "morning" and item.max_stops == 0
    assert item.budget.amount_minor == 600000
    assert item.preferred_airlines == ["6E", "AI"]
    assert req.missing_fields == []


async def test_missing_date_is_reported_not_guessed(llm_returns):
    llm_returns(out(depart_date=None))
    req = await router.route("Book a flight Mumbai to Delhi", TODAY)
    assert req.missing_fields == ["leg1.depart_date"]


async def test_past_date_is_missing(llm_returns):
    llm_returns(out(depart_date="2026-11-01"))
    req = await router.route("x", TODAY)
    assert req.missing_fields == ["leg1.depart_date"]


async def test_bad_iata_is_missing(llm_returns):
    llm_returns(out(destination_iata="Delhi"))
    req = await router.route("x", TODAY)
    assert req.missing_fields == ["leg1.destination"]


async def test_out_of_scope_has_no_items(llm_returns):
    llm_returns(RouterOutput(request_type="out_of_scope", flights=[], hotels=[], passengers=1, total_budget_inr=None,
                             flexible_days=0, sort_by="price", booking_ref=None, question="write a poem",
                             preferences=[], sub_requests=[], pick_option=None,
                        booking_kind="any", trip_scope="all"))
    req = await router.route("write a poem", TODAY)
    assert req.items == [] and req.missing_fields == []


@pytest.mark.live
async def test_live_router_example():
    req = await router.route(EXAMPLE, TODAY)
    item = req.items[0]
    assert req.request_type == "book_flight"
    assert (item.origin, item.destination, str(item.depart_date)) == ("BOM", "DEL", "2026-12-15")
    assert item.time_window == "morning" and item.max_stops == 0 and item.budget.amount_minor == 600000
    assert set(item.preferred_airlines) == {"6E", "AI"}


@pytest.mark.live
@pytest.mark.parametrize("text,day,flex", [
    ("which day is cheapest to fly from Mumbai to Delhi between 14 and 20 December?", "2026-12-17", 3),
    ("is it cheaper to fly Mumbai to Delhi on the 16th instead of the 15th of December?", "2026-12-15", 1),
])
async def test_live_router_cheapest_day(text, day, flex):
    req = await router.route(text, TODAY)
    item = req.items[0]
    assert req.request_type == "fare_question" and len(req.items) == 1
    assert (item.origin, item.destination, str(item.depart_date), item.flexible_days) == ("BOM", "DEL", day, flex)


@pytest.mark.live
async def test_live_router_flights_on_a_day_after_a_fare_question():
    prev = ('<previous_request>{"request_type": "fare_question", "items": [{"kind": "flight", "item_id": "leg1", '
            '"origin": "BOM", "destination": "DEL", "depart_date": "2026-12-17", "flexible_days": 3}], '
            '"passengers": 1, "already_booked": []}</previous_request>\n')
    req = await router.route(prev + "Message 1: show flights on 16 Dec", TODAY)
    item = req.items[0]
    assert req.request_type == "search_flights" and req.missing_fields == []
    assert (item.origin, item.destination, str(item.depart_date), item.flexible_days) == ("BOM", "DEL", "2026-12-16", 0)


@pytest.mark.live
@pytest.mark.parametrize("text,kind,scope", [
    ("list all my hotel bookings", "hotel", "all"),
    ("list all my confirmed hotel bookings", "hotel", "upcoming"),
    ("list all my flight bookings", "flight", "all"),
    ("show my confirmed flights", "flight", "upcoming"),
    ("show my cancelled hotels", "hotel", "cancelled"),
    ("show my past hotel stays", "hotel", "past"),
    ("list all my bookings", "any", "all"),
])
async def test_live_router_booking_lists(text, kind, scope):
    req = await router.route(text, TODAY)
    assert (req.request_type, req.trip_kind, req.trip_scope) == ("list_trips", kind, scope)


def package(**hotel):
    h = {"near": "DEL airport", "check_in": "2026-12-15", "nights": 1, "min_stars": None, "budget_per_night_inr": None,
         "like_trip": None, "free_breakfast": None}
    h.update(hotel)
    o = out()
    return o.model_copy(update={"request_type": "book_package", "hotels": [RouterHotel(**h)]})


async def test_package_has_flight_then_hotel(llm_returns):
    llm_returns(package())
    req = await router.route(EXAMPLE + " plus a hotel near the airport for 1 night", TODAY)
    assert [i.item_id for i in req.items] == ["leg1", "stay1"]
    assert isinstance(req.items[1], HotelItem) and req.items[1].nights == 1 and req.missing_fields == []


async def test_hotel_without_nights_is_missing(llm_returns):
    llm_returns(package(nights=None))
    req = await router.route("x", TODAY)
    assert req.missing_fields == ["stay1.nights"]


async def test_package_without_hotel_details_asks(llm_returns):
    llm_returns(out().model_copy(update={"request_type": "book_package"}))
    req = await router.route("x", TODAY)
    assert req.missing_fields == ["stay1.near", "stay1.check_in", "stay1.nights"]


async def test_total_budget_in_paise(llm_returns):
    llm_returns(package().model_copy(update={"total_budget_inr": 10000}))
    req = await router.route("x", TODAY)
    assert req.total_budget.amount_minor == 1000000


async def test_fare_question_flex_capped(llm_returns):
    llm_returns(out().model_copy(update={"request_type": "fare_question", "flexible_days": 10}))
    req = await router.route("x", TODAY)
    assert req.items[0].flexible_days == 7


async def test_fare_question_naming_two_dates_is_one_route_with_a_range(llm_returns):
    """Live bug: "the 16th instead of the 15th" came back as two legs, i.e. two overlapping comparisons."""
    o = out(time_window="any", max_stops=None, budget_inr=None, preferred_airlines_iata=[], depart_date="2026-12-16")
    other = o.flights[0].model_copy(update={"depart_date": "2026-12-15"})
    llm_returns(o.model_copy(update={"request_type": "fare_question", "flexible_days": 0, "flights": [o.flights[0], other]}))
    req = await router.route("x", TODAY)
    assert [(i.depart_date.isoformat(), i.flexible_days) for i in req.items] == [("2026-12-15", 1)]


async def test_free_breakfast_is_read_into_the_hotel_item(llm_returns):
    llm_returns(package(free_breakfast=True))
    assert (await router.route("x", TODAY)).items[1].free_breakfast is True


async def test_round_trip_two_legs(llm_returns):
    back = RouterFlight(origin_iata="DEL", destination_iata="BOM", depart_date="2026-12-16", time_window="any",
                        max_stops=None, budget_inr=None, preferred_airlines_iata=[], cabin="economy")
    o = out()
    llm_returns(o.model_copy(update={"request_type": "book_round_trip", "flights": [*o.flights, back]}))
    req = await router.route("x", TODAY)
    assert [(i.item_id, i.origin, i.destination) for i in req.items] == [("leg1", "BOM", "DEL"), ("leg2", "DEL", "BOM")]


@pytest.mark.live
async def test_live_router_package():
    req = await router.route(EXAMPLE.replace("I prefer", "plus a hotel near the airport for 1 night. I prefer"), TODAY)
    assert req.request_type == "book_package"
    hotel = next(i for i in req.items if isinstance(i, HotelItem))
    assert "DEL" in hotel.near.upper() or "DELHI" in hotel.near.upper()
    assert str(hotel.check_in) == "2026-12-15" and hotel.nights == 1 and req.missing_fields == []


async def test_preferences_and_like_trip_pass_through(llm_returns):
    from tripmate.orchestrator.router import RouterPreference
    o = package(like_trip="Goa trip").model_copy(update={"preferences": [RouterPreference(
        text="No red-eye flights", preferred_airlines_iata=["6e"], avoid_red_eye=True, time_window="any",
        hotel_min_stars=None, hotel_extras=[])]})
    llm_returns(o)
    req = await router.route("x", TODAY)
    assert req.items[1].like_trip == "Goa trip"
    assert req.preferences[0].hints.avoid_red_eye and req.preferences[0].hints.preferred_airlines == ["6E"]
