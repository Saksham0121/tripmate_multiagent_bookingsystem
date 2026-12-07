# TripMate: multi-agent travel booking assistant

Chat to search and book flights and hotels, change or cancel bookings, ask travel-policy questions and say
"like my Goa trip". An orchestrator (LangGraph) and seven agents talk over **A2A** (the Hotel Agent runs on Google
ADK). **Demo mode:** real flight and hotel data, no real tickets, no real money. You can also use it from Claude
Desktop or Claude Code through its **MCP server** (section 7).

Design: [ARCHITECTURE.md](ARCHITECTURE.md) · [COMPONENTS.md](COMPONENTS.md) · Plan: [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) ·
Rules: [RULES.md](RULES.md) · Status: [PROGRESS.md](PROGRESS.md) · Operations: [docs/RUNBOOK.md](docs/RUNBOOK.md) ·
Demo: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) · Security: [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md) ·
Load: [docs/LOAD_TEST.md](docs/LOAD_TEST.md) · Test results: [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md)

---

## Quick start (about 10 minutes)

```bash
git clone https://github.com/Saksham0121/tripmate_multiagent_bookingsystem.git
cd tripmate_multiagent_bookingsystem
cp .env.example .env
cp web/.env.example web/.env.local
```

Fill in the two env files (section 2), then run everything in Docker (section 3) and open http://localhost:3007.

---

## 1. Prerequisites

| Tool | Version | Check | Install |
|---|---|---|---|
| Docker Desktop (with Compose v2) | recent | `docker compose version` | docker.com/products/docker-desktop |
| Node.js | 20+ | `node -v` | nodejs.org (or `nvm install 20`) |
| uv (Python manager) | 0.13+ | `uv --version` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| openssl | any | `openssl version` | preinstalled on macOS/Linux |

uv installs Python 3.13 by itself. Ports used: **3007** (web), **8765** (API), **8801–8807** (agents), **55432**
(Postgres), **56379** (Redis). Make sure they're free.

## 2. Configure the env files

### 2a. Generate the secrets

Run this once and paste each value into the file shown:

```bash
for k in INTERNAL_API_TOKEN AGENT_JWT_SECRET SANDBOX_PAY_KEY_SECRET PAYMENT_WEBHOOK_SECRET BETTER_AUTH_SECRET; do echo "$k=$(openssl rand -hex 32)"; done
```

| Value | Goes in |
|---|---|
| `INTERNAL_API_TOKEN` | **both** `.env` and `web/.env.local` (must be identical) |
| `AGENT_JWT_SECRET`, `SANDBOX_PAY_KEY_SECRET`, `PAYMENT_WEBHOOK_SECRET` | `.env` |
| `BETTER_AUTH_SECRET` | `web/.env.local` |

Also set `ADMIN_EMAILS=you@example.com` (the email you'll sign up with) in **both** files; it unlocks the
scenario panel at `/admin`.

### 2b. API keys (all have free tiers)

| Key (in `.env`) | Needed for | Where to get it |
|---|---|---|
| `GROQ_API_KEY` | understanding messages (LLM router) | console.groq.com → API Keys |
| `GROQ_API_KEY_2` *(optional)* | second Groq key, used when the first is rate-limited | another Groq account |
| `GEMINI_API_KEY` | embeddings (memory, policy search) + LLM fallback | aistudio.google.com → Get API key |
| `SERPAPI_API_KEY` | real flight + hotel search | serpapi.com → dashboard (250 searches/month free) |
| `RESEND_API_KEY` *(optional)* | booking emails | resend.com (test sender only mails your own address) |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` *(optional)* | traces | cloud.langfuse.com → project → API keys |

Leave the rest as they are: `TRIPMATE_MODE=demo`, `PAYMENT_PROVIDER=sandbox`, `PROVIDER_MODE=real`,
empty `AGENT_CARD_URLS` (Docker sets it), and the `DATABASE_URL` / `REDIS_URL` / `BETTER_AUTH_URL` defaults.
`SERPER_API_KEY` and `RAZORPAY_*` are unused in demo mode.

**No API keys at all?** Use the local setup (section 4) with `PROVIDER_MODE=fixtures` in `.env`: search, the router
and embeddings use recorded data (Mumbai → Delhi, 14–16 Dec 2026, hotels near DEL airport). Fixtures mode doesn't
work inside Docker.

## 3. Run everything in Docker (recommended)

```bash
docker compose --profile stack up -d --build --wait
```

This builds and starts 11 containers: Postgres + pgvector, Redis, the 7 agents, the API (8765) and the web app (3007).
The first build takes a few minutes; `--wait` returns when everything is healthy. Database tables for the Python
side are created automatically on start.

Then create the sign-in tables once (Better Auth):

```bash
cd web && npm install && npm run auth:migrate && cd ..
```

Open **http://localhost:3007**, click **Create account** and sign up with the email from `ADMIN_EMAILS`. Try:

> *Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000, plus a hotel near the airport
> for 1 night. I prefer IndiGo or Air India and no layovers.*

You'll get the results, an approval card, then a payment step (sandbox: no real money). The **Scenarios** link at
the top right (admins only) opens `/admin`, where you can trigger the price-change, partial-failure, agent-conflict,
prompt-injection and outage scenarios.

Useful commands:

```bash
docker compose --profile stack ps                 # status of every container
docker compose --profile stack logs -f api        # follow the API logs (or any service name)
docker compose --profile stack down               # stop (data is kept in the pgdata volume)
docker compose --profile stack down -v            # stop and wipe the database
```

After pulling new code, rebuild with the same `up -d --build --wait` command.

## 4. Run locally (for development)

```bash
make up                                            # Postgres (55432) + Redis (56379) only, in Docker
uv sync                                            # Python deps
(cd web && npm install && npm run auth:migrate)    # web deps + sign-in tables
make api                                           # API + all 7 agents in one process (real A2A over ASGI), :8765
make web                                           # in a second terminal: UI on :3007
```

To run each agent as its own server instead: `make agents` (ports 8801–8807), then start the API with
`AGENT_CARD_URLS=http://localhost:8801,http://localhost:8802,http://localhost:8803,http://localhost:8804,http://localhost:8805,http://localhost:8806,http://localhost:8807 make api`.

Docker (section 3) and local dev use the same ports: stop one before starting the other.

## 5. Tests

Needs `make up` (Postgres + Redis) and `uv sync`. The offline suite needs no API keys.

```bash
make test                                          # ~390 offline tests (~15 s): fixtures, fake LLM, real Postgres/Redis
uv run pytest -q -m live                           # tests against the real Groq/Gemini (needs keys)
uv run pytest -q -m live tests/redteam             # red-team messages through the real LLM router (~2 min)
uv run python scripts/crash_drill.py --runs 2      # kill -9 drills + ledger checks (test DB, ~1 min)
uv run python scripts/load_test.py --help          # load generator (see docs/LOAD_TEST.md)
```

## 6. Troubleshooting

- **`npm run auth:migrate` fails to connect:** Postgres isn't up yet. Run `make up` (or the Docker command) first;
  `DATABASE_URL` in `web/.env.local` must point at `localhost:55432`.
- **Sign-in works but chat says unauthorized:** `INTERNAL_API_TOKEN` differs between `.env` and `web/.env.local`.
  Fix it and restart (`docker compose --profile stack up -d --build --wait`).
- **Port already in use (8765/3007/55432):** another copy is running; `docker compose --profile stack down`, or stop
  `make api`/`make web`.
- **Groq 429 / slow answers:** the free tier allows ~30 requests/min; TripMate keeps to 25/min per key, then tries
  `GROQ_API_KEY_2`, then Gemini. Wait a minute, or use `PROVIDER_MODE=fixtures` locally.
- **"Search is down for a moment":** the SerpApi circuit breaker opened after repeated failures; it retries after
  30 s. Check your monthly quota at serpapi.com. Identical searches are cached for 5 minutes.
- **No booking email:** Resend's test sender only delivers to the Resend account owner's address; the in-app
  notification still appears.
- **`/admin` shows 404:** your email isn't in `ADMIN_EMAILS` in both files, or `TRIPMATE_MODE` isn't `demo`.
- **Tests fail after mid-December 2026:** the recorded fixtures are for 14–16 Dec 2026; re-record them with
  `uv run python scripts/record_fixtures.py` (about 4 SerpApi searches).
- **A change doesn't show up in Docker:** rebuild that service: `docker compose --profile stack build web` (or `api`),
  then `up -d --wait`.

## 7. Use TripMate from Claude Desktop or Claude Code (MCP server)

TripMate is also an MCP server for **you, on this laptop** (stdio, one user). Your MCP client can search flights and
hotels, ask policy questions, see your trips and notifications, manage preferences and plan a trip. It **can't
approve, pay, book or cancel**: a plan stops at the approval step and gives you a link that opens the web app with
the request ready. Press **Send** there, then approve and pay as usual. Design: ARCHITECTURE §13.

1. Postgres and Redis must be running (`make up`, or the Docker stack), and you need a TripMate account (sign up in the
   web app).
2. In `.env`, set:
   - `MCP_AGENT_JWT_SECRET`: a new secret, different from `AGENT_JWT_SECRET`
     (`python -c "import secrets; print(secrets.token_urlsafe(36))"`);
   - `MCP_USER_ID`: your user id (`docker compose exec postgres psql -U tripmate -d tripmate -c
     "SELECT id FROM \"user\" WHERE email='you@example.com'"`).
   - Optional: `MCP_TOOLS` (default `read,memory,plan`), `MCP_SEARCHES_PER_DAY` (default 10).
   Keep `AGENT_CARD_URLS` empty: the MCP server runs the agents in its own process.
3. Add it to your client (replace the path):
   - **Claude Code:**
     ```bash
     claude mcp add tripmate -- uv --directory /path/to/tripmate_multiagent run python -m tripmate.mcp_server
     ```
   - **Claude Desktop** (`claude_desktop_config.json`):
     ```json
     {"mcpServers": {"tripmate": {"command": "uv",
       "args": ["--directory", "/path/to/tripmate_multiagent", "run", "python", "-m", "tripmate.mcp_server"]}}}
     ```
   No keys go in the client config; the server reads `.env`.
4. Ask, for example: *"Use TripMate to find the cheapest non-stop flight from Mumbai to Delhi on 15 December."*

Searches use your SerpApi quota: each `search_*`, `plan_trip` and `continue_trip` call counts against
`MCP_SEARCHES_PER_DAY`. Every tool call is logged to the `mcp_audit` table (arguments hashed). To test without a client:
`npx @modelcontextprotocol/inspector uv run python -m tripmate.mcp_server`.
