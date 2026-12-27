"""Regression tests for GitHub issues #48, #49, #50, #51, and #52."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import sympy as sp
from agentic_science_core import app as core_app
from agentic_science_core.budget import BudgetRecord
from agentic_science_core.llm_provider import (
    BRIDGE_BLOCK_FIELDS,
    PROPOSAL_BLOCK_FIELDS,
    REPAIR_BLOCK_FIELDS,
    LLMCallResult,
    LLMConfig,
    parse_delimited_response,
)
from agentic_science_core.orchestrator.session import DeliberationSession
from agentic_science_core.persistence import PersistenceStore
from agentic_science_core.schemas import PhaseId
from agentic_science_core.security import Principal
from fastapi.responses import JSONResponse
from vpi_physics.constraint_spec import _build_isolated_target_binding
from vpi_physics.plugin import PhysicsDomainPlugin


@pytest.mark.unit
@pytest.mark.asyncio
async def test_issue_48_tree_endpoint_redacts_safety_blocked_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/sessions/{id}/tree must return 403 when session.safety_blocked is True."""
    session = DeliberationSession(
        problem="Test safety-blocked tree redaction",
        domain_plugin=PhysicsDomainPlugin(),
    )
    session.safety_blocked = True
    session.safety_block_rule_id = "REDLINE-001"
    session.safety_block_reason = "Blocked by safety policy gate"

    async def _fake_restore(
        session_id: str,
        principal: Principal | None = None,
        *,
        fresh: bool = False,
    ) -> DeliberationSession:
        del session_id, principal, fresh
        return session

    monkeypatch.setattr(core_app, "_get_or_restore_session_async", _fake_restore)

    principal = Principal(user_id=session.owner_id, role="chair")
    resp = await core_app.get_mcts_tree(session.session_id, principal)
    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 403
    assert b"proposal_snapshot" not in resp.body
    assert b"REDLINE-001" in resp.body


@pytest.mark.unit
def test_issue_49_delimited_block_fields_extract_bridge_cadabra_and_lean4() -> None:
    """BRIDGE/PROPOSAL/REPAIR block field lists must preserve suggested_ansatz_latex, cadabra, and lean4."""
    bridge_raw = (
        '{"bridge_idea": "Combine symmetries"}\n'
        "<<<BLOCK:suggested_ansatz_latex>>>\n"
        r"\mathcal{L} = -\frac{1}{4} F_{\mu\nu} F^{\mu\nu}" "\n"
        "<<<END_BLOCK:suggested_ansatz_latex>>>"
    )
    bridge_parsed, _ = parse_delimited_response(bridge_raw, BRIDGE_BLOCK_FIELDS)
    assert bridge_parsed["suggested_ansatz_latex"] == r"\mathcal{L} = -\frac{1}{4} F_{\mu\nu} F^{\mu\nu}"

    proposal_raw = (
        '{"title": "Gauge Action"}\n'
        "<<<BLOCK:cadabra_code>>>\n"
        "ex := A_{m} B^{m};\n"
        "<<<END_BLOCK:cadabra_code>>>\n"
        "<<<BLOCK:lean4_code>>>\n"
        "theorem trivial_ok : 1 + 1 = 2 := rfl\n"
        "<<<END_BLOCK:lean4_code>>>"
    )
    prop_parsed, _ = parse_delimited_response(proposal_raw, PROPOSAL_BLOCK_FIELDS)
    assert "A_{m} B^{m}" in prop_parsed["cadabra_code"]
    assert "theorem trivial_ok" in prop_parsed["lean4_code"]

    repair_raw = (
        '{"explanation": "Fixed tensor index"}\n'
        "<<<BLOCK:patched_cadabra_code>>>\n"
        "ex := A_{a} B^{a};\n"
        "<<<END_BLOCK:patched_cadabra_code>>>\n"
        "<<<BLOCK:patched_lean4_code>>>\n"
        "theorem fixed_ok : True := trivial\n"
        "<<<END_BLOCK:patched_lean4_code>>>"
    )
    rep_parsed, _ = parse_delimited_response(repair_raw, REPAIR_BLOCK_FIELDS)
    assert "A_{a} B^{a}" in rep_parsed["patched_cadabra_code"]
    assert "theorem fixed_ok" in rep_parsed["patched_lean4_code"]

    session = DeliberationSession(
        problem="Test plugin block fields",
        domain_plugin=PhysicsDomainPlugin(),
    )
    assert "suggested_ansatz_latex" in session._block_fields("bridge", BRIDGE_BLOCK_FIELDS)
    assert "cadabra_code" in session._block_fields("proposal", PROPOSAL_BLOCK_FIELDS)
    assert "patched_lean4_code" in session._block_fields("repair", REPAIR_BLOCK_FIELDS)


@pytest.mark.unit
def test_issue_50_isolated_target_binding_handles_piecewise_exprcondpair() -> None:
    """_build_isolated_target_binding must import ExprCondPair from sympy.functions.elementary.piecewise."""
    x = sp.Symbol("x", real=True)
    expr = sp.Piecewise((x**2, x > 0), (-x, True))
    binding = _build_isolated_target_binding("srepr", sp.srepr(expr), "RESULT_EXPR")

    assert "from sympy.functions.elementary.piecewise import ExprCondPair" in binding
    for line in binding.splitlines():
        if line.startswith("from sympy import "):
            assert "ExprCondPair" not in line

    ns: dict[str, Any] = {}
    exec(binding, ns)  # nosec B102 - executing trusted srepr binding generated in unit test
    assert ns["RESULT_EXPR"] == expr


@pytest.mark.unit
@pytest.mark.asyncio
async def test_issue_51_scratchpad_compute_action_exit_returns_fallback_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exiting _call_agent_with_scratchpad on a compute action must set fallback_reason and empty data."""
    session = DeliberationSession(
        problem="Test scratchpad compute-action exit",
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-live"),
        max_scratchpad_turns=1,
        budget_per_agent=6,
        domain_plugin=PhysicsDomainPlugin(),
    )
    agent_id = next(iter(session.agents))
    rec = BudgetRecord(
        agent_id=agent_id,
        call_number=1,
        max_calls=6,
        remaining_calls=5,
        generation=1,
        phase="phase_1",
        purpose="test",
        provider="openai",
        model="gpt-4o",
    )

    compute_res = LLMCallResult(
        data={"action": "compute", "code": "print(1 + 1)", "note": "checking"},
        record=rec,
        fallback_reason=None,
    )

    # Case 1: max_scratchpad_turns reached while still emitting a compute action
    monkeypatch.setattr(session.llm, "call_agent_json_ex", AsyncMock(return_value=compute_res))
    from agentic_science_core.orchestrator import session as session_mod

    fake_chk = type("Chk", (), {"status": "VERIFIED", "stdout": "2", "stderr": "", "duration_ms": 1.0})()
    monkeypatch.setattr(session_mod, "run_compute_step_async", AsyncMock(return_value=fake_chk))

    out_limit = await session._call_agent_with_scratchpad(
        agent_id=agent_id,
        agent_role_prompt="Role",
        phase="phase_1",
        generation=1,
        purpose="Test limit",
        user_prompt="Derive",
        fallback_payload={"title": "fallback"},
    )
    assert out_limit.fallback_reason == "scratchpad_ended_without_final_payload"
    assert out_limit.data == {}

    # Case 2: budget exhausted on turn 0 while emitting a compute action
    monkeypatch.setattr(session.budget, "can_spend", lambda *_a, **_kw: False)
    out_budget = await session._call_agent_with_scratchpad(
        agent_id=agent_id,
        agent_role_prompt="Role",
        phase="phase_1",
        generation=1,
        purpose="Test budget",
        user_prompt="Derive",
        fallback_payload={"title": "fallback"},
    )
    assert out_budget.fallback_reason == "scratchpad_ended_without_final_payload"
    assert out_budget.data == {}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_issue_52_distributed_rehydration_preserves_in_memory_client_api_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In distributed mode, rehydrating a manual session must preserve non-persisted client API keys."""
    store = PersistenceStore(f"sqlite:///{tmp_path / 'dist_keys.db'}")
    plugin = PhysicsDomainPlugin()
    plugin.seed_defaults(store)

    session = DeliberationSession(
        problem="Test distributed client key preservation",
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-client-secret"),
        store=store,
        domain_plugin=plugin,
    )
    await session._flush_persistence()

    # Verify the DB never persisted the client API key
    raw_restored = DeliberationSession.restore_from_store(
        session_id=session.session_id,
        store=store,
        domain_plugin=plugin,
    )
    assert raw_restored is not None
    assert raw_restored.llm_config.api_key == ""

    fake_pubsub = type("FakePubSub", (), {"publish_sync": lambda self, *_a, **_kw: None})()
    monkeypatch.setattr(core_app, "STORE", store)
    monkeypatch.setattr(core_app, "ACTIVE_DOMAIN_PLUGIN", plugin)
    monkeypatch.setattr(core_app, "EVENT_PUBSUB", fake_pubsub)
    monkeypatch.setattr(core_app, "SESSIONS", core_app.OrderedDict({session.session_id: session}))
    monkeypatch.setattr(core_app, "_HYDRATION_LOCKS", {})
    monkeypatch.setattr(core_app, "_has_active_run_task", lambda _sid: False)

    principal = Principal(user_id=session.owner_id, role="chair")
    rehydrated = await core_app._get_or_restore_session_async(session.session_id, principal)
    assert rehydrated.llm_config.api_key == "sk-client-secret"
    assert rehydrated.llm.default_config.api_key == "sk-client-secret"
    for cfg in rehydrated.llm.agent_configs.values():
        assert cfg.api_key == "sk-client-secret"

    # Once COMPLETED, keys must NOT be carried over on rehydration
    rehydrated.phase = PhaseId.COMPLETED
    await rehydrated._flush_persistence()
    completed = await core_app._get_or_restore_session_async(session.session_id, principal)
    assert completed.phase == PhaseId.COMPLETED
    assert completed.llm_config.api_key == ""
