"""Answers that need no search: saving preferences (P3.2) and travel-policy questions with citations (P3.3)."""

from langchain_core.messages import HumanMessage
from psycopg_pool import AsyncConnectionPool

from tripmate.agents.policy_agent import policy
from tripmate.agents.preference_agent import memory
from tripmate.orchestrator.nodes.common import done, request_of
from tripmate.orchestrator.state import TripState
from tripmate.shared.embeddings import EmbeddingError
from tripmate.shared.llm import LLMUnavailableError


def make_remember(pool: AsyncConnectionPool | None):
    async def remember(state: TripState, config) -> dict:
        prefs = request_of(state).preferences
        if not prefs:
            return done(state, "What should I remember? For example: \"I prefer aisle seats and no red-eye flights\".",
                        "needs_info")
        try:
            saved = await memory.save_preferences(pool, config["configurable"].get("user_id", "demo-user"), prefs)
        except EmbeddingError:
            return done(state, "I couldn't save that right now. Please try again in a minute.", "search_failed")
        return done(state, "Got it, I'll remember:\n\n" + "\n".join(f"- {t}" for t in saved) +
                    "\n\nYou can see or delete what I remember in the Preferences tab.", "preferences_saved")
    return remember


def make_policy_answer(pool: AsyncConnectionPool | None):
    async def policy_answer(state: TripState) -> dict:
        human = [m.content for m in state["messages"] if isinstance(m, HumanMessage)]
        question = request_of(state).question or (human[-1] if human else "")
        if pool is None:
            return done(state, "The travel policy isn't available here.", "unsupported")
        try:
            text, _ = await policy.answer_question(pool, question)
        except (LLMUnavailableError, EmbeddingError):
            return done(state, "I can't check the travel policy right now. Please try again in a minute.",
                        "search_failed")
        return done(state, text, "policy_answered")
    return policy_answer
