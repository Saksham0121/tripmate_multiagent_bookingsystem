"""Hotel Agent as an A2A service (LangGraph-free module version; P3.8 runs it on Google ADK)."""

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.hotel_agent import serpapi_hotels
from tripmate.shared.a2a_server import Skill, make_agent_app
from tripmate.shared.schemas import HotelItem, HotelOffer

NAME, SCOPE = "hotel-agent", "hotels.search"


def app(pool, url: str):
    async def search_hotels(inp, ctx):
        offers = await serpapi_hotels.search_hotels(HotelItem.model_validate(inp["item"]))
        return {"offers": [o.model_dump(mode="json") for o in offers]}

    async def reprice_hotel(inp, ctx):
        return {"price": (await sandbox.reprice(HotelOffer.model_validate(inp["offer"]))).model_dump()}

    async def hotel_address(inp, ctx):
        return {"address": await serpapi_hotels.hotel_address(HotelOffer.model_validate(inp["offer"]))}
    return make_agent_app(NAME, "Searches hotels near an airport or place and re-prices hotel offers.", url, [
        Skill("search_hotels", "Search hotels for one stay.", SCOPE, search_hotels, ["near DEL airport, 15 Dec, 1 night"]),
        Skill("reprice_hotel", "Current price of a hotel offer.", SCOPE, reprice_hotel),
        Skill("hotel_address", "Short street address of a hotel offer.", SCOPE, hotel_address),
    ])
