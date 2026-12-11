# TripMate: Components, How They Work, and Why These Tools

> Covers **Part 2 (Component Questions)** of `TripMate_Interview_Question.md`.
> Each section has the same structure: **what it does → how it works here → the interview questions → why this tool and not the alternative.**
> Architecture, flow and scenarios are in [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 1. LangGraph: the orchestrator

### What it does
LangGraph runs the trip as a **state machine**: nodes are steps (parse intent, search, rank, approve, pay, book), edges are transitions, and a typed `TripState` is passed through and **saved after every step** by a checkpointer.

### How it works here
- `StateGraph(TripState)` with nodes from ARCHITECTURE §4–6.
- **Parallel nodes**: one node fans out to `flight_search`, `hotel_search` and `fx_rate`. They run in the same superstep, and their writes merge through reducers (`Annotated[list, add]`). A join node waits for all three. For a dynamic number of branches (say, one per provider), use `Send(...)`.
- **Conditional edges**: `add_conditional_edges("budget_check", route_budget, {...})`, where `route_budget` is a plain Python function that reads state.
- **Retries**: per-node `RetryPolicy(max_attempts=3, backoff_factor=2, retry_on=TransientError)` on search nodes. Never on payment or booking nodes; those use idempotency instead (§4).
- **Checkpointer**: `PostgresSaver` / `AsyncPostgresSaver` from `langgraph-checkpoint-postgres`, keyed by `thread_id` (one per trip).

### Q: How do you add human approval before payment?
```python
from langgraph.types import interrupt, Command

def human_approval(state: TripState):
    decision = interrupt({            # pauses here; state is checkpointed
        "type": "approve_booking",    # the UI renders this as the Approval card
        "items": state["selected"],   # item_id -> offer (flights, hotels)
        "total": total(state),        # computed by code, in paise
    })
    return {"approval": decision["action"],
            "approved_total": total(state)}

graph = builder.compile(checkpointer=PostgresSaver(pool))

# later, from the API when the user taps "Approve":
graph.invoke(Command(resume={"action": "approved"}),
             config={"configurable": {"thread_id": trip_id}})
```
Key facts:
- `interrupt()` needs a checkpointer. Without one there is nothing to resume from.
- The paused trip costs a DB row, not a running process. The user can approve hours later, from another device.
- **Gotcha**: on resume, the node runs **again from the top** and `interrupt()` returns the resume value. So no side effects may come *before* `interrupt()` in the same node. Payment is a separate node *after* approval.
- Approval is checked again in code (`state["approval"] == "approved"`) in the payment node: defence against a bug in routing.

### Q: How do you resume after a crash mid-booking?
1. Checkpoints are written after every superstep to Postgres. Use `durability="sync"` for the booking phase so the checkpoint is committed before the next step starts.
2. A crashed worker's trip is found by a **sweeper** (trips with `status="booking"` and no heartbeat for N seconds) and re-invoked with `graph.invoke(None, config)` on the same `thread_id`. LangGraph continues from the last completed node.
3. The node that was running when the crash happened **runs again**. That's safe only because every side-effect node is idempotent:
   - Before calling the booking provider (Sandbox/Duffel) or Razorpay, the Booking Agent writes a ledger row `(idempotency_key, status=PENDING)`.
   - On re-run it sees `PENDING`, **queries the provider** for an order with that reference first, and only creates one if none exists.
4. Checkpoints alone don't keep a dead process running. For very long or high-value workflows, Temporal's LangGraph integration adds process-level durable execution. Not needed here: the steps are short and idempotent, and the sweeper handles crashes.

### Q: How do you prevent an infinite loop between the Budget and Hotel agents?
Four guards, from strongest to weakest:
1. **Loop counter in state**: `retry_count` increments on every `relax_and_research`. The conditional edge routes to `ask_user` when `retry_count >= 2`.
2. **Progress check**: each relaxation must change something. `relaxations_applied` lists what was loosened (`"widen_time_window"`, `"drop_airline_preference"`, `"hotel_radius_10km"`). If there's nothing left to relax, stop. Same query twice = no progress = exit.
3. **Graph-level `recursion_limit`** in the run config (for example 25 supersteps). LangGraph raises `GraphRecursionError`, which we catch and turn into "I couldn't find options within budget; here's the closest."
4. **Hard constraints never relax**: budget, date, policy. Only soft preferences do. The loop is bounded by the number of soft preferences.

### Why LangGraph and not the alternatives
| Alternative | Why not here |
|---|---|
| **CrewAI** | Role/task abstraction is quick to start, but control flow (conditional loops, exact retry semantics, pausing mid-graph for days) is less explicit. Booking needs exact control |
| **AutoGen / AG2** | Conversation-driven: agents chat until done. Hard to guarantee "payment only after approval" and hard to audit |
| **Temporal alone** | Best-in-class durable execution, but no LLM/agent primitives, and heavier to run. Can be added under LangGraph later |
| **Hand-written state machine** | You'd rebuild checkpointing, interrupts, parallel merges and streaming |
| **LangGraph** ✅ | Explicit graph (auditable), typed state, parallel supersteps with reducers, conditional edges, `interrupt()` and Postgres checkpointing built in, streaming to the UI, first-class Langfuse/LangSmith tracing. It is also a mandatory component |

---

## 2. Vector DB: memory and policy

### What we store (and what we never store)
| Collection (table) | Content | Metadata (filter columns) |
|---|---|---|
| `user_memory` | Preferences ("aisle seat", "no red-eye"), trip summaries ("Goa, Mar 2026: 4★ beach resort, pool, ₹4,500/night, rated 5/5") | `user_id`, `kind` (preference/trip/hotel_stay), `city`, `trip_date`, `star_rating`, `price_per_night_minor`, `amenities[]`, `rating` |
| `policy_chunks` | Travel policy documents, chunked | `org_id`, `doc_id`, `section`, `effective_from`, `version` |
| `hotel_profiles` (optional) | Embedded descriptions of hotels the user stayed in | `hotel_id`, `city`, `stars`, `amenities[]` |

**Never stored in the vector DB**: live prices, seat availability, booking state, payment data. See the "live prices" question below.

### Choice: PostgreSQL + pgvector
We already run Postgres for the LangGraph checkpointer and the bookings ledger. pgvector puts vectors in the same database:
- one service to deploy, back up, secure and monitor;
- `WHERE user_id = $1` is a normal SQL filter, so tenant isolation is simple, and you can add row-level security;
- memory writes and booking writes commit in **one transaction** (the trip is saved to memory only if the booking succeeded);
- hybrid search: `tsvector` full-text + vector, fused with Reciprocal Rank Fusion in one SQL query.

Cosine distance, 768 dimensions. **No HNSW index on `user_memory`** (removed 2026-12-11): every recall filters by
`user_id` and `kind`, and HNSW returns its ~40 nearest rows of *all* users before that filter runs. Once one user had
many memories Postgres chose the HNSW plan and a recall of their 3 past stays returned 0. A user has a few hundred
rows at most, so the `(user_id, kind)` btree plus an exact sort is correct and fast. (pgvector ≥ 0.8's
`hnsw.iterative_scan` is the fix if per-user data ever grows to tens of thousands of rows.) `policy_chunks` keeps
its HNSW index: one policy version, no per-user filter.
```sql
CREATE TABLE user_memory (
  id bigserial PRIMARY KEY,
  user_id uuid NOT NULL,
  kind text NOT NULL,
  city text, trip_date date, star_rating int, price_per_night_minor bigint,
  amenities text[], content text NOT NULL,
  embedding vector(768) NOT NULL
);
CREATE INDEX ON user_memory (user_id, kind);  -- exact search within one user's rows
```

### Embedding model: `gemini-embedding-001`, truncated to 768 dims
- Free through Google AI Studio, GA, 100+ languages (Indian users mix Hindi and English).
- Trained with Matryoshka representation learning: you can ask for 768 dims instead of 3072, giving 4× smaller vectors with small quality loss. Fine for this data size.
- Same API key and SDK as the LLM: one less vendor.
- Use `task_type="RETRIEVAL_DOCUMENT"` when storing and `"RETRIEVAL_QUERY"` when searching. *(As built, Phase 3: called through Gemini's OpenAI-compatible `/embeddings` endpoint, which has no `task_type`; tested at 768 dims. Switch to the native endpoint if retrieval quality needs it.)*
- Risk: free-tier 429s were reported in 2026. Mitigation: embed once on write (trips and policies change rarely), cache query embeddings, and the self-hosted fallback below.
- **Self-hosted alternative** (no API limits, data stays in-house): **BGE-M3** (dense + sparse in one model, multilingual) or **Qwen3-Embedding** (Apache 2.0, top of MTEB in 2026). Choose this when traffic is high or data can't leave your infrastructure.

### Q: "Same kind of hotel as my Goa trip"
Two-step retrieval: **find the reference, then search by its features**. A plain vector search for the sentence would match the *words* "Goa trip", not the hotel's characteristics.

1. **Resolve the reference** (metadata filter, not semantic):
   `SELECT ... FROM user_memory WHERE user_id=$1 AND kind='hotel_stay' AND city ILIKE 'goa%' ORDER BY trip_date DESC LIMIT 1`
   → "Taj Holiday Village, 4★, beach, pool, spa, ₹4,500/night, rated 5/5."
   If there were several Goa trips, ask which one (or take the highest-rated).
2. **Build a profile**: structured attributes (`stars=4`, `amenities ⊇ {pool}`, price band ₹3,500–5,500) + the embedding of its description.
3. **Search live hotel options** (from the Hotel Agent, near DEL airport) and rank:
   - hard filters from structured attributes first (stars ≥ 4, within budget);
   - then cosine similarity between each live hotel's description embedding and the Goa hotel profile;
   - **top-k = 5** to the ranker; **top-3** shown to the user, each with a short reason ("4★ with pool, like your Goa stay").

**Chunking**:
- Memory items are short and self-contained. **One item = one chunk** (one trip summary, one preference). Splitting a 3-sentence trip summary loses context.
- Policy documents: split by **section heading** (Markdown/PDF structure), ~300–500 tokens per chunk with ~50-token overlap, and prefix each chunk with its heading path ("Travel Policy › Air › Domestic") so it carries context.
- **top-k**: memory k=5 (small corpus, filtered by user); policy k=4–6, then optionally re-rank. Always filter by `user_id` / `org_id` **before** the similarity search so one user can never retrieve another user's memories.

### Q: Why is a vector DB wrong for live prices?
1. **Prices change by the minute**; embeddings are a snapshot. A stale ₹5,420 that is really ₹6,100 now leads to a bad booking.
2. **Similarity is not equality.** "₹5,420" and "₹5,240" embed almost identically. Vector search can't do `price < 6000`, and doesn't sort numerically.
3. **No source of truth.** The airline's API decides the price at booking time (hence `reprice`).
4. Prices are structured numeric data → SQL or the live API, with at most a short-TTL cache (Redis, 2–5 min) for search, **always re-validated before payment**.

### Why pgvector and not the alternatives
| Alternative | Why not (here) | When I'd switch |
|---|---|---|
| **Qdrant** | Better filtered-HNSW and built-in hybrid (dense + sparse) search, but it's another service with its own auth, backups and network boundary | Tens of millions of vectors, or heavy hybrid/filter workloads where pgvector latency is measured to be too high |
| **Pinecone** | Managed, simple, but data leaves your infra, costs grow, vendor lock-in | Team with no ops capacity at all |
| **Chroma** | Great for prototypes; weaker for multi-tenant production and HA | Local experiments |
| **Weaviate / Milvus** | Powerful, heavy to run for a small memory store | Very large multimodal corpora |
| **pgvector** ✅ | Our data is small per user (hundreds of rows), filter-first, needs transactions with bookings, and Postgres is already required by the checkpointer | — |

---

## 3. LLM API

### Choice
- **Primary: Gemini Flash (current GA version)** on the free tier. Most generous free quota of the major providers, native **JSON-schema structured output** (`response_mime_type="application/json"` + `response_json_schema`, Pydantic supported by the SDK), function calling, long context, OpenAI-compatible endpoint available.
- **Fallback: Groq `openai/gpt-oss-120b`**. Free, very fast, separate quota (~30 RPM / ~1,000 RPD per model). Groq's Llama 3.x models are being retired in favour of gpt-oss, so don't build on them.
- Both through LangChain chat models so the graph code never changes: `primary.with_structured_output(TripIntent).with_fallbacks([groq.with_structured_output(TripIntent)])`.
- **Paid production upgrade**: Claude Sonnet 5.5 (best tool-use and instruction-following, needed when the explanations or policy reasoning get harder) or a paid Gemini tier. The adapter makes this a config change.
- Rejected: **Mistral** (free API access reported removed / region-gated in late 2026), **OpenRouter `:free`** (shared, unpredictable limits), **OpenAI** (no meaningful free tier).
- Verify exact model IDs in Google AI Studio and the Groq console; names change monthly.

### Q: Where should the LLM be used, and where not?
| Use the LLM ✅ | Do NOT use the LLM ❌ |
|---|---|
| Intent extraction from free text ("morning", "near the airport", Hinglish) | Price arithmetic, totals, currency conversion (use `Decimal` / integer paise) |
| Asking clarifying questions | Budget comparison (`price <= budget`) |
| Extracting rules from policy documents (with citations) | Filtering by time window, stops, airline |
| Explaining trade-offs ("₹420 cheaper but lands 2 h later") | Sorting / picking "cheapest" |
| Summarizing a trip for memory | Generating flight numbers, PNRs, prices, offer IDs |
| Query rewriting for retrieval | Deciding to pay or book |
| Fuzzy matching ("the Goa one") | Idempotency, retries, saga logic |

Rule: **the LLM translates between human language and structured data; code does everything with consequences.**

### Q: How do you get structured JSON output?
1. **Schema-enforced decoding**: Pydantic model → JSON schema → provider's structured-output mode (Gemini `response_json_schema`, Groq/OpenAI `json_schema`). The model *cannot* emit invalid JSON for the schema.
2. **Validate anyway**: `TripIntent.model_validate_json(...)` plus business validators (IATA code exists, date is in the future, budget > 0).
3. **Use enums and `Literal`s** for closed sets (`time_window`) so code, not the model, maps "morning" → hours.
4. **Allow "unknown"**: include `missing_fields` so the model reports gaps instead of inventing values.
5. **On validation failure**: one repair retry with the error message, then ask the user.

### Q: Rate limits, cost, and hallucinated flight numbers
**Rate limits**
- Exponential backoff with jitter on 429/503, respecting `Retry-After` (`tenacity`).
- Provider fallback (Gemini → Groq) on 429 after retries.
- Gateway-side per-user rate limit and a global token bucket in Redis so one user can't drain the quota.
- Queue requests instead of failing at peaks.

**Cost**
- The LLM is called ~3–4 times per trip (intent, policy extraction (cached per policy version), explanation, trip summary), not on every node.
- Small/Flash models for extraction; bigger only for hard reasoning.
- Cache: intent results for identical text, policy rules per `doc_version`, embeddings.
- Trim context: send the top 5 ranked options to the explanation step, not 200 raw offers.
- Track token cost per trip in Langfuse; alert on outliers.

**Hallucinated flight numbers**
- The LLM **never produces identifiers**. It receives options with `offer_id`s and may only *reference* them.
- Any LLM-chosen `offer_id` is checked: `assert chosen in {o.offer_id for o in state["ranked_flights"]}`.
- Explanations are rendered from **templates filled by code** for facts (flight number, times, price); the LLM only writes the connecting sentence. Optionally, regex every flight number and price in the LLM text and check it exists in state; regenerate if not.
- Booking uses the `offer_id` from state, never a value parsed from LLM text.

---

## 4. Communication

### Q: LangGraph state vs Redis Pub/Sub vs Kafka vs direct HTTP
| Mechanism | Delivery | Best for | In TripMate |
|---|---|---|---|
| **LangGraph state** | In-process, checkpointed | Steps inside one workflow that share context | Orchestrator's nodes pass `TripState` |
| **Direct HTTP (A2A JSON-RPC / SSE)** | Synchronous request/response, streaming | "I need an answer to continue" calls between services | Orchestrator → Flight / Hotel / Price / Policy / Booking agents |
| **Redis Pub/Sub** | Fire-and-forget, **lost if no one is listening**, no replay | Ephemeral signals (live "typing…"/progress to a connected UI) | Only UI progress events; **never** for anything that must arrive |
| **Redis Streams** | Persistent, consumer groups, ack, replay | Durable async jobs at moderate scale | `trip.events` → Notification Agent (booking confirmed, refund done) |
| **Kafka** | Durable, partitioned, high-throughput, long retention | Event sourcing, analytics, many consumers, very high volume | Not on day one. Add when audit/analytics consumers multiply or volume reaches millions of events/day |

Why Redis Streams over Pub/Sub for notifications: a confirmation email must survive a Notification Agent restart. Pub/Sub would drop it. Why not Kafka yet: it's heavy to run, and Redis is already in the stack for caching and rate limiting.

**Outbox pattern** for reliability: the Booking Agent writes `booking_confirmed` into an `outbox` table in the same Postgres transaction as the booking row. A relay publishes outbox rows to Redis Streams. No "booked but never notified" gap.

**User communication** (web UI only for now; Telegram removed):
- **AG-UI over SSE** between the orchestrator and the Next.js/CopilotKit UI: streamed text, progress events, state updates (cards) and interrupts (approval card). SSE rather than WebSockets because traffic is mostly server → browser, it works through proxies, and reconnects automatically.
- **In-app notifications**: Notification Agent writes to a `notifications` table and pushes over SSE (bell icon), so a user who closed the tab sees them on return.
- **Email** via **Resend** (free tier 3,000/month, 100/day) for the confirmation/itinerary copy.
- SMS/WhatsApp/Telegram can be added later as extra Notification Agent channels without touching the graph.

### Q: Message schema between Flight and Price agents
Sent as the data part of an A2A message. Versioned and self-describing.

```json
{
  "schema": "tripmate.flight_offers.v1",
  "message_id": "0f3c3c9e-1b2a-4c1e-9d3b-6a2f0e7c1a11",
  "correlation_id": "trip_7b1e...",          // = LangGraph thread_id
  "causation_id": "msg_search_request_...",   // message that caused this one
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "sender": "flight-agent@1.4.0",
  "recipient": "price-agent",
  "created_at": "2026-12-02T10:15:30Z",
  "payload": {
    "search": { "origin": "BOM", "destination": "DEL", "date": "2026-12-15",
                "max_stops": 0, "time_window": {"from": "05:00", "to": "11:59"} },
    "offers": [
      {
        "offer_id": "off_0000AbCdEf",
        "provider": "duffel",
        "airline": { "iata": "6E", "name": "IndiGo" },
        "flight_number": "6E2155",
        "departs_at": "2026-12-15T07:10:00+05:30",
        "arrives_at": "2026-12-15T09:20:00+05:30",
        "stops": 0,
        "cabin": "economy",
        "fare_brand": "Saver",
        "baggage": { "checked_kg": 15, "cabin_kg": 7 },
        "price": { "amount_minor": 542000, "currency": "INR",
                   "taxes_included": true },
        "expires_at": "2026-12-02T10:45:30Z"
      }
    ],
    "partial": false,
    "provider_errors": []
  }
}
```
Design notes: integer `amount_minor` (no float rounding), ISO-8601 with timezone, `expires_at` so the Price Agent knows the quote is perishable, `partial` + `provider_errors` so a failed provider doesn't look like "no flights", `schema` version so both sides can evolve.

### Q: How do you make retries idempotent so a ticket is never booked twice?
1. **Idempotency key per side effect**, deterministic from the workflow, not random per attempt:
   `key = sha256(thread_id + ":" + step + ":" + offer_id + ":" + approval_version)`.
   Retrying the same step produces the same key.
2. **Ledger table with a unique constraint**:
   `bookings(idempotency_key UNIQUE, status, provider_ref, request_hash, response)`.
   - Insert `PENDING` *before* calling the provider (insert conflict ⇒ someone already did or is doing it).
   - On retry with `PENDING`: **look up at the provider first** (by our reference/metadata), then create only if missing.
   - `CONFIRMED` ⇒ return the stored response, don't call the provider.
3. **Pass the key to the provider** where supported: Razorpay order `receipt` (unique per order) and refund `X-Refund-Idempotency` header; Duffel orders created from one `offer_id` plus our reference stored in order metadata for lookup.
4. **Retry only what's safe**: GET/search retried freely; POST create-order retried only through the ledger path above; never blind-retry on timeout (a timeout doesn't mean it failed).
5. **Webhooks are at-least-once**: dedupe Razorpay webhooks on `x-razorpay-event-id`.
6. **Single writer per trip**: LangGraph runs one step per `thread_id` at a time; a Postgres advisory lock on `thread_id` stops two workers resuming the same trip.

---

## 5. Third-party APIs

### Q: Which APIs?
| Need | Chosen (free) | Why | Rejected |
|---|---|---|---|
| Flight **search, real prices** | **SerpApi Google Flights** (250 searches/month free) | Real Google Flights data for Indian domestic routes, JSON, self-serve key | Amadeus Self-Service (**closed 17 Jul 2026**); Skyscanner/Kiwi (partner approval); RapidAPI scrapers (unreliable, ToS risk) |
| Hotel **search, real data** | **SerpApi Google Hotels** (`engine=google_hotels`, same 250/month quota) | Real hotels and prices near DEL airport; same key and adapter style as flights | Duffel Stays (access needs contacting Duffel), Booking.com Demand sandbox (very few test properties) |
| Flight & hotel **booking (demo mode)** | **TripMate Sandbox Provider** (our own simulated provider, ARCHITECTURE §1A) | Lets us "book" the exact real offer the user saw; issues `DEMO-` PNRs; supports change/cancel/refund; scenario switches for Part 3 demos. Nothing real is booked | Duffel test mode as the default: its test airline (ZZ) has unrealistic schedules/prices and won't match "IndiGo or Air India" |
| Booking **when live** | **Duffel** (flights + Stays), pay-as-you-go, no upfront fee; `duffel_test` available now to prove the integration | Real booking contract: offer → reprice → order → change → cancel/refund | Amadeus Enterprise (sales contract), GDS (Sabre/Travelport: approval needed) |
| Payment | **Razorpay test mode** (demo: test cards / test UPI, no money moves) | INR, UPI, cards, netbanking; Orders API + Checkout keeps card data off our servers; documented retry/idempotency guidance; same endpoints in test and live | Stripe (new Indian business onboarding is restricted; weaker UPI); PayU/Cashfree (fine, but less clear docs) |
| Currency | **Frankfurter v2** (`api.frankfurter.dev/v2`, no key) | Free, open source, reference rates incl. INR; can self-host | exchangerate.host / Fixer (keys and limits); live FX feeds (paid). Note: reference rates, fine for display, not for settlement |
| Airport coordinates | Static dataset (OurAirports, public domain) loaded once | No API needed | Geocoding APIs |

### Q: Failures, timeouts, rate limits, different response formats
- **Adapter layer (anti-corruption layer)**: each provider has an adapter that converts its response into our Pydantic models (`FlightOffer`, `HotelOffer`, `Money`). Agents and the LLM only see our schema. Adding a provider = one adapter.
- **Timeouts on every call** (`httpx`: connect 3 s, read 10 s for search, longer for order creation) and an overall deadline per search fan-out. Return partial results (`partial: true`) instead of waiting forever.
- **Retries** (`tenacity`): exponential backoff + jitter, only on 429/5xx/network errors and only for idempotent calls, honour `Retry-After`.
- **Circuit breaker** per provider: after N consecutive failures, skip the provider for 30–60 s and use another one if configured (SerpApi ↔ Duffel once live), or serve cached results.
- **Rate limiting**: a Redis token bucket per provider sized to its quota; cache search results for 2–5 minutes per `(route, date, filters)` and coalesce identical concurrent searches.
- **Errors are data**: provider errors go into `state["errors"]` with provider, code and retryable flag, so the graph can decide (ask user, try other provider) rather than crash.
- **Contract tests**: record real responses (test mode) as fixtures; run adapter tests in CI so a provider format change is caught.

### Q: Keeping API keys and payment data safe (never pass card data through the LLM)
- **Card data never touches our backend, let alone the LLM.** Razorpay Checkout runs in the user's browser/app; the card goes straight to Razorpay. We receive only `razorpay_payment_id`, `order_id` and a signature, which we **verify with HMAC** server-side. This also keeps us mostly out of PCI-DSS scope.
- **Secrets**: provider keys live in a secret manager (local `.env` in dev, git-ignored), injected as env vars at runtime, rotated, never in prompts, state, logs or traces.
- **Least privilege per agent**: only the Booking Agent has Duffel order keys and Razorpay secret; the Flight/Hotel agents get search-scoped access where the provider allows it; the orchestrator has none.
- **LLM sees no secrets and no PII it doesn't need**: send city, dates and preferences, not phone numbers or passport data. Passenger details are filled into the booking request by code from the user profile.
- **Redact in observability**: Langfuse masking for emails, phones, names; never log request bodies of payment/booking calls.
- **Webhook security**: verify Razorpay signature, check event IDs, accept only from expected endpoints.
- **Test vs live separation**: different keys, different environments, a startup assertion that refuses `live` keys outside production.

---

## 6. A2A (Agent-to-Agent protocol)

### What it is
A2A is an open protocol (started by Google, now under the Linux Foundation, v1.0 in 2026) for **agents to discover and call other agents** over HTTP, whatever framework they're built with. Transport bindings: JSON-RPC 2.0 over HTTP, gRPC, and HTTP+JSON/REST; streaming over Server-Sent Events; push notifications through webhooks for long tasks. Official SDKs: Python (`a2a-sdk`), JS, Java, Go, .NET.

### Q: What is an Agent Card, and how does the Orchestrator discover the Flight Agent?
An **Agent Card** is a JSON document describing an agent: name, description, endpoint URL, supported transports, capabilities (streaming, push notifications), **skills** (what it can do, with input/output modes and examples), and **security schemes** (how to authenticate). In v1.0 cards can be **digitally signed** so callers can verify who published them.

It is served at a well-known URL: `https://flight-agent.tripmate.internal/.well-known/agent-card.json`

```json
{
  "name": "TripMate Flight Agent",
  "description": "Searches and quotes domestic and international flights.",
  "url": "https://flight-agent.tripmate.internal/a2a",
  "version": "1.4.0",
  "capabilities": { "streaming": true, "pushNotifications": false },
  "defaultInputModes": ["application/json", "text/plain"],
  "defaultOutputModes": ["application/json"],
  "skills": [{
    "id": "search_flights",
    "name": "Search flights",
    "description": "Search flights by route, date, stops, time window and airline.",
    "tags": ["flights", "search", "india"],
    "examples": ["BOM to DEL on 15 Dec, non-stop, morning"]
  }],
  "securitySchemes": { "oauth2": { "type": "oauth2", "flows": { "clientCredentials": {
      "tokenUrl": "https://auth.tripmate.internal/token", "scopes": { "flights.search": "" } } } } },
  "security": [{ "oauth2": ["flights.search"] }]
}
```
**Discovery** options, from simplest:
1. **Static config**: the orchestrator has a list of agent base URLs; on startup it fetches each card and caches it (refresh every few minutes). Enough for one company.
2. **Registry**: a small internal registry (or a cloud agent registry) where agents register their card; the orchestrator queries by skill tag (`"flights"`). Needed when many teams publish agents.
3. The orchestrator **routes by skill**, not by hard-coded agent names, so a new Flight Agent version is picked up by changing the card.

### Q: A different team builds the Hotel Agent on another framework. How does A2A connect it?
- The Hotel team builds with, say, **Google ADK** (or CrewAI, or plain Java). They expose it through their framework's A2A server adapter (ADK, CrewAI, LangGraph and others ship one) or the A2A SDK directly, and publish an Agent Card with a `search_hotels` skill.
- Our orchestrator uses the **A2A client** from `a2a-sdk`: fetch card → authenticate per its `securitySchemes` → send a message with a JSON data part (our `HotelSearchRequest` schema) → receive a Task whose artifacts hold hotel offers.
- Neither side knows or cares about the other's framework, language, LLM or prompts. The contract is: **Agent Card + message/artifact schemas** (we version the JSON schema of the data parts, like `tripmate.hotel_offers.v1`).
- Each side keeps its internals opaque. That's a feature: the Hotel team can change models or frameworks without coordinating.

### Q: Task lifecycle: submitted → working → input-required → completed
Using the Hotel Agent as the example:

| State | What happens |
|---|---|
| **submitted** | Orchestrator sends `message/send` (or `message/stream`) with the search request. Hotel Agent creates a Task with an id and acknowledges |
| **working** | Hotel Agent searches hotels (SerpApi Google Hotels in demo mode). If streaming, it sends status updates over SSE ("found 23 hotels, ranking…") |
| **input-required** | It needs something it doesn't have, e.g. "2 hotels match equally: prefer breakfast included or free cancellation?" It pauses and returns the question. The orchestrator answers from preferences, or turns it into a LangGraph `interrupt()` to the user, then sends a new message **with the same `taskId`/`contextId`** to continue |
| **completed** | Results returned as an **artifact** (JSON hotel offers). Task is terminal |

Other states: `failed`, `canceled` (orchestrator cancels, e.g. the user changed the date), `rejected` (agent refuses), `auth-required`. Terminal states can't be restarted; a follow-up uses a new task in the same context. Long tasks can use **push notifications** (webhook) instead of holding a stream open.

Mapping to LangGraph: the A2A `taskId` is stored in `TripState`, so if the orchestrator crashes it can resume and poll `tasks/get` instead of starting a new search.

### Q: How does A2A differ from MCP, and where would you use each?
| | **MCP** (Model Context Protocol) | **A2A** |
|---|---|---|
| Connects | an LLM app/agent ↔ **tools, data, prompts** | an agent ↔ **another agent** |
| The other side is | a passive capability (function call, resource read) | an autonomous peer with its own reasoning, state and LLM |
| Interaction | single call → result | multi-turn task with lifecycle, streaming, `input-required` |
| Opacity | tool schema fully exposed to the caller's LLM | internals hidden; only skills are advertised |
| Example in TripMate | Flight Agent's LLM calls a `duffel_search` tool exposed by an MCP server; Policy Agent reads policy docs through an MCP resource | Orchestrator delegates "find hotels near DEL" to the Hotel Agent |

Rule of thumb: **MCP for tools (vertical: agent → its capabilities), A2A for delegation (horizontal: agent → agent).** They complement each other. In v1 of TripMate, tools are plain Python functions inside each agent (no need for MCP until a tool is shared across teams or LLM clients); A2A is used between agents because that's where the team and framework boundary is.

*As built (Phase 5):* TripMate itself is now an **MCP server** for the owner's MCP clients (Claude Desktop / Claude Code, stdio). That is the "shared with LLM clients" case: MCP faces the outside LLM app, A2A stays between our agents. The MCP server signs its own agent tokens (`iss=tripmate-mcp`) and agents allow that issuer only read and memory scopes, so the external LLM can search and plan but never book, pay, cancel or refund. See ARCHITECTURE §13.

### Q: How do agents authenticate to each other?
- **Declared in the Agent Card** (`securitySchemes`): A2A reuses standard HTTP auth (OAuth 2.0, OpenID Connect, API keys, mTLS), not a custom scheme. Credentials go in HTTP headers, never in A2A message payloads.
- **Our choice**:
  - **mTLS** between services inside the cluster (service mesh or SPIFFE/SPIRE identities): every agent proves who it is at the transport layer.
  - **OAuth 2.0 client credentials** with **scoped, short-lived JWTs**: the orchestrator gets a token with `hotels.search` to call the Hotel Agent; only the orchestrator gets `bookings.create` for the Booking Agent. The callee validates issuer, audience, expiry and scopes.
  - **User context propagation**: when acting for a user, pass a token exchange / on-behalf-of token so the Booking Agent knows *which user* approved, and logs it.
  - **Signed Agent Cards** (v1.0): verify the card's signature before trusting its URL, so a spoofed card can't redirect traffic.
- For the external Hotel team: their gateway trusts our identity provider (or we exchange tokens with theirs). No shared static API keys.
- *As built (demo, Phase 3):* the orchestrator signs short-lived (≤ 5 min) HS256 JWTs per call with `aud` = the target agent, `scope` = the skill's scope and `sub` = the user; every agent verifies them before any work. No mTLS locally. Production path: OAuth2 client-credentials server with per-agent RS256 keys + mTLS, same claims.

### Why A2A and not the alternatives
| Alternative | Why not |
|---|---|
| Custom REST per agent | Works, but every team invents discovery, long-running task handling, streaming and errors differently |
| MCP for agent-to-agent | Built for tool calls; no task lifecycle, `input-required`, or peer opacity |
| Framework-native multi-agent (all in one LangGraph) | Forces every team onto one framework and one deployment; no cross-team boundary |
| **A2A** ✅ | Open standard with broad industry support, framework-neutral, discovery + lifecycle + auth defined. It is also mandatory |

---

## 7. Supporting components (short)

| Component | Choice | Why better than the alternative |
|---|---|---|
| Web UI | **Next.js + CopilotKit (AG-UI) + Tailwind/shadcn-ui** | AG-UI gives streaming, shared state and LangGraph interrupt handling out of the box. Streamlit re-runs the script on every click and suits demos only; Chainlit is limited for custom screens (My Trips, payment); plain React + WebSockets means reinventing the protocol. Details: ARCHITECTURE §3 |
| User auth | **Better Auth** | Free, open source, users in our Postgres; Auth.js is now maintained by the Better Auth team, who recommend Better Auth for new projects |
| API gateway / backend | **FastAPI** | Async (many concurrent waits on provider APIs), Pydantic built in, SSE streaming. Flask is sync-first; Django is heavier than needed |
| Cache, rate limits, streams | **Redis** | One tool for cache, token buckets and Streams. Memcached has no streams; Kafka is heavier |
| Observability | **Langfuse (self-hosted) + OpenTelemetry** | Free and open source (MIT), ingests OTel and LangGraph callbacks, shows agent graphs, tracks cost. LangSmith self-hosting is Enterprise-only; Phoenix is a good alternative |
| HTTP client / retries | **httpx + tenacity** | Async, timeouts by default; tenacity is the standard retry library |
| Validation | **Pydantic v2** | Same models for LLM schemas, A2A payloads, DB and API; fast |
| Local runtime | **Docker Compose** | Postgres(pgvector) + Redis + Langfuse + agents with one command. Kubernetes only at real scale |
| Testing | **pytest** + recorded provider fixtures + LangGraph graph tests with an in-memory checkpointer | Deterministic, no quota burn in CI |

---

## 8. What to recheck before coding
- Exact current model IDs and free-tier limits: Gemini (Google AI Studio rate-limit page) and Groq (console rate-limits page). Third-party blogs disagreed.
- Demo mode needs only: SerpApi key, Razorpay **test** keys, Gemini + Groq keys, Resend key. Duffel (and Duffel Stays, which needs contacting Duffel) is only needed for going live.
- SerpApi's 250 free searches/month are shared by flights and hotels: cache results and keep recorded fixtures for development and tests.
- `a2a-sdk` version: target v1.0 (the SDKs also ship a 0.3 compatibility mode).
- The missing Part 4 (Coding Task) prompt.

---

## Sources
- LangGraph: [checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), [durable execution](https://docs.langchain.com/oss/python/langgraph/durable-execution), [Temporal LangGraph plugin](https://temporal.io/blog/temporal-langgraph-plugin-durable-execution)
- Vector DB: [pgvector vs Qdrant trade matrix 2026](https://dev.to/gabrielanhaia/vector-db-choice-2026-pgvector-vs-qdrant-vs-pinecone-vs-weaviate-the-real-trade-matrix-166o), [vector DB comparison 2026](https://buttondown.com/ultradune/archive/eval-002-vector-databases-in-2026-qdrant-vs)
- Embeddings: [Gemini Embedding GA](https://developers.googleblog.com/en/gemini-embedding-available-gemini-api/), [Gemini Embedding 2](https://blog.google/innovation-and-ai/technology/developers-tools/gemini-embedding-2/), [MTEB leaderboard overview](https://frontend.modal.com/blog/mteb-leaderboard-article), [BentoML open-source embedding guide](https://bentoml.com/blog/a-guide-to-open-source-embedding-models)
- LLM: [Gemini structured outputs](https://ai.google.dev/gemini-api/docs/structured-output), [Gemini API reference](https://ai.google.dev/api/generate-content), [Gemini free tier (Nov 2026)](https://infro.io/blog/gemini-api-rate-limits-and-free-tier-by-model-read-26-nov-2026), [Groq rate limits](https://console.groq.com/docs/rate-limits), [Groq changelog](https://console.groq.com/docs/changelog), [free LLM API comparison 2026](https://agentdeals.dev/free-llm-apis)
- A2A: [Linux Foundation announcement](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year), [A2A v1.0 builder's guide part 1](https://aaif.io/blog/a2a-v1-0-a-builder-s-guide-part-1-discovery-tasks-and-clients), [part 2: security and production](https://aaif.io/blog/a2a-v1-0-a-builder-s-guide-part-2-migration-security-and-production), [a2aproject GitHub](https://github.com/a2aproject)
- APIs: [Duffel test mode](https://duffel.com/docs/api/overview/test-mode), [Duffel Stays](https://duffel.com/docs/guides/getting-started-with-stays), [Booking.com Demand sandbox](https://developers.booking.com/demand/docs/getting-started/sandbox), [SerpApi pricing](https://serpapi.com/pricing), [Razorpay retries and idempotency](https://razorpay.com/docs/payments/payment-gateway/s2s-integration/test-s2s/best-practices/retries-and-idempotency), [Frankfurter](https://frankfurter.dev/)
- Notifications: [Resend free tier](https://resend.com/blog/new-free-tier)
- Observability: [Langfuse vs LangSmith](https://langfuse.com/faq/all/langsmith-alternative)
