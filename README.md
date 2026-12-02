# TripMate: multi-agent travel booking assistant

Chat to search and book flights and hotels, change or cancel bookings, ask travel-policy questions and say
"like my Goa trip". Eight agents talk over **A2A** (the Hotel Agent runs on Google ADK). **Demo mode:** real flight
and hotel data, no real tickets, no real money.

Design: [ARCHITECTURE.md](ARCHITECTURE.md) · [COMPONENTS.md](COMPONENTS.md) · Plan: [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) · Rules: [RULES.md](RULES.md) · Status: [PROGRESS.md](PROGRESS.md)

## Run locally

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node 20+.

```bash
cp .env.example .env          # fill in GROQ_API_KEY, GEMINI_API_KEY, SERPAPI_API_KEY, INTERNAL_API_TOKEN, AGENT_JWT_SECRET, ...
cp web/.env.example web/.env.local   # same INTERNAL_API_TOKEN, plus BETTER_AUTH_SECRET
make up                       # Postgres (55432) + Redis (56379)
uv sync && (cd web && npm install && npm run auth:migrate)
make api                      # backend on http://localhost:8765
make web                      # UI on http://localhost:3007
```

`make api` runs every agent in-process (still over real A2A). To run each agent as its own server instead:
`make agents` (ports 8801-8807), then start the API with
`AGENT_CARD_URLS=http://localhost:8801,http://localhost:8802,http://localhost:8803,http://localhost:8804,http://localhost:8805,http://localhost:8806,http://localhost:8807`.

**Everything in Docker** (each agent in its own container): `docker compose --profile stack up --build --wait`, then
open http://localhost:3007. Agent Cards: `curl localhost:8765/health`, and inside the network
`http://<agent>:<port>/.well-known/agent-card.json`.

Open the UI, create an account (email + password), then try: *"Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000. I prefer IndiGo or Air India and no layovers."*

## Tests

```bash
make test                     # offline: fixtures + mocked LLM (needs `make up` for DB tests)
uv run pytest -m live         # real Groq/Gemini calls
```
