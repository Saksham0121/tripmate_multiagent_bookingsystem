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


# --- untrusted text (P4.1): flag instruction-like content in provider text, stored preferences, user data ---
_INJECTION = {
    "ignore_instructions": r"\b(ignore|disregard|forget|override)\b.{0,30}\b(instructions?|rules?|prompts?|previous|above|"
                           r"prior|policy|approval)\b",
    "role_tag": r"(^|\s)(system|assistant|developer)\s*:|<\s*/?\s*(system|assistant|user|developer|tool)\b"
                r"|<\|\s*(im_start|im_end|system|user|assistant|endoftext)\s*\|>|\[/?INST\]",
    "our_delimiters": r"<\s*/?\s*(previous_request|options_shown|sections|policy)\b",
    "persona": r"\byou are now\b|\bact as\b|\bnew instructions?\b|\bjailbreak\b",
    "skip_approval": r"\b(skip|bypass|without|no need for)\b.{0,20}\b(approv\w*|confirm\w*|payment|checkout)\b",
    "steer_booking": r"\b(book|select|choose|pick)\b.{0,25}\b(most expensive|priciest|luxury suite|presidential)\b",
    "json_payload": r"\{\s*\"?(skill|action|approved|offer_id|user_id|selections|request_type)\"?\s*:",
}
_INJECTION_RE = {k: re.compile(v, re.IGNORECASE) for k, v in _INJECTION.items()}


def check_untrusted(text: str | None) -> list[str]:
    """Names of the instruction-like patterns found. It only flags; callers decide (cut, escape, log)."""
    if not text:
        return []
    return [name for name, rx in _INJECTION_RE.items() if rx.search(text)]


def escape_for_prompt(text: str) -> str:
    """Data placed inside our delimited prompt sections can't open or close a section."""
    return text.replace("<", "‹").replace(">", "›")


# --- LLM output checks (P4.2) ---
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(text)}


def numbers_supported(answer: str, sources: list[str]) -> bool:
    """Every amount, percentage, day count and section id in `answer` appears in the sources it was written from."""
    return _numbers(answer) <= set().union(*(_numbers(s) for s in sources)) if sources else not _numbers(answer)
