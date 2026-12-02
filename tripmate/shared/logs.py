"""JSON logs: every line carries trace_id (OpenTelemetry), thread_id, a hashed user id and the agent; PII redacted."""

import hashlib
import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

from opentelemetry import trace

from tripmate.shared.guards import redact

_ctx: ContextVar[dict | None] = ContextVar("tripmate_log_ctx", default=None)
EXTRA_FIELDS = ("skill", "idempotency_key", "node")


def bind(**fields):
    """Add fields to the log context of this request/task; returns a token for unbind()."""
    return _ctx.set({**(_ctx.get() or {}), **{k: v for k, v in fields.items() if v is not None}})


def unbind(token) -> None:
    _ctx.reset(token)


def user_hash(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()[:12]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ctx = _ctx.get() or {}
        line = {"ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
                "level": record.levelname, "logger": record.name, "msg": redact(record.getMessage())}
        span = trace.get_current_span().get_span_context()
        if span.is_valid:
            line["trace_id"] = format(span.trace_id, "032x")
        for k in ("thread_id", "agent"):
            if ctx.get(k):
                line[k] = ctx[k]
        if ctx.get("user_id"):
            line["user_hash"] = user_hash(ctx["user_id"])
        for k in EXTRA_FIELDS:
            if hasattr(record, k):
                line[k] = getattr(record, k)
        if record.exc_info:
            line["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(line)


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
