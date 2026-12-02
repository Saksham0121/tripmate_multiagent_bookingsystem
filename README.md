# TripMate: multi-agent travel booking assistant

Chat to search and book flights. **Demo mode:** real flight data, no real tickets, no real money.

Design: [ARCHITECTURE.md](ARCHITECTURE.md) · [COMPONENTS.md](COMPONENTS.md) · Plan: [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) · Rules: [RULES.md](RULES.md) · Status: [PROGRESS.md](PROGRESS.md)

## Run locally

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node 20+.

```bash
cp .env.example .env          # fill in GROQ_API_KEY, GEMINI_API_KEY, SERPAPI_API_KEY, INTERNAL_API_TOKEN, ...
cp web/.env.example web/.env.local   # same INTERNAL_API_TOKEN, plus BETTER_AUTH_SECRET
make up                       # Postgres (55432) + Redis (56379)
uv sync && (cd web && npm install && npm run auth:migrate)
make api                      # backend on http://localhost:8765
make web                      # UI on http://localhost:3007
```

Open the UI, create an account (email + password), then try: *"Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000. I prefer IndiGo or Air India and no layovers."*

## Tests

```bash
make test                     # offline: fixtures + mocked LLM (needs `make up` for DB tests)
uv run pytest -m live         # real Groq/Gemini calls
```
