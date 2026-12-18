"""Unit tests for multi-provider token usage extraction and hard USD cost enforcement."""

from __future__ import annotations

from typing import Any

import pytest

from backend.budget import BudgetGuard, QuotaExhaustedError
from backend.llm_provider import BudgetedLLMClient, extract_token_usage
from backend.schemas import DEFAULT_ROSTER, LLMConfig

AGENT_IDS = [a.agent_id for a in DEFAULT_ROSTER]


@pytest.mark.unit
def test_extract_token_usage_for_all_providers() -> None:
    assert extract_token_usage(
        "gemini",
        {"usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 45}},
    ) == (120, 45)
    assert extract_token_usage(
        "anthropic",
        {"usage": {"input_tokens": 200, "output_tokens": 80}},
    ) == (200, 80)
    assert extract_token_usage(
        "openai",
        {"usage": {"prompt_tokens": 300, "completion_tokens": 90}},
    ) == (300, 90)
    assert extract_token_usage(
        "deepseek",
        {"usage": {"prompt_tokens": 410, "completion_tokens": 115}},
    ) == (410, 115)
    assert extract_token_usage(
        "ollama",
        {"prompt_eval_count": 500, "eval_count": 150},
    ) == (500, 150)
    assert extract_token_usage("openai", {}) == (0, 0)


@pytest.mark.unit
def test_budget_guard_enforces_hard_max_usd_budget_and_custom_pricing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_MODEL_PRICING_JSON", '{"gpt-4o": [10.0, 20.0]}')
    guard = BudgetGuard(
        agent_ids=AGENT_IDS,
        max_calls_per_agent=10,
        closing_reserve=1,
        max_usd_budget=0.05,
    )

    rec = guard.consume(
        agent_id="theorist",
        phase="p1",
        generation=1,
        purpose="derive",
        provider="openai",
        model="gpt-4o",
    )
    updated = guard.record_usage(rec, prompt_tokens=2000, completion_tokens=2000)
    # (2000 * 10 + 2000 * 20) / 1e6 = 0.02 + 0.04 = 0.06 >= 0.05
    assert updated.estimated_cost_usd == pytest.approx(0.06)
    assert guard.total_cost_usd == pytest.approx(0.06)
    assert guard.can_spend("theorist") is False

    with pytest.raises(QuotaExhaustedError, match="USD cost budget"):
        guard.consume(
            agent_id="scholar_1",
            phase="p1",
            generation=1,
            purpose="over-budget",
            provider="openai",
            model="gpt-4o",
        )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_live_llm_client_records_tokens_and_cost_and_restores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_MODEL_PRICING_JSON", '{"gpt-4o": [2.5, 10.0]}')

    class _Resp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, Any]:
            return {
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            }

    class _FakeHttpClient:
        async def post(self, url: str, **kwargs: Any) -> _Resp:
            return _Resp()

    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=10, closing_reserve=1)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-token"),
        budget_guard=guard,
        agent_ids=AGENT_IDS,
        http_client=_FakeHttpClient(),  # type: ignore[arg-type]
    )

    res = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="p1",
        generation=1,
        purpose="usage-test",
        user_prompt="prompt",
        fallback_payload={"fallback": True},
    )
    assert res.fallback_reason is None
    assert res.record.prompt_tokens == 1000
    assert res.record.completion_tokens == 500
    assert res.record.estimated_cost_usd == pytest.approx(0.0075)
    summary = guard.cost_summary()
    assert summary["prompt_tokens"] == 1000
    assert summary["completion_tokens"] == 500
    assert summary["total_tokens"] == 1500
    assert summary["estimated_cost_usd"] == pytest.approx(0.0075)

    rehydrated = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=10, closing_reserve=1)
    rehydrated.restore_from_ledger(guard.ledger)
    assert rehydrated.cost_summary() == summary
