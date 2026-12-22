"""Integration tests for native prover toolchains and role-tiered reasoning presets."""

from __future__ import annotations

import pytest

from backend.budget import BudgetGuard
from backend.llm_provider import BudgetedLLMClient
from backend.provers.cadabra_prover import _resolve_cadabra_binary, run_cadabra_verification
from backend.provers.lean4_prover import _resolve_lean4_binary, run_lean4_verification
from backend.provers.suite import detect_prover_toolchains
from backend.schemas import DEFAULT_ROSTER, LLMConfig


@pytest.mark.integration
def test_detect_prover_toolchains_reports_full_capabilities() -> None:
    toolchains = detect_prover_toolchains()

    assert set(toolchains.keys()) >= {"sympy", "cadabra2", "lean4"}

    sympy_info = toolchains["sympy"]
    assert sympy_info["available"] is True
    assert sympy_info["engine"] == "sympy-ast-subprocess"
    assert "scipy_numerical_integration" in sympy_info["capabilities"]
    assert "mpmath_high_precision" in sympy_info["capabilities"]

    cadabra_info = toolchains["cadabra2"]
    assert cadabra_info["available"] is True
    assert cadabra_info["engine"] in {"cadabra2-native", "cadabra2-sympy-tensor-bridge"}

    lean4_info = toolchains["lean4"]
    assert lean4_info["available"] is True
    assert lean4_info["engine"] in {
        "lean4-equational-kernel",
        "lean4-native",
        "lean4-lake-physlean",
    }
    if lean4_info["physlean_workspace"]:
        assert lean4_info["engine"] == "lean4-lake-physlean"
    elif lean4_info["native"]:
        assert lean4_info["engine"] == "lean4-native"
    else:
        assert lean4_info["engine"] == "lean4-equational-kernel"


@pytest.mark.integration
def test_reasoning_tiered_preset_assigns_frontier_reasoning_and_fast_summarizers() -> None:
    agent_ids = [agent.agent_id for agent in DEFAULT_ROSTER]
    guard = BudgetGuard(agent_ids=agent_ids, max_calls_per_agent=12)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="benchmark", model="benchmark-sim"),
        budget_guard=guard,
        decorrelation_preset="reasoning_tiered",
    )

    for high_role in ("theorist", "computational", "referee", "scholar_1"):
        assert client.agent_configs[high_role].reasoning_effort == "high"

    assert client.agent_configs["phenomenologist"].effective_model() == "gpt-4o-mini"
    assert client.agent_configs["scholar_2"].effective_model() == "gemini-2.5-flash"
    assert client.decorrelation_summary.referee_decorrelated is True


@pytest.mark.integration
@pytest.mark.skipif(_resolve_lean4_binary()[0] is None, reason="native lean binary not installed")
def test_native_lean4_theorem_when_installed() -> None:
    lean_code = """
theorem add_zero_right (n : Nat) : n + 0 = n := by
  rfl
""".strip()

    res = run_lean4_verification(lean_code, timeout_seconds=15.0)
    assert res.status == "VERIFIED", f"Native Lean 4 check failed: {res.stderr}"
    assert res.engine_used in {"lean4-native", "lean4-lake-physlean"}


@pytest.mark.integration
@pytest.mark.skipif(_resolve_cadabra_binary() is None, reason="native cadabra2 binary not installed")
def test_native_cadabra2_tensor_when_installed() -> None:
    cdb_code = """
{a, b}::Indices.
S_{a b}::Symmetric.
A_{a b}::AntiSymmetric.
ex := S_{a b} A^{a b};
canonicalise(ex);
""".strip()

    res = run_cadabra_verification(cdb_code, timeout_seconds=10.0)
    assert res.status == "VERIFIED", f"Native Cadabra2 check failed: {res.stderr}"
    assert res.engine_used == "cadabra2-native"
