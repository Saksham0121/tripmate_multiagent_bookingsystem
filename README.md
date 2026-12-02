# TripMate: multi-agent travel booking assistant

Chat to search and book flights and hotels, change or cancel bookings, ask travel-policy questions and say
"like my Goa trip". An orchestrator (LangGraph) and seven agents talk over **A2A** (the Hotel Agent runs on Google
ADK). **Demo mode:** real flight and hotel data, no real tickets, no real money.

Design: [ARCHITECTURE.md](ARCHITECTURE.md) · [COMPONENTS.md](COMPONENTS.md) · Plan: [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) ·
Rules: [RULES.md](RULES.md) · Status: [PROGRESS.md](PROGRESS.md) · Operations: [docs/RUNBOOK.md](docs/RUNBOOK.md) ·
Demo: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) · Security: [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md) ·
Load: [docs/LOAD_TEST.md](docs/LOAD_TEST.md) · Test results: [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md)

## 1. Prerequisites

Docker (with Compose), [uv](https://docs.astral.sh/uv/) 0.13+, Node 20+, `openssl`.

## 2. Keys

```bash
cp .env.example .env
cp web/.env.example web/.env.local
```

| Key (file) | Needed for | Where to get it |
|---|---|---|
| `GROQ_API_KEY` (.env) | the router (understanding messages) | console.groq.com → API Keys (free tier) |
| `GROQ_API_KEY_2` (.env, optional) | a second Groq key, tried when the first is rate-limited or failing | another Groq account's key |
| `GEMINI_API_KEY` (.env) | embeddings (memory, policy search) + LLM fallback | aistudio.google.com → Get API key |
| `SERPAPI_API_KEY` (.env) | real flight + hotel search | serpapi.com → dashboard (250 searches/month free) |
| `INTERNAL_API_TOKEN` (.env **and** web/.env.local, same value) | Next.js → Python trust | `openssl rand -hex 32` |
| `AGENT_JWT_SECRET`, `SANDBOX_PAY_KEY_SECRET`, `PAYMENT_WEBHOOK_SECRET` (.env) | agent tokens, demo payments | `openssl rand -hex 32` each |
| `BETTER_AUTH_SECRET` (web/.env.local) | sign-in sessions | `openssl rand -hex 32` |
| `ADMIN_EMAILS` (.env **and** web/.env.local) | the demo panel at `/admin` | the email you'll sign up with |
| `RESEND_API_KEY` (.env, optional) | booking emails | resend.com (test sender only delivers to your own address) |
| `LANGFUSE_*` (.env, optional) | traces | cloud.langfuse.com → project → API keys |

Leave `TRIPMATE_MODE=demo` and `PAYMENT_PROVIDER=sandbox`. **No keys at all?** Run locally (section 4) with
`PROVIDER_MODE=fixtures` in `.env`: search, the router and embeddings use recorded data (BOM→DEL, 14–16 Dec 2026,
hotels near DEL airport); everything else is real.

## 3. Run everything in Docker (one command)

```bash
docker compose --profile stack up -d --build --wait     # Postgres, Redis, 7 agents, API (8765), web (3007)
(cd web && npm install && npm run auth:migrate)         # once: Better Auth tables (DATABASE_URL in web/.env.local → localhost:55432)
```

Open http://localhost:3007, **create an account** with the email you put in `ADMIN_EMAILS`, then try:
*"Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000. I prefer IndiGo or Air India
and no layovers."* The **Demo panel** link (top right, admins only) opens `/admin` with the scenario switches.
Stop with `docker compose --profile stack down`.

## 4. Run locally (dev)

```bash
make up                                   # Postgres (55432) + Redis (56379) only
uv sync && (cd web && npm install && npm run auth:migrate)
make api                                  # API + all agents in-process (real A2A over ASGI) on :8765
make web                                  # UI on :3007
```

`make agents` runs each agent as its own server (8801–8807); then start the API with
`AGENT_CARD_URLS=http://localhost:8801,…,http://localhost:8807`. The Docker stack and `make api`/`make web` use the
same ports: stop one before starting the other.

## 5. Tests

```bash
make test                                         # ~350 offline tests (~15 s): fixtures, fake LLM, real Postgres/Redis
uv run pytest -q -m live tests/redteam            # red-team messages through the real LLM router (~2 min)
uv run python scripts/crash_drill.py --runs 2     # kill -9 drills + ledger checks (test DB, ~1 min)
uv run python scripts/load_test.py --help         # load generator (see docs/LOAD_TEST.md)
```

## 6. Troubleshooting

- **Groq 429 / slow answers:** the free tier allows ~30 requests/min; TripMate keeps to 25/min per key, then tries
  `GROQ_API_KEY_2` if set, then Gemini (8/min). Wait a minute, or use `PROVIDER_MODE=fixtures` for demos.
- **"Search is down for a moment":** the SerpApi circuit breaker opened after repeated failures; it retries on its
  own after 30 s. Check the monthly quota at serpapi.com. Identical searches are cached for 5 minutes.
- **No booking email:** Resend's test sender only delivers to the Resend account owner's address; other recipients
  get 403 (logged, the in-app notification still appears).
- **Tests fail after ~12 Dec 2026:** the recorded fixtures are for 14–16 Dec 2026; re-record them
  (`uv run python scripts/record_fixtures.py`, about 4 SerpApi searches).
- **Port already in use (8765/3007):** the Docker stack is running; `docker compose --profile stack down` first.
- **`/admin` shows 404:** your email isn't in `ADMIN_EMAILS` (both files), or `TRIPMATE_MODE` isn't `demo`.
