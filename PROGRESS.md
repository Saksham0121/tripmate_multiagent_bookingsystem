# TripMate: Progress Tracker

> Updated at the **end of every coding session** (RULES.md #4).
> Newest session log entry goes on top. Task IDs refer to [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md).

**Current phase:** Phase 0 (design) complete → **next: Phase 1**
**Mode:** demo (no real bookings, no real money)
**Last updated:** 2026-12-02

---

## Phase status

| Phase | Status | Tasks done | Exit criteria met | Detailed plan |
|---|---|---|---|---|
| 0. Design | ✅ Done | — | — | ARCHITECTURE.md, COMPONENTS.md |
| 1. Foundation + flight booking slice | ⏳ Not started | 0 / 13 | 0 / 7 | `docs/plans/phase-1.md` (to write) |
| 2. Full booking engine | ⏳ Not started | 0 / 11 | 0 / 6 | — |
| 3. Memory, policy and A2A | ⏳ Not started | 0 / 11 | 0 / 6 | — |
| 4. Hardening and interview demo | ⏳ Not started | 0 / 10 | 0 / 5 | — |

Status values: ⏳ Not started · 🔨 In progress · ✅ Done · ⛔ Blocked

---

## Task checklist

### Phase 1: Foundation + flight booking slice
- [ ] P1.1 Repo setup
- [ ] P1.2 Local infra (Docker Compose)
- [ ] P1.3 Config + demo-mode guard
- [ ] P1.4 Shared schemas
- [ ] P1.5 LLM client (Gemini + Groq fallback)
- [ ] P1.6 Router
- [ ] P1.7 Flight Agent (SerpApi + fixtures)
- [ ] P1.8 Deterministic nodes (rank, budget, loop guard)
- [ ] P1.9 Orchestrator graph + PostgresSaver
- [ ] P1.10 Sandbox Provider (flights)
- [ ] P1.11 Backend API (AG-UI)
- [ ] P1.12 Web UI v1
- [ ] P1.13 Tracing v1 (Langfuse)

### Phase 2: Full booking engine
- [ ] P2.1 User auth (Auth.js)
- [ ] P2.2 Hotel Agent (SerpApi Hotels)
- [ ] P2.3 Price / Budget Agent
- [ ] P2.4 Multi-item graph
- [ ] P2.5 Razorpay test payments
- [ ] P2.6 Booking Agent (hotels, change, cancel)
- [ ] P2.7 Saga + reprice
- [ ] P2.8 Manage bookings paths
- [ ] P2.9 Notifications (outbox → Redis Stream → bell + email)
- [ ] P2.10 UI v2 (My Trips, payment, bell)
- [ ] P2.11 Conversation tests per request type

### Phase 3: Memory, policy and A2A
- [ ] P3.1 pgvector setup
- [ ] P3.2 Preference / Memory Agent
- [ ] P3.3 Policy Agent
- [ ] P3.4 Precedence in ranking
- [ ] P3.5 A2A servers
- [ ] P3.6 Discovery + client
- [ ] P3.7 Agent auth
- [ ] P3.8 Hotel Agent on another framework
- [ ] P3.9 Trace propagation
- [ ] P3.10 Multi-intent + follow-ups
- [ ] P3.11 Compose update

### Phase 4: Hardening and interview demo
- [ ] P4.1 Prompt-injection defence
- [ ] P4.2 Hallucination guards
- [ ] P4.3 Resilience
- [ ] P4.4 Scenario switches
- [ ] P4.5 Observability
- [ ] P4.6 Load test
- [ ] P4.7 Security review
- [ ] P4.8 Crash/recovery drills
- [ ] P4.9 Docs + demo script
- [ ] P4.10 Part 4 coding task

---

## Decisions

| Date | Decision | Why |
|---|---|---|
| 2026-12-02 | Web UI (Next.js + CopilotKit/AG-UI) is the only user channel; Telegram removed | Owner request; AG-UI handles streaming + LangGraph interrupts |
| 2026-12-02 | Demo mode: real search (SerpApi), Razorpay test payments, Sandbox Provider for bookings | No real bookings yet; Duffel test airline can't match real IndiGo/Air India offers |
| 2026-12-02 | pgvector over Qdrant | Small per-user data; Postgres already needed for checkpoints and bookings |
| 2026-12-02 | ~~Gemini Flash primary, Groq fallback~~ → **Groq `openai/gpt-oss-120b` primary, Gemini `gemini-3.5-flash-lite` fallback**, both through one OpenAI-compatible client | Tested with real keys: both return correct strict-schema JSON; Groq is far faster, Gemini's native endpoint is closed to this key and `gemini-3.8-flash` was overloaded |
| 2026-12-02 | Embeddings: `gemini-embedding-001` at 768 dims | Tested, works with the current key |
| 2026-12-02 | Agents in-process (Phases 1–2), behind A2A from Phase 3 | Faster start; same Pydantic interfaces, so no rewrite |

## Blockers / open questions

- [ ] Part 4 (Coding Task) text is missing from `TripMate_Interview_Question.md`. Needed by P4.10.
- [x] Groq key works (2026-12-02): `openai/gpt-oss-120b` returned correct strict-JSON trip fields.
- [x] **Gemini key (new one)**: embeddings work (`gemini-embedding-001`, 768 dims). Native `generateContent` returns empty 404s for this key, and Google says older models are closed to new users. **Text generation works through Gemini's OpenAI-compatible endpoint** (`/v1beta/openai/chat/completions`, `gemini-3.5-flash` answered). `gemini-3.8-flash` returned 503 "high demand" and `gemini-2.5-flash` is retired for new users. Consequence: use one OpenAI-compatible client for both Gemini and Groq.
- [x] **SerpApi key works** (2026-12-02): real BOM→DEL 15 Dec flights (58 options) and DEL-airport hotels (20) saved as fixtures in `tests/fixtures/serpapi/` (API key stripped). 2 of 250 monthly searches used. Note: the cheapest non-stop morning IndiGo flight in that data is ₹6,584, **above the ₹6,000 budget**, so the real example exercises the over-budget path.
- Serper.dev key: web search only (no flights/hotels endpoints). Not used.
- [ ] Docker Desktop must be running (installed, daemon off). Needed for P1.2.
- [ ] Install `uv` (P1.1). Python 3.13.5 is present; use it instead of 3.12.
- Keys are stored only in `.env` (permissions 600, git-ignored). Rotate them later since they were pasted into chat.

---

## Session log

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
