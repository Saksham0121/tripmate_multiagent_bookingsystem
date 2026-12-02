"""Context before search: the user's preferences (soft hints) and "like my X trip" references, from memory.

Memory text never reaches an LLM prompt here; only structured hints and the referenced stay are used by code.
"""

import logging

from langchain_core.messages import AIMessage
from langgraph.graph import END
from langgraph.types import Command
from psycopg_pool import AsyncConnectionPool

from tripmate.agents.policy_agent import policy
from tripmate.agents.preference_agent import memory
from tripmate.orchestrator.nodes import search
from tripmate.orchestrator.nodes.common import done, item_label, request_of
from tripmate.orchestrator.ranking import apply_policy_cabin
from tripmate.orchestrator.state import TripState
from tripmate.shared.embeddings import EmbeddingError
from tripmate.shared.llm import LLMUnavailableError
from tripmate.shared.schemas import FlightItem, HotelItem

log = logging.getLogger(__name__)


def make_context(pool: AsyncConnectionPool | None):
    async def context(state: TripState, config) -> Command:
        req, user_id = request_of(state), config["configurable"].get("user_id", "demo-user")
        ctx: dict = {"hints": {}, "like": {}, "policy": None, "notes": []}
        update: dict = {}
        if pool is not None:
            try:  # company policy first: it outranks everything (RULES.md #16); fail closed if it can't be read
                rules = await policy.get_rules(pool)
            except LLMUnavailableError:
                return Command(goto=END, update=done(
                    state, "I can't check the travel policy right now, so I won't search yet. Please try again in a "
                           "minute.", "search_failed"))
            ctx["policy"] = rules.model_dump(mode="json")
            items = []
            for item in req.items:
                if isinstance(item, FlightItem):
                    item, note = apply_policy_cabin(item, rules)
                    if note:
                        ctx["notes"].append(note)
                items.append(item)
            if ctx["notes"]:
                req = req.model_copy(update={"items": items})
                update["request"] = req.model_dump(mode="json")
            try:
                query = f"{req.request_type}: " + "; ".join(item_label(i) for i in req.items)
                ctx["hints"] = memory.merge_hints(await memory.recall(pool, user_id, query)).model_dump()
            except EmbeddingError:  # memory is a nice-to-have: search still works without it
                log.warning("preferences unavailable for this request")
            for item in req.items:
                if not (isinstance(item, HotelItem) and item.like_trip):
                    continue
                ref = await memory.find_reference(pool, user_id, item.like_trip)
                if ref is None:  # never guess which stay the user meant
                    return Command(goto=END, update={**update, "context": ctx, "status": "needs_info", "messages": [AIMessage(
                        f"I couldn't find your {item.like_trip} in your past stays. Which hotel was it, or should I "
                        "search without it?")]})
                ctx["like"][item.item_id] = ref.model_dump(mode="json")
        return Command(goto=search.plan_search({**state, **update, "context": ctx}), update={**update, "context": ctx})
    return context
