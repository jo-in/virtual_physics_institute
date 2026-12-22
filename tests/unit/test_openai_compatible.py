"""Unit tests for the openai_compatible LLM proxy provider."""

from __future__ import annotations

import json
import socket

import httpx
import pytest
from pydantic import ValidationError

from backend.budget import BudgetGuard
from backend.llm_provider import BudgetedLLMClient
from backend.schemas import DEFAULT_ROSTER, LLMConfig, infer_model_family

AGENT_IDS = [a.agent_id for a in DEFAULT_ROSTER]


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_getaddrinfo(_self, host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("asyncio.BaseEventLoop.getaddrinfo", _fake_getaddrinfo, raising=False)


@pytest.mark.unit
def test_openai_compatible_model_family_and_redacted_summary() -> None:
    assert infer_model_family("openai_compatible", "x-ai/grok-3") == "xai-grok"
    assert infer_model_family("openai_compatible", "anthropic/claude-3.7-sonnet") == "anthropic-claude"
    assert infer_model_family("openai_compatible", "cohere/command-r-plus") == "cohere-command"
    assert infer_model_family("openai_compatible", "perplexity/sonar-pro") == "perplexity-sonar"

    cfg = LLMConfig(
        provider="openai_compatible",
        model="x-ai/grok-3",
        base_url="https://openrouter.ai/api/v1/",
        api_key="sk-secret-key",
    )
    summary = cfg.redacted_summary()
    assert summary["base_url"] == "https://openrouter.ai/api/v1"
    assert "api_key" not in summary


@pytest.mark.unit
def test_openai_compatible_enforces_ssrf_unless_host_whitelisted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_ALLOWED_LLM_HOSTS", raising=False)
    with pytest.raises(ValidationError):
        LLMConfig(provider="openai_compatible", base_url="http://localhost:8000/v1")
    with pytest.raises(ValidationError):
        LLMConfig(provider="openai_compatible", base_url="https://10.0.0.5/v1")

    monkeypatch.setenv("VPI_ALLOWED_LLM_HOSTS", "localhost")
    cfg = LLMConfig(provider="openai_compatible", base_url="http://localhost:8000/v1", model="vllm-model")
    assert cfg.base_url == "http://localhost:8000/v1"


@pytest.mark.unit
async def test_openai_compatible_dispatch_retry_without_response_format_and_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_public_dns(monkeypatch)
    seen_bodies: list[dict] = []
    seen_urls: list[str] = []
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_auth.append(request.headers.get("Authorization"))
        body = json.loads(request.content.decode())
        seen_bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, text="response_format unsupported")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"answer": 42}'}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            },
        )

    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = BudgetedLLMClient(
            config=LLMConfig(
                provider="openai_compatible",
                model="meta-llama/llama-3.3-70b-instruct",
                base_url="https://openrouter.ai/api/v1",
                api_key="sk-or-test",
            ),
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        res = await client.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="role",
            phase="p1",
            generation=1,
            purpose="proxy-test",
            user_prompt="compute",
            fallback_payload={"fallback": True},
        )

    assert res.fallback_reason is None
    assert res.data == {"answer": 42}
    assert seen_urls == [
        "https://openrouter.ai/api/v1/chat/completions",
        "https://openrouter.ai/api/v1/chat/completions",
    ]
    assert seen_auth == ["Bearer sk-or-test", "Bearer sk-or-test"]
    assert "response_format" in seen_bodies[0]
    assert "response_format" not in seen_bodies[1]
    assert res.record.prompt_tokens == 120
    assert res.record.completion_tokens == 30


@pytest.mark.unit
async def test_openai_compatible_never_leaks_server_key_to_untrusted_custom_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_public_dns(monkeypatch)
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "sk-server-only-secret")
    monkeypatch.delenv("VPI_ALLOWED_LLM_HOSTS", raising=False)

    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})

    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = BudgetedLLMClient(
            config=LLMConfig(
                provider="openai_compatible",
                model="custom-model",
                base_url="https://untrusted.example.com/v1",
                api_key="",
            ),
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        res = await client.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="role",
            phase="p1",
            generation=1,
            purpose="leak-check",
            user_prompt="compute",
            fallback_payload={"fallback": True},
        )

    assert called is False
    assert res.fallback_reason is not None and "Missing client api_key" in res.fallback_reason


@pytest.mark.unit
async def test_openai_compatible_keyless_whitelisted_local_proxy_and_full_endpoint_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_ALLOWED_LLM_HOSTS", "localhost")
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY", raising=False)
    seen_headers: list[dict[str, str]] = []
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_headers.append(dict(request.headers))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"local": true}'}}]},
        )

    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = BudgetedLLMClient(
            config=LLMConfig(
                provider="openai_compatible",
                model="local-qwen",
                base_url="http://localhost:8000/v1/chat/completions",
                api_key="",
            ),
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        res = await client.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="role",
            phase="p1",
            generation=1,
            purpose="local-proxy",
            user_prompt="compute",
            fallback_payload={"fallback": True},
        )

    assert res.fallback_reason is None
    assert res.data == {"local": True}
    assert seen_urls == ["http://localhost:8000/v1/chat/completions"]
    assert "authorization" not in {k.lower() for k in seen_headers[0]}
