# TripMate: Development Plan (5 Phases)

**Goal:** Build TripMate, a multi-agent travel assistant with a web UI. It handles many kinds of flight/hotel queries, books end to end in **demo mode** (real search data, Razorpay test payments, simulated bookings), and covers every requirement in `TripMate_Interview_Question.md`.

**Design docs (the spec):** [ARCHITECTURE.md](ARCHITECTURE.md), [COMPONENTS.md](COMPONENTS.md)
**Rules:** [RULES.md](RULES.md) (apply to every task)
**Progress:** [PROGRESS.md](PROGRESS.md) (updated at the end of every coding session)

**Tech stack:** Python 3.13, LangGraph 1.x, FastAPI, Pydantic v2, PostgreSQL 16 + pgvector, Redis 7, Gemini Flash (+ Groq fallback), `a2a-sdk` v1.0, Next.js + CopilotKit (AG-UI) + Tailwind/shadcn-ui, Better Auth, Razorpay (test mode), SerpApi, Frankfurter, Resend, Langfuse (self-hosted), Docker Compose, pytest, Playwright.

---

## How the phases are built

- **Each phase ends with something that works in the UI** and can be demoed. No phase is "backend only".
- **Agents are built as in-process modules first** (Phases 1–2), each behind a typed Pydantic interface. Phase 3 puts them behind A2A without changing that interface, so nothing is rewritten.
- **Before a phase starts**, its detailed task-by-task plan (test-first, file paths, signatures) is written to `docs/plans/phase-N.md`, based on the most recent code. Writing all four in detail now would go stale.
- **A phase is done only when all of its exit criteria pass** and PROGRESS.md is updated.

| Phase | Name | Main outcome | Mandatory components first used |
|---|---|---|---|
| 1 | Foundation + flight booking slice | Search a flight in the UI, approve it, get a `DEMO-` PNR | LangGraph, LLM API, Third-party API (SerpApi) |
| 2 | Full booking engine | Hotels, packages, round trips, Razorpay test payments, change/cancel/refund, My Trips, notifications | Third-party APIs (Razorpay, FX), Communication |
| 3 | Memory, policy and A2A | Preferences and travel policy via pgvector; every agent behind A2A; Hotel Agent on another framework | Vector DB, A2A |
| 4 | Hardening and interview demo | Security, observability across agents, scale, scenario switches, demo script | (all six, production-ready) |
| 5 | MCP server (v2) | Use TripMate from Claude Desktop / Claude Code: search, trips, preferences, plan a trip; approve and pay stay in the web app | MCP (on top of all six) |

---

## Phase 1: Foundation + flight booking slice

**Outcome:** In the browser, the user types *"Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000, IndiGo or Air India, non-stop"*. TripMate shows flight cards, an Approval card, and after Approve returns a `DEMO-` PNR. No payment yet.

| ID | Task | Deliverable |
|---|---|---|
| P1.1 | Repo setup | `git init`, monorepo layout from ARCHITECTURE §11, `pyproject.toml` (uv), pinned versions, `.env.example`, `.gitignore`, pre-commit (ruff, mypy), pytest config |
| P1.2 | Local infra | `docker-compose.yml`: Postgres 16 + pgvector, Redis 7, Langfuse; one `make up` |
| P1.3 | Config + demo-mode guard | Settings loader; `TRIPMATE_MODE=demo`; **app refuses to start with any live key** (`rzp_live_`, `duffel_live_`) |
| P1.4 | Shared schemas | `Money` (integer paise), `FlightItem`, `HotelItem`, `TripRequest`, `FlightOffer`, message envelope (`schema`, `message_id`, `correlation_id`, `trace_id`) |
| P1.5 | LLM client | Gemini structured output → Pydantic, Groq fallback, retry with backoff on 429, one repair retry on invalid output, token/cost logging |
| P1.6 | Router | Classifies all 15 `request_type`s and extracts slots; `missing_fields` instead of guessing. Types not built yet answer "coming in a later phase" |
| P1.7 | Flight Agent (module) | SerpApi Google Flights adapter → `FlightOffer`; timeouts; Redis cache (5 min); **recorded fixtures** so tests never use quota |
| P1.8 | Deterministic nodes | `filter_and_rank` (time window, stops, airlines, sort), `budget_check` with `retry_count` + `relaxations_applied` loop guard |
| P1.9 | Orchestrator graph | LangGraph `StateGraph(TripState)`, `PostgresSaver`, router → plan → search → rank → budget → `interrupt` approval → reprice → book → END |
| P1.10 | Sandbox Provider (flights) | `hold / reprice / confirm / status` with idempotency ledger table; `DEMO-` PNRs |
| P1.11 | Backend API | FastAPI app exposing the graph over AG-UI (SSE); dev user id (real auth in Phase 2) |
| P1.12 | Web UI v1 | Next.js + CopilotKit chat, flight cards, Approval card wired to `interrupt`/resume, DEMO banner |
| P1.13 | Tracing v1 | Langfuse callback on the graph and LLM calls |

**Exit criteria**
- [ ] The example flight request works end to end in the UI and returns a `DEMO-` PNR.
- [ ] Missing info ("Book a flight to Delhi") produces a clarifying question, not a guess.
- [ ] Killing the backend while the Approval card is open, restarting it, and then clicking Approve still completes the booking (checkpoint resume).
- [ ] Clicking Approve twice / retrying the book node never creates two bookings (test).
- [ ] App refuses to start with a live-looking key (test).
- [ ] Unit tests for router (fixture prompts), ranking, budget loop guard; all pass without network.
- [ ] One trip visible as a trace in Langfuse.

---

## Phase 2: Full booking engine

**Outcome:** The question's exact example works: flight + hotel near DEL airport, paid with Razorpay test mode, booked in order with saga recovery. Users can also search only, book round trips/multi-city, change, cancel, check status and see **My Trips**.

| ID | Task | Deliverable |
|---|---|---|
| P2.1 | User auth | Better Auth (email + password) in the UI; Next.js verifies the session and calls Python with a signed user id; threads owned by their user; every query filtered by `user_id` |
| P2.2 | Hotel Agent (module) | SerpApi Google Hotels adapter, geo search near airport coordinates (OurAirports dataset), fixtures, cache |
| P2.3 | Price / Budget Agent | Frankfurter FX, totals in paise, total vs per-item budgets, relaxation proposals, fare-difference and refund calculation |
| P2.4 | Multi-item graph | Trip = list of items; `Send` fan-out per leg/stay; join with reducers; supports one-way, round trip, multi-city, hotel-only, package, search-only, `fare_question` (±N days) |
| P2.5 | Razorpay test payments | Order create (unique `receipt`), Checkout in UI, server-side signature verification, webhook (dedupe on event id), refunds with idempotency header |
| P2.6 | Booking Agent | Sandbox Provider extended to hotels + `change` + `cancel` with fare rules; ledger writes before provider calls; book items sequentially |
| P2.7 | Saga + reprice | `reprice` before payment (back to approval if price rose/over budget); compensation (cancel + refund) with ask-before-undo |
| P2.8 | Manage bookings | `modify_booking`, `cancel_booking`, `booking_status`, `list_trips` paths in the graph |
| P2.9 | Notifications | Outbox table → Redis Stream `trip.events` → Notification Agent → in-app bell (SSE) + Resend email `[DEMO]` |
| P2.10 | UI v2 | Hotel cards, package Approval card with price breakdown, Razorpay Checkout, **My Trips** page (Modify/Cancel), notification bell, clarifying-question UI |
| P2.11 | Conversation tests | One end-to-end test conversation per supported `request_type` (fixtures, no network) |

**Exit criteria**
- [ ] The full example (flight + 1 night hotel near DEL) completes: approve → test payment → flight booked → hotel booked → notification + email.
- [ ] Round trip, hotel-only, search-only, fare question, change, cancel, status and My Trips each work from the UI.
- [ ] Price-rise path: reprice above approved total or budget returns to approval; nothing is charged.
- [ ] Hotel failure after flight booked: user is asked; on cancel-all, flight cancelled and refund issued exactly once.
- [ ] Duplicate Razorpay webhook does not double-process (test).
- [ ] User A can never see or change user B's bookings (test).

---

## Phase 3: Memory, policy and A2A

**Outcome:** TripMate remembers preferences and past trips ("same kind of hotel as my Goa trip"), follows a travel policy with citations, and every agent is a separate service talking over A2A. The Hotel Agent is built on a different framework.

| ID | Task | Deliverable |
|---|---|---|
| P3.1 | pgvector setup | `user_memory`, `policy_chunks` tables, HNSW indexes, `gemini-embedding-001` at 768 dims, embedding cache |
| P3.2 | Preference / Memory Agent | Retrieve with `user_id` filter first, then similarity (top-k 5); save preferences; trip summary after booking; "like my Goa trip" two-step retrieval; Preferences page (view/delete) |
| P3.3 | Policy Agent | Policy docs chunked by section (300–500 tokens, heading path prefix); LLM rule extraction → machine-checkable rules with citations, cached per version; `policy_question` answers |
| P3.4 | Precedence in ranking | Policy > user constraints > preferences > price, applied in `filter_and_rank` before ranking |
| P3.5 | A2A servers | Each agent wrapped with `a2a-sdk`: Agent Card at `/.well-known/agent-card.json`, skills, task lifecycle incl. `input-required`; streaming where useful |
| P3.6 | Discovery + client | Orchestrator loads Agent Cards from config, caches them, routes by skill; stores A2A `taskId` in state for resume |
| P3.7 | Agent auth | Service-to-service OAuth2 client-credentials JWTs (short-lived, scoped: `flights.search`, `bookings.create`…), validated by each agent |
| P3.8 | Hotel Agent on another framework | Re-implement Hotel Agent with Google ADK (or another non-LangGraph framework) behind its A2A server; orchestrator code unchanged |
| P3.9 | Trace propagation | W3C `traceparent` on every A2A call + in message metadata; one Langfuse trace across all agents |
| P3.10 | Multi-intent + follow-ups | Router splits "cancel X and book Y"; "the second one" resolves against last results; `update_preferences` path |
| P3.11 | Compose update | Each agent its own container; health checks |

**Exit criteria**
- [ ] "Book a hotel in Delhi like my Goa trip" returns hotels matched to the stored Goa stay, with a reason.
- [ ] Policy forbidding Akasa removes Akasa before ranking; the UI cites the policy section.
- [ ] Each agent's Agent Card is reachable; orchestrator discovers agents from cards, not hard-coded logic.
- [ ] Hotel Agent (other framework) works through A2A, including an `input-required` round trip.
- [ ] Calls without a valid scoped token are rejected (test).
- [ ] One request shows a single trace spanning all 8 agents.

---

## Phase 4: Hardening and interview demo

**Outcome:** Production-quality safety, resilience and observability, plus a demo panel and script that walk through every Part 3 scenario live.

| ID | Task | Deliverable |
|---|---|---|
| P4.1 | Prompt-injection defence | Untrusted-content delimiting, sanitizing provider text, chosen-id validation, plain-text rendering; red-team test set |
| P4.2 | Hallucination guards | Every flight number / price in LLM text checked against state; regenerate or fall back to template |
| P4.3 | Resilience | Circuit breaker per provider, partial results, Redis token buckets per provider and per user, request coalescing |
| P4.4 | Scenario switches | Admin-only demo panel: `price_jump`, `hotel_fail`, `provider_timeout`, `inject_text`, `policy_akasa` |
| P4.5 | Observability | Metrics (booking success, compensations, reprice increases, LLM 429s, provider p95), structured logs with `trace_id`/`thread_id`, PII redaction in traces |
| P4.6 | Load test | k6 or Locust run; document what breaks first and the fixes (ARCHITECTURE §10.5) |
| P4.7 | Security review | Secrets audit, dependency audit, webhook signature checks, authz on every endpoint, OWASP top-10 pass on the UI |
| P4.8 | Crash/recovery drills | Kill workers mid-payment and mid-booking; sweeper resumes; ledger proves no duplicates |
| P4.9 | Docs + demo script | README (setup in < 10 min), runbook, interview demo script mapping each question/scenario to a screen |
| P4.10 | Part 4 coding task | Implement the original Part 4 prompt once it's provided (its text is missing from the question file) |

**Exit criteria**
- [ ] Each Part 3 scenario (price change, partial failure, agent conflict, prompt injection, scale, observability) can be shown live in under 2 minutes.
- [ ] Red-team prompt-injection set: zero unapproved bookings or out-of-budget selections.
- [ ] Crash drills: zero duplicate bookings or charges.
- [ ] Load test report committed with bottlenecks and mitigations.
- [ ] Fresh clone → running demo by following the README.

## Phase 5: MCP server (v2)

Owner request (2026-12-07): expose TripMate as an MCP server for the owner's own MCP clients on this laptop.
Detailed plan: [docs/plans/mcp-server.md](docs/plans/mcp-server.md).

- **P5.0** Design docs (ARCHITECTURE, COMPONENTS §6, this plan, PROGRESS decisions)
- **P5.1** `tripmate/mcp_server` skeleton over stdio, startup checks (safe mode, `MCP_USER_ID`, separate MCP agent secret)
- **P5.2** Second agent-token issuer `tripmate-mcp` with a scope allow-list (never bookings/payments)
- **P5.4–P5.5** Read tools and preference tools
- **P5.6** Per-user rate limit, daily search budget, `mcp_audit`, tracing
- **P5.7** `plan_trip` / `continue_trip` / `request_cancellation`: run the graph until it pauses, never resume; hand off to the web app
- **P5.8–P5.10** Injection tests, security addendum, README

**Exit criteria:** see docs/plans/mcp-server.md §8.

---

## Dependencies between phases

```
Phase 1 ──► Phase 2 ──► Phase 3 ──► Phase 4
 graph,       multi-item    agents move     hardening on
 schemas,     graph,        behind A2A      the final
 sandbox      payments,     (same Pydantic  architecture
 provider     notifications interfaces)
```
Inside a phase, independent tasks (e.g. P2.2 Hotel Agent and P2.5 Razorpay) can be built in parallel.

## Keys needed (all free)

| Phase | Keys |
|---|---|
| 1 | Gemini API, Groq API, SerpApi |
| 2 | + Razorpay **test** keys, Resend (no OAuth app needed: email + password sign-in) |
| 3 | (none new; embeddings use the Gemini key) |
| 4 | (none new) |
| 5 | (none new; `MCP_AGENT_JWT_SECRET` is generated locally) |
