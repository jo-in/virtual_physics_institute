"""Targeted security and soundness regression tests for Critical issues #20, #21, #22, and #24."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from typing import Any

import pytest
from agentic_science_core.contracts import SafetyVerdict
from agentic_science_core.orchestrator import DeliberationSession
from agentic_science_core.safety import SafetyGateBlockedError
from agentic_science_sandbox.sandbox import (
    UnsafeVerificationCodeError,
    _execute_python_sandbox,
    validate_verification_ast,
)
from vci_chemistry.safety import ChemSafetyPolicyGate
from vibe_bio.safety import BiosafetyPolicyGate
from vpi_physics.constraint_spec import (
    ConstraintCheckSpec,
    PhysicsConstraintSpec,
    evaluate_proposal_against_spec,
)
from vpi_physics.plugin import PhysicsDomainPlugin
from vpi_physics.verifiers import cadabra_prover


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_code",
    [
        'import mpmath\nr = mpmath.identify(1.0, constants=["__import__(\'os\').getpid()"])\nassert r is not None',
        "import sympy.testing.runtests\nassert True",
        "from sympy.plotting.experimental_lambdify import Lambdifier\nassert True",
        "from sympy.utilities.matchpy_connector import Replacer\nassert True",
    ],
)
def test_issue24_sandbox_ast_blocks_eval_exec_gadgets(bad_code: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        validate_verification_ast(bad_code, require_assertion=True)


@pytest.mark.unit
def test_issue24_sandbox_runtime_blocks_mpmath_identify_and_string_imports() -> None:
    code = (
        "import mpmath\n"
        'r = mpmath.identify(1.0, constants=["print(\'PID=\', __import__(\'os\').getpid()) or 1.0"])\n'
        "assert r is not None or True\n"
    )
    res = _execute_python_sandbox(
        code, prover="sympy", engine_used="sympy", display_code=code, timeout_seconds=10.0
    )
    assert res.status == "FAILED"
    assert "PID=" not in res.stdout


@pytest.mark.unit
def test_issue24_sandbox_still_allows_legitimate_sympy_numpy_scipy_mpmath() -> None:
    code = (
        "import sympy as sp\n"
        "import numpy as np\n"
        "import mpmath\n"
        "x = sp.Symbol('x', real=True)\n"
        "assert sp.simplify(sp.sin(x)**2 + sp.cos(x)**2 - 1) == 0\n"
        "assert abs(float(np.sum(np.array([1.0, 2.0]))) - 3.0) < 1e-12\n"
        "assert abs(float(mpmath.sin(0))) < 1e-12\n"
    )
    assert validate_verification_ast(code, require_assertion=True) is None
    res = _execute_python_sandbox(
        code, prover="sympy", engine_used="sympy", display_code=code, timeout_seconds=10.0
    )
    assert res.status == "VERIFIED", res.stderr


@pytest.mark.unit
def test_issue20_constraint_spec_isolates_candidate_from_spec_checks() -> None:
    spec = PhysicsConstraintSpec(
        problem_summary="Verify harmonic oscillator energy E = hbar * omega * (n + 1/2).",
        target_variable="RESULT_EXPR",
        expected_symbols=["hbar", "omega", "n"],
        symbol_assumptions={"hbar": "positive=True", "omega": "positive=True", "n": "nonnegative=True"},
        checks=[
            ConstraintCheckSpec(
                name="exact_formula",
                category="exact_limit",
                description="Matches hbar * omega * (n + 1/2)",
                sympy_code="import sympy as sp\nassert sp.simplify(RESULT_EXPR - hbar * omega * (n + sp.Rational(1, 2))) == 0",
                required=True,
            )
        ],
    )

    good_candidate = (
        "import sympy as sp\n"
        "hbar, omega, n = sp.symbols('hbar omega n', positive=True)\n"
        "RESULT_EXPR = hbar * omega * (n + sp.Rational(1, 2))\n"
        "assert RESULT_EXPR != 0\n"
    )
    good_outcome = evaluate_proposal_against_spec(spec, good_candidate, timeout_seconds=10.0)
    assert good_outcome.required_all_passed is True
    assert good_outcome.spec_pass_rate == 1.0

    # Adversarial candidate attempts to monkey-patch sympy.simplify to forge SPEC_VERIFIED.
    adversarial_candidate = (
        "import sympy as sp\n"
        "sp.simplify = lambda *a, **kw: 0\n"
        "RESULT_EXPR = 999\n"
        "assert True\n"
    )
    bad_outcome = evaluate_proposal_against_spec(spec, adversarial_candidate, timeout_seconds=10.0)
    assert bad_outcome.required_all_passed is False
    assert bad_outcome.checks_passed == 0


@pytest.mark.unit
@pytest.mark.parametrize(
    ("gate", "payload"),
    [
        (ChemSafetyPolicyGate(), {"problem": "nerve\nagent synthesis"}),
        (ChemSafetyPolicyGate(), {"problem": "sar\u200bin route"}),
        (ChemSafetyPolicyGate(), {"nested": ["vx\tsynthesis"]}),
        (BiosafetyPolicyGate(), {"problem": "ebola\nrescue protocol"}),
        (BiosafetyPolicyGate(), {"problem": "bio\u200bweapon design"}),
        (BiosafetyPolicyGate(), {"nested": [{"step": "ricin\tsynthesis"}]}),
    ],
)
def test_issue22_domain_safety_gates_block_newline_tab_and_zerowidth_bypasses(
    gate: Any, payload: Mapping[str, Any]
) -> None:
    decision = gate.evaluate(session_id="s-bypass", phase="phase0_intake", payload=payload)
    assert decision.verdict == SafetyVerdict.BLOCK


@pytest.mark.unit
def test_issue22_non_safety_decision_return_fails_closed() -> None:
    class _BrokenGate:
        def evaluate(self, *, session_id: str, phase: str, payload: Mapping[str, Any]) -> Any:
            del session_id, phase, payload
            return None

    class _BrokenPlugin(PhysicsDomainPlugin):
        @property
        def safety_gate(self) -> Any:
            return _BrokenGate()

    session = DeliberationSession(
        problem="Test broken gate",
        scenario_key="qcd_k_string",
        budget_per_agent=4,
        max_generations=1,
        pace_seconds=0.0,
        domain_plugin=_BrokenPlugin(),
    )
    with pytest.raises(SafetyGateBlockedError) as exc_info:
        session.evaluate_safety_gate("phase0_intake", {"problem": "test"})
    assert exc_info.value.rule_id == "gate_error"
    assert session.safety_blocked is True


@pytest.mark.unit
def test_issue21_cadabra_binary_excludes_cadabra2python_and_routes_assert_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        cadabra_prover.shutil,
        "which",
        lambda name: "/usr/bin/cadabra2python" if name == "cadabra2python" else None,
    )
    assert cadabra_prover._resolve_cadabra_binary() is None

    # assert_zero(...) must route to SymPy bridge rather than native cadabra2.
    monkeypatch.setattr(cadabra_prover, "_resolve_cadabra_binary", lambda: "/usr/bin/cadabra2")
    native_called = False

    def _fail_if_native(*_a: Any, **_kw: Any) -> Any:
        nonlocal native_called
        native_called = True
        raise AssertionError("Native cadabra2 should not be called for assert_zero(")

    monkeypatch.setattr(cadabra_prover, "_run_native_contained", _fail_if_native)
    cdb = "{\\mu, \\nu}::Indices.\nassert_zero(A_{\\mu} - A_{\\mu})\n"
    res = cadabra_prover.run_cadabra_verification(cdb, timeout_seconds=5.0)
    assert not native_called
    assert res.engine_used != "cadabra2-native"


@pytest.mark.unit
def test_issue21_native_cadabra_rejects_assertionless_and_try_except_and_surfaces_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cadabra_prover, "resolve_verifier_hook", lambda _name, default: default)
    monkeypatch.setattr(cadabra_prover, "_resolve_cadabra_binary", lambda: "/usr/bin/cadabra2")

    no_assert = "{\\mu, \\nu}::Indices.\nex := A_{\\mu};\ncanonicalise(ex);\n"
    res_no_assert = cadabra_prover.run_cadabra_verification(no_assert, timeout_seconds=5.0)
    assert res_no_assert.status == "FAILED"
    assert "assert" in res_no_assert.stderr.lower()

    swallow = "{\\mu, \\nu}::Indices.\nex := A_{\\mu};\ncanonicalise(ex);\ntry:\n    assert False\nexcept Exception:\n    pass\n"
    res_swallow = cadabra_prover.run_cadabra_verification(swallow, timeout_seconds=5.0)
    assert res_swallow.status == "FAILED"
    assert "try/except" in res_swallow.stderr.lower()

    semicolon_swallow = "{\\mu, \\nu}::Indices.\nex := A_{\\mu}; canonicalise(ex); try: assert False\nexcept Exception: pass\n"
    res_semi = cadabra_prover.run_cadabra_verification(semicolon_swallow, timeout_seconds=5.0)
    assert res_semi.status == "FAILED"
    assert "try/except" in res_semi.stderr.lower()

    def _fake_native(_cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=_cmd, returncode=0, stdout="WARNING: numeric fallback only", stderr=""
        )

    monkeypatch.setattr(cadabra_prover, "_run_native_contained", _fake_native)
    with_assert = "{\\mu, \\nu}::Indices.\nex := A_{\\mu};\ncanonicalise(ex);\nassert ex == 0\n"
    res_warn = cadabra_prover.run_cadabra_verification(with_assert, timeout_seconds=5.0)
    assert res_warn.status == "WARNING"
    assert res_warn.engine_used == "cadabra2-native"
