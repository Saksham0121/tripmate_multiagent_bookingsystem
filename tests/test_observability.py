"""P4.5: metrics in Redis (shared by every process), JSON logs with trace/thread ids, PII redaction."""

import io
import json
import logging

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from tripmate.shared import guards, logs, metrics


@pytest.fixture
async def fresh_metrics():
    await metrics.reset()
    yield
    await metrics.reset()


async def test_counters_and_labels(fresh_metrics):
    await metrics.inc("bookings_total", kind="flight", status="CONFIRMED")
    await metrics.inc("bookings_total", kind="flight", status="CONFIRMED")
    await metrics.inc("bookings_total", kind="hotel", status="FAILED")
    snap = await metrics.snapshot()
    assert snap["counters"]["bookings_total{kind=flight,status=CONFIRMED}"] == 2
    assert snap["counters"]["bookings_total{kind=hotel,status=FAILED}"] == 1


async def test_histogram_percentiles(fresh_metrics):
    for ms in [3] * 90 + [400] * 9 + [9000]:
        await metrics.observe("provider_latency_ms", ms, provider="serpapi")
    h = (await metrics.snapshot())["histograms"]["provider_latency_ms{provider=serpapi}"]
    assert h["count"] == 100 and h["p50"] == 5 and h["p95"] == 500 and h["max_bucket"] == 10000


async def test_timed_records_latency_and_errors(fresh_metrics):
    async with metrics.timed("provider_latency_ms", provider="groq"):
        pass
    with pytest.raises(RuntimeError):
        async with metrics.timed("provider_latency_ms", errors="provider_errors_total", provider="groq"):
            raise RuntimeError("boom")
    snap = await metrics.snapshot()
    assert snap["histograms"]["provider_latency_ms{provider=groq}"]["count"] == 2
    assert snap["counters"]["provider_errors_total{provider=groq}"] == 1


async def test_metrics_never_break_the_caller(monkeypatch):
    def down():
        raise ConnectionError("redis down")
    monkeypatch.setattr(metrics.redis_client, "get", down)
    await metrics.inc("bookings_total", kind="flight", status="CONFIRMED")  # no exception
    assert await metrics.snapshot() == {"counters": {}, "histograms": {}, "error": "metrics store unavailable"}


def test_redact_removes_pii_keeps_booking_refs():
    text = ("alice@tripmate.test called +91 98765 43210 about DEMO-K87NXA, payment pay_88a1149934ee42, "
            "signature " + "ab" * 32 + ", offer srp_75489abf1d3d3ccb")
    out = guards.redact(text)
    assert "alice@" not in out and "98765" not in out and "pay_88a1149934ee42" not in out and "ab" * 32 not in out
    assert "DEMO-K87NXA" in out and "srp_75489abf1d3d3ccb" in out


def test_langfuse_mask_walks_nested_data():
    data = {"input": [{"content": "mail me at bob@tripmate.test"}], "n": 3, "phone": "9876543210"}
    out = guards.mask(data=data)
    assert out["input"][0]["content"] == "mail me at [email]" and out["n"] == 3 and out["phone"] == "[phone]"


def test_json_log_line_has_trace_thread_and_no_raw_email():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logs.JsonFormatter())
    log = logging.getLogger("tripmate.test.logs")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    tracer = TracerProvider().get_tracer("t")
    tok = logs.bind(thread_id="thread-123", user_id="user-abc", agent="booking-agent")
    try:
        with tracer.start_as_current_span("run") as span:
            log.info("booked for alice@tripmate.test", extra={"idempotency_key": "k1"})
            trace_id = format(span.get_span_context().trace_id, "032x")
    finally:
        logs.unbind(tok)
        log.removeHandler(handler)
    line = json.loads(stream.getvalue().strip())
    assert line["trace_id"] == trace_id and line["thread_id"] == "thread-123" and line["agent"] == "booking-agent"
    assert line["user_hash"] != "user-abc" and len(line["user_hash"]) == 12
    assert "alice@" not in line["msg"] and line["idempotency_key"] == "k1" and line["level"] == "INFO"
    assert trace.get_current_span() is not None


@pytest.mark.db
async def test_booking_and_failure_counted_once(pool, fresh_metrics):
    import uuid

    from tests.test_hotel_agent import HOTELS
    from tripmate.agents.booking_agent import sandbox
    key = f"k-{uuid.uuid4()}"
    await sandbox.confirm(pool, HOTELS[0], "u-metrics", key)
    await sandbox.confirm(pool, HOTELS[0], "u-metrics", key)  # idempotent repeat: not a second booking
    sandbox.FAIL_NEXT.add("hotel")
    with pytest.raises(sandbox.ProviderError):
        await sandbox.confirm(pool, HOTELS[1], "u-metrics", f"k-{uuid.uuid4()}")
    c = (await metrics.snapshot())["counters"]
    assert c["bookings_total{kind=hotel,status=CONFIRMED}"] == 1 and c["bookings_total{kind=hotel,status=FAILED}"] == 1


async def test_rate_limited_llm_call_is_counted(fresh_metrics, monkeypatch):
    import httpx
    import openai
    from pydantic import BaseModel

    from tripmate.shared import llm

    class Out(BaseModel):
        city: str

    async def limited(*a):
        raise openai.RateLimitError("429", response=httpx.Response(429, request=httpx.Request("POST", "http://x")),
                                    body=None)

    async def ok(*a):
        return Out(city="DEL")
    monkeypatch.setattr(llm, "_providers", lambda: [("groq", limited, llm.get_settings().llm_primary_model), ("gemini", ok, "gemini")])
    assert (await llm.structured_call(Out, "s", "u")).city == "DEL"
    c = (await metrics.snapshot())["counters"]
    assert c["llm_calls_total{outcome=rate_limited,provider=groq}"] == 1 and c["llm_calls_total{outcome=ok,provider=gemini}"] == 1
