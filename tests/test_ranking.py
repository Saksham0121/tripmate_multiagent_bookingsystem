from datetime import datetime

from tests.test_flight_agent import FIXTURE, ITEM
from tripmate.agents.flight_agent.serpapi import parse_flights
from tripmate.orchestrator.ranking import budget_check, filter_flights, in_window, rank_flights
from tripmate.shared.schemas import Money

OFFERS = parse_flights(FIXTURE, ITEM)


def test_windows_do_not_overlap():
    assert in_window(datetime(2026, 12, 15, 5, 0), "morning")
    assert in_window(datetime(2026, 12, 15, 11, 59), "morning")
    assert not in_window(datetime(2026, 12, 15, 12, 0), "morning")
    assert not in_window(datetime(2026, 12, 15, 4, 59), "morning")
    assert in_window(datetime(2026, 12, 15, 23, 0), "any")


def test_filter_applies_all_hard_and_soft_constraints():
    kept = filter_flights(OFFERS, ITEM)
    assert kept
    for o in kept:
        assert 5 <= o.departs_at.hour < 12 and o.stops == 0 and o.airline_iata in {"6E", "AI"}


def test_rank_cheapest_first_and_real_cheapest_price():
    ranked = rank_flights(filter_flights(OFFERS, ITEM), "price")
    prices = [o.price.amount_minor for o in ranked]
    assert prices == sorted(prices)
    assert ranked[0].price == Money.from_rupees(6584)


def test_rank_ties_broken_by_departure():
    ranked = rank_flights(filter_flights(OFFERS, ITEM), "price")
    same = [o for o in ranked if o.price == ranked[0].price]
    assert [o.departs_at for o in same] == sorted(o.departs_at for o in same)


def test_budget_over_with_gap():
    status, gap = budget_check(rank_flights(filter_flights(OFFERS, ITEM), "price"), ITEM.budget)
    assert status == "over" and gap == Money.from_rupees(584)


def test_dropping_airline_preference_still_over_budget():
    kept = filter_flights(OFFERS, ITEM, use_airline_pref=False)
    assert all(o.price.amount_minor > 600000 for o in kept)


def test_budget_within_and_unknown():
    ranked = rank_flights(filter_flights(OFFERS, ITEM), "price")
    assert budget_check(ranked, Money.from_rupees(7000)) == ("within", None)
    assert budget_check(ranked, None) == ("unknown", None)
    assert budget_check([], Money.from_rupees(7000)) == ("unknown", None)


def test_free_breakfast_filter_keeps_only_free_breakfast_and_preference_only_reorders():
    from tests.test_hotel_agent import HOTELS
    from tests.test_hotel_agent import ITEM as STAY
    from tripmate.orchestrator.ranking import filter_hotels, has_breakfast, prefer_hotels
    from tripmate.shared.schemas import PreferenceHints
    paid = HOTELS[0].model_copy(update={"amenities": ["Breakfast ($)"]})
    free = HOTELS[1].model_copy(update={"amenities": ["Free breakfast"]})
    want = STAY.model_copy(update={"free_breakfast": True})
    assert filter_hotels([paid, free], want, radius_km=50) == [free]  # a paid breakfast isn't "free breakfast"
    assert prefer_hotels([paid, free], PreferenceHints(hotel_extras=["breakfast"]), STAY) == [free, paid]
    assert not has_breakfast(paid) and has_breakfast(free)
