# Phase 1: Foundation + Flight Booking Slice — Implementation Plan

> **For agentic workers:** implement task by task, test first. Steps use checkboxes for tracking.

**Goal:** In the browser, a user asks for a flight; TripMate shows ranked options with budget status, the user approves one, and gets a `DEMO-` PNR. No payment yet.

**Architecture:** One Python package `tripmate/` (shared schemas + LLM client, orchestrator graph, in-process agents) served by FastAPI over AG-UI; a Next.js + CopilotKit app in `web/`. Postgres holds LangGraph checkpoints and the bookings ledger; Redis caches searches.

**Tech stack:** Python 3.13 (uv), LangGraph 1.x + langgraph-checkpoint-postgres, FastAPI, Pydantic v2 + pydantic-settings, `openai` SDK (used for both Groq and Gemini OpenAI-compatible endpoints), httpx, redis-py, psycopg 3, ag-ui-langgraph; Next.js + CopilotKit; Docker Compose; pytest + pytest-asyncio.

**Spec:** [ARCHITECTURE.md](../../ARCHITECTURE.md), [COMPONENTS.md](../../COMPONENTS.md), [DEVELOPMENT_PLAN.md](../../DEVELOPMENT_PLAN.md) §Phase 1, [RULES.md](../../RULES.md)

## Global constraints
- `TRIPMATE_MODE=demo`; startup refuses live-looking keys (`rzp_live_`, `duffel_live_`).
- Money = `int` paise; never float.
- LLM: Groq `openai/gpt-oss-120b` primary, Gemini `gemini-3.5-flash-lite` fallback, via `openai` SDK `chat.completions.parse` with Pydantic models (strict JSON schema).
- LLM never produces ids/prices; selection is by `offer_id` validated against state.
- Tests never hit the network; SerpApi fixtures in `tests/fixtures/serpapi/`. Live smoke tests are marked `@pytest.mark.live` and skipped by default.
- Time windows (local departure time): early_morning 00:00–04:59, morning 05:00–11:59, afternoon 12:00–16:59, evening 17:00–20:59, night 21:00–23:59.
- Hard constraints (date, route, time window, stops, budget) are never relaxed automatically; only `preferred_airlines` is (soft).

## Review focus
1. Request with no date / no destination → clarifying question, never a guessed value.
2. All options over budget (the real 15 Dec data: cheapest morning non-stop ₹6,584 > ₹6,000) → approval card shows them flagged over budget with the gap; nothing books without explicit approval.
3. Approve sent twice / book node re-run after crash → exactly one ledger row and one PNR.
4. Approve with an `offer_id` not in the ranked list → rejected.
5. Provider timeout / SerpApi error → graceful "search failed" message, no crash.

---

## File structure
```
pyproject.toml, uv.lock, Makefile, docker-compose.yml, .env.example
tripmate/
  shared/config.py        Settings + assert_safe_mode()
  shared/schemas.py       Money, FlightItem, HotelItem, TripRequest, FlightOffer, Envelope
  shared/llm.py           structured_call(model_cls, system, user) with fallback
  shared/db.py            pool + schema bootstrap (ledger tables)
  orchestrator/router.py  route(text, today) -> TripRequest
  orchestrator/ranking.py filter_flights, rank_flights, budget_check, TIME_WINDOWS
  orchestrator/state.py   TripState
  orchestrator/graph.py   build_graph(checkpointer)
  orchestrator/api.py     FastAPI app (AG-UI endpoint, health)
  agents/flight_agent/serpapi.py   parse_flights(raw, item), search_flights(item)
  agents/booking_agent/sandbox.py  reprice(offer), confirm(offer, user_id, idem_key)
tests/ (mirrors the above) + tests/fixtures/serpapi/*.json
web/  Next.js + CopilotKit
```

## Tasks

### P1.1 Repo setup
- [ ] `git init`, branch `phase-1`; `uv init`; deps pinned in `pyproject.toml`; ruff + pytest config; `Makefile` targets `up`, `down`, `test`, `api`, `web`.
- [ ] Verify: `uv run pytest` runs (0 tests OK).

### P1.2 Local infra
- [ ] `docker-compose.yml`: `postgres` (`pgvector/pgvector:pg16`), `redis:7`; Langfuse under compose profile `observability` (P1.13).
- [ ] Verify: `make up` → both healthy.

### P1.3 Config + demo guard
- Produces: `Settings` (pydantic-settings, reads `.env`), `get_settings()`, `assert_safe_mode(s: Settings) -> None` raising `UnsafeConfigError`.
- [ ] Tests: demo + `rzp_live_x` key → raises; demo + test keys → ok; live mode + `rzp_test_` → raises.

### P1.4 Shared schemas
- Produces: `Money(amount_minor:int, currency:str="INR")` with `from_rupees(int)`, `rupees` display; `FlightItem`, `HotelItem`, `TripRequest`, `FlightOffer(offer_id, provider, airline, airline_iata, flight_number, departs_at: datetime, arrives_at: datetime, stops, duration_min, price: Money, item_id)`.
- [ ] Tests: `Money.from_rupees(6000).amount_minor == 600000`; float amount rejected.

### P1.5 LLM client
- Produces: `async structured_call(model_cls: type[T], system: str, user: str) -> T` — Groq first, Gemini fallback on any API/validation error; one repair retry handled by SDK `max_retries`.
- [ ] Tests (mocked clients): primary ok → primary result; primary raises → fallback result; both fail → `LLMUnavailableError`.
- [ ] Live smoke (`-m live`): example sentence → BOM/DEL/morning/0/6000/[6E, AI].

### P1.6 Router
- Produces: `RouterOutput` (LLM-facing, all fields required, nullable), `async route(text: str, today: date) -> TripRequest` (converts rupees → paise, builds items, fills `missing_fields` for book/search flight without origin/destination/date).
- [ ] Tests (mocked `structured_call`): example → `book_flight`, budget 600000 paise; missing date → `missing_fields == ["depart_date"]`; past date → `missing_fields` contains `depart_date`.

### P1.7 Flight Agent (SerpApi)
- Produces: `parse_flights(raw: dict, item: FlightItem) -> list[FlightOffer]`; `async search_flights(item) -> list[FlightOffer]` (httpx timeout 15 s, Redis cache 5 min keyed by params, cache optional if Redis down); `SearchError`.
- `offer_id` = `"srp_" + sha1(date|flight_numbers|price)[:16]` — deterministic.
- [ ] Tests on fixture: 58 offers parsed; 6E 333 departs 07:45, ₹6,584 → 658400 paise, stops 0; ids unique and stable.

### P1.8 Ranking + budget
- Produces: `filter_flights(offers, item, *, use_airline_pref=True)`, `rank_flights(offers, sort_by)`, `budget_check(offers, budget) -> ("within"|"over"|"unknown", gap: Money|None)`.
- [ ] Tests on fixture with the example item: all results morning, non-stop, 6E/AI; cheapest = ₹6,584; budget → `over`, gap ₹584; without airline pref still no morning non-stop ≤ ₹6,000.

### P1.9 Orchestrator graph
- Nodes: `router → (clarify ⟲ | reply_unsupported | search) → rank → [relax ⟲ max 1] → approval(interrupt) → reprice → book → END`; search-only requests end after `rank` with results.
- `approval` interrupt payload: `{type:"approve_flight", options:[top 5], budget, budget_status, gap}`; resume `{action:"approve", offer_id}` | `{action:"cancel"}` | `{action:"change", text}`; unknown `offer_id` → interrupt again with an error.
- [ ] Tests (MemorySaver, mocked router/search): example flow reaches interrupt with 5 options flagged over budget; resume approve → `booking_ref` starts `DEMO-`; resume with bad id → re-interrupt; missing date → clarify interrupt; `recursion_limit` set.
- [ ] Test (Postgres, needs Docker): build graph, run to interrupt, drop graph object, rebuild with same `thread_id`, resume → booked (crash-resume).

### P1.10 Sandbox Provider
- Tables (`shared/db.py` bootstrap): `bookings(idempotency_key text unique, booking_ref, user_id, mode, status, item jsonb, price_minor, created_at)`.
- Produces: `async reprice(offer) -> Money`; `async confirm(offer, user_id, idempotency_key) -> str` (insert PENDING → generate `DEMO-XXXXXX` → CONFIRMED; existing key returns the existing ref).
- [ ] Tests: confirm twice with same key → same ref, one row; different key → different ref.

### P1.11 Backend API
- FastAPI app: `GET /health`; AG-UI endpoint at `/agent` via `ag-ui-langgraph` with the Postgres checkpointer; startup runs `assert_safe_mode` and DB bootstrap.
- [ ] Verify: `make api`, `/health` 200; a scripted AG-UI run reaches the approval interrupt.

### P1.12 Web UI v1
- Next.js + CopilotKit: chat; flight option cards with budget badges; approval card rendered from the interrupt (Approve per option / Cancel); DEMO banner.
- [ ] Verify in browser: example request → cards → approve → PNR shown.

### P1.13 Tracing v1
- Langfuse (compose profile `observability`), LangGraph callback + traced LLM calls when `LANGFUSE_*` keys set; no-op otherwise.
- [ ] Verify: one trip visible as a trace.

## Exit criteria
See DEVELOPMENT_PLAN.md §Phase 1 (7 items); checked and recorded in PROGRESS.md.
