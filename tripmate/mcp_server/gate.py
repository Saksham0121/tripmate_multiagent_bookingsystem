"""Planning tools: run the orchestrator graph for the MCP user until it finishes or pauses, and stop there.

The graph puts every money step (reprice, payment, booking, cancel, refund) behind an interrupt(). This module never
resumes one (it never imports LangGraph's Command type, and a test keeps it that way), so a plan started from an MCP client
can at most show options and the approval card's numbers. To go ahead, the user opens `continue_url`: the web app
pre-fills the same request, the user presses Send, and the normal approval, reprice and payment run there.
"""

import re
from typing import Annotated, Any
from urllib.parse import quote
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tripmate.mcp_server.server import PROVIDER_NOTE, flight_view, guarded, hotel_view, own_booking, state
from tripmate.shared.config import get_settings
from tripmate.shared.tracing import init_tracing

RECEIPT = re.compile(r"\s*<!--tripmate-receipt .*?-->", re.DOTALL)  # card data for the web chat; Claude gets the text

PREFIX = "mcp-"
MAX_OPTIONS = 5
WEB_ONLY = ("Approving, choosing, paying, booking and cancelling happen only in the TripMate web app: open "
            "continue_url and press Send there.")
Request = Annotated[str, Field(min_length=3, max_length=1000)]
Reply = Annotated[str, Field(min_length=1, max_length=1000)]


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id, "user_id": state["user_id"], "user_email": state["email"]},
            "recursion_limit": 25, "callbacks": init_tracing()}


def continue_url(values: dict, picks: list[str] | None = None) -> str:
    """Web link that pre-fills this request (all of the user's messages since it started) in the chat, and the
    options chosen in Claude, which the web approval card pre-selects if they are still offered at that price."""
    msgs = values.get("messages", [])[values.get("turn_start", 0):]
    text = " ".join(m.content for m in msgs if isinstance(m, HumanMessage))[:500]
    # shortcut: the request text rides in the URL (local, single user); remote use should store it server-side by id
    url = f"{get_settings().web_base_url}/?ask={quote(text)}"
    return url + f"&pick={','.join(picks)}" if picks else url


def options(ranked: dict) -> dict[str, Any]:
    return {item_id: [(flight_view if "flight_numbers" in o else hotel_view)(o) for o in offers[:MAX_OPTIONS]]
            for item_id, offers in (ranked or {}).items()}


async def run(text: str, thread_id: str) -> dict[str, Any]:
    graph, cfg = state["graph"], _config(thread_id)
    seen = len((await graph.aget_state(cfg)).values.get("messages", []))
    await graph.ainvoke({"messages": [HumanMessage(text)]}, cfg)
    snap = await graph.aget_state(cfg)
    values = snap.values
    out = {"conversation_id": thread_id, "status": values.get("status"),
           "replies": [RECEIPT.sub("", m.content).strip() for m in values.get("messages", [])[seen:]
                       if isinstance(m, AIMessage) and m.content],
           "options": options(values.get("ranked")), "provider_note": PROVIDER_NOTE}
    if snap.interrupts:
        card = snap.interrupts[0].value
        out.update(status="paused", paused_for=card.get("type"), card=card, continue_url=continue_url(values),
                   note=WEB_ONLY)
    return out


async def plan_trip(request: Request) -> dict[str, Any]:
    """Plan a trip in plain words: search flights and/or hotels, apply your travel policy, preferences and budget,
    and rank the options. Also handles fare comparisons and 'show my trips'. If TripMate needs more details it asks
    in `replies`; answer with continue_trip. It never books or pays: when the plan reaches approval it returns the
    approval card's numbers and a continue_url to finish in the TripMate web app."""
    return await guarded("plan_trip", {"request": request}, lambda: run(request, f"{PREFIX}{uuid4().hex}"), search=True)


async def continue_trip(conversation_id: Annotated[str, Field(pattern=r"^mcp-[0-9a-f]{32}$")], message: Reply) -> dict[str, Any]:
    """Reply in a plan_trip conversation, e.g. to answer TripMate's question or refine the request. Not possible
    once the plan is waiting for approval, payment or a choice: that continues in the web app (continue_url)."""
    async def work():
        snap = await state["graph"].aget_state(_config(conversation_id))
        if snap.values.get("owner_id") != state["user_id"]:  # unknown, or someone else's (RULES.md #18)
            raise ToolError("No such conversation.")
        if snap.interrupts:
            raise ToolError(f"This plan is waiting for you in the web app. {WEB_ONLY} "
                            f"continue_url: {continue_url(snap.values)}")
        return await run(message, conversation_id)
    return await guarded("continue_trip", {"conversation_id": conversation_id, "message": message}, work, search=True)


async def choose_options(
    conversation_id: Annotated[str, Field(pattern=r"^mcp-[0-9a-f]{32}$")],
    offer_ids: Annotated[list[Annotated[str, Field(pattern=r"^s(rp|ht)_[0-9a-f]{16}$")]],
                         Field(min_length=1, max_length=5)],
) -> dict[str, Any]:
    """When a plan is waiting for approval and the user has chosen options (by offer_id from the card, at most one
    per flight or hotel), get a continue_url that pre-selects them on the web approval card. Nothing is booked."""
    async def work():
        snap = await state["graph"].aget_state(_config(conversation_id))
        if snap.values.get("owner_id") != state["user_id"]:
            raise ToolError("No such conversation.")
        card = snap.interrupts[0].value if snap.interrupts else {}
        if card.get("type") != "approve_trip":
            raise ToolError("This plan isn't waiting for approval, so there is nothing to choose.")
        item_of = {o["offer_id"]: i["item_id"] for i in card["items"] for o in i["options"]}
        if unknown := [o for o in offer_ids if o not in item_of]:  # ids come from the card, never made up (#12)
            raise ToolError(f"Not options on this plan's card: {', '.join(unknown)}")
        if len({item_of[o] for o in offer_ids}) < len(offer_ids):
            raise ToolError("Choose at most one option per flight or hotel.")
        return {"continue_url": continue_url(snap.values, offer_ids), "note": WEB_ONLY}
    return await guarded("choose_options", {"conversation_id": conversation_id, "offer_ids": offer_ids}, work)


async def request_cancellation(booking_ref: Annotated[str, Field(pattern=r"^[A-Za-z]{4}-[A-Za-z0-9]{4,12}$")]) -> dict[str, Any]:
    """Start cancelling one of your bookings: shows the refund TripMate would give under the fare rules. It does
    not cancel; confirm in the TripMate web app (continue_url)."""
    async def work():
        booking = await own_booking(booking_ref)
        if booking["status"] != "CONFIRMED":
            raise ToolError(f"{booking['booking_ref']} is {booking['status'].lower()}, so there is nothing to cancel.")
        return await run(f"Cancel my booking {booking['booking_ref']}", f"{PREFIX}{uuid4().hex}")
    return await guarded("request_cancellation", {"booking_ref": booking_ref}, work)
