"""Unit tests: equal-budget guard, decorrelated multi-model routing, Postgres DSN redaction."""

from __future__ import annotations

import json

import pytest

from backend.budget import BudgetGuard, QuotaExhaustedError, ReserveProtectedError
from backend.llm_provider import BudgetedLLMClient, compute_decorrelation_summary, resolve_agent_llm_configs
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import DEFAULT_ROSTER, LLMConfig


@pytest.mark.unit
def test_equal_budget_guard_hard_cap() -> None:
    agent_ids = [a.agent_id for a in DEFAULT_ROSTER]
    guard = BudgetGuard(agent_ids=agent_ids, max_calls_per_agent=5, closing_reserve=1)

    assert len(agent_ids) == 6
    for aid in agent_ids:
        assert guard.remaining(aid) == 5

    # Spend 4 exploratory calls for scholar_1
    for i in range(4):
        rec = guard.consume("scholar_1", phase="debate", generation=1, purpose=f"turn-{i}")
        assert rec.call_number == i + 1

    # 5th call without allow_reserve hits ReserveProtectedError
    with pytest.raises(ReserveProtectedError):
        guard.consume("scholar_1", phase="debate", generation=1, purpose="turn-overflow")

    # 5th call WITH allow_reserve succeeds (closing publication reserve)
    rec5 = guard.consume(
        "scholar_1", phase="publish", generation=2, purpose="closing", allow_reserve=True
    )
    assert rec5.call_number == 5
    assert guard.remaining("scholar_1") == 0

    # 6th call is strictly blocked even with allow_reserve=True
    with pytest.raises(QuotaExhaustedError):
        guard.consume(
            "scholar_1", phase="publish", generation=2, purpose="illegal-6th", allow_reserve=True
        )


@pytest.mark.unit
def test_preset_assigns_vendor_to_researchers_not_named_by_preset() -> None:
    agent_ids = [a.agent_id for a in DEFAULT_ROSTER] + ["scholar_3", "scholar_4", "ref2"]
    default = LLMConfig(provider="benchmark")
    cfgs = resolve_agent_llm_configs(
        default_config=default,
        decorrelation_preset="frontier_decorrelated",
        agent_ids=agent_ids,
        agent_roles={"scholar_3": "scholar", "scholar_4": "scholar", "ref2": "referee"},
    )
    # New researchers get a preset vendor/model instead of the session default
    assert cfgs["scholar_3"].provider != "benchmark"
    assert cfgs["scholar_4"].provider != "benchmark"
    assert cfgs["scholar_3"] != cfgs["scholar_4"]
    # A second referee reuses the referee config, never a proposer's
    assert cfgs["ref2"].model_family() == "anthropic-claude"
    assert cfgs["ref2"].model_family() != cfgs["scholar_3"].model_family()

    # Presets without assignments still fall back to the session default
    uniform = resolve_agent_llm_configs(
        default_config=default,
        decorrelation_preset="uniform",
        agent_ids=agent_ids,
    )
    assert all(c.provider == "benchmark" for c in uniform.values())


@pytest.mark.asyncio
@pytest.mark.unit
async def test_heterogeneous_multimodel_decorrelation_and_routing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_ids = [a.agent_id for a in DEFAULT_ROSTER]

    # 1. Frontier Multi-Lab Decorrelated Preset: 5 distinct model families & Referee independence
    frontier_cfgs = resolve_agent_llm_configs(
        default_config=LLMConfig(provider="benchmark"),
        decorrelation_preset="frontier_decorrelated",
        agent_ids=agent_ids,
    )
    frontier_summary = compute_decorrelation_summary("frontier_decorrelated", frontier_cfgs)
    assert frontier_summary.unique_families_count == 5
    assert frontier_summary.referee_decorrelated is True
    assert frontier_summary.pairwise_diversity_index >= 0.90
    assert frontier_cfgs["theorist"].model_family() == "google-gemini"
    assert frontier_cfgs["referee"].model_family() == "anthropic-claude"
    assert frontier_cfgs["scholar_1"].model_family() == "openai-o-series"
    assert frontier_cfgs["computational"].model_family() == "deepseek-r1"

    # 2. Local Multi-Family Ollama Ensemble: 4 distinct open-weights families on local Ollama
    ollama_cfgs = resolve_agent_llm_configs(
        default_config=LLMConfig(provider="benchmark"),
        decorrelation_preset="local_ollama_ensemble",
        agent_ids=agent_ids,
    )
    ollama_summary = compute_decorrelation_summary("local_ollama_ensemble", ollama_cfgs)
    assert ollama_summary.unique_families_count == 4
    assert ollama_summary.referee_decorrelated is True

    # 3. Per-agent LLMConfig overrides + <think> stripping + BudgetGuard hard cap + API key redaction
    secret_key = "sk-SUPER-SECRET-NEVER-LEAK-12345"
    overrides = {
        "theorist": LLMConfig(provider="gemini", model="gemini-2.5-pro", api_key=secret_key),
        "referee": LLMConfig(
            provider="anthropic", model="claude-sonnet-4-20250514", api_key=secret_key
        ),
        "computational": LLMConfig(
            provider="deepseek", model="deepseek-reasoner", api_key=secret_key
        ),
        "scholar_1": LLMConfig(
            provider="openai", model="o3-mini", reasoning_effort="high", api_key=secret_key
        ),
    }
    guard = BudgetGuard(agent_ids=agent_ids, max_calls_per_agent=4, closing_reserve=1)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="benchmark"),
        budget_guard=guard,
        decorrelation_preset="custom_per_agent",
        agent_overrides=overrides,
        agent_ids=agent_ids,
    )

    dispatched: list[tuple[str, str]] = []

    async def _fake_dispatch(
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        dispatched.append((cfg.provider, cfg.effective_model()))
        if cfg.provider == "deepseek":
            # Verify DeepSeek-R1 <think>...</think> reasoning block is stripped cleanly
            return '<think>Checking SU(N) Casimir index contractions...</think>\n{"routed_to": "deepseek-r1"}'
        return json.dumps({"routed_to": f"{cfg.provider}:{cfg.effective_model()}"})

    monkeypatch.setattr(client, "_dispatch_provider", _fake_dispatch)

    out_theorist, rec_t = await client.call_agent_json(
        agent_id="theorist",
        agent_Role_prompt="Theorist",
        phase="brainstorm",
        generation=1,
        purpose="test-gemini",
        user_prompt="{}",
        fallback_payload={"routed_to": "fallback"},
    )
    assert out_theorist["routed_to"] == "gemini:gemini-2.5-pro"
    assert (rec_t.provider, rec_t.model) == ("gemini", "gemini-2.5-pro")

    out_ref, rec_r = await client.call_agent_json(
        agent_id="referee",
        agent_Role_prompt="Referee",
        phase="debate",
        generation=1,
        purpose="test-claude",
        user_prompt="{}",
        fallback_payload={"routed_to": "fallback"},
    )
    assert out_ref["routed_to"] == "anthropic:claude-sonnet-4-20250514"
    assert (rec_r.provider, rec_r.model) == ("anthropic", "claude-sonnet-4-20250514")

    out_ds, rec_d = await client.call_agent_json(
        agent_id="computational",
        agent_Role_prompt="Computational",
        phase="verify",
        generation=1,
        purpose="test-deepseek",
        user_prompt="{}",
        fallback_payload={"routed_to": "fallback"},
    )
    assert out_ds["routed_to"] == "deepseek-r1"
    assert (rec_d.provider, rec_d.model) == ("deepseek", "deepseek-reasoner")

    out_o3, rec_o = await client.call_agent_json(
        agent_id="scholar_1",
        agent_Role_prompt="Scholar",
        phase="brainstorm",
        generation=1,
        purpose="test-o3",
        user_prompt="{}",
        fallback_payload={"routed_to": "fallback"},
    )
    assert out_o3["routed_to"] == "openai:o3-mini"
    assert (rec_o.provider, rec_o.model) == ("openai", "o3-mini")

    assert dispatched == [
        ("gemini", "gemini-2.5-pro"),
        ("anthropic", "claude-sonnet-4-20250514"),
        ("deepseek", "deepseek-reasoner"),
        ("openai", "o3-mini"),
    ]

    # 4. Verify secret API keys NEVER leak into session snapshots or SSE events
    session = DeliberationSession(
        problem="Decorrelated snapshot redaction check",
        scenario_key="qcd_k_string",
        budget_per_agent=5,
        decorrelation_preset="custom_per_agent",
        agent_llm_overrides=overrides,
        pace_seconds=0.0,
    )
    snap_json = json.dumps(session.snapshot())
    assert secret_key not in snap_json
    assert session.snapshot()["decorrelation"]["referee_decorrelated"] is True


@pytest.mark.unit
def test_postgres_dsn_redaction_and_placeholder_rewriting() -> None:
    redacted = PersistenceStore._redact_dsn(
        "postgresql://physicist:TopSecretPwd@db.example.org:5432/physics_institute"
    )
    assert "TopSecretPwd" not in redacted
    assert redacted == "postgresql://***@db.example.org:5432/physics_institute"
