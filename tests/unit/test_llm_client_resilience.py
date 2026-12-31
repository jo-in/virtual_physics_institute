"""Unit tests for shared httpx.AsyncClient pooling/shutdown and bounded LLM retry behavior."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from backend import llm_provider
from backend.budget import BudgetGuard
from backend.llm_provider import (
    BudgetedLLMClient,
    close_shared_http_client,
    get_shared_http_client,
)
from backend.schemas import DEFAULT_ROSTER, LLMConfig

AGENT_IDS = [a.agent_id for a in DEFAULT_ROSTER]


def _make_client(provider: str = "openai") -> BudgetedLLMClient:
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=10, closing_reserve=1)
    return BudgetedLLMClient(
        config=LLMConfig(provider=provider, model="gpt-4o", api_key="sk-unit-test"),  # type: ignore[arg-type]
        budget_guard=guard,
        agent_ids=AGENT_IDS,
    )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_shared_http_client_reused_across_calls_and_closed_on_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await close_shared_http_client()
    try:
        c1 = get_shared_http_client()
        c2 = get_shared_http_client()
        assert c1 is c2
        assert c1.is_closed is False

        recorded_clients: list[int] = []
        orig_post = c1.post

        async def _spy_post(self_or_url: Any, *args: Any, **kwargs: Any) -> Any:
            recorded_clients.append(id(c1))
            url = str(self_or_url)
            if "generativelanguage.googleapis.com" in url:
                return httpx.Response(
                    200,
                    json={"candidates": [{"content": {"parts": [{"text": '{"ok": 1}'}]}}]},
                    request=httpx.Request("POST", url),
                )
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"ok": 2}'}}]},
                request=httpx.Request("POST", url),
            )

        assert orig_post is not None
        monkeypatch.setattr(c1, "post", _spy_post)

        openai_client = _make_client("openai")
        gemini_client = BudgetedLLMClient(
            config=LLMConfig(provider="gemini", model="gemini-3.8-flash", api_key="gem-key"),
            budget_guard=openai_client.budget,
            agent_ids=AGENT_IDS,
        )

        out1 = await openai_client._call_openai(
            openai_client.config_for_agent("theorist"), "sys", "usr"
        )
        out2 = await gemini_client._call_gemini(
            gemini_client.config_for_agent("theorist"), "sys", "usr"
        )
        assert json.loads(out1) == {"ok": 2}
        assert json.loads(out2) == {"ok": 1}
        assert len(recorded_clients) == 2
        assert recorded_clients[0] == recorded_clients[1] == id(c1)

        await close_shared_http_client()
        assert c1.is_closed is True
        c3 = get_shared_http_client()
        assert c3 is not c1
        assert c3.is_closed is False
    finally:
        await close_shared_http_client()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_retry_then_succeed_on_429_and_503_charges_budget_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_LLM_MAX_RETRIES", "2")
    delays: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(llm_provider.asyncio, "sleep", _fake_sleep)

    attempts = 0
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")

    async def _flaky_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            resp = httpx.Response(429, headers={"Retry-After": "2"}, request=req)
            raise httpx.HTTPStatusError("rate limited", request=req, response=resp)
        if attempts == 2:
            resp = httpx.Response(503, request=req)
            raise httpx.HTTPStatusError("unavailable", request=req, response=resp)
        return '{"recovered": true}'

    client = _make_client()
    monkeypatch.setattr(client, "_dispatch_provider", _flaky_dispatch)

    res = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="p",
        generation=1,
        purpose="retry-test",
        user_prompt="u",
        fallback_payload={"fallback": True},
    )
    assert attempts == 3
    assert res.fallback_reason is None
    assert res.data == {"recovered": True}
    assert len(delays) == 2
    assert delays[0] == 2.0
    assert 1.0 <= delays[1] <= 1.25
    assert client.budget.used("theorist") == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_retry_after_capped_and_401_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_LLM_MAX_RETRIES", "2")
    delays: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(llm_provider.asyncio, "sleep", _fake_sleep)
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")

    client = _make_client()
    calls_401 = 0

    async def _unauthorized(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal calls_401
        calls_401 += 1
        resp = httpx.Response(401, request=req)
        raise httpx.HTTPStatusError("unauthorized", request=req, response=resp)

    monkeypatch.setattr(client, "_dispatch_provider", _unauthorized)
    res_401 = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="p",
        generation=1,
        purpose="auth-fail",
        user_prompt="u",
        fallback_payload={"fallback": True},
    )
    assert calls_401 == 1
    assert res_401.fallback_reason == "HTTP 401"
    assert delays == []
    assert client.budget.used("theorist") == 1

    # Verify Retry-After is capped at 10s
    monkeypatch.setenv("VPI_LLM_MAX_RETRIES", "1")
    async def _huge_retry_after(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        resp = httpx.Response(429, headers={"Retry-After": "120"}, request=req)
        raise httpx.HTTPStatusError("rate limited", request=req, response=resp)

    monkeypatch.setattr(client, "_dispatch_provider", _huge_retry_after)
    res_429 = await client.call_agent_json_ex(
        agent_id="scholar_1",
        agent_Role_prompt="role",
        phase="p",
        generation=1,
        purpose="cap-test",
        user_prompt="u",
        fallback_payload={"fallback": True},
    )
    assert res_429.fallback_reason == "HTTP 429"
    assert delays == [10.0]
    assert client.budget.used("scholar_1") == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_timeout_and_connect_error_retry_up_to_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_LLM_MAX_RETRIES", "2")
    delays: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(llm_provider.asyncio, "sleep", _fake_sleep)
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")

    client = _make_client()
    attempts = 0

    async def _flaky_net(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("timed out", request=req)
        raise httpx.ConnectError("connect failed", request=req)

    monkeypatch.setattr(client, "_dispatch_provider", _flaky_net)
    res = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="p",
        generation=1,
        purpose="net-retry",
        user_prompt="u",
        fallback_payload={"fallback": True},
    )
    assert attempts == 3
    assert len(delays) == 2
    assert res.fallback_reason == "network error (ConnectError)"
    assert client.budget.used("theorist") == 1


@pytest.mark.unit
def test_get_llm_timeout_seconds_clamped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_LLM_TIMEOUT_SECONDS", raising=False)
    assert llm_provider.get_llm_timeout_seconds() == 120.0

    monkeypatch.setenv("VPI_LLM_TIMEOUT_SECONDS", "not-a-number")
    assert llm_provider.get_llm_timeout_seconds() == 120.0

    monkeypatch.setenv("VPI_LLM_TIMEOUT_SECONDS", "1")
    assert llm_provider.get_llm_timeout_seconds() == 5.0

    monkeypatch.setenv("VPI_LLM_TIMEOUT_SECONDS", "9999")
    assert llm_provider.get_llm_timeout_seconds() == 600.0

    monkeypatch.setenv("VPI_LLM_TIMEOUT_SECONDS", "45")
    assert llm_provider.get_llm_timeout_seconds() == 45.0


@pytest.mark.asyncio
@pytest.mark.unit
async def test_call_gemini_extracts_non_thought_text_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("VPI_LLM_TIMEOUT_SECONDS", "90")
    captured: dict[str, object] = {}

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "internal chain of thought"},
                                {"text": '{"answer": 42}'},
                            ]
                        }
                    }
                ]
            }

    class _FakeHttpClient:
        async def post(self, url: str, **kwargs: object) -> _FakeResp:
            captured["url"] = url
            captured["timeout"] = kwargs.get("timeout")
            return _FakeResp()

    async def _noop_ssrf(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(llm_provider, "assert_endpoint_resolves_safely", _noop_ssrf)
    client = _make_client()
    monkeypatch.setattr(client, "_client", lambda: _FakeHttpClient())

    cfg = LLMConfig(provider="gemini", model="gemini-2.5-flash")
    out = await client._call_gemini(cfg, "sys", "usr")
    assert out == '{"answer": 42}'
    assert captured["timeout"] == 90.0
