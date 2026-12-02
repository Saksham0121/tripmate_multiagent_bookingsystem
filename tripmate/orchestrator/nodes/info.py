"""Answers that need no search: saving preferences (P3.2); policy questions arrive with P3.3."""

from psycopg_pool import AsyncConnectionPool

from tripmate.agents.preference_agent import memory
from tripmate.orchestrator.nodes.common import done, request_of
from tripmate.orchestrator.state import TripState
from tripmate.shared.embeddings import EmbeddingError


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
