"""Unit tests for Anthropic Claude 5 / Opus 4.7 API params, truncation checks, JSON schema, control-char validation, parse retry, and /api/llm/test."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from backend.app import create_app
from backend.budget import BudgetGuard
from backend.llm_provider import (
    DECORRELATION_PRESET_SPECS,
    BudgetedLLMClient,
    LiveLLMCallError,
    LLMControlCharError,
    LLMResponseTruncatedError,
    _extract_json_object,
    validate_no_control_chars,
)
from backend.llm_provider import test_llm_connection as probe_llm_connection
from backend.payloads import PROPOSAL_JSON_SCHEMA, STE100_JSON_SCHEMA
from backend.schemas import DEFAULT_PROVIDER_MODELS, DEFAULT_ROSTER, LLMConfig

AGENT_IDS = [a.agent_id for a in DEFAULT_ROSTER]


@pytest.mark.unit
def test_anthropic_defaults_use_claude_sonnet_5_6() -> None:
    assert DEFAULT_PROVIDER_MODELS["anthropic"] == "claude-sonnet-5-6"
    assert (
        DECORRELATION_PRESET_SPECS["frontier_decorrelated"]["assignments"]["referee"].model
        == "claude-sonnet-5-6"
    )
    assert (
        DECORRELATION_PRESET_SPECS["reasoning_tiered"]["assignments"]["referee"].model
        == "claude-sonnet-5-6"
    )


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    "model,effort",
    [
        ("claude-sonnet-5-6", "high"),
        ("claude-sonnet-5-6", ""),
        ("claude-opus-4-7", "medium"),
        ("claude-opus-4-7", ""),
    ],
)
async def test_anthropic_adaptive_models_omit_temperature_and_legacy_thinking(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    effort: str,
) -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"ste100_markdown": "Clear summary."}'}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 50, "output_tokens": 20},
            },
        )

    async def _noop_dns(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("backend.llm_provider.assert_endpoint_resolves_safely", _noop_dns)
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = BudgetedLLMClient(
            config=LLMConfig(
                provider="anthropic",
                model=model,
                api_key="sk-ant-test",
                reasoning_effort=effort,  # type: ignore[arg-type]
            ),
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        res = await client.call_agent_json_ex(
            agent_id="referee",
            agent_Role_prompt="Referee",
            phase="publish",
            generation=1,
            purpose="anthropic-params",
            user_prompt="Summarize.",
            fallback_payload={"ste100_markdown": "canned"},
            json_schema=STE100_JSON_SCHEMA,
            schema_name="vpi_ste100",
        )

    assert res.fallback_reason is None
    assert res.data == {"ste100_markdown": "Clear summary."}
    assert len(captured) == 1
    body = captured[0]
    assert "temperature" not in body
    assert "top_p" not in body
    assert "top_k" not in body
    assert "thinking" not in body
    assert body["max_tokens"] >= 16384
    assert body["output_config"]["format"] == {
        "type": "json_schema",
        "schema": STE100_JSON_SCHEMA,
    }
    if effort:
        assert body["output_config"]["effort"] == effort
    else:
        assert "effort" not in body["output_config"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_anthropic_legacy_4_5_model_uses_temperature_or_budget_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"ok": true}'}],
                "stop_reason": "end_turn",
            },
        )

    async def _noop_dns(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("backend.llm_provider.assert_endpoint_resolves_safely", _noop_dns)
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=6, closing_reserve=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        c_low = BudgetedLLMClient(
            config=LLMConfig(
                provider="anthropic", model="claude-sonnet-4-5-20250929", api_key="sk-ant-test"
            ),
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        await c_low.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="T",
            phase="p1",
            generation=1,
            purpose="legacy-temp",
            user_prompt="u",
            fallback_payload={},
        )

        c_high = BudgetedLLMClient(
            config=LLMConfig(
                provider="anthropic",
                model="claude-sonnet-4-5-20250929",
                api_key="sk-ant-test",
                reasoning_effort="high",
            ),
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        await c_high.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="T",
            phase="p1",
            generation=1,
            purpose="legacy-thinking",
            user_prompt="u",
            fallback_payload={},
        )

    assert captured[0]["temperature"] == 0.4
    assert "thinking" not in captured[0]
    assert "temperature" not in captured[1]
    assert captured[1]["thinking"]["type"] == "enabled"
    assert captured[1]["thinking"]["budget_tokens"] > 0


@pytest.mark.asyncio
@pytest.mark.unit
async def test_anthropic_stop_reason_max_tokens_retries_once_with_higher_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_max_tokens: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_max_tokens.append(body["max_tokens"])
        if len(captured_max_tokens) == 1:
            return httpx.Response(
                200,
                json={
                    "content": [{"type": "text", "text": '{"ste100_markdown": "partial'}],
                    "stop_reason": "max_tokens",
                    "usage": {"input_tokens": 100, "output_tokens": 16384},
                },
            )
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"ste100_markdown": "complete"}'}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 120, "output_tokens": 40},
            },
        )

    async def _noop_dns(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("backend.llm_provider.assert_endpoint_resolves_safely", _noop_dns)
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = BudgetedLLMClient(
            config=LLMConfig(provider="anthropic", model="claude-sonnet-5-6", api_key="sk-ant-test"),
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        res = await client.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="T",
            phase="p5",
            generation=1,
            purpose="truncation-retry",
            user_prompt="u",
            fallback_payload={"ste100_markdown": "canned"},
            json_schema=STE100_JSON_SCHEMA,
        )

    assert res.fallback_reason is None
    assert res.data == {"ste100_markdown": "complete"}
    assert len(captured_max_tokens) == 2
    assert captured_max_tokens[1] > captured_max_tokens[0]
    assert guard.used("theorist") == 1
    assert res.record.prompt_tokens == 220
    assert res.record.completion_tokens == 16424


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    "provider,payload",
    [
        (
            "gemini",
            {
                "candidates": [
                    {"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": '{"a": 1}'}]}}
                ]
            },
        ),
        (
            "openai",
            {"choices": [{"finish_reason": "length", "message": {"content": '{"a": 1}'}}]},
        ),
        (
            "deepseek",
            {"choices": [{"finish_reason": "length", "message": {"content": '{"a": 1}'}}]},
        ),
    ],
)
async def test_other_providers_raise_on_truncation_finish_reason(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    payload: dict[str, Any],
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    async def _noop_dns(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("backend.llm_provider.assert_endpoint_resolves_safely", _noop_dns)
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = BudgetedLLMClient(
            config=LLMConfig(provider=provider, model="test-model", api_key="sk-test"),  # type: ignore[arg-type]
            budget_guard=guard,
            agent_ids=AGENT_IDS,
            http_client=http_client,
        )
        with pytest.raises(LLMResponseTruncatedError):
            await client._dispatch_provider(client.config_for_agent("theorist"), "sys", "usr")


@pytest.mark.unit
def test_extract_json_object_handles_inner_code_fences() -> None:
    raw = (
        "```json\n"
        '{"title": "Paper", "technical_paper_markdown": "### Code\\n```python\\nprint(1)\\n```\\nDone."}\n'
        "```"
    )
    parsed = _extract_json_object(raw)
    assert parsed["title"] == "Paper"
    assert "```python" in parsed["technical_paper_markdown"]


@pytest.mark.unit
def test_validate_no_control_chars_catches_latex_corruption_and_allows_valid_strings() -> None:
    # Unescaped \frac -> \x0crac, \beta -> \x08eta, \rho -> \x0dho, \tau -> \tau (tab + au)
    for bad_payload in (
        {"core_ansatz_latex": "\frac{1}{2}"},  # \f = \x0c
        {"core_ansatz_latex": "\beta + 1"},  # \b = \x08
        {"core_ansatz_latex": "\rho(r)"},  # \r = \x0d
        {"core_ansatz_latex": "\tau = 1"},  # \t + au in latex field
        {"technical_paper_markdown": "Energy is $\tau_0 = 1$."},  # \t + au in math span
        {"core_ansatz_latex": "\nabla \\cdot E = 0"},  # \n + abla in latex field
    ):
        with pytest.raises(LLMControlCharError):
            validate_no_control_chars(bad_payload)

    # Properly escaped LaTeX + normal multiline Python/Markdown MUST pass
    valid_payload = {
        "core_ansatz_latex": r"\frac{\alpha \beta \tau \rho}{\nabla^2}",
        "sympy_code": "import sympy as sp\nfor i in range(2):\n\tpass\nassert 1 == 1\n",
        "technical_paper_markdown": "### Abstract\nLine 1\n\n$$\n\\frac{\\beta}{\\tau} = 1\n$$\n",
    }
    validate_no_control_chars(valid_payload)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_single_backslash_latex_and_control_char_retry_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=6, closing_reserve=1)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        budget_guard=guard,
        agent_ids=AGENT_IDS,
    )

    # 1. Single-backslash \alpha -> JSONDecodeError -> retries once -> succeeds
    calls_alpha: list[str] = []

    async def _alpha_then_ok(_cfg: LLMConfig, _sys: str, usr: str) -> str:
        calls_alpha.append(usr)
        if len(calls_alpha) == 1:
            return '{"core_ansatz_latex": "\\alpha + 1"}'
        return '{"core_ansatz_latex": "\\\\alpha + 1"}'

    monkeypatch.setattr(client, "_dispatch_provider", _alpha_then_ok)
    res1 = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="T",
        phase="p1",
        generation=1,
        purpose="latex-alpha",
        user_prompt="derive",
        fallback_payload={"core_ansatz_latex": "canned"},
        json_schema=PROPOSAL_JSON_SCHEMA,
    )
    assert res1.fallback_reason is None
    assert res1.data == {"core_ansatz_latex": r"\alpha + 1"}
    assert len(calls_alpha) == 2
    assert "FORMAT REPAIR RETRY" in calls_alpha[1]
    assert guard.used("theorist") == 1

    # 2. Unescaped \frac -> \x0crac -> LLMControlCharError -> retries once -> succeeds
    calls_frac: list[str] = []

    async def _frac_then_ok(_cfg: LLMConfig, _sys: str, usr: str) -> str:
        calls_frac.append(usr)
        if len(calls_frac) == 1:
            return '{"core_ansatz_latex": "\\frac{1}{2}"}'
        return '{"core_ansatz_latex": "\\\\frac{1}{2}"}'

    monkeypatch.setattr(client, "_dispatch_provider", _frac_then_ok)
    res2 = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="T",
        phase="p1",
        generation=1,
        purpose="latex-frac",
        user_prompt="derive",
        fallback_payload={"core_ansatz_latex": "canned"},
    )
    assert res2.fallback_reason is None
    assert res2.data == {"core_ansatz_latex": r"\frac{1}{2}"}
    assert len(calls_frac) == 2
    assert guard.used("theorist") == 2

    # 3. Persistent invalid JSON -> call_agent_json raises LiveLLMCallError (never returns canned)
    async def _always_bad(_cfg: LLMConfig, _sys: str, _usr: str) -> str:
        return '{"core_ansatz_latex": "\\alpha"}'

    monkeypatch.setattr(client, "_dispatch_provider", _always_bad)
    with pytest.raises(LiveLLMCallError):
        await client.call_agent_json(
            agent_id="theorist",
            agent_Role_prompt="T",
            phase="p1",
            generation=1,
            purpose="always-bad",
            user_prompt="derive",
            fallback_payload={"core_ansatz_latex": "canned"},
        )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_llm_connection_probe_and_api_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "sk-ant-SUPER-SECRET-999"

    async def _noop_dns(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("backend.llm_provider.assert_endpoint_resolves_safely", _noop_dns)

    # Benchmark probe succeeds without network
    bench = await probe_llm_connection(LLMConfig(provider="benchmark"))
    assert bench["ok"] is True and bench["provider"] == "benchmark"

    # Anthropic 401 probe returns ok=False with secret-free detail
    def _fail_401(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"type": "authentication_error", "message": f"invalid x-api-key {secret}"}},
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_401)) as http_client:
        bad = await probe_llm_connection(
            LLMConfig(provider="anthropic", model="claude-sonnet-5-6", api_key=secret),
            http_client=http_client,
        )
    assert bad["ok"] is False
    assert bad["status_code"] == 401
    assert "authentication_error" in bad["detail"]
    assert secret not in bad["detail"]

    # FastAPI endpoint /api/llm/test
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as api_client:
        resp_bench = await api_client.post(
            "/api/llm/test",
            json={"llm_config": {"provider": "benchmark"}, "test_team": False},
        )
        assert resp_bench.status_code == 200
        body = resp_bench.json()
        assert body["ok"] is True
        assert body["results"][0]["provider"] == "benchmark"

        # SSRF base_url is rejected by Pydantic validation (422)
        resp_ssrf = await api_client.post(
            "/api/llm/test",
            json={
                "llm_config": {
                    "provider": "openai",
                    "base_url": "https://169.254.169.254/v1",
                }
            },
        )
        assert resp_ssrf.status_code == 422
