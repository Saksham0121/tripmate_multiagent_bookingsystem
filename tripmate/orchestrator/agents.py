"""The orchestrator's view of the other 7 agents: discovered from Agent Cards, called over A2A by skill id.

With AGENT_CARD_URLS set (compose / production) the cards are fetched over HTTP. Without it (tests, single-process
dev) every agent's A2A app runs in this process behind httpx.ASGITransport: still the real protocol, cards, tokens.
"""

from urllib.parse import urlsplit

import httpx
from psycopg_pool import AsyncConnectionPool

from tripmate.agents.booking_agent import payments, sandbox, sandbox_pay
from tripmate.agents.booking_agent import server as booking
from tripmate.agents.flight_agent import server as flight
from tripmate.agents.hotel_agent import adk_agent as hotel  # Google ADK (P3.8)
from tripmate.agents.notification_agent import server as notification
from tripmate.agents.policy_agent import server as policy
from tripmate.agents.preference_agent import server as preference
from tripmate.agents.price_agent import server as price
from tripmate.shared.a2a_client import AgentDirectory
from tripmate.shared.agent_auth import ISSUER
from tripmate.shared.config import get_settings
from tripmate.shared.embeddings import EmbeddingError
from tripmate.shared.llm import LLMUnavailableError
from tripmate.shared.serpapi_client import SearchError

# name -> (app factory, dev port)
AGENTS = {
    "preference-agent": (preference.app, 8801), "policy-agent": (policy.app, 8802), "flight-agent": (flight.app, 8803),
    "hotel-agent": (hotel.app, 8804), "price-agent": (price.app, 8805), "booking-agent": (booking.app, 8806),
    "notification-agent": (notification.app, 8807),
}
# Errors that cross the A2A boundary keep their type, so saga/payment code handles them as before.
ERRORS: dict[str, type[Exception]] = {
    "ProviderError": sandbox.ProviderError, "BookingNotFound": sandbox.BookingNotFound,
    "PaymentError": payments.PaymentError, "GatewayError": sandbox_pay.GatewayError, "SearchError": SearchError,
    "EmbeddingError": EmbeddingError, "LLMUnavailableError": LLMUnavailableError, "PermissionError": PermissionError,
}
# Reads and quotes only: safe to retry once after a transport error. Never creates/cancels/refunds (RULES.md #9).
RETRY = frozenset({"search_flights", "search_hotels", "reprice_flight", "reprice_hotel", "hotel_address", "check_budgets",
                   "refund_quote", "change_quote", "get_booking", "list_bookings", "payment_for", "recall_hints",
                   "find_reference", "rank_like", "list_memories", "get_rules", "list_notifications"})


def local_url(name: str) -> str:
    return f"http://{name}.internal"


def directory(pool: AsyncConnectionPool | None, issuer: str = ISSUER) -> AgentDirectory:
    urls = [u.strip() for u in get_settings().agent_card_urls.split(",") if u.strip()]
    if urls:
        return AgentDirectory(urls, errors=ERRORS, retry_skills=RETRY, issuer=issuer)
    apps = {local_url(n): factory(pool, local_url(n)) for n, (factory, _) in AGENTS.items()}

    def transport_for(url: str) -> httpx.AsyncBaseTransport:
        parts = urlsplit(url)
        return httpx.ASGITransport(app=apps[f"{parts.scheme}://{parts.netloc}"])
    return AgentDirectory(list(apps), transport_for, ERRORS, RETRY, issuer)
