# TripMate MCP Server: Plan (proposed Phase 5)

> Status: **approved by the owner 2026-12-07 ("implement as v2"), built as Phase 5 on branch `phase-5` (session 15); see PROGRESS.md for what was verified.**
> Before any code (RULES.md #2, #3): the owner approves this plan, it is added to DEVELOPMENT_PLAN.md as Phase 5
> (after Phase 4 is done), and the design goes into ARCHITECTURE.md and COMPONENTS.md §6 (the "A2A vs MCP" section,
> which today says "no need for MCP until a tool is shared across LLM clients"). This plan is that trigger.
> Written 2026-12-07 from README, ARCHITECTURE, COMPONENTS, RULES, PROGRESS, SECURITY_REVIEW and the current code.
>
> **Owner decision (2026-12-07): v1 is local and single-user.** Only the owner uses it, from an MCP client on the same
> laptop (Claude Desktop / Claude Code), over **stdio**. No network listener, no OAuth. Remote, multi-user access is
> kept in §11 as a later upgrade, not built now.

---

## 1. Goal

Let any MCP client (Claude Desktop, Claude Code, Cursor, an IDE, another company's agent) use TripMate as a **set of
tools**: search flights and hotels, ask policy questions, look at trips, manage preferences, and **start** a booking,
while every rule in RULES.md still holds.

One sentence that drives the whole design:

> **The MCP server is a new front door, not a new back door.** It gets no power the web app's user doesn't have,
> and less power than the orchestrator: it can never approve, pay, book, cancel or refund by itself.

### Where it sits (protocol map from ARCHITECTURE §3)

| Protocol | Connects | In TripMate |
|---|---|---|
| AG-UI | agent ↔ user interface | web app ↔ orchestrator (exists) |
| A2A | agent ↔ agent | orchestrator ↔ 7 agents (exists) |
| **MCP** | **LLM app ↔ tools/data** | **external MCP client ↔ TripMate (this plan)** |

```
MCP client (Claude Desktop / Claude Code, same laptop)
   │  stdio: the client starts `uv run python -m tripmate.mcp_server` as a child process
   ▼
TripMate MCP server  (tripmate/mcp_server/, no port)
   │  user_id = MCP_USER_ID from .env, checked against the Better Auth user table at startup
   │  per-user rate limit, quota, audit, redaction, tracing
   │
   ├── A2A (JWT iss=tripmate-mcp, sub=user, READ/memory scopes only) ──► Flight, Hotel, Policy, Price,
   │                                                                     Preference, Booking(read), Notification
   └── LangGraph graph (same PostgresSaver, owner_id = user) ──► runs up to the approval interrupt, then stops
                                                                 → returns a link: approve + pay in the web app
```

---

## 2. Non-negotiable design principles (mapped to RULES.md)

| # | Principle | Rule | How |
|---|---|---|---|
| 1 | **No money moves through MCP.** Approval and payment happen only in the web app, by the signed-in human | #8, #10, #13 | Booking-type tools stop at the `interrupt()` and return a deep link. No MCP tool calls `book_item`, `create_order`, `confirm_payment`, `refund*`, `cancel_booking`, `change_booking` |
| 2 | **Approval is out-of-band.** MCP elicitation is *not* used for approval | #8 | The MCP client (and its LLM) sits between the server and the human, so an elicitation answer can't prove a human clicked. Only the web app's session can |
| 3 | **The MCP server is a least-privilege caller** | #19 | Its own JWT issuer `tripmate-mcp`; agents accept it only for an explicit scope allow-list (§5). It never holds payment/booking credentials or `INTERNAL_API_TOKEN` |
| 4 | **Every call is for one fixed user** | #18 | `user_id` comes only from `MCP_USER_ID` in `.env`, never from a tool argument. Every A2A call carries `sub = user_id` |
| 5 | **No local listener** | attack surface | stdio only: nothing on the network for another process or a web page to reach |
| 6 | **Tool output is untrusted data** | #15 | Provider text is wrapped/sanitised (reuse `hotel_agent.sanitise` / `untrusted`), returned as `structuredContent` with an `outputSchema`, never as instructions |
| 7 | **Ids come from us, not the LLM** | #12 | Tools taking an id (`offer_id`, `booking_ref`, `memory_id`, `thread_id`) check it exists and belongs to the user before use |
| 8 | **Money is integer paise** | #7 | Outputs carry `amount_minor` + `currency`, plus a display string. No floats |
| 9 | **Demo-mode guard** | #6 | Server calls `assert_safe_mode()` at startup; refuses live keys in demo |
| 10 | **Static, reviewed tool definitions** | tool poisoning | Tool names/descriptions are constants in code; no dynamic tool lists; `listChanged` off |
| 11 | **Bounded and cheap** | #22, #25 | Timeouts on every call, per-user rate limits, a per-user daily SerpApi search budget, 5-min search cache (exists) |
| 12 | **Observable, PII-free** | #17, #20 | One trace per tool call (`init_tracing`, `bind`), logs through `redact`, audit row per call |
| 13 | **Reuse, don't fork** | #21, #27 | Calls the existing agents via `AgentDirectory` and the existing graph. No business logic is copied into the MCP server |

---

## 3. Scope: what to expose

### 3a. Tools (v1)

Annotations follow the MCP spec (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).

| Tool | Backed by (existing) | Scope needed | Annotations | Notes |
|---|---|---|---|---|
| `search_flights` | Flight Agent `search_flights` | `flights.search` | read-only, open-world | Costs a SerpApi search → counts against per-user quota. Inputs: IATA codes, date, time window, stops, cabin, airlines, budget (paise) |
| `search_hotels` | Hotel Agent `search_hotels` | `hotels.search` | read-only, open-world | Same quota. Descriptions wrapped as untrusted. `input-required` tie-break → returned as a normal result asking the user to narrow down |
| `ask_policy` | Policy Agent `answer_policy_question` | `policy.read` | read-only | Returns answer + section citations |
| `list_trips` | Booking Agent `list_bookings` | `bookings.read` | read-only | Own bookings only |
| `get_trip` | Booking Agent `get_booking` | `bookings.read` | read-only | `booking_ref` must belong to the caller |
| `list_preferences` | Preference Agent `list_memories` | `memory.read` | read-only | |
| `save_preference` | Preference Agent `save_preferences` | `memory.write` | idempotent | Structured input (airlines, seat, time), not free text |
| `forget_preference` | Preference Agent `delete_memory` | `memory.write` | **destructive** | Own rows only; 404 otherwise |
| `list_notifications` | Notification Agent `list_notifications` | `notifications.read` | read-only | |
| `plan_trip` | Orchestrator graph (router → search → rank → budget) | (graph) | not read-only | Natural-language request. Runs the graph on a new `mcp-…` thread owned by the user until it finishes or pauses. Returns the replies, ranked options, and at a pause the card's data **plus a link** that opens the web app with the request ready to send. Never resumes an `interrupt()` |
| `continue_trip` | Same graph, same thread | (graph) | not read-only | Answer a clarifying question / refine. Rejected if the thread is paused at any interrupt (approval, payment, choose, tie-break): those are web-only |
| `request_cancellation` | Graph `cancel_booking` path | (graph) | not read-only | Checks the booking is the user's, runs up to the refund card, returns the refund quote + web link. Does not cancel |

**Deliberately not exposed:** `book_item`, `change_booking`, `cancel_booking`, `create_order`, `confirm_payment`,
`refund`, `refund_from`, `payment_for`, `save_hotel_stay`, `mark_notifications_read` (UI state), admin scenarios,
metrics, audit. Admin stays in the web app.

### 3b. Resources (read-only context)

| URI | Content |
|---|---|
| `tripmate://policy/current` | Current travel policy text + version (from `data/policies/`) |
| `tripmate://cities` | The 14 supported cities and airport codes |

### 3c. Prompts

| Prompt | Purpose |
|---|---|
| `plan_business_trip` | Template that collects origin, destination, dates, budget and calls `plan_trip` |
| `compare_dates` | Fare question over ±N days (`fare_question` path) |

Keep v1 at this size. Anything else waits for a real need (#27).

---

## 4. Technology choices

| Concern | Choice | Why / alternative rejected |
|---|---|---|
| SDK | Official **`mcp` Python SDK** (includes FastMCP), version pinned (#24) | Same language as the backend, typed tools from Pydantic models. The separate `fastmcp` 2.x package is not needed for v1 |
| Transport | **stdio** only | Single local user; the MCP spec says stdio servers take credentials from the environment, not OAuth. Streamable HTTP waits for §11 |
| Running it | The MCP client launches `uv run python -m tripmate.mcp_server` (`make mcp` for a manual run). No compose service | Agents either run in the same process (like `make api`) or are reached through `AGENT_CARD_URLS` (Docker stack) |
| User identity | `MCP_USER_ID` in `.env` = the owner's Better Auth user id; startup fails if it is empty or not in the user table | No sign-in flow needed for one local user; secrets stay in `.env`, not in the client's config file |
| Agent auth | Existing `agent_auth.issue_token`, new issuer `tripmate-mcp` + scope allow-list | One small change, same verification code |
| Graph access | Import `build_graph` with the same `AsyncPostgresSaver` | Same checkpoints, so the web app can open the thread later |

---

## 5. Security design (detail)

### 5.1 Identity: MCP client → MCP server (local)
- Trust boundary = the owner's OS account: only a process the owner starts can talk to the server (stdio pipe).
- `MCP_USER_ID` from `.env` is the only identity. Startup checks it exists in the Better Auth `user` table; tool
  arguments never carry a user id.
- `MCP_TOOLS` in `.env` (default `read,memory,plan`) switches tool groups off, standing in for OAuth scopes.
- **stdout is the protocol channel**: all logs go to stderr (one stray `print` corrupts the session). A test checks it.
- The client config file (e.g. `claude_desktop_config.json`) holds only the command and the repo path, never keys.

### 5.2 Authorisation: MCP server → agents
- Change `agent_auth` to support a second issuer: `iss = tripmate-mcp`. Agents keep a per-issuer scope allow-list:
  - `tripmate-mcp` may hold: `flights.search`, `hotels.search`, `policy.read`, `price.read`, `bookings.read`,
    `memory.read`, `memory.write`, `notifications.read`.
  - Anything else from that issuer → **403 before any work**, even with a valid signature.
- Production: separate key per issuer (RS256, private key only in the MCP container), so a stolen MCP key can't sign
  orchestrator tokens. Demo: separate HS256 secret `MCP_AGENT_JWT_SECRET` (32+ chars, startup check).
- `sub = user_id` on every token; agents already filter by it (#18).

### 5.3 Booking/payment boundary
- `plan_trip` / `continue_trip` / `request_cancellation` run the graph with an MCP-specific config flag
  and stop at the first `interrupt()`, returning `{status, replies, pause: {type, card}, continue_url}`.
- **The MCP server never resumes an interrupt** (no `Command(resume=…)` in the package; a test checks the source).
  Every money step in the graph sits behind one, so the graph run by MCP stops before any of them.
- `continue_url` = web app URL + `?ask=<the original request>`. The web app shows a "Continue this request from
  Claude?" banner; **Send** re-runs it in a normal web thread (searches hit the 5-minute cache), where the usual
  approval card, reprice and payment happen. Nothing is sent automatically, so a crafted link can only pre-fill text.
  # shortcut: the request text rides in the URL (local, single user); remote use would store it server-side by id.
  (Opening the same `mcp-…` thread in the web app was rejected: CopilotKit v2 doesn't load an existing thread's
  pending interrupt reliably.)
- Test that **no sequence of MCP tool calls** can reach `book_item` / `create_order` / `refund` (see §8).

### 5.4 Prompt injection and tool safety
- **Outputs**: every tool returns `structuredContent` that validates against a declared `outputSchema`, plus a short
  text summary built by code (not by an LLM). Provider strings (hotel names, descriptions, amenities) are sanitised
  and length-capped, and wrapped in a clearly marked `untrusted` field.
- **Inputs**: Pydantic models with tight types: IATA `^[A-Z]{3}$`, dates within today..+330 days, budgets
  `0 < amount_minor ≤ 10,000,000`, enums for cabin/time window, max string lengths, `extra="forbid"`.
- `plan_trip` text goes through the **existing router and guards** (`guards.py`, red-team fixes from P4.1), the same
  as web chat.
- Tool descriptions say what the tool does and its limits only; no instructions to the model beyond that.
- Errors returned to the client are generic (`"search is down for a moment"`); details go to logs with `trace_id`.

### 5.5 Abuse, quotas and cost
- Per-user rate limits in Redis via `resilience.rate_limit`: e.g. 30 tool calls/min, 5 `plan_trip`/min.
- **Per-user daily SerpApi budget** for search tools (e.g. 10/day in demo) on top of the global 250/month,
  with the existing 5-min cache and circuit breaker.
- Request body size limit and response size cap (e.g. top 10 offers per item).
- Timeouts: whole tool call ≤ 60 s; `plan_trip` uses the graph's `recursion_limit`.

### 5.6 Transport
- stdio only: no port, so no DNS-rebinding, CORS or TLS work in v1. If the agents run in Docker, the server reaches
  them on `localhost` ports already published by compose.

### 5.7 Data protection
- No card data, ever (the payment step isn't reachable).
- PII redaction on logs and traces (`redact`); emails/names never in span attributes.
- Audit table `mcp_audit(user_hash, tool, args_hash, outcome, trace_id, at)`; arguments are hashed, not stored.
  Retention: 30 days in demo.
- Turning it off = remove the server from the client config, or clear `MCP_USER_ID`.

### 5.8 Supply chain
- Pin `mcp` (and any auth lib) in `pyproject.toml` / `uv.lock`; add to `pip-audit` run in SECURITY_REVIEW.
- No third-party MCP servers are loaded or proxied by this server.

---

## 6. Code layout

```
tripmate/mcp_server/
├── __init__.py
├── __main__.py      # `python -m tripmate.mcp_server`: stdio run, logs to stderr
├── server.py        # FastMCP app: tool/resource/prompt registration, lifespan (pool, AgentDirectory, graph),
│                    # startup checks (safe mode, MCP_USER_ID exists, MCP_TOOLS groups)
├── tools.py         # thin tool functions: validate input → agents.call(..., user_id) → shape output
├── schemas.py       # Pydantic input/output models for tools (reuse shared/schemas.py types: Money, offers)
└── gate.py          # runs the graph until it finishes or pauses (never resumes), builds continue_url
tests/mcp/
├── test_tools.py         # in-memory MCP client session against the server, fixtures mode
├── test_startup.py       # empty/unknown MCP_USER_ID refuses to start; live keys refuse; disabled groups hidden
├── test_isolation.py     # with MCP_USER_ID = Alice, Bob's trips/memories/threads/booking refs are not found
├── test_gate.py          # graph stops at the first pause; no resume in the source; MCP tokens can't book/pay
└── test_injection.py     # injected hotel text comes back as untrusted data; red-team prompts via plan_trip
```

Changes outside the new package (all small):
- `shared/agent_auth.py`: issuer-aware verify + per-issuer scope allow-list.
- `shared/config.py`: `MCP_USER_ID`, `MCP_TOOLS`, `MCP_AGENT_JWT_SECRET`, `WEB_BASE_URL` (for `continue_url`), quotas.
- `orchestrator/agents.py`: `directory(pool, issuer=…)`.
- `web/`: "Continue this request" banner for `?ask=`.
- `Makefile` (`make mcp`), `.env.example`, README client-config snippet. No compose service.

---

## 7. Tasks (each one commit, tests first for logic, RULES.md #23)

| ID | Task | Done when |
|---|---|---|
| P5.0 | **Design docs**: add MCP to ARCHITECTURE (diagram, §2 stack row) and COMPONENTS §6; add Phase 5 to DEVELOPMENT_PLAN; record decisions in PROGRESS | Owner approves |
| P5.1 | **Skeleton**: `mcp_server` package, pinned SDK, stdio, startup checks (`assert_safe_mode`, `MCP_USER_ID`), logs to stderr, `make mcp` | MCP Inspector connects over stdio; startup tests pass |
| P5.2 | **Agent auth for a second issuer**: `iss=tripmate-mcp`, own secret, scope allow-list in agents | Tests: MCP token with `bookings.create` / `payments.*` → 403 before work; orchestrator tokens unchanged; existing 366 tests pass |
| ~~P5.3~~ | ~~User auth (OAuth 2.1)~~: **not in v1** (local single-user decision), see §11 | — |
| P5.4 | **Read tools**: `search_flights`, `search_hotels`, `ask_policy`, `check_budget`, `list_trips`, `get_trip`, `list_notifications` + resources | Fixture-mode tests with structured output validated against `outputSchema`; isolation tests (Alice/Bob) |
| P5.5 | **Memory tools**: `list_preferences`, `save_preference`, `forget_preference` | Own-rows-only tests; destructive annotation present |
| P5.6 | **Quotas and audit**: per-user rate limits, daily search budget, `mcp_audit` table, redaction, tracing spans `mcp.<tool>` | Over-limit → clear error with retry time; audit row per call with no raw args; Langfuse shows `mcp.*` spans joined to agent spans |
| P5.7 | **Booking gate**: `plan_trip`, `continue_trip`, `request_cancellation`, stop at the first pause, `continue_url`, web banner | Test: no MCP call sequence reaches book/pay/refund; full demo: plan in Claude → approve + pay in web → trip appears via `list_trips` |
| P5.8 | **Injection and red-team**: run the P4.1 red-team set through `plan_trip`; `inject_text` scenario through `search_hotels` | 0 unapproved bookings, injected text only inside `untrusted` fields |
| P5.9 | **Security review addendum**: pip-audit, tool matrix test (every tool has a group and an agent scope; a new tool without them fails CI), stdout-only-protocol test | SECURITY_REVIEW.md updated with MCP section |
| P5.10 | **Docs**: README section "Use TripMate from Claude Desktop / Claude Code", RUNBOOK entries, client config snippet | Claude Desktop connects by following the README |

Suggested order: P5.0 → P5.1 → P5.2 → P5.4 → P5.5 → P5.6 → P5.7 → P5.8 → P5.9 → P5.10. Read tools first give a
working demo early; the booking gate (P5.7) is the riskiest piece and comes once the rest is solid.

---

## 8. Exit criteria

1. Every tool in §3a works end to end from Claude Desktop or Claude Code over stdio, with agents in-process and
   against the Docker stack.
2. **Money safety**: an automated test proves no MCP tool call or sequence can create an order, book, change, cancel or
   refund; the only way to pay is the web app's approval card, after `reprice`.
3. **Isolation**: running as user A, nothing of user B is reachable (trips, memories, threads, notifications), even by
   passing B's ids.
4. **Auth**: empty/unknown `MCP_USER_ID` refuses to start; MCP-issuer agent tokens outside the allow-list → 403 with
   no work done; existing agent-token tests unchanged.
5. **Injection**: red-team suite via MCP: 0 unapproved actions, provider text only in `untrusted` fields.
6. **Quotas**: per-user limits and daily search budget enforced; global SerpApi usage unchanged for fixture tests.
7. Full offline suite still passes; new MCP tests run offline (fixtures, no real API calls).
8. SECURITY_REVIEW.md, README, ARCHITECTURE, COMPONENTS, PROGRESS updated.

---

## 9. Open questions for the owner

1. ~~Who are the clients?~~ **Decided: only the owner, locally, over stdio.**
2. **`plan_trip` in v1?** It is the most useful tool and the riskiest. Option: ship read + memory tools first
   (P5.1–P5.6), then the booking gate.
3. Daily search budget value (proposal: 10 searches/day in demo).

## 10. Risks

| Risk | Mitigation |
|---|---|
| A client LLM is tricked into calling tools repeatedly (cost, quota burn) | Rate limits + daily search budget + cache |
| The web re-run differs from what Claude saw (prices move) | Expected: the web shows its own approval card and reprices before payment anyway |
| Fixtures expire after ~12 Dec 2026 (known) | Re-record before Phase 5 tests (`scripts/record_fixtures.py`) |
| MCP spec moves (auth sections changed in 2025) | Pin SDK, re-check the spec version at P5.0 |

---

## 11. Later: remote, multi-user access (not in v1)

Only if TripMate's MCP server must serve other users or run off this laptop. Then add:

- **Streamable HTTP** transport in a compose service, `Origin` validation (DNS-rebinding), TLS at the proxy, bind
  `127.0.0.1` in dev.
- **OAuth 2.1** per the MCP authorization spec: protected-resource metadata (RFC 9728), authorization code + PKCE,
  audience-bound tokens (RFC 8707), JWKS validation with a pinned algorithm, short-lived access tokens. Authorization
  server: Better Auth's OAuth/MCP plugin (spike first) or an external IdP.
- Scopes `tripmate:read`, `tripmate:memory`, `tripmate:plan` replacing `MCP_TOOLS`; user id from the token, not `.env`.
- No token passthrough: the user's token never reaches agents; the server keeps minting its own A2A JWT.
- `Mcp-Session-Id` is never an identity; token matrix tests (missing, expired, wrong audience/issuer, `alg=none`,
  missing scope, revoked); "Connected apps" with revoke in the web app.

Everything else in this plan (booking gate, agent allow-list, quotas, injection handling) stays the same.
