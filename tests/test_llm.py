import pytest
from pydantic import BaseModel

from tripmate.shared import llm


class Out(BaseModel):
    city: str


class FakeClient:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    async def call(self, model_cls, system, user, model):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def clients(monkeypatch):
    def install(primary, fallback):
        monkeypatch.setattr(llm, "_providers", lambda: [("groq", primary.call, "p"), ("gemini", fallback.call, "f")])
    return install


async def test_primary_result_used(clients):
    p, f = FakeClient(Out(city="DEL")), FakeClient(Out(city="BOM"))
    clients(p, f)
    assert (await llm.structured_call(Out, "s", "u")).city == "DEL"
    assert f.calls == 0


async def test_fallback_on_primary_error(clients):
    p, f = FakeClient(error=RuntimeError("429")), FakeClient(Out(city="BOM"))
    clients(p, f)
    assert (await llm.structured_call(Out, "s", "u")).city == "BOM"


async def test_both_fail_raises(clients):
    clients(FakeClient(error=RuntimeError("a")), FakeClient(error=RuntimeError("b")))
    with pytest.raises(llm.LLMUnavailableError):
        await llm.structured_call(Out, "s", "u")


@pytest.mark.live
async def test_live_primary_and_fallback_extract():
    for _, call, model in llm._providers():
        out = await call(Out, "Return the IATA code of the city.", "Delhi", model)
        assert out.city == "DEL", model


async def test_second_groq_key_is_used_before_gemini(monkeypatch):
    s = llm.get_settings()
    real = llm._providers
    monkeypatch.setattr(s, "groq_api_key_2", "second-key")
    assert [name for name, _, _ in real()] == ["groq", "groq2", "gemini"]
    used = []

    def provider(name, fail):
        async def call(model_cls, system, user, model):
            used.append(name)
            if fail:
                raise RuntimeError(f"{name} exhausted")
            return Out(city="DEL")
        return (name, call, s.llm_primary_model)
    monkeypatch.setattr(llm, "_providers", lambda: [provider("groq", True), provider("groq2", False),
                                                    provider("gemini", False)])
    assert (await llm.structured_call(Out, "s", "u")).city == "DEL" and used == ["groq", "groq2"]
    monkeypatch.setattr(s, "groq_api_key_2", "")
    assert [name for name, _, _ in real()] == ["groq", "gemini"]  # optional: absent key, no entry
