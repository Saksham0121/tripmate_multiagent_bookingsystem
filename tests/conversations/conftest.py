import json
import re

import pytest
from langgraph.pregel import Pregel

from tests.test_graph import fakes  # noqa: F401 - shared fixtures for conversation tests
from tests.test_manage import setup  # noqa: F401
from tripmate.orchestrator.nodes.manage import quote_for

FLIGHT_NO = re.compile(r"\b(?:6E|AI|QP|SG|UK|IX|I5|9I|S5) ?\d{2,4}\b")
REF = re.compile(r"\bDEMO-[A-Z0-9]{6}\b")
RUPEES = re.compile(r"₹(\d{1,3}(?:,\d{2,3})*(?:\.\d{2})?|\d+(?:\.\d{2})?)")


def _amounts(obj, out):
    """Every amount_minor anywhere in the state (offers, totals, quotes, refunds)."""
    if isinstance(obj, dict):
        if isinstance(obj.get("amount_minor"), int):
            out.add(obj["amount_minor"])
        for v in obj.values():
            _amounts(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _amounts(v, out)
    return out


def invented(text: str, state: dict, ledger: str = "") -> list[str]:
    """Identifiers and prices in a reply that state (or the user's own ledger rows) doesn't contain (P4.2)."""
    known = json.dumps(state, default=str, ensure_ascii=False) + ledger
    amounts = _amounts(json.loads(json.dumps(state, default=str)), set())
    if state.get("target_booking") and (state.get("selected") or {}).get("leg1"):  # a change: quote computed by code
        amounts |= _amounts(quote_for(state["target_booking"], state["selected"]["leg1"]).model_dump(mode="json"), set())
    bad = [f for f in FLIGHT_NO.findall(text) if f not in known and f.replace(" ", "") not in known]
    bad += [r for r in REF.findall(text) if r not in known]
    for r in RUPEES.findall(text):
        paise = round(float(r.replace(",", "")) * 100)
        if paise not in amounts and not re.search(rf"\b{paise}\b", ledger):
            bad.append(f"₹{r}")
    return bad


@pytest.fixture(autouse=True)
def replies_come_from_state(monkeypatch, request):
    """Every reply in the conversation suite: each flight number, DEMO- ref and ₹ amount must come from state."""
    original = Pregel.ainvoke
    ledger = {"rows": ""}

    async def checked(self, inp, config=None, **kw):
        result = await original(self, inp, config, **kw)
        msgs = result.get("messages") or [] if isinstance(result, dict) else []
        if msgs and getattr(msgs[-1], "type", "") == "ai":
            if "setup" in request.fixturenames:  # read/manage flows quote the user's own ledger rows
                setup_ = request.getfixturevalue("setup")
                async with setup_["pool"].connection() as conn:
                    rows = await (await conn.execute("SELECT * FROM bookings WHERE user_id=%s",
                                                     (setup_["user"],))).fetchall()
                ledger["rows"] = json.dumps(rows, default=str, ensure_ascii=False)
            bad = invented(msgs[-1].content, {k: v for k, v in result.items() if k != "messages"}, ledger["rows"])
            assert not bad, f"reply has values not in state: {bad}\n{msgs[-1].content}"
        return result
    monkeypatch.setattr(Pregel, "ainvoke", checked)
