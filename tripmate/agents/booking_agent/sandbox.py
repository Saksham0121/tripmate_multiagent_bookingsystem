"""TripMate Sandbox Provider: simulated airline booking for demo mode. Nothing real is booked.

Idempotency (RULES.md #9): the ledger row is written PENDING before "calling the provider"; a repeated
key returns the existing booking instead of creating a new one.
"""

import secrets
import string

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from tripmate.agents.price_agent.pricing import offer_price
from tripmate.shared.config import get_settings
from tripmate.shared.schemas import FlightOffer, HotelOffer, Money

ALPHABET = string.ascii_uppercase + string.digits


async def reprice(offer: FlightOffer | HotelOffer) -> Money:
    # Sandbox prices don't move unless a demo scenario switch says so (Phase 4, P4.4).
    return offer_price(offer)


async def confirm(pool: AsyncConnectionPool, offer: FlightOffer | HotelOffer, user_id: str, idempotency_key: str,
                  amount: Money | None = None) -> str:
    """`amount` = what the traveller pays for this item (flights: fare x passengers); defaults to one fare."""
    kind, price = ("flight" if isinstance(offer, FlightOffer) else "hotel"), amount or offer_price(offer)
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO bookings (idempotency_key, user_id, mode, status, provider, kind, item, price_minor, currency)
               VALUES (%s, %s, %s, 'PENDING', 'sandbox', %s, %s, %s, %s)
               ON CONFLICT (idempotency_key) DO NOTHING""",
            (idempotency_key, user_id, get_settings().tripmate_mode, kind, Jsonb(offer.model_dump(mode="json")),
             price.amount_minor, price.currency),
        )
        ref = "DEMO-" + "".join(secrets.choice(ALPHABET) for _ in range(6))
        # Only the first caller moves PENDING -> CONFIRMED; everyone else reads that result.
        await conn.execute(
            """UPDATE bookings SET status='CONFIRMED', booking_ref=%s, updated_at=now()
               WHERE idempotency_key=%s AND status='PENDING'""",
            (ref, idempotency_key),
        )
        row = await (await conn.execute(
            "SELECT booking_ref, status FROM bookings WHERE idempotency_key=%s", (idempotency_key,)
        )).fetchone()
    if row["status"] != "CONFIRMED":
        raise RuntimeError(f"booking {idempotency_key} is {row['status']}")
    return row["booking_ref"]
