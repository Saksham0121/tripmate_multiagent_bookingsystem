"""Payment step: one gateway order per approval, checkout via interrupt, verify before booking."""

from langchain_core.messages import AIMessage
from langgraph.graph import END
from langgraph.types import Command, interrupt

from tripmate.agents.booking_agent import payments
from tripmate.orchestrator.state import TripState
from tripmate.shared.schemas import Money


def make_payment(agents):
    async def payment(state: TripState, config) -> Command:
        key, user_id = state["booking_key"], config["configurable"].get("user_id", "demo-user")
        paid = (await agents.call("payment_for", {"booking_key": key}, user_id=user_id))["payment"]
        if paid and paid["status"] == "CAPTURED":  # resumed after a crash: never charge twice
            return Command(goto="book", update={"payment": {"order_id": paid["order_id"],
                                                            "payment_id": paid["payment_id"]}})
        amount = Money.model_validate(state["approved_total"])
        if amount.amount_minor == 0:  # e.g. a change to a cheaper flight: nothing to charge
            return Command(goto="book")
        # Safe before interrupt(): this node re-runs on resume, and create_order is idempotent per booking key.
        order = await agents.call("create_order", {"amount": amount.model_dump(), "booking_key": key,
                                                   "thread_id": config["configurable"]["thread_id"]}, user_id=user_id)
        result = interrupt({
            "type": "payment", "provider": "sandbox", "mode": "demo",
            "order_id": order["order_id"], "amount": amount.model_dump(),
            "description": "TripMate trip (DEMO, no real money)",
            "error": state.get("payment_error"),
            "message": f"Pay {amount.display()} to confirm (demo checkout).",
        })
        result = result if isinstance(result, dict) else {}
        if result.get("__agui_cancelled__") or result.get("action") == "cancel":
            return Command(goto=END, update={"messages": [AIMessage("Payment cancelled, nothing was booked.")],
                                             "status": "cancelled", "payment_error": None})
        try:
            payment_id = (await agents.call("confirm_payment", {"order_id": order["order_id"], "amount": amount.model_dump(),
                                                                "result": result}, user_id=user_id))["payment_id"]
        except payments.PaymentError as e:
            return Command(goto="payment", update={"payment_error": f"{e}. You can try again."})
        return Command(goto="book", update={"payment": {"order_id": order["order_id"], "payment_id": payment_id},
                                            "payment_error": None})
    return payment
