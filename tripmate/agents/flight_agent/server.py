"""Flight Agent as an A2A service: search and re-price flights (SerpApi in demo mode)."""

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent import serpapi
from tripmate.shared.a2a_server import Skill, make_agent_app
from tripmate.shared.schemas import FlightItem, FlightOffer

NAME, SCOPE = "flight-agent", "flights.search"


def app(pool, url: str):
    async def search_flights(inp, ctx):
        offers = await serpapi.search_flights(FlightItem.model_validate(inp["item"]))
        return {"offers": [o.model_dump(mode="json") for o in offers]}

    async def reprice_flight(inp, ctx):
        return {"price": (await sandbox.reprice(FlightOffer.model_validate(inp["offer"]))).model_dump()}
    return make_agent_app(NAME, "Searches and re-prices flights by route, date, stops, time window and airline.", url, [
        Skill("search_flights", "Search flights for one leg.", SCOPE, search_flights, ["BOM to DEL on 15 Dec, non-stop"]),
        Skill("reprice_flight", "Current price of a flight offer.", SCOPE, reprice_flight),
    ])
