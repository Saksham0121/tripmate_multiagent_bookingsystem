"""Price / Budget Agent as an A2A service: budgets, refund and change quotes. Integer paise only."""

from datetime import datetime

from pydantic import TypeAdapter

from tripmate.agents.price_agent import pricing
from tripmate.orchestrator.nodes.common import offer_of
from tripmate.shared.a2a_server import Skill, make_agent_app
from tripmate.shared.schemas import BookingView, FlightOffer, Money, TripItem

NAME, SCOPE = "price-agent", "prices.quote"
ITEMS = TypeAdapter(list[TripItem])


def app(pool, url: str):
    async def check_budgets(inp, ctx):
        ranked = {k: [offer_of(o) for o in v] for k, v in inp["ranked"].items()}
        total = Money.model_validate(inp["total_budget"]) if inp.get("total_budget") else None
        return pricing.check_budgets(ITEMS.validate_python(inp["items"]), ranked, total,
                                     inp.get("passengers", 1)).model_dump(mode="json")

    async def refund_quote(inp, ctx):
        return {"refund": pricing.refund_quote(BookingView.model_validate(inp["booking"]),
                                               datetime.fromisoformat(inp["now"])).model_dump()}

    async def change_quote(inp, ctx):
        return pricing.change_quote(FlightOffer.model_validate(inp["old"]), FlightOffer.model_validate(inp["new"]),
                                    inp.get("passengers", 1)).model_dump(mode="json")
    return make_agent_app(NAME, "Totals, budget checks, refund and change quotes (integer paise).", url, [
        Skill("check_budgets", "Per-item and total budget status for ranked offers.", SCOPE, check_budgets),
        Skill("refund_quote", "Refund due for cancelling a booking under the fare rules.", SCOPE, refund_quote),
        Skill("change_quote", "Fare difference, change fee, amount to pay or refund for a flight change.", SCOPE,
              change_quote),
    ])
