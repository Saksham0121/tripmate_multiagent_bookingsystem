"""Flight Agent as an A2A service: search and re-price flights (SerpApi in demo mode)."""

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent import serpapi
from tripmate.shared import scenarios
from tripmate.shared.a2a_server import Skill, make_agent_app
from tripmate.shared.schemas import FlightItem, FlightOffer, Money

NAME, SCOPE = "flight-agent", "flights.search"


def akasa_offer(cheapest: FlightOffer) -> FlightOffer:
    """Demo switch `policy_akasa`: the same flight on Akasa Air, ₹1,000 cheaper (policy §2.1 must remove it)."""
    return cheapest.model_copy(update={
        "offer_id": cheapest.offer_id.replace("srp_", "srp_qp_", 1), "airline": "Akasa Air", "airline_iata": "QP",
        "flight_numbers": ["QP 1101"],
        "price": Money(amount_minor=max(cheapest.price.amount_minor - 100000, 10000))})


def app(pool, url: str):
    async def search_flights(inp, ctx):
        offers = await serpapi.search_flights(FlightItem.model_validate(inp["item"]))
        if offers and await scenarios.take(ctx.user_id, "policy_akasa"):
            offers.append(akasa_offer(min(offers, key=lambda o: o.price.amount_minor)))
        return {"offers": [o.model_dump(mode="json") for o in offers]}

    async def reprice_flight(inp, ctx):
        return {"price": (await sandbox.reprice(FlightOffer.model_validate(inp["offer"]))).model_dump()}
    return make_agent_app(NAME, "Searches and re-prices flights by route, date, stops, time window and airline.", url, [
        Skill("search_flights", "Search flights for one leg.", SCOPE, search_flights, ["BOM to DEL on 15 Dec, non-stop"]),
        Skill("reprice_flight", "Current price of a flight offer.", SCOPE, reprice_flight),
    ])
