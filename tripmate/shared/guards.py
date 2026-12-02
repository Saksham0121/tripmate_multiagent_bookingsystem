"""Guards around untrusted text and LLM output (P4.1, P4.2) and PII redaction for logs/traces (P4.5)."""

import re
from typing import Any

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w-])(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?![\w-])")
_PAYMENT = re.compile(r"\b(?:pay|rfnd)_[0-9a-f]{8,}\b")
_SIGNATURE = re.compile(r"\b[0-9a-f]{64}\b")


def redact(text: str) -> str:
    """Emails, Indian phone numbers, payment/refund ids and signatures out; booking refs and offer ids stay."""
    text = _EMAIL.sub("[email]", text)
    text = _PHONE.sub("[phone]", text)
    text = _PAYMENT.sub("[payment_id]", text)
    return _SIGNATURE.sub("[signature]", text)


def mask(*, data: Any, **_: Any) -> Any:
    """Langfuse MaskFunction: redact every string in the trace payload, keep its structure."""
    if isinstance(data, str):
        return redact(data)
    if isinstance(data, dict):
        return {k: mask(data=v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [mask(data=v) for v in data]
    return data
