# One image for the API and every Python agent; each compose service runs a different command.
FROM python:3.13-slim
RUN pip install --no-cache-dir uv==0.13.12
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY tripmate ./tripmate
COPY scripts ./scripts
COPY data ./data
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
