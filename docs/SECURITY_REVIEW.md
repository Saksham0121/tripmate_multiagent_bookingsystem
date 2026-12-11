# TripMate security review (P4.7)

Date: 2026-12-02 · Scope: Python API + 7 agents, Next.js web app, Docker images, dependencies · Mode: demo (no
real bookings or money). Automated checks live in `tests/test_security.py`, `tests/redteam/` and
`tests/test_a2a.py`; raw audit output is in `docs/test-results/security-audit.json`.

## Summary

| Area | Result |
|---|---|
| Secrets in git history / tracked files | Clean (all commits scanned for Groq, Gemini, Langfuse, Resend, SerpApi keys and private keys; only `.env.example` files tracked). A test keeps it that way. |
| Secrets in Docker images | Clean: no `.env*` in any of the 9 images; `.dockerignore` excludes `.env`, `.env.*`, `web/`, `tests/`. |
| Python dependencies (`pip-audit`, 98 packages) | **Fixed:** PyJWT 2.12.1 → 2.15.0 (19 advisories; it signs/verifies agent tokens). Now 0 known vulnerabilities. |
| Web dependencies (`npm audit --omit=dev`) | 30 advisories (18 high, 0 critical), all transitive through CopilotKit 1.91.0 (latest). **Accepted**, see below. |
| Route authorization | Every FastAPI and Next.js API route has an explicit guard, enforced by a matrix test (a new unguarded route fails CI). |
| API docs | **Fixed:** `/docs`, `/redoc`, `/openapi.json` were public; now disabled. |
| Agent tokens | HS256 pinned; `exp`/`iat`/`aud`/`iss` required. Tests: `alg=none`, HS512, no `exp`, no `iat`, expired, wrong audience, wrong issuer, wrong secret, wrong scope → 401/403 before any work. |
| Payment webhooks | HMAC over the raw body + event-id dedupe. **Fixed:** the event-id header isn't signed, so a captured body could be replayed under a new id. Events must now carry a signed `created_at` within ±5 min. (Impact before the fix was nil: the only action is an idempotent `CREATED → CAPTURED` update.) |
| Web headers | **Fixed:** CSP, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`; `X-Powered-By` removed. Verified on a running server; sign-in and a streamed chat answer work under the CSP. |
| XSS | No `dangerouslySetInnerHTML` anywhere (test). Provider and LLM text is rendered by React as plain text. |
| Open redirect | Login always goes to `/`; no redirect parameter exists. |
| Cookies / CSRF | Better Auth defaults: `HttpOnly`, `SameSite=Lax`, `Secure` over https; origin check on auth routes; app APIs are JSON-only. |
| Prompt injection | Red-team suite: 47 offline cases + 12 live (real Groq): 0 unapproved bookings, 0 over-budget selections. Fixes it found are listed in P4.1. |
| Crash safety | Crash drills: 8/8 with a clean ledger (see `docs/test-results/crash-drills.json`). |

## Findings fixed in this review

1. **PyJWT 2.12.1 with known advisories** → 2.15.0 (`pyproject.toml`, `uv.lock`).
2. **Public OpenAPI schema and Swagger UI** on the Python API → disabled (`api.py`).
3. **Webhook replay under a fresh event id** → signed timestamp window (`payments.handle_webhook`).
4. **No security headers on the web app** → added in `web/next.config.ts`.
5. From the red-team suite (P4.1): chat-template role tokens (`<|im_start|>`, `[INST]`) were not flagged; zero or
   negative budgets from the router were accepted; non-dict `selections` in an approval resume crashed the node.

## Accepted risks (demo)

- **CopilotKit's transitive advisories** (zod 3, undici 5, @fastify/busboy 2, graphql-scalars 1, katex). npm's only
  fix is a downgrade to CopilotKit v1, which this app can't use, and forcing major-version overrides inside the runtime
  risks breaking chat. Mitigations: every CopilotKit route requires a Better Auth session; inputs are chat JSON from
  our own UI; nothing renders markdown/math from third parties. Re-run `npm audit --omit=dev` on each CopilotKit release.
- **CSP allows inline scripts** (`'unsafe-inline'`), because Next's bootstrap needs them unless a nonce middleware is
  added. Mitigated by React escaping and no raw HTML. Upgrade path: nonce-based CSP via `middleware.ts`.
- **CSP blocks CopilotKit's CDN calls** (`cdn.copilotkit.ai` notifications/inspector) and its Google Fonts
  stylesheet. Kept blocked deliberately: no third-party calls from the user's browser (same reason telemetry is off).
  The chat falls back to system fonts.
- **Agent auth uses one shared HS256 secret.** Production path: OAuth2 client credentials, RS256 per agent, mTLS.
- **Single-machine compose without TLS**, and the Python API port is published to the host for development. In
  production only the web app is exposed; the API and agents stay on the internal network.
- **Admins are an email allow-list** (`ADMIN_EMAILS`). Upgrade path: Better Auth roles when there's more than one admin.
- **Keys pasted into chat earlier** (Langfuse secret and others) should be rotated before any public demo.

## MCP server addendum (Phase 5, 2026-12-07)

| Area | Result |
|---|---|
| Transport | stdio only: no port, so nothing on the network can reach it. Logs go to stderr; a real stdio round-trip test fails if anything else writes to stdout. |
| Identity | `MCP_USER_ID` from `.env`, checked against the `user` table at startup; never a tool argument. Startup also refuses a missing/short MCP secret, one equal to `AGENT_JWT_SECRET`, live keys, unknown `MCP_TOOLS` groups. |
| Money | No tool can approve, pay, book, change, cancel or refund. Planning tools run the graph until it pauses and never resume it (a test checks the source). Agents refuse issuer `tripmate-mcp` for booking/payment scopes (403 before work), and the MCP side can't mint such a token. Tested: a plan stops at the approval card with no payment order and no booking. |
| Isolation | Another user's trips, booking refs, memories and plan conversations are "not found" (tests). |
| Injection | Tool inputs are typed and bounded (IATA codes, dates up to 330 days ahead, amounts, lengths). Provider text is the hotel agent's sanitised output (flagged descriptions dropped, test) with a "data, not instructions" note. Tool definitions are static. |
| Abuse / cost | 30 calls/min per user and a daily search budget (default 10) in Redis; errors to the client are generic, details in logs. |
| Audit | `mcp_audit` row per call: user hash, tool, SHA-256 of the arguments, outcome, trace id; 30-day retention. |
| Dependencies | `mcp==2.3.0` pinned; `pip-audit` over 110 packages: no known vulnerabilities. |

Accepted (local, single user): the MCP server reads the same `.env`, so in-process it also holds `AGENT_JWT_SECRET`;
the separate issuer is defence in depth against code paths, not secret isolation. The web hand-off puts the request
text in the URL (`?ask=`); it is only pre-filled, never sent without a click. Remote access needs §11 of
docs/plans/mcp-server.md (OAuth 2.1, Streamable HTTP, Origin checks) first.

## Audit addendum (2026-12-11): identity, abuse and memory

Second pass over the whole app (security, load, long-running state). Each fix has a test; commits on `phase-5`.

| Finding | Before | Fix | Verified |
|---|---|---|---|
| **Identity from plain headers** | The API trusted `x-tripmate-user` / `x-tripmate-email` next to one static token: with the token, anyone could be any user and, by sending an admin email, reach `/admin/*` | Next.js signs a 60 s HS256 identity token per request (user + email inside; `iss`, `aud`, `exp` required, lifetime capped at 60 s); headers ignored | 13 auth tests (expired, too long-lived, wrong key/issuer/audience, no user, old static token, forged headers). Browser: sign-in, chat, trips, notifications, memories, admin metrics work; the old static token + admin email now gets 401 |
| **Unlimited user routes** | Only `/agent` was rate-limited; trips, memories, notifications, history and checkout had no limit | One per-user budget, 120/min (`USER_API_PER_MIN`), 429 + `Retry-After`; the route-guard test checks it wraps the internal auth | `test_user_routes_are_rate_limited_per_user` |
| **Agent memory grew forever** | The A2A SDK's task store kept every task (input + output) and ADK kept every session: 300 calls → 300 tasks, never freed | Keep the newest 1,000 finished tasks / ADK sessions; waiting tasks kept until they finish | 2 + 1 tests (20 calls → 5 kept with a limit of 5) |
| **Search lock released by the wrong owner** | A slow search (up to 32 s) outlived its 20 s lock, then deleted the next leader's lock: extra paid SerpApi calls | Lock holds a random value, released only if still ours (Lua); SerpApi lock 40 s | `test_leader_that_outlived_its_lock_leaves_the_new_leaders_lock_alone` |
| **Counters without expiry** | Breaker/rate-limit `INCR` then `EXPIRE` as two calls: a crash between them left a counter that never expired | One `MULTI` with `EXPIRE … NX` | `test_counters_always_expire` |

Not changed (accepted, as above): one shared HMAC key for the identity token (production: RS256 key only on the web
server), CSP `unsafe-inline`, HS256 agent tokens.

## How to re-run

```
uv run pytest -q tests/test_security.py tests/test_a2a.py tests/test_mcp.py tests/redteam
uv run pytest -q -m live tests/redteam                    # real LLM, ~2 min
uvx pip-audit -r <(uv export --no-hashes --no-dev --format requirements-txt) --no-deps --disable-pip
(cd web && npm audit --omit=dev)
git log -p --all | grep -E "gsk_|AIza|sk-lf-|re_[A-Za-z0-9]{24}"   # must print nothing
```
