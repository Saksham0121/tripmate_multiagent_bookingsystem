"""Book approved items in order: flights (by leg) first, then hotels."""

from psycopg_pool import AsyncConnectionPool

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.price_agent.pricing import offer_price
from tripmate.orchestrator.nodes.common import done, offer_line, offer_of, request_of
from tripmate.orchestrator.state import TripState


def booking_order(state: TripState) -> list[str]:
    ids = [i.item_id for i in request_of(state).items]
    return [i for i in ids if i.startswith("leg")] + [i for i in ids if not i.startswith("leg")]


def make_book(pool: AsyncConnectionPool):
    async def book(state: TripState, config) -> dict:
        user_id = config["configurable"].get("user_id", "demo-user")
        refs = dict(state.get("booking_refs") or {})
        passengers = request_of(state).passengers
        for item_id in booking_order(state):
            if item_id in refs:
                continue  # already booked before a crash/resume
            offer = offer_of(state["selected"][item_id])
            refs[item_id] = await sandbox.confirm(pool, offer, user_id, f"{state['booking_key']}:{item_id}",
                                                  offer_price(offer, passengers))
        lines = [f"- **{refs[i]}** · {offer_line(offer_of(state['selected'][i]))}" for i in booking_order(state)]
        text = "Booked (DEMO, no real ticket or payment):\n\n" + "\n".join(lines)
        return {**done(state, text, "booked"), "booking_refs": refs}
    return book
