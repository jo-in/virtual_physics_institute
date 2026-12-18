"""Unit tests for Phase 1 review fixes: ContextVar token usage and custom referee role resolution."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from backend.budget import BudgetGuard
from backend.llm_provider import DECORRELATION_PRESET_SPECS, BudgetedLLMClient
from backend.schemas import DEFAULT_ROSTER, LLMConfig

AGENT_IDS = [a.agent_id for a in DEFAULT_ROSTER]


@pytest.mark.unit
async def test_concurrent_gather_token_accounting_has_zero_cross_contamination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    monkeypatch.setenv("VPI_MODEL_PRICING_JSON", '{"gpt-4o": [10.0, 20.0]}')

    async def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][1]["content"]
        if "agent=theorist" in user_msg:
            await asyncio.sleep(0.03)
            pt, ct = 100, 50
        elif "agent=scholar_1" in user_msg:
            await asyncio.sleep(0.01)
            pt, ct = 700, 300
        else:
            await asyncio.sleep(0.02)
            pt, ct = 1200, 400
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps({"tag": user_msg})}}],
                "usage": {"prompt_tokens": pt, "completion_tokens": ct},
            },
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
        client = BudgetedLLMClient(
            config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-key"),
            budget_guard=guard,
            decorrelation_preset="uniform",
            http_client=http_client,
        )

        res_t, res_s, res_r = await asyncio.gather(
            client.call_agent_json_ex(
                agent_id="theorist",
                agent_Role_prompt="Theorist",
                phase="grounding_brainstorm",
                generation=1,
                purpose="concurrent-test",
                user_prompt="agent=theorist",
                fallback_payload={"tag": "fallback"},
            ),
            client.call_agent_json_ex(
                agent_id="scholar_1",
                agent_Role_prompt="Scholar",
                phase="grounding_brainstorm",
                generation=1,
                purpose="concurrent-test",
                user_prompt="agent=scholar_1",
                fallback_payload={"tag": "fallback"},
            ),
            client.call_agent_json_ex(
                agent_id="referee",
                agent_Role_prompt="Referee",
                phase="grounding_brainstorm",
                generation=1,
                purpose="concurrent-test",
                user_prompt="agent=referee",
                fallback_payload={"tag": "fallback"},
            ),
        )

    assert (res_t.record.prompt_tokens, res_t.record.completion_tokens) == (100, 50)
    assert (res_s.record.prompt_tokens, res_s.record.completion_tokens) == (700, 300)
    assert (res_r.record.prompt_tokens, res_r.record.completion_tokens) == (1200, 400)

    assert res_t.record.estimated_cost_usd == pytest.approx((100 * 10 + 50 * 20) / 1_000_000)
    assert res_s.record.estimated_cost_usd == pytest.approx((700 * 10 + 300 * 20) / 1_000_000)
    assert res_r.record.estimated_cost_usd == pytest.approx((1200 * 10 + 400 * 20) / 1_000_000)


@pytest.mark.unit
def test_budgeted_llm_client_resolves_custom_referee_role() -> None:
    preset_assignments = DECORRELATION_PRESET_SPECS["frontier_decorrelated"]["assignments"]
    expected_referee_cfg = preset_assignments["referee"]

    ids = ["custom_proposer", "custom_ref"]
    roles = {"custom_proposer": "proposer", "custom_ref": "referee"}
    guard = BudgetGuard(agent_ids=ids, max_calls_per_agent=5, closing_reserve=1)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="benchmark"),
        budget_guard=guard,
        decorrelation_preset="frontier_decorrelated",
        agent_ids=ids,
        agent_roles=roles,
    )

    ref_cfg = client.config_for_agent("custom_ref")
    prop_cfg = client.config_for_agent("custom_proposer")
    assert ref_cfg.provider == expected_referee_cfg.provider
    assert ref_cfg.effective_model() == expected_referee_cfg.effective_model()
    assert prop_cfg.provider == preset_assignments["theorist"].provider
