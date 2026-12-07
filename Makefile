.PHONY: up down test test-all api web agents mcp
up:        ; docker compose up -d --wait
down:      ; docker compose down
test:      ; uv run pytest -q
test-all:  ; uv run pytest -q -m "live or not live"
api:       ; uv run uvicorn tripmate.orchestrator.api:app --reload --port 8765
web:       ; cd web && npm run dev -- --port 3007
agents:    ; uv run python scripts/agents.py
mcp:       ; uv run python -m tripmate.mcp_server  # stdio: normally your MCP client starts this (README §7)
