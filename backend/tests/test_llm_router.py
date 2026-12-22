"""LLM router: fall through Groq -> Gemini -> OpenRouter on rate limits, outages and bad keys."""
import httpx
import pytest

from app.config import get_settings
from app.services import llm


class FakeResp:
    def __init__(self, status=200, content='{"ok": true}', headers=None):
        self.status_code, self._c, self.headers = status, content, headers or {}

    def json(self):
        return {"choices": [{"message": {"content": self._c}}]}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=None, response=None)


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    s = get_settings()
    for k in ("groq_api_key", "gemini_api_key", "openrouter_api_key"):
        monkeypatch.setattr(s, k, "test-key")
    llm.reset_router_state()
    yield
    llm.reset_router_state()


def route(monkeypatch, plan):
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        host = url.split("/")[2]
        calls.append(host)
        return plan[host]() if callable(plan[host]) else plan[host]
    monkeypatch.setattr(httpx, "post", fake_post)
    return calls


G, GM, OR = "api.groq.com", "generativelanguage.googleapis.com", "openrouter.ai"


def test_first_provider_used_when_healthy(monkeypatch):
    calls = route(monkeypatch, {G: FakeResp()})
    assert llm.complete_json("s", "u") == {"ok": True}
    assert calls == [G]


def test_rate_limit_falls_through_and_groq_is_skipped_next_time(monkeypatch):
    calls = route(monkeypatch, {G: FakeResp(429), GM: FakeResp(content='{"from": "gemini"}')})
    assert llm.complete_json("s", "u") == {"from": "gemini"}
    llm.complete_json("s", "u")
    assert calls == [G, GM, GM]  # Groq is cooling down on the second call
    assert {r["name"]: r["state"] for r in llm.router_status()}["groq"] == "cooling down"


def test_outage_and_bad_json_fall_through_to_third(monkeypatch):
    calls = route(monkeypatch, {G: FakeResp(503), GM: FakeResp(content="not json"), OR: FakeResp(content='{"from": "or"}')})
    assert llm.complete_json("s", "u") == {"from": "or"}
    assert calls == [G, GM, OR]


def test_rejected_key_is_disabled_for_the_run(monkeypatch):
    calls = route(monkeypatch, {G: FakeResp(401), GM: FakeResp()})
    llm.complete_json("s", "u"); llm.complete_json("s", "u")
    assert calls == [G, GM, GM]
    assert {r["name"]: r["state"] for r in llm.router_status()}["groq"] == "key rejected"


def test_all_fail_raises_llmerror_so_callers_use_fallbacks(monkeypatch):
    route(monkeypatch, {G: FakeResp(429), GM: FakeResp(500), OR: FakeResp(401)})
    with pytest.raises(llm.LLMError):
        llm.complete_json("s", "u")


def test_no_keys_is_unavailable_not_an_error(monkeypatch):
    s = get_settings()
    for k in ("groq_api_key", "gemini_api_key", "openrouter_api_key"):
        monkeypatch.setattr(s, k, "")
    assert not llm.llm_configured()
    with pytest.raises(llm.LLMUnavailable):
        llm.complete_json("s", "u")


def test_network_error_falls_through(monkeypatch):
    def boom():
        raise httpx.ConnectError("down")
    route(monkeypatch, {G: boom, GM: FakeResp()})
    assert llm.complete_json("s", "u") == {"ok": True}


def test_order_is_configurable(monkeypatch):
    monkeypatch.setattr(get_settings(), "llm_order", "openrouter,groq")
    calls = route(monkeypatch, {OR: FakeResp()})
    llm.complete_json("s", "u")
    assert calls == [OR]
