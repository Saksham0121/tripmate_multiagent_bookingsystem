"""Answers that need no search: saving preferences (P3.2) and travel-policy questions with citations (P3.3)."""

from langchain_core.messages import HumanMessage

from tripmate.orchestrator.nodes.common import done, request_of
from tripmate.orchestrator.state import TripState
from tripmate.shared.embeddings import EmbeddingError
from tripmate.shared.llm import LLMUnavailableError


def make_remember(agents):
    async def remember(state: TripState, config) -> dict:
        prefs = request_of(state).preferences
        if not prefs:
            return done(state, "What should I remember? For example: \"I prefer aisle seats and no red-eye flights\".",
                        "needs_info")
        try:
            saved = (await agents.call("save_preferences", {"preferences": [p.model_dump() for p in prefs]},
                                       user_id=config["configurable"].get("user_id", "demo-user")))["saved"]
        except EmbeddingError:
            return done(state, "I couldn't save that right now. Please try again in a minute.", "search_failed")
        return done(state, "Got it, I'll remember:\n\n" + "\n".join(f"- {t}" for t in saved) +
                    "\n\nYou can see or delete what I remember in the Preferences tab.", "preferences_saved")
    return remember


def make_policy_answer(agents):
    async def policy_answer(state: TripState) -> dict:
        human = [m.content for m in state["messages"] if isinstance(m, HumanMessage)]
        question = request_of(state).question or (human[-1] if human else "")
        try:
            text = (await agents.call("answer_policy_question", {"question": question}))["text"]
        except (LLMUnavailableError, EmbeddingError):
            return done(state, "I can't check the travel policy right now. Please try again in a minute.",
                        "search_failed")
        return done(state, text, "policy_answered")
    return policy_answer
