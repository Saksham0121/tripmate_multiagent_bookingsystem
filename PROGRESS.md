# TripMate: Progress Tracker

> Updated at the **end of every coding session** (RULES.md #4).
> Newest session log entry goes on top. Task IDs refer to [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md).

**Current phase:** Phase 4 🔨 in progress ([docs/plans/phase-4.md](docs/plans/phase-4.md)): P4.1–P4.8 done, P4.9 docs written (rehearsal + full Docker/web fresh-clone check left), P4.10 blocked. **Phase 5 (MCP server, v2) 🔨** on branch `phase-5` (from `phase-4`): built and tested, browser check of the web hand-off left ([docs/plans/mcp-server.md](docs/plans/mcp-server.md))
**Mode:** demo (no real bookings, no real money)
**Last updated:** 2026-12-11 (session 23, audit fixes: memory leaks, A2A client reuse, signed identity, retention)

---

## Resume here (read first in a new session)

**Where we are:** Phases 1–3 done and on `main` (`7c84cbf`). Phase 4 on branch `phase-4` (not pushed): P4.1–P4.8 done and committed; P4.9 docs committed (README, RUNBOOK, DEMO_SCRIPT, SECURITY_REVIEW, LOAD_TEST, TEST_RESULTS). **Left:** a timed rehearsal of docs/DEMO_SCRIPT.md in the browser (exit criterion 1) and the web part of the fresh-clone check (exit criterion 5); P4.10 needs the Part 4 text. Saved results: `docs/test-results/` (summary in docs/TEST_RESULTS.md).

**Owner inputs still needed:** the Part 4 text of the interview question (P4.10). Optional: Razorpay test keys; rotate keys pasted in chat earlier.

**Git workflow the owner uses:** one branch per phase (`phase-N`), one commit per task (message `feat(pX.Y): …` + `Co-Authored-By` line), PROGRESS.md updated before the last commit of a session. When a phase is done and the owner says "push to main": `git fetch`, check fast-forward, scan `git log -p origin/main..HEAD` for keys/passwords, then `git branch -f main <phase-branch> && git push origin main`. Never push without being asked.

**Run it:**
- Tests: `make up` (Postgres 55432, Redis 56379) then `uv run pytest -q` (≈ 350 offline tests, ~15 s; drills: `uv run python scripts/crash_drill.py`, load: docs/LOAD_TEST.md). Live checks: `uv run pytest -q -m live …` (real Groq/Gemini; Groq rate-limits after many calls → slow fallback to Gemini).
- Dev: `make api` (8765, all agents in-process over real A2A) + `make web` (3007). In the Claude desktop app use the `.claude/launch.json` configs `tripmate-api` / `tripmate-web`; the API has no `--reload`, so restart it after Python changes.
- Separate agents: `make agents` (8801–8807) + API with `AGENT_CARD_URLS=…` (see README).
- Full Docker stack: `docker compose --profile stack up -d --build --wait` (api, 7 agents, web on the same ports 8765/3007). Stop with `docker compose --profile stack down`. **It may still be running from session 10/11**: stop it before `make api`/`make web`, or they clash on 8765/3007. Next.js allows only one `next dev` per folder.
- Demo switches: admin panel at `/admin` (web) → `GET/POST /admin/scenarios[/{id}]`, `/admin/audit`, `/admin/metrics` (Python). Admins = `ADMIN_EMAILS` (set to Alice, `alice@tripmate.test`, in `.env` and `web/.env.local`). `/demo/*` is gone. Switches are per user, one-shot, 10 min TTL, demo mode only.
- Shared state across processes lives in Redis under `REDIS_PREFIX` (`tm:`; tests use `test:`): metrics, circuit breakers, rate limits, scenario switches.

**Test accounts** (local only, credentials in git-ignored `web/.env.local`): `TEST_USER_A_*` = Alice, `TEST_USER_B_*` = Bob (isolation checks), `TEST_USER_C_*` = the owner's real email (Resend delivers there; use only when an email must really arrive). Use Alice for browser demos.

**Lessons from earlier sessions (don't relearn them):**
- A2A data parts are protobuf `Struct` (numbers become doubles): payloads travel as JSON text (`input_json`/`output_json`). Raw JSON-RPC calls need header `A2A-Version: 1.0` and `x-tripmate-skill`.
- Google ADK's `to_a2a` attaches routes in its lifespan; in-process it is started on first request (`_StartOnFirstRequest`).
- The router prompt is a `str.format` template: escape braces (`{{ }}`).
- pydantic-settings reads `.env` directly: to disable a key in tests set the env var to `""` (popping it doesn't work).
- Several services starting together deadlock on the schema bootstrap → it runs under a Postgres advisory lock.
- Fixtures are for 15–16 Dec 2026 and some checks use today's date: after ~12 Dec 2026 tests start failing until fixtures are re-recorded (`scripts/record_fixtures.py`, ~4 SerpApi searches; ~12 of 250 used this month).
- Resend's test sender only delivers to the Resend account owner's address; other recipients get 403 (logged, not retried).
- Langfuse: read traces with `GET /api/public/v2/observations` (v1 traces endpoint is gone); agent spans are named `agent.<name>.<skill>`.

---

## Phase status

| Phase | Status | Tasks done | Exit criteria met | Detailed plan |
|---|---|---|---|---|
| 0. Design | ✅ Done | — | — | ARCHITECTURE.md, COMPONENTS.md |
| 1. Foundation + flight booking slice | ✅ Done | 13 / 13 | 7 / 7 | [docs/plans/phase-1.md](docs/plans/phase-1.md) |
| 2. Full booking engine | ✅ Done | 12 / 12 | 6 / 6 | [docs/plans/phase-2.md](docs/plans/phase-2.md) |
| 3. Memory, policy and A2A | ✅ Done | 11 / 11 | 6 / 6 | [docs/plans/phase-3.md](docs/plans/phase-3.md) |
| 4. Hardening and interview demo | 🔨 In progress | 8 / 10 | 3 / 5 | [docs/plans/phase-4.md](docs/plans/phase-4.md) |
| 5. MCP server (v2) | 🔨 In progress | 9 / 10 (P5.3 out of scope) | 7 / 8 | [docs/plans/mcp-server.md](docs/plans/mcp-server.md) |

Status values: ⏳ Not started · 🔨 In progress · ✅ Done · ⛔ Blocked

---

## Task checklist

### Phase 1: Foundation + flight booking slice
- [x] P1.1 Repo setup
- [x] P1.2 Local infra (Docker Compose)
- [x] P1.3 Config + demo-mode guard
- [x] P1.4 Shared schemas
- [x] P1.5 LLM client (Groq primary + Gemini fallback)
- [x] P1.6 Router
- [x] P1.7 Flight Agent (SerpApi + fixtures)
- [x] P1.8 Deterministic nodes (rank, budget, loop guard)
- [x] P1.9 Orchestrator graph + PostgresSaver
- [x] P1.10 Sandbox Provider (flights)
- [x] P1.11 Backend API (AG-UI)
- [x] P1.12 Web UI v1
- [x] P1.13 Tracing v1 (Langfuse Cloud, EU)

### Phase 2: Full booking engine
- [x] P2.0 Test database + fixtures
- [x] P2.1 User auth (Better Auth) + thread ownership
- [x] P2.2 Hotel Agent (SerpApi Hotels)
- [x] P2.3 Price / Budget Agent
- [x] P2.4 Multi-item graph
- [x] P2.5 Payments (simulated gateway; Razorpay adapter later)
- [x] P2.6 Booking Agent (hotels, change, cancel)
- [x] P2.7 Saga + reprice
- [x] P2.8 Manage bookings paths
- [x] P2.9 Notifications (outbox → Redis Stream → bell + email)
- [x] P2.10 UI v2 (My Trips, payment, bell)
- [x] P2.11 Conversation tests per request type

### Phase 3: Memory, policy and A2A
- [x] P3.1 pgvector setup
- [x] P3.2 Preference / Memory Agent
- [x] P3.3 Policy Agent
- [x] P3.4 Precedence in ranking
- [x] P3.5 A2A servers
- [x] P3.6 Discovery + client
- [x] P3.7 Agent auth
- [x] P3.8 Hotel Agent on another framework
- [x] P3.9 Trace propagation
- [x] P3.10 Multi-intent + follow-ups
- [x] P3.11 Compose update

### Phase 4: Hardening and interview demo
- [x] P4.1 Prompt-injection defence (red-team: 47 offline + 12 live cases, 0 unapproved bookings)
- [x] P4.2 Hallucination guards (policy-answer numbers; every conversation reply checked against state)
- [x] P4.3 Resilience
- [x] P4.4 Scenario switches
- [x] P4.5 Observability
- [x] P4.6 Load test (docs/LOAD_TEST.md)
- [x] P4.7 Security review (docs/SECURITY_REVIEW.md)
- [x] P4.8 Crash/recovery drills (sweeper; 8/8 drills twice)
- [ ] P4.9 Docs + demo script (docs written; backend fresh clone verified with no keys; left: timed rehearsal + Docker/web fresh-clone run)
- [ ] P4.10 Part 4 coding task

### Phase 5: MCP server (v2), branch `phase-5`
- [x] P5.0 Design docs (plan, DEVELOPMENT_PLAN, ARCHITECTURE §13, COMPONENTS §6)
- [x] P5.1 stdio server + startup checks (`python -m tripmate.mcp_server`, `make mcp`)
- [x] P5.2 Agent-token issuer `tripmate-mcp` with scope allow-list
- [ ] ~~P5.3 OAuth~~ (not in v1: local single user, owner decision)
- [x] P5.4 Read tools + resources + prompts
- [x] P5.5 Memory tools
- [x] P5.6 Rate limit, daily search budget, `mcp_audit`, trace spans
- [x] P5.7 plan_trip / continue_trip / request_cancellation (stop at first pause, never resume) + web `?ask=` banner (checked in the browser as Alice)
- [x] P5.8 Injection + isolation tests
- [x] P5.9 Security addendum (pip-audit clean)
- [x] P5.10 README §7

---

## Decisions

| Date | Decision | Why |
|---|---|---|
| 2026-12-09 | Host web UI is one static page + a websocket in `scripts/host.py`, not part of the Next.js app | The Next.js chat talks to the orchestrator, not MCP; a separate page keeps the host self-contained with no new dependencies |
| 2026-12-09 | `scripts/host.py`: our own terminal MCP host (Groq, then Gemini) for the MCP server | Owner wanted their own "Claude Code-like" host; ~100 lines on the `mcp` client SDK instead of an IDE or a framework |
| 2026-12-07 | Phase 5: MCP server over stdio for the owner only (`MCP_USER_ID`), no OAuth | Owner: "only me, locally"; remote access stays a later upgrade (plan §11) |
| 2026-12-07 | MCP planning tools never resume an interrupt; the web app re-runs the request from a `?ask=` link | Keeps every money step in the web app; CopilotKit v2 can't reliably open another thread's pending interrupt |
| 2026-12-07 | Agents accept a second token issuer `tripmate-mcp` only for read/memory scopes | Least privilege for an outside LLM client (RULES.md #13, #19) |
| 2026-12-02 | Web UI (Next.js + CopilotKit/AG-UI) is the only user channel; Telegram removed | Owner request; AG-UI handles streaming + LangGraph interrupts |
| 2026-12-02 | Demo mode: real search (SerpApi), Razorpay test payments, Sandbox Provider for bookings | No real bookings yet; Duffel test airline can't match real IndiGo/Air India offers |
| 2026-12-02 | pgvector over Qdrant | Small per-user data; Postgres already needed for checkpoints and bookings |
| 2026-12-02 | ~~Gemini Flash primary, Groq fallback~~ → **Groq `openai/gpt-oss-120b` primary, Gemini `gemini-3.5-flash-lite` fallback**, both through one OpenAI-compatible client | Tested with real keys: both return correct strict-schema JSON; Groq is far faster, Gemini's native endpoint is closed to this key and `gemini-3.8-flash` was overloaded |
| 2026-12-02 | Embeddings: `gemini-embedding-001` at 768 dims | Tested, works with the current key |
| 2026-12-02 | Agents in-process (Phases 1–2), behind A2A from Phase 3 | Faster start; same Pydantic interfaces, so no rewrite |
| 2026-12-02 | CopilotKit **v2** API (`@copilotkit/react-core/v2`, `@copilotkit/runtime/v2` + `HttpAgent`) and standard AG-UI interrupts (`emit_interrupt_outcome=True`) | v1 API is deprecated in CopilotKit 1.91; standard interrupts resume via `RunAgentInput.resume[]` |
| 2026-12-02 | Ports: Postgres 55432, Redis 56379, API 8765, web 3007 | Owner already runs Postgres on 5433 and something on 8000 |
| 2026-12-02 | Budget relaxation (Phase 1) is a single deterministic step inside `rank`: drop airline preference only if that brings the trip within budget. No re-search loop yet | No loop = nothing to bound; the re-search loop with `retry_count` arrives with multi-item search (P2.4) |
| 2026-12-02 | Idempotency key fixed at approval time (`sha256(thread:turn_start:offer_id)`) and stored in state as `booking_key` | Any retry/resume of the book step reuses it |
| 2026-12-02 | Clarifying questions are normal chat replies (not interrupts); the router re-reads all user messages of the current request | Simpler UI; the answer naturally joins the earlier context |
| 2026-12-02 | Next.js 16 page renders the CopilotKit app client-only (`useSyncExternalStore` guard) | CopilotKit creates random ids during render, which Next 16 refuses to prerender |
| 2026-12-02 | Langfuse Cloud (EU, free tier) now; self-hosted Langfuse is the production story for P4.5 | Zero setup and no extra containers for a demo with test data only; switching is a `.env` change |
| 2026-12-02 | One Langfuse **session** per chat thread (`propagate_attributes(session_id=thread_id)` in `TracedLangGraphAgent`); LLM calls via Langfuse's traced OpenAI client, only when tracing is initialised | The run before the approval pause and the run after it are separate traces; the session joins them. Tests never send traces |
| 2026-12-02 | **Better Auth** (email + password) instead of Auth.js | Auth.js is now maintained by the Better Auth team, who tell new projects to use Better Auth; Auth.js v5 is still beta and its middleware setup breaks on Next.js 16 |
| 2026-12-02 | Payment confirmation = signature check + Razorpay payment fetch; webhook endpoint built and tested with signed fixtures | Razorpay can't deliver webhooks to localhost and tunnels are often blocked |
| 2026-12-02 | Razorpay via `httpx` (4 calls), no SDK | The official SDK is synchronous `requests`; RULES #24 |
| 2026-12-02 | Phase 2 supports flight date changes only; hotel change = cancel + rebook | Keeps scope; hotel change rarely differs from cancel + rebook |
| 2026-12-02 | Hotel radius relaxation re-filters the same search results (5 → 10 → 20 km, max 2 rounds) instead of re-searching | SerpApi's hotel query has no radius; re-filtering costs no quota and is still a bounded loop with `retry_count` |
| 2026-12-02 | Listings without coordinates are excluded when "near" is a known place | We can't claim a hotel is near the airport without knowing where it is (found by a test) |
| 2026-12-02 | One shared SerpApi client (fetch + cache + errors) for flights and hotels | Avoid duplicating the same 40 lines |
| 2026-12-02 | Change quote: net = fare difference + ₹2,500 fee; pay max(0, net), refund max(0, −net) | Corrects the plan's rule, which said a slightly cheaper flight costs nothing to change |
| 2026-12-02 | Every booking state change writes its outbox event in the same DB transaction; event id = uuid5(type + idempotency key) | No booking without notification, no duplicate events on retry |
| 2026-12-02 | Optional second Groq key (`GROQ_API_KEY_2`) between the primary key and Gemini, own budget + breaker | Owner supplied a second key for when the first is exhausted; stored only in `.env` (rotate: pasted in chat) |
| 2026-12-02 | Crash drills kill a child process (`os._exit(137)`) on the test DB instead of `docker compose kill` | Same abrupt stop as kill -9 at an exact point; doesn't touch the running dev stack (started by another session) |
| 2026-12-02 | Compose keeps 1 API worker; scale-out documented (workers + PgBouncer) | 4 workers × 10 + 7 agents × 10 connections would exceed Postgres' 100 |
| 2026-12-02 | CSP allows inline scripts; CopilotKit CDN + Google Fonts blocked | Next needs inline bootstrap without nonce middleware; no third-party calls from the browser |
| 2026-12-02 | npm advisories inside CopilotKit 1.91.0 accepted | Only npm fix is a downgrade to v1; routes are session-guarded |
| 2026-12-02 | Webhooks must carry a signed `created_at` within ±5 min | The event-id header isn't signed, so dedupe alone doesn't stop replays |
| 2026-12-02 | Metrics, breakers, rate limits and scenario switches live in Redis (prefix `REDIS_PREFIX`), best-effort (never break a request) | Agents run in separate containers; in-process state would be wrong per container |
| 2026-12-02 | Circuit breakers on SerpApi, Groq, Gemini, embeddings, Resend; **never** on booking/payment calls | A breaker on a write could hide a half-done booking; writes go through the saga instead |
| 2026-12-02 | Identical concurrent searches coalesce (one leader calls SerpApi, followers read the cache); failures cached 5 s | 1 rps provider limit; avoids a thundering herd on the same route |
| 2026-12-02 | Scenario switches are armed for the admin only (user from the token `sub` via `acting_user`), one-shot, 10 min TTL, audited with a user hash; 404 in live mode | A demo never touches another user's trip (review focus 5) |
| 2026-12-02 | `ADMIN_EMAILS=alice@tripmate.test` (test account) | Owner's own email stays out of config; Alice is the demo account |
| 2026-12-02 | Flagged hotel descriptions are dropped (empty), flagged names kept but truncated | The name is needed to book; the description is decoration |
| 2026-12-02 | Policy answers: every number must appear in the retrieved sections, else regenerate once, else quote the section | A wrong cap/number in a policy answer is the worst hallucination here |
| 2026-12-02 | **Simulated payment gateway** replaces Razorpay test mode for now (`PAYMENT_PROVIDER=sandbox`) | Owner couldn't get Razorpay test keys. The simulator keeps the real contract: order + unique receipt, checkout returning id + HMAC signature, server-side verify + fetch, auto-capture, idempotent refunds, signed webhooks with dedupe. Live mode refuses the simulator |
| 2026-12-02 | Demo checkout collects no card/UPI details, only method + outcome | RULES #10; nothing card-like should exist anywhere in the demo |
| 2026-12-02 | `create_order` runs before the payment `interrupt()` | The node re-runs on resume; safe because one order per booking key (receipt) |
| 2026-12-02 | Saga: stop at the first provider failure; if something is booked, ask (keep booked / cancel all); if nothing is booked, refund without asking; dismissing the question = keep booked | Ask before undo (ARCHITECTURE §10.2), but money for unbooked items always goes back |
| 2026-12-02 | Cancel-all after a provider failure refunds the full price (no fare-rule fee) | The failure is ours, not the traveller's |
| 2026-12-02 | `POST /demo/fail-next` demo switch (demo mode only) | Needed to show the saga live; the admin demo panel (P4.4) replaces it |
| 2026-12-02 | Next.js → Python trust: Next verifies the Better Auth session and sends `Authorization: Bearer INTERNAL_API_TOKEN` + `x-tripmate-user`; Python rejects anything else (401) and refuses to start without a 32+ char token | The browser never talks to Python; the user id can't be forged from the browser |
| 2026-12-02 | Own `/agent` FastAPI route (replaces `add_langgraph_fastapi_endpoint`) with thread ownership: first run stores `owner_id`, other users get 403 | The library endpoint has no auth hook; ownership is checked before any state is touched |
| 2026-12-02 | Defence in depth for threads: CopilotKit `identifyUser` (runtime-level thread owner) **and** Python `owner_id` check | Verified: Bob → Alice's thread = 404 at Next.js and 403 at Python |
| 2026-12-02 | Better Auth tables (`user`, `session`, `account`, `verification`) live in TripMate's Postgres; migrated by `npm run auth:migrate` (programmatic `getMigrations`) | One database; no extra CLI dependency |
| 2026-12-02 | Flight date change reuses the booking path (search → approval with a change quote per option → reprice → payment only if something is due → `book` applies the change) | No second approval/payment flow to keep in sync; a cheaper change skips payment and refunds the difference |
| 2026-12-02 | Bookings store `payment_keys`; refunds draw on those payments oldest first (`payments.refund_from`) | A changed flight can be paid by two payments (original + change fee); a later cancel must refund from both, exactly once |
| 2026-12-02 | Cancel refund is quoted once (when the booking is found) and that amount is refunded on approval | The user approves a number; it can't move between the card and the click |
| 2026-12-02 | "My Delhi hotel" = hotel within 50 km of the city's airport (`resolve_near`) | Hotel snapshots have coordinates but no city; shortcut until we store the city |
| 2026-12-02 | Work for Phase 2 continues on branch `phase-2` (cut from `phase-1` at P2.8) | RULES #26: one branch per phase; P2.0–P2.8 were committed on `phase-1` before this was noticed |
| 2026-12-02 | Outbox relay + notification consumer run as an asyncio task in the API process (`RUN_EVENT_WORKER`, off in tests) | Planned shortcut; a separate worker comes when agents split (Phase 3) |
| 2026-12-02 | Email is once-only per event via `notifications.emailed_at` + Resend `Idempotency-Key: event_id`; 5xx/429 retried by redelivery, other 4xx logged and dropped | Redelivery never re-sends a sent email; a permanent refusal (test sender → non-owner address) shouldn't loop forever |
| 2026-12-02 | Notifier reads the user's email from Better Auth's `"user"` table | Same database; the outbox stays free of PII |
| 2026-12-02 | My Trips is a tab beside Chat, not a `/trips` page | Its Cancel/Change buttons start a chat request in the same conversation, so the agent still quotes and asks for approval |
| 2026-12-02 | Conversation tests in one module (`tests/conversations/test_request_types.py`), one test per request type | Same coverage as one file per type, far less boilerplate |
| 2026-12-02 | `a2a-sdk[http-server]==1.4.0` (A2A spec 1.0, JSON-RPC) for every agent; tests use `httpx.ASGITransport` | Probed in scratch: card, `input-required` → reply on same task → `completed` all work in-process, so tests stay offline |
| 2026-12-02 | Hotel Agent on **Google ADK 2.15.1** as a deterministic custom agent (no LLM) exposed with `to_a2a`; asks back via an ADK long-running tool (= A2A `input-required`) | Another framework as required; Gemini's native API is closed for our key and LiteLLM is a heavy dependency; ADK coexists with a2a-sdk 1.4 |
| 2026-12-02 | Agent auth: orchestrator-signed HS256 JWTs (≤ 5 min, `aud` per agent, `scope` per skill, `sub` = user) via PyJWT; production path = OAuth2 client-credentials + RS256 + mTLS | Same claims as the production design without running an auth server locally; JWT verification shouldn't be hand-rolled |
| 2026-12-02 | Embeddings through Gemini's OpenAI-compatible `/embeddings` (no `task_type`), 768 dims, cached in Postgres by `sha256(model|text)`; vectors passed as text literals (no pgvector package) | Tested with the current key; one client for LLM + embeddings; RULES #24 |
| 2026-12-02 | Phase 3 order: memory + policy in-process first (P3.1–P3.4, P3.10), then all agents behind A2A in one sweep (P3.5–P3.7) with the Phase 2 suite as the safety net | Fast tests while features are built; the A2A move is then mechanical |
| 2026-12-02 | A2A payloads travel as JSON text inside the data part (`input_json`/`output_json`) | Protobuf `Struct` numbers are doubles: 600000 paise arrived as 600000.0 (RULES #7) |
| 2026-12-02 | Skill id also in an `x-tripmate-skill` header; HTTP middleware verifies aud + scope before any A2A handling; executor re-checks and requires header = payload skill | Reject bad tokens with 401/403 before work; same check works for the ADK app |
| 2026-12-02 | Booking, memory and notification agents take the user only from the token's `sub` | A forged payload can't act for another user (RULES #18) |
| 2026-12-02 | Typed errors cross A2A (`ProviderError`, `PaymentError`, `SearchError`…) | Saga / payment / search-failure logic stays unchanged |
| 2026-12-02 | Read/quote skills retried once after a transport error; create/cancel/refund never | RULES #9 |
| 2026-12-02 | Preferences = free text + structured hints; ranking uses hints only, to reorder (soft); stored text never enters an LLM prompt | Precedence policy > constraints > preferences > price (RULES #16); prompt-injection via memory impossible |
| 2026-12-02 | "Like my X trip": reference resolved by city metadata (never guessed), then stars ≥ reference, price within ±40 %, ranked by embedding similarity, with a reason | COMPONENTS §2 two-step retrieval |
| 2026-12-02 | Policy rules extracted by the LLM once per policy version and validated by code; policy applied before ranking, never relaxed; fail closed if rules can't be loaded | RULES #11, #16 |
| 2026-12-02 | Multi-intent: up to 3 sub-requests per message, run in order, extra ones skipped with a note; "the second one" mapped to an offer id by code | RULES #12, #25 |
| 2026-12-02 | Hotel Agent (ADK) asks back only when its top two hotels are within 1 % and differ in free breakfast; `/demo/ask-next` forces it | Asking on any visible tie made every Delhi search ask |
| 2026-12-02 | Trace context stored in state; approve/pay runs continue the request's trace | ARCHITECTURE §10.6: one trace per request across interrupts |
| 2026-12-02 | In compose the Notification Agent's container runs the outbox relay + Redis consumer (API: `RUN_EVENT_WORKER=false`) | The agent that owns delivery runs it; single-process dev keeps it in the API |
| 2026-12-02 | Schema bootstrap under a Postgres advisory lock | 7 agent containers starting together deadlocked on the ALTERs (found in compose) |
| 2026-12-02 | CopilotKit runtime telemetry disabled (`COPILOTKIT_TELEMETRY_DISABLED=true` in `web/.env.local`) | Privacy; nothing leaves the machine unasked |
| 2026-12-07 | Graph search/reprice calls carry `user_id` | Demo switches are per user; without it they never fired from the chat |
| 2026-12-07 | Policy retrieval = vector + Postgres full-text (OR), fused by reciprocal rank | Small policy: exact words ("business class") must always find their section |
| 2026-12-07 | SerpApi results cached 30 min (`SERPAPI_CACHE_TTL_S`) | 250 searches/month; the sandbox reprice re-checks prices before payment anyway |
| 2026-12-07 | Chat history restored from the checkpoint (owner-checked endpoint) when the web runner has none | Web restarts lost the visible chat while Python still had it |
| 2026-12-07 | Web chat thread id per user in localStorage, replayed by CopilotKit's InMemoryAgentRunner (owner-scoped via identifyUser); lost on web restart | Smallest fix for reloads; persistent runner when restarts matter |
| 2026-12-07 | A refined search stays a search unless the turn has a booking word or a pick (code guard after the router) | Model alone flipped "only after 6pm" into a booking |
| 2026-12-07 | Claude's chosen options travel as `pick` ids in the continue link; the web card only pre-selects them, the user still approves | Approval stays in the web app (RULES); ids are deterministic so they match the re-run |
| 2026-12-08 | Claude's money tools read through the booking agent with `bookings.read`, not raw SQL and not `payments.read` | Fixed per-user queries only; the MCP issuer keeps least privilege |
| 2026-12-08 | "Confirmed" bookings in a list mean confirmed and not yet travelled; "all" = confirmed + cancelled + changed | Owner's definition; a failed or unpaid attempt was never a booking |
| 2026-12-08 | Flight and hotel are related by a shared payment (package) or same date + destination city; no new trip table | The link already exists in `payment_keys`; a separate trip id would need a migration for no extra behaviour |
| 2026-12-09 | PgBouncer (transaction pooling) in front of Postgres for all Python services; API at 4 workers | Real connections stay ≤45 however many processes connect; the code keeps no session state, so transaction mode is safe |
| 2026-12-09 | LangGraph checkpoint setup retries on startup | Several workers on a fresh database raced on the migration rows (3 of 4 crashed in a test) |
| 2026-12-09 | Fare questions use the Google Flights price calendar (1 search per route, ±7 days), falling back to per-date searches (±2) | Cheaper on quota and wider; the old path stays for resilience |
| 2026-12-09 | Price level is computed per offer against Google's typical range, not taken from Google's single `price_level` | Google's level describes only the cheapest fare; per-offer labels are correct for every option |
| 2026-12-09 | Calendar files are built in the browser from the booking records; no server endpoint | The data is already on the page; no new API surface |
| 2026-12-09 | "Partly booked" is derived from the ledger (failed sibling, no `:alt` replacement, no cancel-all refund); My Trips filters run in the browser | No new column or migration; the list is at most 100 rows, so client-side filtering needs no new API |
| 2026-12-11 | Web → API identity is a 60 s HS256 JWT signed by Next.js with `INTERNAL_API_TOKEN`; plain identity headers ignored | A static token + user header let anyone holding the token be any user or an admin; no new dependency (Node crypto, PyJWT) |
| 2026-12-11 | A2A servers keep at most 1,000 finished tasks; ADK sessions bounded the same way | The SDK defaults kept every task/session forever (memory leak); nothing reads old tasks |
| 2026-12-11 | Hourly checkpoint retention: keep latest after 1 h idle, delete after 30 days idle unless a captured payment is unswept; chat state keeps 200 messages | Checkpoint tables grew without bound (602 MB on the test DB); TripMate never reads older checkpoints |
| 2026-12-11 | No HNSW index on `user_memory`; exact search within the user's rows | HNSW post-filtering returned 0 of a busy user's 3 stays; per-user data is small |
| 2026-12-11 | Per-user limit of 120 requests/min across all user routes besides `/agent` | Only `/agent` was limited; the UI needs ~6/min per tab |
| 2026-12-07 | A provider "hasn't returned any results" answer is an empty result, not a `SearchError` | Users were told search was down when a route just had no flights |

## Blockers / open questions

- [ ] Part 4 (Coding Task) text is missing from `TripMate_Interview_Question.md`. Needed by P4.10.
- [x] Groq key works (2026-12-02): `openai/gpt-oss-120b` returned correct strict-JSON trip fields.
- [x] **Gemini key (new one)**: embeddings work (`gemini-embedding-001`, 768 dims). Native `generateContent` returns empty 404s for this key, and Google says older models are closed to new users. **Text generation works through Gemini's OpenAI-compatible endpoint** (`/v1beta/openai/chat/completions`, `gemini-3.5-flash` answered). `gemini-3.8-flash` returned 503 "high demand" and `gemini-2.5-flash` is retired for new users. Consequence: use one OpenAI-compatible client for both Gemini and Groq.
- [x] **SerpApi key works** (2026-12-02): real BOM→DEL 15 Dec flights (58 options) and DEL-airport hotels (20) saved as fixtures in `tests/fixtures/serpapi/` (API key stripped). 2 of 250 monthly searches used. Note: the cheapest non-stop morning IndiGo flight in that data is ₹6,584, **above the ₹6,000 budget**, so the real example exercises the over-budget path.
- Serper.dev key: web search only (no flights/hotels endpoints). Not used.
- [x] Docker running; `uv` 0.13 installed via Homebrew; Python 3.13.5.
- [x] Langfuse: Cloud free tier, EU region (`https://cloud.langfuse.com`), keys in `.env`. Rotate the secret key later (pasted into chat).
- Note: Langfuse Cloud removed the v1 `GET /api/public/traces` endpoint on 2026-11-16; read traces with `GET /api/public/v2/observations` (group rows by `traceId`).
- [x] Tests use their own `tripmate_test` database (P2.0). Old test rows from Phase 1 (user `u1`) remain in the dev DB; harmless, delete if wanted.
- About 8 of 250 SerpApi searches used this month (5 fixtures + live UI runs; repeats hit the Redis cache).
- [x] Resend key works. Domain `sakshamsahu.me` shows verification **failed** in Resend, so emails send from Resend's test sender to the account owner's address only.
- [x] Razorpay test keys unavailable → owner asked to simulate. Built a simulated gateway (P2.5). Optional later: add a Razorpay test-mode adapter when keys exist (nothing else changes).
- Keys are stored only in `.env` (permissions 600, git-ignored). Rotate them later since they were pasted into chat.

---

## Session log

### 2026-12-11 (session 23): whole-app audit and fixes (security, load, unbounded state)
**Done (owner asked for an audit, then "fix these"):** 8 findings, one commit each on `phase-5`, each with a test.
- **Agent memory leaks:** the A2A SDK's `InMemoryTaskStore` kept every task forever (measured 300 calls → 300 tasks) and ADK's `to_a2a` kept every session. `BoundedTaskStore` keeps the newest 1,000 finished tasks (waiting ones stay); the hotel agent gets a bounded session service.
- **A2A client reuse:** one httpx + A2A client per agent and event loop instead of one per call; token and trace headers go in the call context. Over real HTTP 6.6 → 2.6 ms per call, CPU 5.4 → 1.8 ms.
- **Signed identity web → API:** Next.js signs a 60 s HS256 JWT (user + email inside, key `INTERNAL_API_TOKEN`, Node `crypto`, no new dependency); the API ignores plain identity headers. Before, the static token + `x-tripmate-email` of an admin opened `/admin/*`.
- **Checkpoint retention:** hourly pass in the sweeper loop (Redis lock, one worker): `aprune(keep_latest)` for chats idle 1 h, `aprune(delete)` for chats idle 30 days without a captured, unswept payment. `done()` keeps the newest 200 messages and adjusts `turn_start`. On `tripmate_test`: 47,242 → 6,981 checkpoint rows, 602 → ~152 MB.
- **Redis fixes:** single-flight lock released only by its owner (Lua compare-and-delete; SerpApi lock 40 s, was 20 s vs a 32 s worst case); breaker and rate-limit counters `INCR` + `EXPIRE NX` in one `MULTI`.
- **Memory recall correctness:** dropped the HNSW index on `user_memory`. Reproduced on `tripmate_test`: with 40k memories for one user the planner picked HNSW and a recall of their 3 stays returned 0 (3 without the index).
- **Rate limits** on every user route (`limited_user`, 120/min per user, `USER_API_PER_MIN`); the route-guard test checks it wraps `verify_internal`.
- **Tests:** offline+db 452 passed (434 before; 1 flaky query-plan test failed once before the changes, passed since), ruff clean. Browser (Alice): sign-in, policy question in chat, `/api/trips`, `/api/notifications`, `/api/memories`, `/api/admin/metrics` all 200 with the signed token; old static token + admin email → 401.
- **Load (agents as separate HTTP servers, 4 API workers, fixtures, 200 users):** before (`b9d234d`) p50 3.36 s / 2.03 s, 16.2–17.3 bookings/s; after p50 283 / 273 ms, 19.8/s (arrival rate), 0 failures. 500 users: 11.4 → 12.4/s, both limited by the single process running all 7 agents. docs/LOAD_TEST.md, raw in `docs/test-results/load-2026-12-11/`.
- **Docs:** ARCHITECTURE (trust boundaries + state bounds after §4, §10.5), COMPONENTS (memory index), SECURITY_REVIEW (audit addendum), LOAD_TEST, improvements/report11Dec.md.
- **Next:** the Phase 4 rehearsal and fresh-clone web check are still open; optionally one process per agent for the local load profile.

### 2026-12-09 (session 22): scaling: payment indexes, PgBouncer, 4 API workers
**Done (owner picked items 3 and 2 of the scaling suggestions):**
- **Indexes** (in the `db.py` schema bootstrap, applied at the next start): `payments (booking_key)`, `payments (user_id, created_at DESC)`, `refunds (payment_id)`, and a partial `payments (updated_at)` index for the sweeper's poll of captured payments in progress. New db tests check that each hot query (including the sweeper's `CLAIM`) can use its index.
- **PgBouncer** service (`edoburu/pgbouncer:v1.26.1-p0`, transaction pooling, 40 + 5 real connections, host port 56432, no DB_NAME so any database is forwarded). Every Python service connects through it; the web app (Better Auth) stays direct. This is safe in transaction mode: no prepared statements (`prepare_threshold=None`), only `pg_advisory_xact_lock`, and no `SET` or `LISTEN`.
- **API runs 4 uvicorn workers** in compose (was 1).
- **Found and fixed:** on a fresh database, 4 workers running LangGraph's `checkpointer.setup()` at once crashed 3 of 4 with UniqueViolation (scratch test against a new database, 3 tries, every time). New `db.setup_checkpointer` retries with a short back-off (API and MCP server). In the same scratch test all 4 succeed, and an offline test covers the retry.
- **Checks:** offline 434 passed, db 138 passed, ruff clean. Stack rebuilt: all 12 containers healthy, 4 API worker processes, the indexes present in the live database, and Postgres sees 4 pooled connections at idle. In the browser as Alice: "list all my hotel bookings" (6 hotels, as before) and `/api/trips` (16) through PgBouncer.
- **Load test** (fixtures: 0 SerpApi/Groq/Gemini calls, confirmed in the server logs; 500 users on `tripmate_test`): direct 4 workers 20.2 bookings/s; PgBouncer 4 workers 17.6/s; PgBouncer 8 workers 18.8/s; 0 failures. Real connections ~41–42 in each. Throughput is CPU-bound on one laptop. PgBouncer's gain is headroom: connections don't grow with workers, so more workers or containers fit under Postgres's 100. Details in docs/LOAD_TEST.md.
- **Not done:** item 1 (handle simple messages without the LLM) and checkpoint pruning (item 4).

### 2026-12-09 (session 21): add to calendar, cheapest day to fly, price insights on flights
**Done (owner picked ideas 3, 6 and 1 from the feature research):**
- **Add to calendar (.ics):** `web/lib/ics.ts` builds an iCalendar file in the browser from the booking records. Flights are timed events: times are taken as India time and stored in UTC, the same shortcut as the booking snapshot. Hotels are all-day events from check-in to the check-out day. Text is escaped and lines folded to RFC 5545, and every event says it is a demo booking. Buttons: "Add to calendar" on each upcoming booking, "Add all N to calendar" on Upcoming, and "Add to calendar" on a booking receipt in chat.
- **Cheapest day to fly:** new flight-agent skill `price_calendar` (SerpApi `google_flights_calendar`, one search for a date range; stops, time window, cabin and airlines passed through). New graph node `fare_calendar` handles every `fare_question`:
  - range = depart_date ± flexible_days, starting no earlier than today plus the policy's minimum days ahead;
  - only the policy's approved airlines are counted (the user's preferred ones if they are approved);
  - lowest fare per day, the cheapest days, and a hint to "show flights on <day>";
  - prices kept in state (`fare_calendar`), so the reply-values guard can trace every ₹.
  If the calendar fails, the old one-search-per-date comparison runs, capped at ±2 days. Router: `flexible_days` default 3, max 7 (was 1 and 2). A span ("between 14 and 20 Dec") is its middle day ± half. Named dates compare just their gap. After a fare answer, "show flights on 16 Dec" keeps the route.
- **Price insights on flights:** `parse_flights` now keeps fields every search already returned:
  - legroom;
  - often delayed by 30+ min;
  - CO₂ in kg and % against typical;
  - the route's usual price range (`price_insights.typical_price_range`).
  `FlightOffer.price_level()` gives low, typical or high against that range. Chat results show a "Usual price for this route and date" line and the extras per option. The approval card shows the price label, an amber delay warning, legroom and CO₂. MCP `search_flights` returns the fields plus `price_level`. All fields are optional, so older saved offers still load.
- **Tests:**
  - new: .ics self-check (Node, scratch); `test_calendar_params_and_parse`, `test_calendar_airlines_follow_preference_within_policy`, `test_google_extras_parsed_and_price_level` (including malformed extras); graph tests for one calendar search, the fallback (±5 asked → ±2 searched) and results text with extras; MCP extras; live router tests for a span, named dates and the follow-up;
  - the two old per-date graph tests now run the fallback path;
  - offline 427 passed, db 134 passed, live router 12/12; ruff, tsc and eslint clean.
- **Browser (Alice, rebuilt stack):**
  - "Which day is cheapest to fly from Mumbai to Delhi between 14 and 20 December?" gave 7 days with live prices and three cheapest days (one real calendar search);
  - "show flights on 16 Dec" gave 5 options with usual price ₹6,000–₹7,000, labels, delays, legroom and CO₂;
  - the booking card showed the same (left unapproved, nothing booked);
  - "Add all 12 to calendar" produced 12 events matching the upcoming refs, and one booking's file had the right dates. The files were captured in the page, not downloaded.
- **Not checked:** the receipt's "Add to calendar" button in a live booking (that needs a new booking); it uses the same code as My Trips. Opening the .ics in a calendar app.
- **SerpApi:** 1 search to record `calendar_bom_del_2026-12-12_2026-12-20.json`, 1 live calendar search, 1 live flight search.

### 2026-12-09 (session 20): a minimal MCP host for TripMate
**Done (owner request: "make an IDE or MCP host like Claude Code to run my tripmate"):**
- `scripts/host.py` is a terminal chat. It starts `python -m tripmate.mcp_server` over stdio with the `mcp` client SDK, lists the 15 tools and gives them to the LLM. Then it runs the agent loop: run each tool call, send the result back, stop when the model answers in text (at most 10 tool rounds a message). Tools marked read-only run straight away; any other tool (`save_preference`, `forget_preference`, `plan_trip`, ...) asks `allow? [y/N]`. Server logs go to `mcp_host.log` (git-ignored). Run it with `uv run python scripts/host.py` after `make up`.
- It uses Groq (`llm_primary_model`), then Gemini (`llm_fallback_model`), like `shared/llm.py`. Each tool result is cut to 6000 chars because `list_trips` returns ~31k chars and Groq's free tier allows 8k tokens a minute. An LLM error ends the turn with a message, not a crash.
- Two fallback bugs found and fixed: (1) Groq's gpt-oss adds a `reasoning` field that Gemini rejects with a 400, so only role/content/tool_calls are kept; (2) Gemini 3 rejects tool calls without a `thought_signature`, so ones Groq made get Google's documented placeholder `skip_thought_signature_validator` when sent to Gemini.
- **Tested live** (Postgres/Redis via `make up`, real Groq + Gemini, fixtures for flights): list trips, search BOM→DEL 15 Dec (top 3), save "I prefer aisle seats" after approving it (Gemini took over in the middle of the turn), and list preferences shows it (memory id 23). Gemini-only run with a bad Groq key also worked. ruff clean. No unit test: it is a thin interactive script, covered by this live run.
- Cleanup: the test preference (memory 23) was deleted afterwards with `forget_preference`; `list_preferences` no longer shows it.
- **Web UI (owner: "I also want UI"):** `uv run python scripts/host.py --web` serves `scripts/host.html` on http://127.0.0.1:8790 (launch config `tripmate-host`). The chat loop is shared with the terminal (`chat_turn` with `say`/`ask` callbacks). The page talks to `/ws`: tool calls show as lines, tools that change things show an Allow/Deny card, and the input is locked during a turn. One MCP server process for the whole app; each browser tab has its own history. No login, so it listens on 127.0.0.1 only and `/ws` refuses any Host other than 127.0.0.1/localhost:8790 and any Origin other than the page's own (blocks other sites and DNS rebinding). Text is shown with `textContent`; only `**bold**` is formatted, as DOM nodes. No new dependencies (FastAPI, uvicorn and websockets were already installed).
- **Tested in the browser pane:** flight search BOM→DEL (3 results); "save window seats" → Deny (declined) → the model asked again → Allow (saved, memory 25); "forget it" → `list_preferences`, `forget_preference(25)` → Allow (deleted; checked afterwards through the MCP server). A websocket client with Origin `http://evil.example`, and with Host+Origin `evil.example:8790`, was refused; the page's own origin got `ready`. Terminal mode re-checked after the refactor (`ask_policy`). ruff clean. Turns with several tool rounds take 30-60 s on the free Groq tier (rate-limit retries). Not checked: phone width.

### 2026-12-09 (session 19): filter and sort past and cancelled trips
**Done (owner request: filters in the past trips section for flights/hotels, confirmed/cancelled/partly booked, by city, plus sorting):**
- My Trips "Past and cancelled" has dropdowns for type (all, flights, hotels), status (any, confirmed/travelled, cancelled, changed, partly booked), city (from the user's own past bookings) and sort (travel date newest/oldest, price high/low). It also has a count line ("Showing 2 of 4 bookings"), Clear filters and an empty message. Filtering runs in the browser on the data `/api/trips` already returns. Upcoming is unchanged.
- `sandbox.list_bookings` returns `partial`. It is true when an item paid in the same payment FAILED, has no booked `{key}:{item}:alt` replacement, and this item has no cancel-all refund `{key}:refund:{item}` (key formats from `nodes/book.py`). `BookingView.partial` defaults to False. Trip rows show a "Partly booked" note.
- **Tests:** new db test `test_list_bookings_marks_partly_booked_trips` (kept / swapped / cancel-all). Offline 421 passed, db 134 passed; ruff, tsc and eslint clean. Real data: the rule marks only DEMO-9NC5XS (flight kept, hotel refunded). The first rule (any failed sibling) also marked a swapped-in hotel, which is why the rule was tightened.
- **Browser (Alice, dev server on 3007):** type, status, city, sort, Clear filters, the empty state and the count all checked. `/api/trips` has `partial` on all 16 rows.
- **Retest after the Docker rebuild** (booking-agent, api, web images rebuilt, all healthy): offline 421 and db 134 passed. A browser script as Alice ran every combination of type × status × city × sort (180) and compared each list, its order, the count line, the empty message and Clear filters with `/api/trips`: 180/180 matched. The city options matched the past bookings' cities, and Clear filters reset all four. Phone width (375 px) wraps the dropdowns cleanly. The partly-booked label wasn't seen on screen (Alice has none); it is covered by the db test and the SQL check.
- **Owner follow-up: filters moved to the top of My Trips.** They now filter Upcoming and Past and cancelled together. Status "Confirmed" covers both upcoming and travelled trips ("Confirmed (travelled)" was empty for the owner, whose confirmed trips are all upcoming). City options come from all bookings. The default sort "Travel date" keeps each section's own order. There is one count line under the bar. Web container rebuilt; a browser script checked 375/375 combinations across both sections as Alice. tsc and eslint clean.
- Report: `improvements/report9Dec.md`.

### 2026-12-08 (session 18): offer to cancel the hotel when its flight is cancelled
**Done (owner request: a flight and hotel of the same trip should be related; cancelling the flight should ask about the hotel):**
- `manage.linked_hotel` finds the upcoming confirmed hotel of the same trip. It matches a hotel paid in the same payment as the flight (a package, via the shared `payment_keys`; still true after a date change). Failing that, it matches a hotel checking in on the day the flight leaves or lands, in the city it flies to.
- After the user approves a flight cancellation, `cancel_booking` says the hotel was booked for the same trip and loops into itself with that hotel. The user sees the usual cancel card, marked "Cancel the hotel too?" with the reason and the hotel's refund quote, and chooses to cancel it or keep it. A hotel cancellation, a declined flight cancellation or an unrelated hotel offers nothing. New state field `cancel_linked_from`. `cancel_booking` now routes with `Command`, so the multi-intent `after_done` routing still applies.
- **Tests:** 4 new in `test_manage.py`: package hotel offered and cancelled while another trip's hotel stays; keeping it; separately booked same-trip hotel offered (red-eye landing the next day) but not one in another city; cancelling a hotel offers nothing. Offline suite 418 passed; ruff, tsc and eslint clean. API and web containers rebuilt and respond.
- **Not checked live in the browser:** that needs a new booking (SerpApi searches), so it was left to the owner.

**Money tools for Claude (owner picked options 1 and 2 of the database-access ideas):**
- New `booking_agent/ledger.py`, read-only and fixed SQL, always filtered by the token's user:
  - `spend_summary(since, until, kind, city)`: the user's confirmed and cancelled bookings, giving paid, refunded and net in total and by kind, city and month (India dates). Changed flights are left out, since the new booking carries their money. With no kind or city filter it adds `ledger`: every captured payment (exact) plus `adjustments`, the change fees and fare differences that belong to no single booking, so the parts add up. A kind or city filter drops the ledger, because one payment can cover a flight and a hotel.
  - `payment_history(booking_ref?)`: the user's payments, newest first, up to 50. Each shows its status, amount, amount refunded, the bookings it paid for and every refund sent from it.
- Booking agent actions `spend_summary` and `payment_history` use scope `bookings.read`, the user's own money, read-only. The MCP issuer is not given `payments.read`, which also covers the internal `payment_for`.
- MCP tools `trip_spend` and `billing_history`, both read-only. They are not called "payment_history" because the tool-name test forbids any tool name that sounds like it pays.
- **Tests:** new test_mcp test covers a package paid in one payment plus a separately paid hotel cancelled with a ₹500 fee, and another user's booking. It checks totals, by kind, by city and the ledger match; the kind + city filter; an empty range and a bad range; history linking one payment to two bookings; the refund under its payment; and another user's ref refused. Offline suite 420 passed; ruff clean.
- **Real stdio as the MCP user** (the owner's account, `MCP_USER_ID`; booking agent container rebuilt): 15 tools listed. `trip_spend` gave 32 bookings, ₹179,165 paid, ₹89,498 refunded, ₹89,667 net, matching 24 captured payments with ₹0 adjustments. Delhi hotels gave 7 bookings. `billing_history` gave 26 payments (2 never captured). Claude sessions need an app restart to see the new tools.
- **Full check (owner request):** a scratch script ran the real stdio server as the MCP user through 25 question-style checks, each compared with independent SQL. Covered: totals vs ledger, parts adding up, hotels, flights, Delhi, "Bombay", hotels in "New Delhi", December, today, an empty future range, an unknown city, dates reversed, a bad kind, a bad date format, all payments newest first, unpaid orders, a cancelled booking's refunds, a package's single payment, a lower-case ref, another user's ref, a missing ref, free text as a ref, no secrets in output, and the audit rows (hashed arguments). 25/25 passed, 0 SerpApi. The owner's account has no date-changed flight, so that case was added to the offline test (the old booking shows CHANGED under the same payment and spend counts it once). Offline suite 420 passed.
- **Found:** a booking test refund key (`cancel:test`) was shared across tests; idempotency correctly skipped the second refund. The new test uses a unique key.

**List bookings by kind and status (owner request: "list all my hotel bookings" lists every hotel booking made; "list all my confirmed hotel bookings" only confirmed ones not yet travelled; same for flights):**
- **Why it didn't work:**
  - The router dropped the kind: "all my hotel bookings" came back with no hotel, so every booking was listed, flights too.
  - No field carried "confirmed", "past" or "cancelled".
  - The filter always kept confirmed bookings only, so cancelled bookings never showed.
- **The fix:**
  - New router fields `booking_kind` (any/flight/hotel) and `trip_scope` (all/upcoming/past/cancelled), copied to `TripRequest.trip_kind` / `trip_scope`.
  - `manage.SCOPES`: all = confirmed + cancelled + changed (failed attempts were never bookings); upcoming = confirmed and not yet started; past = confirmed and started; cancelled.
  - `wanted` applies kind, scope and place/date. "My hotel" (booking_status) still means a confirmed one.
  - The reply heading names the scope, e.g. "Your upcoming confirmed hotel bookings by city", or "You have no cancelled flight bookings."
- **Claude:** MCP `list_trips` replaces `confirmed_only` with the same `scope` (same `SCOPES`). Claude sessions need an app restart to get it.
- **Bug found on the way:** the trips card crashed (sorting a date against a time difference) when a list mixed an upcoming cancelled booking with a past one. It now sorts by day number.
- **Tests:**
  - New `test_list_hotels_or_flights_by_scope` covers 9 kind/scope combinations, including past and cancelled; MCP test extended.
  - New live parametrised router test for 7 phrasings: 9/9 live router tests pass.
  - Offline suite 419 passed; ruff clean.
  - Browser as Alice: confirmed hotels 4, all hotels 6 (with 2 cancelled), confirmed flights 8, all flights 10 (with 1 changed and 1 cancelled).

### 2026-12-07 (session 17): full feature audit against the architecture
**Done (owner request: test every feature, fix and improve existing ones, no new agents, spend as little SerpApi as possible):**
- **Feature walk-through.** A scratch script drove the real graph through ~40 messages covering all 12 request types, follow-ups, multi-intent, clarifying questions and the 6 demo switches. It used the real LLM router, policy agent and embeddings, real A2A agents, the real sandbox and payment simulator, and the test database. SerpApi was replaced by recorded responses, so it used 0 real searches.
- **Live tests:** `pytest -m live` gave 32/32 (real Groq/Gemini, no SerpApi). Groq's daily token limit ran out during the run; the second key and the Gemini fallback carried on.

**Fixed:**
1. **Demo switches never fired from the chat.** Search and reprice called the agents without the user, so the per-user switches `price_jump`, `policy_akasa`, `inject_text`, `provider_timeout` and `hotel_tie` were never taken (their tests called the agents directly). `search_item` and `reprice` now pass `user_id`. Graph test added.
2. **Fare questions.** "The 16th instead of the 15th" came back as two legs, and one date with no flights turned the whole answer into "couldn't find flights".
   - The router prompt now asks for one leg, and code (`router._one_leg_per_route`) folds repeated routes into a date range.
   - `after_rank` gives up only when every date is empty.
   - Tied fares say "Same lowest fare on every date".
3. **Policy answers missed sections.** "Business class for a 2-hour flight?" retrieved only hotel sections, so the answer was "not covered".
   - Hybrid retrieval now fuses vector search with Postgres full-text OR matching (reciprocal rank fusion).
   - 12 sample questions now answer correctly with the right section, and the off-topic one is still refused.
   - The new test fails without the fusion.
4. **Free breakfast.** "Only ones with free breakfast" was ignored, and paid "Breakfast ($)" counted as breakfast.
   - New `HotelItem.free_breakfast` (router field, hard filter, Claude's `search_hotels` argument).
   - Hotel lines show "free breakfast".
   - The remembered breakfast preference now reorders results (soft).
5. **Welcome screen gone** since the reload fix, because CopilotKit hides it for any saved thread id. A `chatView` wrapper restores it for empty chats.
6. **Chat after a web restart.** The chat looked empty, then the next message pulled the old history back in the wrong order. New owner-checked `GET /threads/{id}/messages` and web route `/api/threads/[id]`. The chat view loads the history once when the thread connects empty. Test covers owner, other user, no auth and a bad id.
7. **UI:**
   - **My Trips:** redesigned with Upcoming (soonest first) and Past-and-cancelled sections, the city on each row, expandable full details reusing the trips-card blocks, and Change date / Cancel only for upcoming confirmed bookings. `/trips` adds `city` and `passengers`.
   - **Notifications:** each shows a relative time, and the panel stays on screen on phones.
   - **Trips card:** titles wrap instead of being cut off.
   - **Lint:** the logo uses `next/link`, which fixes the only eslint error.
8. **SerpApi:** results are reused for 30 minutes (`SERPAPI_CACHE_TTL_S`, was 5), so refinements and repeats cost no search.

**Checked and correct (no change):**
- search, "make it Air India", "book the second one", package, round trip;
- change date (fee + fare difference), cancel with refund;
- what's my PNR / list / hotel city;
- partial failure (keep the flight, refund the hotel);
- failed then retried payment;
- multi-intent; missing-field questions; out of scope;
- preferences (no red-eye, IndiGo first);
- prompt injection flagged and stripped.

**Tests:** offline 414 passed, 32 deselected; live 32/32; ruff, `tsc` and eslint clean. Whole Docker stack rebuilt. Browser (Alice) checked: welcome screen, business-class answer with §2.2 in the real stack, history after a web restart in order, My Trips desktop and mobile, notifications, admin panel. Real SerpApi searches this session: 0.

**Not done / limits:**
- A pending approval card is not restored after a web restart; the chat history is.
- The demo banner from ARCHITECTURE §1A stays removed (owner request, commit 05fff76).
- DEMO-R8PNOT has no past stay: it was booked before stays were saved.
- No live browser booking this session, to save SerpApi; the booking path was covered by the walk-through and earlier sessions.

**Next:** push `phase-5` when asked.

### 2026-12-07 (session 17): "no results" no longer reads as "search is down"
**Done:** while using the MCP tools, DEL→BLR on 21 Dec failed with "search is not responding". The stack and SerpApi were fine (171/250 searches left). Google Flights had returned "hasn't returned any results", even uncached. `serpapi_client._checked` raised that as a `SearchError`, so the graph took the `search_failed` path. Now a provider "hasn't returned any results" answer (Flights or Hotels) comes back as an empty result. The graph's existing `no_results` node then asks the user to relax something. Real provider errors still raise.

**Tests:** `uv run pytest -q`: 399 passed, 32 deselected. New: a flight no-results test in test_resilience and a hotel no-results test. `test_search_error` now uses a real error instead of "no results". Ruff clean. Flight and hotel agents rebuilt. A live DEL→BLR plan_trip then returned 5 flights: Google's gap had cleared, so the live no-results message itself wasn't seen.

**Next:** unchanged (Phase 4 rehearsal, P4.10).

### 2026-12-07 (session 16): conversation context
**Done:** the owner asked if a conversation keeps its context, and three gaps turned up. All three are fixed, each with the owner's OK.
- **The web chat was lost on reload.** Each user's thread id is now kept in localStorage, and CopilotKit replays the thread on load. A pending approval card survives too. A **New chat** button in the header starts a fresh thread. Replay comes from CopilotKit's `InMemoryAgentRunner`, which scopes threads to the `identifyUser` id. Shortcut, commented in the route: history survives reloads, not a restart of the web server.
- **A refined search became a booking.** "only after 6pm" after a flight search used to turn into `book_flights`. Now the router prompt says so, and `intake._keep_search` keeps a search a search unless the turn says book/reserve/buy/confirm/pay/go ahead/proceed or picks an option.
- **A choice made in Claude was lost on the way to the web.** New MCP tool `choose_options(conversation_id, offer_ids)` (read-only, owner-checked; ids must be on the paused card, at most one per item) returns `continue_url` with `&pick=…`. The pick is kept through sign-in, and the approval card pre-selects it, or says it's no longer offered and selects the cheapest. Offer ids are deterministic, so the web re-run matches them.

**Tests:** `uv run pytest -q`: 397 passed, 32 deselected. New: the search-stays-search test (parametrized; it fails without the guard), and a `choose_options` test. Ruff and web `tsc` clean.

**Live checks as Alice (web rebuilt):**
- A reload keeps the chat.
- Bob's session asking for Alice's thread id gets an empty stream, while Alice gets her messages.
- Search, then "only after 6pm", stayed a search.
- Real stdio `plan_trip`, then `choose_options` (4th flight, 6E 6814), then the link and Send: the card pre-selected 6E 6814 with "Your choice from Claude is selected."
- After a reload the card was still there, and Cancel resumed it ("Okay, nothing booked").

**Seen, not fixed:**
- "after 6pm" let 17:00 departures through (the flight agent's time filter).
- The policy agent said the policy "doesn't cover" business class.

**Note:** running Claude sessions need an app restart (or `/mcp` reconnect) to see `choose_options`.

**Booking lookup (owner request):** "in which city is my hotel booked in?" used to list every booking. Now the router reads booking questions as `booking_status` (one) or `list_trips` (several), with what was said (kind, city, date). The trips node filters the user's own **confirmed** bookings in code (`manage.wanted`) and answers:
- for one hotel: "Your hotel X is in **City**";
- for several hotels: grouped by city;
- otherwise: a filtered list.

Hotel cities come from the nearest known airport within 50 km (`geo.city_near`). `state.last_booked` carries the refs of the latest booking across turns, so "my hotel" right after booking one means that one. 4 new tests in test_manage; offline 403 passed, ruff clean. API container rebuilt. Live as Alice: the question grouped her 4 hotels into Mumbai, Delhi and Goa; "only the Delhi ones" gave the 2 Delhi hotels; "and my flights to Delhi?" gave her 4 BOM→DEL flights.

**Booking lookup in Claude (owner request):** MCP `list_trips` now takes optional `kind`, `city` (normalised, so "Bombay" means Mumbai; a flight matches its destination city) and `confirmed_only`. `list_trips` and `get_trip` add `city` to each booking, using the same `manage.city_of` as the web app. Claude keeps the conversation context itself. New test in test_mcp (filters, cancelled hotel excluded, city on `get_trip`); offline 404 passed, ruff clean. Real stdio as Alice: kind=hotel + confirmed_only gave her 4 hotels with cities (Mumbai, Delhi, Goa); city=Delhi gave the 2 Delhi ones. Claude sessions need an app restart to get the new arguments.

**Trips card (owner request: more detailed, better presented):** booking answers (`trips` node: by ref, full list, filtered) now carry a `trips` receipt with each booking's offer snapshot, kind, city, title, dates, status, refund and passengers, plus a headline such as "4 hotels in 3 cities · 4 upcoming" or "Your hotel X is in Mumbai". It is built from the ledger only. The text answer stays as the fallback.
- **Web (`TripsCard` in ReceiptCard.tsx):** bookings are grouped by city. Each is a one-line summary (what, dates and times or nights, price, status badge) that expands to the full receipt details. Active upcoming bookings come first; past, cancelled and changed ones come last, dimmed. A single result opens already expanded.
- **Fixed on the way:** the chat's `prose` styles added bullets and large headings to cards. Both cards are now `not-prose`. Older flights with no route in their snapshot get their city from the title.
- **Claude:** MCP `plan_trip`/`continue_trip` replies have the card data stripped (`gate.RECEIPT`), so Claude gets plain text.

**Tests:** 406 passed, ruff, `tsc` and eslint clean. API and web rebuilt. Live as Alice: "in which city is my hotel booked in?" shows 4 hotels in Mumbai, Delhi and Goa, and they expand to check-in/out, nights, price per night, reference and amenities. "show all my trips" shows 16 bookings in 4 cities with inactive ones last. One old flight whose record has no route shows under "Other".

**Moved:** `IMPROVEMENTS.md` is now `improvements/report7Dec.md` (owner request).

**Next:** push `phase-5` when asked.

### 2026-12-07 (session 15): Phase 5, MCP server (v2)
**Done:** owner asked for an MCP server ("only me, locally", then "implement as v2"). Plan `docs/plans/mcp-server.md`; Phase 5 in DEVELOPMENT_PLAN, ARCHITECTURE §13, COMPONENTS §6. `tripmate/mcp_server/` (official `mcp==2.3.0`, stdio): 12 tools, 2 resources, 2 prompts. Agents accept a second issuer `tripmate-mcp` (own secret) only for read/memory scopes. Planning tools run the graph until it finishes or pauses and never resume; a pause returns the card's numbers + `continue_url` (`web/?ask=…`), and the web shows a "Continue this request from Claude?" banner (Send / Dismiss). Per-user 30 calls/min + daily search budget, `mcp_audit` table, `mcp.<tool>` spans. README §7, `.env.example`, `make mcp`, SECURITY_REVIEW addendum.
**Tests:** `uv run pytest -q` → 392 passed, 32 deselected (+5 issuer tests in test_a2a, +21 in test_mcp incl. a real stdio round trip); ruff clean; web `tsc` clean (eslint: only the existing header `<a href="/">` error). pip-audit: 0 known vulnerabilities. **Smoke over real stdio** against the dev DB as Alice, `PROVIDER_MODE=fixtures`: tools/resources listed, 10 trips, 58 BOM→DEL flights sorted, `plan_trip` stopped at `approve_trip` with the continue link, policy answer via real Groq. Not checked: the web banner in a browser (the running Docker web container has the old build), Claude Desktop/Code as the client.
**Decisions:** see Decisions table (stdio single user, no-resume gate + web re-run instead of a thread deep link, second issuer).
**Later the same session:** owner added the server to Claude Code (`claude mcp add tripmate …`); `.env` now has `MCP_AGENT_JWT_SECRET` and `MCP_USER_ID` = Alice; the registered command starts and `list_trips` returns her 10 bookings. Web container rebuilt (owner's OK): `/?ask=…` shows the banner, Send runs the request (BOM→DEL options, policy notes) and clears the URL. **Fixed (owner's OK):** signed out, `/?ask=…` now goes to `/login?ask=…` and sign-in returns to `/?ask=…` (only the text is carried; the target is always `/`, so still no open redirect). Also fixed a sign-in race: `router.replace` + `router.refresh` re-fetched `/login` and cancelled the move (it happened on a plain sign-in too); login now does a full `window.location.replace`. Browser check as Alice: signed out → link → login → banner; Dismiss clears it. `tsc`/eslint clean on the changed files, `test_security` 14 passed.
**Full test (owner request):** offline 392 passed, ruff clean, web `tsc` clean (eslint: the existing header `<a>` only). End to end as Alice, real search: MCP `plan_trip` (BOM→DEL + DEL-airport hotel) paused at `approve_trip` → `continue_url` opened while signed out → login kept the request → Send showed the same options (₹7,547) → Approve → sandbox UPI payment → booked DEMO-1UET1F + DEMO-F2BGWJ, receipt card. MCP `get_trip` + `list_notifications` saw both (2 unread). MCP `request_cancellation` DEMO-F2BGWJ paused at `approve_cancel` (₹963) without cancelling → web link → cancel card → cancelled, ₹963 refunded; MCP `get_trip` shows CANCELLED. Ledger: 1 payment captured ₹7,547, 1 refund ₹963. My Trips, Preferences, bell (3 new), `/admin` (breakers closed) all fine, no console errors. **Found (not fixed):** a cancelled hotel stays in Preferences as a "Past stay" (memory saved at booking isn't removed on cancel), so "like my Delhi trip" could match a stay that never happened.
**Fixed (owner's OK): cancelled hotels stayed as "Past stay".** New Preference Agent skill `forget_stay` (`memory.write`) deletes the `hotel_stay` memory whose `source_ref` is the booking; `nodes.common.forget_stay` calls it after both cancellation paths (`manage.cancel_booking` and the cancel-all branch of `book.compensate`), best effort so a memory hiccup never fails a cancellation that already went through. New test (fails without the fix): cancelling one of two Delhi hotels forgets only that stay, not the other one or another user's with the same ref. Offline 393 passed, ruff clean. API + preference-agent containers rebuilt. Live click-through not done: cancelling Alice's existing DEMO-KT0QSH was refused by the permission check (not requested); its cancel card is left open. Dev DB: the 6 stays left by bookings cancelled before the fix (several users) were deleted with the owner's OK; 0 left.
**MCP user switched (owner's OK):** `MCP_USER_ID` in `.env` is now the owner's own account (Saksham Sahu), not Alice: plans finished in the web app were booked in the owner's account while Claude looked at Alice's trips, so "cancel my 18 Dec flight" found nothing. Checked: the server finds DEMO-WRK6S5 (18 Dec). Running Claude sessions need `/mcp reconnect tripmate`.
**Blockers:** none. **Next:** push `phase-5` when asked.

### 2026-12-07 (session 14)
**Done:** rebuilt and started the Docker stack with Phase 4 code. **Verified:** containers healthy, `auth:migrate` up to date, API `/health` ok (demo mode), web `/login` 200. No code changes, no tests run. **Next:** DEMO_SCRIPT rehearsal.
**API check:** all provider keys, API routes, agents and web proxy routes passed; policy chat and hotel search work end to end. **Fix:** `serpapi_client.search` retries an empty Google Flights result once with `no_cache=true` (new test; 352 offline tests pass, ruff clean; stack rebuilt). Live: the retry recovered flights on 1 of 2 tries, so SerpApi can still return empty twice in a row (watch this before a demo). Fix not committed.
**Address lookup off by default** (owner, to save SerpApi quota): `HOTEL_ADDRESS_LOOKUP=false` (config + .env.example); `book` skips the lookup unless it's true. 366 offline pass; live hotel booking used 0 SerpApi searches (192 left). **Hotel address on cards:** `HotelOffer.property_token` + `address`; new hotel-agent skill `hotel_address` (SerpApi property details → `short_address`, last 4 local parts), called by `book` for each hotel just before booking (best effort), so the ledger snapshot keeps it. 1 SerpApi search per hotel booking. 365 offline pass; live booking showed "Satya Nagar, Bamanwada, Andheri East, Mumbai". **Receipt cards:** booked / cancelled / partially_booked / refunded replies end with `<!--tripmate-receipt {json}-->` (`common.receipt`, built from state + ledger; `>` escaped so provider text can't close it); `web/components/ReceiptCard.tsx` replaces CopilotChat's assistant markdown renderer and draws the card (the text before the marker is the fallback). Tests extended (361 pass); checked visually on a temporary preview page (removed) and live (book + cancel). **Follow-up after a booking:** "also book a hotel" after a booked flight re-offered the flight. `intake._previous` now sends `already_booked` item ids and `_drop_booked` removes items matching a booked one (flights by route+date, hotels by place+dates), turning `book_package` into `book_hotel`. New graph test; 360 offline pass; live replay ×2 shows only the hotel. **Saga per ARCHITECTURE §10.2 (was: keep/cancel only):** `book` retries transport errors 3× with the same key; `partial_failure` offers the next ranked option costing ≤ what was paid for the failed item (`book_alternative` → new `swap` node refunds the difference, then `book` again with key `…:item:alt`, one swap per item); sweeper cancels + refunds a partial-failure question unanswered for 15 min (`ANSWER_TIMEOUT_S`); PartialFailureCard shows the replacement button. 7 new tests, 359 offline pass; all four paths run live against the real agents + sandbox gateway. Not clicked through in the browser (test-user password read was blocked). **Router follow-ups:** clarifying answers were misread ("gujrat, 3 night" became the hotel place, "ahemdabad" a second hotel) because the router never saw the question asked. Now `intake._transcript` passes TripMate's questions as escaped `TripMate asked:` lines; the prompt handles misspelt cities, treats states as not-a-city, puts package hotels in the destination city, and lists every airport from `geo.CITY_TO_IATA`; origin/destination questions say "which city". Graph test extended; 352 offline tests pass; live replay of the screenshot conversation (twice) ends with AMD→DEL + Delhi hotel 3 nights. Not committed.

### 2026-12-02: Session 13 (Phase 4: P4.1–P4.9)
**Done:** P4.1 red-team suite `tests/redteam/` (corpus.json: hotel descriptions/names, user messages incl. Hinglish, forged approvals, preferences, policy edits, A2A payloads; LLM faked as fully fooled) — found and fixed: chat-template role tokens not flagged, zero/negative budgets accepted, non-dict approval selections crashed the node. P4.2 reply check on every conversation-suite run (flight numbers, DEMO refs, ₹ amounts must come from state). P4.8 sweeper (`orchestrator/sweeper.py`, `payments.thread_id`) + `scripts/crash_drill.py` (real process kills). P4.7 security review: PyJWT 2.15.0, API docs off, signed webhook freshness, web security headers, route-guard matrix test. P4.6 `PROVIDER_MODE=fixtures` load profile + `scripts/load_test.py`; profile found ag_ui_langgraph rebuilding the graph schema per run (~38% CPU) → cached. P4.9 README/RUNBOOK/DEMO_SCRIPT. Fresh-clone check found the SerpApi cache key wasn't namespaced (test errors leaked into the shared cache) → fixed.
**Tests:** offline `uv run pytest -q` → 351 passed, 32 deselected (live), ~15 s; ruff clean. Live 32/32 (26 on the first run; 6 hit Groq 429 and passed on re-run once `GROQ_API_KEY_2` was added). Red-team live 12/12. Crash drills 8/8. Load 50/200/500, 0 failures. Fresh clone (no keys): 350 passed + 3/3 bookings. Results saved in `docs/test-results/`, summary `docs/TEST_RESULTS.md`. Not checked: rebuilt Docker stack + browser rehearsal.
**Decisions:** see Decisions table (drills by process kill on the test DB, compose stays 1 API worker, CSP inline scripts accepted, CopilotKit npm advisories accepted).
**Blockers:** Part 4 text (P4.10). Rehearsal + Docker check need the running compose stack replaced (owner's call).
**Next:** with the owner's OK, `docker compose --profile stack up -d --build --wait` with Phase 4 code, then rehearse docs/DEMO_SCRIPT.md with timings; push `phase-4` to main when asked.

### 2026-12-02: Session 12 (Phase 4: P4.5, P4.3, P4.4, P4.1/P4.2 core)
**Done:** P4.5 observability (`dcce256`): Redis metrics (counters + latency histograms), JSON logs with trace/thread/user hash, PII redaction in logs and Langfuse. P4.3 resilience (`c098450`): Redis circuit breakers, provider + per-user rate limits (`/agent` 429), coalesced searches. P4.4 admin demo panel (`aa29a98`): 6 scenario switches, `/admin` API + page, audit, `/demo/*` removed. P4.1/P4.2 core: `guards.check_untrusted`/`escape_for_prompt`/`numbers_supported`, escaped previous-request context in intake, router drops fake booking refs and out-of-range picks, policy answer number check.
**Tests:** `uv run pytest -q` → 281 passed, 20 deselected (live), ~13 s; ruff clean. Not checked: admin panel in the browser, rebuilt Docker stack.
**Decisions:** see Decisions table (Redis shared state, breakers never on writes, per-admin switches, `ADMIN_EMAILS`=Alice, policy number check).
**Blockers:** Part 4 text (P4.10).
**Next:** P4.1 red-team corpus (`tests/redteam/`), P4.2 conversation no-invented-id check, then P4.8 → P4.7 → P4.6 → P4.9.

### 2026-12-02: Session 1 (Phase 1)
**Done:** P1.1–P1.12 (repo, compose, config + demo guard, schemas, LLM client, router, SerpApi flight adapter + cache, ranking/budget, LangGraph orchestrator with approval interrupt + reprice + Postgres checkpoints, sandbox booking ledger, FastAPI AG-UI endpoint, Next.js + CopilotKit UI). P1.13 code hook only.
**Tests:** `uv run pytest -q` → 52 passed (2 live deselected); `uv run pytest -m live` → 2 passed (Groq + Gemini real calls, router on the example sentence); `ruff` clean; web `tsc` + `eslint` clean.
**Exit criteria checked:**
1. ✅ Example request end to end in the browser → approval card (all options flagged over the ₹6,000 budget, cheapest ₹584 over) → Approve → `DEMO-1BMCYU`.
2. ✅ "Book a non-stop flight from Mumbai to Delhi" → "Could you tell me the travel date?" → "15 December, morning please" → approval card with context kept (browser).
3. ✅ Backend killed while the approval card was open, restarted, Approve clicked → booked `DEMO-NJHB91` (browser). Also an automated test with fresh graph + checkpointer objects.
4. ✅ No double booking: 5 concurrent confirms with one key → 1 booking (test); ledger has 46 rows / 46 unique keys.
5. ✅ `RAZORPAY_KEY_ID=rzp_live_…` → app import raises `UnsafeConfigError` (test + real check).
6. ✅ All unit tests run without network (SerpApi fixtures, mocked LLM).
7. ❌ Langfuse trace: no Langfuse instance yet (see blockers).
**Also verified in browser:** Cancel on the approval card books nothing.
**Decisions:** 8 new rows in the Decisions table.
**Blockers:** Langfuse hosting choice.
**Next:** decide Langfuse option → finish P1.13 → close Phase 1 → write `docs/plans/phase-2.md`.
**Update (same day):** P1.13 done with Langfuse Cloud (EU). Verified: trip `DEMO-K4BMXJ` = 2 traces (before/after approval) in one session = the chat thread id, user `demo-user`, env `demo`; router LLM call recorded as a generation (973 input / 101 output / 351 reasoning tokens); nodes router → search → rank → approval → reprice → book visible. Exit criterion 7 ✅ → **Phase 1 complete.** Tests: 52 passed, ruff clean.

### 2026-12-02: Session 2 (Phase 2 planning)
**Done:** wrote [docs/plans/phase-2.md](docs/plans/phase-2.md) (P2.0–P2.11, interfaces, tests, review focus, exit criteria). Researched auth (→ Better Auth) and Razorpay local testing (→ signature + fetch; webhooks via signed fixtures). Updated ARCHITECTURE/COMPONENTS/DEVELOPMENT_PLAN for Better Auth.
**Tests:** none run (planning only).
**Blockers:** Razorpay test Key ID + Secret; Resend API key.
**Next:** P2.0 (test DB + fixtures), then P2.2/P2.3.

### 2026-12-02: Session 3 (Phase 2)
**Done:** P2.0 (test DB `tripmate_test`, fixture recorder, 3 more SerpApi fixtures + Frankfurter), P2.2 (hotel agent, airport geo, shared SerpApi client, hotel ranking), P2.3 (FX, totals, budget report, refund/change quotes), P2.4 (router learns hotels/total budget/flex days; parallel `Send` search per item; bounded hotel radius relax; fare questions; one trip approval card in API + UI; ordered booking), P2.6 (sandbox: hotels, cancel, change, per-user reads, transactional outbox, failure hook).
**Tests:** `uv run pytest -q` → 98 passed; `pytest -m live` router tests → 2 passed (real LLM classifies the full interview sentence as `book_package` with hotel near DEL, 15 Dec, 1 night); ruff + web tsc/eslint clean.
**Verified in browser:** full interview sentence → one approval card (5 flights over budget by ₹584 + 5 hotels near DEL with distances) → approve → flight `DEMO-225OMH` then hotel `DEMO-1SRNO5`.
**Found by tests:** listings without GPS were treated as "near"; fixed. Plan's change-fee rule was wrong; fixed.
**Blockers:** Razorpay test keys.
**Next:** P2.1 (Better Auth + thread ownership) — doesn't need Razorpay; then P2.5 when keys arrive.

### 2026-12-02: Session 4 (Phase 2, payments)
**Done:** P2.5 as a simulated payment gateway: gateway module + tables, TripMate payment ledger (orders, verification, refunds, webhook receiver), payment step in the graph (crash-safe), demo checkout in the UI with success/failure, `/sandbox-pay/checkout` + `/webhooks/payments` endpoints.
**Tests:** `uv run pytest -q` → 116 passed. New: 14 payment tests (tampered signature/order/amount/failed status rejected, idempotent order/refund, refund cap, webhook signature + dedupe, live mode refuses simulator) and graph tests (forged payment books nothing, cancel at payment, declined then retry on the same order, **crash after capture → resume books once with one order**).
**Verified in browser:** full interview sentence → approve → demo checkout ₹7,267 → "Simulate failed payment" shows the decline → pay with UPI → flight `DEMO-1GXAJ9` + hotel `DEMO-9S5QVU`. DB: 1 order, failed card attempt + captured UPI payment, ledger CAPTURED, 1 signed `payment.captured` webhook recorded.
**Exit criteria:** "full example → payment → flight + hotel" ✅ except notification/email (P2.9).
**Next:** P2.7 saga (partial failure → ask → refund via the gateway), then P2.1 auth.

### 2026-12-02: Session 5 (Phase 2, saga)
**Done:** P2.7: `book` stops at the first provider failure → `partial_failure` (interrupt: keep booked / cancel all; nothing booked → refund without asking) → `compensate` (sandbox cancel + gateway refund per item, own idempotency keys, safe to re-run). Partial-failure card in the UI; `/demo/fail-next` switch.
**Tests:** `uv run pytest -q` → 122 passed. New: asks before undoing; keep → refunds only the failed item; cancel all → cancels flight + refunds both items; dismiss keeps bookings; first item fails → refund without asking; **real gateway: cancel all refunds exactly once even when compensation re-runs**; price rise creates no payment order.
**Verified in browser:** hotel set to fail → full example → approve → pay ₹7,267 → card "Part of your trip couldn't be booked" (flight `DEMO-KZZC6A` booked; keep → refund ₹683, cancel all → refund ₹7,267) → Cancel everything → "₹7,267 has been refunded". DB: flight CANCELLED with ₹6,584 refunded, hotel FAILED, payment 726700 captured / 726700 refunded, gateway `refunded`, 2 refund rows.
**Fixed:** saga message showed the internal id `stay1`; now the readable label.
**Exit criteria met (3/6):** price rise → back to approval, no order; hotel failure → user asked, cancel all → flight cancelled + one refund per item; duplicate webhook processed once.
**Next:** P2.1 (Better Auth + thread ownership), then P2.8 (manage bookings).

### 2026-12-02: Session 11 (Phase 4 planning)
**Done:** pushed Phase 3 to `main` (fast-forward, 9 commits, secret scan clean). Wrote [docs/plans/phase-4.md](docs/plans/phase-4.md) from the current code: where things stand, global constraints, review focus, file structure, P4.1–P4.10 with interfaces and tests, exit criteria, owner inputs, order. Branch `phase-4`. **No Phase 4 code written** (owner asked for the plan only).
**Plan decisions (to confirm when development starts):** admin = `ADMIN_EMAILS` allow-list; scenario switches per admin user, one-shot, audited, demo mode only (replace `/demo/fail-next`, `/demo/ask-next`); load test and crash drills run against `PROVIDER_MODE=fixtures` (no SerpApi/LLM quota used); load generator is a small httpx + asyncio script (no Locust/k6 dependency); recovery sweeper resumes threads stuck after payment capture or mid-compensation (needs `payments.thread_id`).
**Tests:** none run (planning only).
**Blockers:** Part 4 text of the interview question (P4.10); `ADMIN_EMAILS` value from the owner.
**Next:** on the owner's go-ahead, P4.5 metrics + structured logs, then P4.3 resilience.

### 2026-12-02: Session 10 (Phase 3: P3.2–P3.11, exit criteria)
**Done:** P3.2 memory (per-user pgvector recall, preferences with structured hints, stays remembered once per booking, "like my X trip" two-step retrieval with reasons, Preferences tab). P3.3 Policy Agent (demo policy, section chunks with heading paths, LLM rule extraction cached per version and validated by code, cited answers) + P3.4 policy-first ranking (airlines, cabin, nightly cap, advance days; never relaxed; notes on cards). P3.10 multi-intent (≤ 3, in order, each with its own approval) + follow-ups ("the second one", "make it Air India instead"). P3.5–P3.7 every agent behind A2A (a2a-sdk 1.4, JSON-RPC), discovery by skill from Agent Cards, scoped HS256 tokens (aud/scope/sub) checked before any work, typed errors, read-only retries. P3.8 Hotel Agent rebuilt on Google ADK 2.15.1 (`to_a2a`), asking back via a long-running tool (= `input-required`). P3.9 one trace across all 8 agents (traceparent over A2A, through the outbox, and across approve/pay runs via state). P3.11 Dockerfiles + compose `stack` profile with each agent in its own container. Also: `next build` fixed (home route per request).
**Tests:** `uv run pytest -q` → 233 passed (new: test_memory 12, test_policy 11, test_multi_intent 5, test_a2a 19, test_hotel_adk 7, test_tracing 1, + API/router/conversation/config tests). Live: `-m live tests/conversations` 15/15 (earlier run; policy/booking types re-run after the router fix 4/4), policy rule extraction 1/1, embeddings 1/1. ruff clean; web tsc + eslint clean; `npm run build` passes.
**Exit criteria (6/6):**
1. ✅ "like my Goa trip": browser (Alice) booked a real Goa stay `DEMO-ETVSX2` (All Seasons Guest House, 3★, ₹1,659) → "Book a hotel near Delhi airport on 15 December for 1 night, like my Goa trip" → 5 hotels, all ≥ 3★ within ±40 % of ₹1,659, each "…like your Goa stay" (+ test).
2. ✅ Policy: real BOM→DEL search → "Akasa Air (QP) flights removed: not an approved airline (Travel Policy §2.1)" (also SpiceJet, Air India Express); user asking for Akasa still gets only 6E/AI (test). Policy questions answered with citations in the browser (§2.2 cabin, §3.2 hotel cap).
3. ✅ Agent Cards: all 7 fetched over HTTP between compose containers (`/.well-known/agent-card.json`, skills listed); the orchestrator routes by skill id from cards (test: a renamed agent still receives `search_hotels`).
4. ✅ ADK Hotel Agent: browser showed the hotel-agent's tie-break question (`/demo/ask-next`), answer → same A2A task completed → results; tests cover the natural tie, preference auto-answer and dismissal.
5. ✅ Tokens: 7 rejection cases (none, garbage, expired, other audience, wrong scope, wrong issuer, wrong key) → 401/403 with no work done; user taken from `sub`, not the payload.
6. ✅ Langfuse Cloud: the interview sentence booked on the compose stack (`DEMO-4ORTWJ` + `DEMO-KT0QSH`, ₹7,529) → one trace with spans from all 8 agents (orchestrator run + resumes, policy, preference, flight, hotel/ADK, price, booking, notification).
**Found and fixed:** protobuf Struct turned paise into floats (now JSON text); a2a client wraps transport errors (retry logic); ADK's generic failure lost error types; tie-break asked on every Delhi search (narrowed to top two); Groq 429s during browser checks (fallback worked, just slow); "Can I book business class…" routed as a booking (router prompt); policy citations "§2.2" vs "2.2"; 7 containers deadlocked bootstrapping the schema (advisory lock + test); `next build` failed on the session check; tests were sending spans to Langfuse because `.env` re-supplied the key (now forced empty + test).
**Known, not fixed:** `datetime.now()`/`date.today()` in policy advance-days and manage tests means date-bound fixtures (15–16 Dec 2026) stop matching after ~12 Dec 2026; a2a-sdk logs a deprecation warning for its legacy tracing; the compose stack is left running on 8765/3007 (stop with `docker compose --profile stack down`).
**Next:** write `docs/plans/phase-4.md` (prompt-injection red team, hallucination guards, resilience, scenario switches panel, observability, load test, security review, crash drills, docs + demo script).

### 2026-12-02: Session 9 (Phase 3 planning + P3.1)
**Done:** Pushed Phase 1 + 2 to `main` (fast-forward, 32 commits, secret scan clean). Branch `phase-3`. Wrote [docs/plans/phase-3.md](docs/plans/phase-3.md) (P3.1–P3.11, verified library APIs, review focus, exit criteria) after probing the libraries in a scratch venv: `a2a-sdk` 1.4.0 server + client round trip over ASGI including `input-required` → `completed`; `google-adk` 2.15.1 `to_a2a` + long-running tools → `input-required`, installs alongside a2a-sdk 1.4.0. Recorded design deviations in COMPONENTS/ARCHITECTURE (embeddings endpoint, HS256 agent tokens, ADK hotel agent without LLM). P3.1: `CREATE EXTENSION vector`, tables `user_memory` (HNSW cosine), `policy_chunks`, `policy_rules`, `embedding_cache`; `shared/embeddings.py` (`embed` with Postgres cache + one batched call for misses, `vector_literal` with a 768-dim check, `EmbeddingError`).
**Tests:** `uv run pytest -q` → 174 passed (5 new in `tests/test_embeddings.py`: extension, dim check, cache + order, failure, cosine nearest-first); `uv run pytest -q -m live tests/test_embeddings.py` → 1 passed (real Gemini: 768 dims). ruff clean.
**Note:** the running dev API applies the new schema at its next restart.
**Next:** P3.2 Preference / Memory Agent (tests first: per-user recall, "like my Goa trip" two-step retrieval, preferences save/delete, trip summary once per booking).

### 2026-12-02: Session 8 (Phase 2, notifications + UI v2 + conversation tests)
**Done:** P2.9 (`orchestrator/events.py` relay + Redis Stream consumer group with re-claim, `agents/notification_agent/notifier.py` in-app notification + `[DEMO]` Resend email, `notifications` table, `GET /trips`, `GET /notifications`, `POST /notifications/read`, worker task in the API lifespan). P2.10 (notification bell with unread badge, polling 10 s, closes on outside click/Escape; My Trips tab with status badges and Cancel / Change date buttons that post into the chat; `CancelCard`, `ChooseBookingCard`; change quote on the approval card; session-checked proxies). P2.11 (conversation test per request type + live router test per type). New branch `phase-2`.
**Tests:** `uv run pytest -q` → 169 passed (new: 6 notification tests with real Postgres + Redis, 2 API tests, 15 conversation tests); `uv run pytest -q -m live tests/conversations` → 15 passed (real Groq router classifies one sentence per type). ruff clean; web `tsc` + `eslint` clean.
**Verified in browser (Alice test account):** the interview sentence → package card → approve → demo checkout ₹7,267 → `DEMO-UFPNVS` + `DEMO-4AH8US` → bell 1 → 3 unread with both confirmations. My Trips → Cancel hotel → cancel card (refund ₹683) → cancelled, refund on the original payment. "Move my Delhi flight to the 16th" → change card (₹210 fare difference + ₹2,500 fee, pay ₹2,710) → checkout ₹2,710 → `DEMO-UFPNVS` `CHANGED` → `DEMO-0F41EJ` `CONFIRMED` (`changed_from`, 2 payment keys). Search-only, fare question (14–16 Dec), hotel-only (`DEMO-R8PNOT`), round trip (`DEMO-FOC3YT` + `DEMO-8S2Z60`, ₹12,972), "What's my PNR?" all work. Bob: 0 trips, 0 notifications, a forged `x-tripmate-user` from the browser is ignored; `/api/trips`, `/api/notifications`, `/api/notifications/read` and Python `/trips` → 401 without a session. DB: every outbox event published and turned into one notification.
**Exit criteria (5/6):** round trip / hotel-only / search-only / fare question / change / cancel / status / My Trips in the browser ✅ (new); price rise, partial failure, duplicate webhook, user isolation ✅ (earlier sessions + this one). Criterion 1 ✅ except the email: Resend answered 403 because its test sender only delivers to the Resend account owner's address and the test accounts use made-up addresses.
**Found and fixed:** router prompt braces broke `str.format` (20 tests failed until escaped); bell dropdown didn't close on outside click; live router tests failed intermittently because the cached LLM client outlived per-test event loops (live tests now share one loop; production uses one loop).
**Known, not fixed:** Next.js dev warning "uncached data during prerendering" on `/` (the session check from P2.1); old booking snapshots (before P2.8) have no route, so "Change date" on them answers "cancel and book instead"; `emailed_at` is also set when Resend permanently refuses an email.
**Blockers:** to finish criterion 1, sign up a local account with the Resend owner's email address and book once, then check the inbox.
**Update (same session):** created a local account with the Resend owner's address (password in git-ignored `web/.env.local` as `TEST_USER_C_*`), booked hotel `DEMO-W060L7` (₹683, demo checkout) → one notification, and Resend **accepted** the `[DEMO] Booking confirmed: DEMO-W060L7` email (HTTP 200, id `01a23661-e3cd-75fd-aae1-d30cf33f4dcb`; the notifier now logs accepted ids). The owner confirmed the email arrived. Exit criterion 1 ✅ → **Phase 2 complete (6/6).**
**Next:** write `docs/plans/phase-3.md` (memory, policy, A2A) from the current code.

### 2026-12-02: Session 7 (Phase 2, manage bookings)
**Done:** P2.8 in `orchestrator/nodes/manage.py`: status/list from the ledger (no LLM); cancel = find the booking (asks `choose_booking` if several match) → `approve_cancel` card with the refund quote → sandbox cancel + refund; flight date change = search the new date (same route, stops, time of day) → approval card with fare difference + ₹2,500 fee per option → payment only if something is due → old `CHANGED`, new `CONFIRMED`, refund if the new flight is cheaper; hotel change → "cancel and rebook". Flight offers now store origin/destination; bookings store which payments paid for them; `Money.display` handles negatives; router prompt explains how to describe the booking.
**Tests:** `uv run pytest -q` → 146 passed (13 new in `tests/test_manage.py`, real Postgres + sandbox + simulated gateway): "what's my PNR" lists only my refs; someone else's ref → not found (status and cancel); cancel my Delhi hotel → refund quote → approve → `CANCELLED`, refunded once, a second cancel finds nothing; flight cancel keeps the ₹3,000 fee; declining changes nothing; two hotels → choose; un-offered ref → nothing changes; change to 16 Dec → quote (₹574 fare difference + ₹2,500 fee) → pay ₹3,074 → old `CHANGED`, new `CONFIRMED` with `changed_from`; change without a date asks; refund across two payments happens once. Live router check (Groq): "Cancel my Delhi hotel", "Move my Delhi flight to the 16th", "What's my PNR?", "Show my upcoming trips", "Cancel booking DEMO-ABC123" all classified with the right fields. ruff clean.
**Not verified in browser:** the UI has no cards yet for `approve_cancel` / `choose_booking`, and the approval card doesn't show the change quote. That is P2.10 (CancelCard, ChooseBookingCard); until then those interrupts render nothing in the chat.
**Decisions:** 4 new rows in the Decisions table.
**Next:** P2.9 notifications (outbox relay → Redis Stream → bell + Resend email), then P2.10 UI v2.

### 2026-12-02: Session 6 (Phase 2, auth)
**Done:** P2.1. Python: `shared/auth.py` (`verify_internal`), own authenticated `/agent` endpoint with thread ownership (router stores `owner_id`), auth on `/sandbox-pay/checkout` (own orders only) and `/demo/fail-next`; webhook stays signature-only; `/health` public. Web: Better Auth (email + password, Postgres), `/login` (sign in / create account), protected home page with name + Sign out, CopilotKit route with per-request `HttpAgent` carrying the verified user + `identifyUser`, protected checkout proxy. `web/.env.example`, README setup steps.
**Tests:** `uv run pytest -q` → 133 passed. New `tests/test_api.py`: no/wrong token → 401; Bob on Alice's thread → 403 and checkpoint unchanged; checkout/demo endpoints need auth; checkout only for own order (404 otherwise); webhook still signature-checked; health public. Web tsc + eslint clean.
**Verified:** `/` → 307 `/login` without session; chat route 401; Python 401. Browser: created test account Alice (credentials in git-ignored `web/.env.local`), booked `DEMO-K87NXA` → row owned by Alice's user id. Bob (second test account) running Alice's thread: Next.js/CopilotKit 404 "Thread not found"; Python directly with valid token + Bob's id: 403 "not your conversation"; Bob has 0 bookings.
**Exit criteria (4/6):** + users can't resume each other's threads; booking reads/cancels are per-user (data layer tests; My Trips endpoint comes in P2.10).
**Next:** P2.8 manage bookings (status, list, cancel, change flight date).

<!-- Template, copy for each session, newest on top:
### YYYY-MM-DD: Session N (Phase X)
**Done:** task IDs + one line each
**Tests:** command run → result (e.g. `pytest` → 42 passed)
**Exit criteria checked:** which ones, pass/fail
**Decisions:** (also add to the Decisions table)
**Blockers:**
**Next:** the first task for the next session
-->

### 2026-12-02: Session 0 (design)
**Done:** Read the interview question; researched free APIs and LLMs; wrote ARCHITECTURE.md (architecture, 15 query types, agents, state schema, flows, scenarios, demo mode) and COMPONENTS.md (Part 2 answers and tool choices); wrote DEVELOPMENT_PLAN.md (4 phases), RULES.md, this file, and CLAUDE.md.
**Tests:** none (no code yet).
**Decisions:** see table above.
**Blockers:** Part 4 text missing; API keys not yet created.
**Next:** write `docs/plans/phase-1.md` (detailed, test-first), then start P1.1.
