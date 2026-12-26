"""Unit tests for Wave 3 P1 fixes (P1-34 and P1-35)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from backend.budget import BudgetGuard
from backend.evals.baseline import run_single_model_baseline
from backend.evals.cases import get_eval_case, list_eval_cases
from backend.evals.grader import (
    grade_submission,
    grade_submission_async,
    has_result_expr_assignment,
    strip_assertions,
)
from backend.evals.runner import list_eval_arms, run_vpi_arm
from backend.evals.schemas import (
    ArmSummary,
    EvalArm,
    EvalCase,
    EvalCriterion,
    EvalReport,
    EvalRunResult,
    EvalSubmission,
)
from backend.provers import cadabra_prover, lean4_prover, remote_client, sandbox
from backend.schemas import LLMConfig, ProverCheckResult, VerificationArtifact
from benchmarks import ablation_harness
from sandbox_service import server as sandbox_server

# ---------------------------------------------------------------------------
# P1-34: Sandbox AST, runtime assert counter, env/bwrap, Lean, Cadabra, remote, server
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_34_timeout_env_rejects_nan_and_inf(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_SYMPY_TIMEOUT_SECONDS", "nan")
    assert sandbox.get_sympy_timeout_seconds() == sandbox.DEFAULT_SYMPY_TIMEOUT_SECONDS
    monkeypatch.setenv("VPI_SYMPY_TIMEOUT_SECONDS", "inf")
    assert sandbox.get_sympy_timeout_seconds() == sandbox.DEFAULT_SYMPY_TIMEOUT_SECONDS


@pytest.mark.unit
def test_p1_34_ast_assertion_swallowing_and_dunder_defs_blocked() -> None:
    # Aliased exception handler bypass blocked
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        sandbox.validate_verification_ast(
            "E = ValueError\ntry:\n    assert 1 == 2\nexcept E:\n    pass\n",
            require_assertion=True,
        )
    # Rebinding allowed exception name blocked
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        sandbox.validate_verification_ast(
            "ValueError = Exception\nassert 2 + 2 == 4\n",
            require_assertion=True,
        )
    # Context-manager __exit__ assertion swallowing blocked
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        sandbox.validate_verification_ast(
            "class S:\n    def __exit__(self, *a):\n        return True\nassert 2 + 2 == 4\n",
            require_assertion=True,
        )
    # Assertion hidden only inside `except ValueError:` does not count as reachable
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        sandbox.validate_verification_ast(
            "x = 1\ntry:\n    y = x + 1\nexcept ValueError:\n    assert y == 999\n",
            require_assertion=True,
        )


@pytest.mark.unit
def test_p1_34_runtime_assert_counter_rejects_unexecuted_assert() -> None:
    # Pure-Python script (no sympy import) whose assert is guarded by a runtime-false condition.
    code = "flag = (2 + 2 == 5)\nif flag:\n    assert flag is True\n"
    res = sandbox._execute_python_sandbox(
        code=code,
        prover="sympy",
        engine_used="sympy-ast-subprocess",
        display_code=code,
        timeout_seconds=5.0,
        require_assertion=True,
    )
    assert res.status == "FAILED"
    assert "0 assertions" in res.stderr


@pytest.mark.unit
def test_p1_34_uppercase_http_rejected_in_prod_and_blas_env_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_ENV", "production")
    monkeypatch.setenv("VPI_VERIFIER_MODE", "remote")
    monkeypatch.setenv("VPI_VERIFIER_URL", "HTTP://vpi-sandbox:8091")
    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", "tok-12345678")
    monkeypatch.delenv("VPI_ALLOW_INSECURE_VERIFIER_URL", raising=False)
    with pytest.raises(RuntimeError, match="https://"):
        sandbox.validate_verifier_settings()

    cmd = sandbox._build_container_command("docker", "vpi-verifier:latest", "/tmp/work", ["python3"])
    assert "OPENBLAS_MAIN_FREE=1" in cmd
    assert "VECLIB_MAXIMUM_THREADS=1" in cmd

    nenv = sandbox._native_env("/usr/bin/lean")
    assert nenv["OPENBLAS_MAIN_FREE"] == "1"
    assert nenv["VECLIB_MAXIMUM_THREADS"] == "1"


@pytest.mark.unit
def test_p1_34_bounded_subprocess_caps_combined_stdout_stderr() -> None:
    # Emit 600 bytes to stdout and 600 bytes to stderr -> combined 1200 > 1000 cap
    script = "import sys; sys.stdout.write('a' * 600); sys.stderr.write('b' * 600)"
    with pytest.raises(sandbox.SandboxOutputLimitError):
        sandbox._run_bounded_subprocess(
            [sys.executable, "-c", script],
            timeout_seconds=5.0,
            max_output_bytes=1000,
        )


@pytest.mark.unit
def test_p1_34_lean_and_cadabra_hardening(monkeypatch: pytest.MonkeyPatch) -> None:
    # Lean expression transpiler rejects statement injection via ast.parse(..., mode="eval")
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        lean4_prover._lean_expr_to_sympy("x; import os")

    # Lean equational fallback downgrades VERIFIED -> WARNING
    monkeypatch.setattr(lean4_prover, "get_verifier_mode", lambda: "subprocess")
    monkeypatch.setattr(lean4_prover, "_resolve_lean4_binary", lambda: (None, None))
    monkeypatch.setattr(
        lean4_prover,
        "_execute_python_sandbox",
        lambda **kwargs: ProverCheckResult(
            prover="lean4",
            engine_used="lean4-equational-kernel",
            code=kwargs["display_code"],
            status="VERIFIED",
            stdout="ok",
            stderr="",
            duration_ms=1.0,
        ),
    )
    lean_res = lean4_prover.run_lean4_verification("theorem t (x : ℝ) : x + 0 = x := by ring")
    assert lean_res.status == "WARNING"
    assert lean_res.engine_used == "lean4-equational-kernel"

    # Both Lean and Cadabra catch RuntimeError from get_verifier_mode()
    def _boom() -> str:
        raise RuntimeError("subprocess disallowed in production")

    monkeypatch.setattr(lean4_prover, "get_verifier_mode", _boom)
    assert lean4_prover.run_lean4_verification("theorem t (x : ℝ) : x = x := by rfl").status == "FAILED"

    monkeypatch.setattr(cadabra_prover, "get_verifier_mode", _boom)
    assert cadabra_prover.run_cadabra_verification("fierz_chiral_check(-1);").status == "FAILED"

    # Cadabra rejects string-smuggled directives and missing Fierz arguments
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        cadabra_prover.validate_cadabra_code('x := "assert_zero(x)"')
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        cadabra_prover._transpile_cadabra_to_python("fierz_chiral_check();")
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        cadabra_prover._transpile_cadabra_to_python("fierz_lr_check();")


@pytest.mark.unit
def test_p1_34_remote_client_handles_get_client_error(monkeypatch: pytest.MonkeyPatch) -> None:
    remote_client.close_remote_sandbox_client()
    monkeypatch.setenv("VPI_VERIFIER_URL", "https://sandbox.internal:8091")
    monkeypatch.setattr(
        remote_client, "_get_client", lambda: (_ for _ in ()).throw(RuntimeError("bad mTLS"))
    )
    assert remote_client.check_remote_sandbox_health() is False
    tcs = remote_client.fetch_remote_toolchains(ttl_seconds=0.0)
    assert tcs["sympy"]["available"] is False
    res = remote_client.run_remote_verification("sympy", "assert 1 == 1")
    assert res.status == "UNAVAILABLE"
    assert "Client initialization error" in res.stderr


@pytest.mark.unit
def test_p1_34_sandbox_service_token_file_fail_fast_timeout_and_exclude_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VPI_VERIFIER_MODE", raising=False)
    monkeypatch.setattr(
        sandbox_server, "_MAX_REQUESTS_THRESHOLD", sandbox_server._MAX_REQUESTS_THRESHOLD
    )
    monkeypatch.setattr(sandbox_server, "_AUTH_TOKEN", sandbox_server._AUTH_TOKEN)
    try:
        # Missing token file fails fast
        monkeypatch.delenv("VPI_SANDBOX_AUTH_TOKEN", raising=False)
        monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN_FILE", str(tmp_path / "missing_token"))
        with pytest.raises(RuntimeError, match="does not exist"):
            sandbox_server._init_security_and_auth()

        # Empty token file fails fast
        empty_tok = tmp_path / "empty_token"
        empty_tok.write_text("   \n", encoding="utf-8")
        monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN_FILE", str(empty_tok))
        with pytest.raises(RuntimeError, match="is empty"):
            sandbox_server._init_security_and_auth()
    finally:
        sandbox.mark_sandbox_server_process(False)

    # VerifyRequestBody accepts 180s timeout
    req = sandbox_server.VerifyRequestBody(prover="sympy", code="assert 1 == 1", timeout_seconds=180.0)
    assert req.timeout_seconds == 180.0

    # /v1/verify omits "code" from JSON response
    from sandbox_service.registry import SandboxVerifierRegistry

    monkeypatch.setattr(sandbox_server, "_AUTH_TOKEN", None)
    monkeypatch.setattr(sandbox_server, "_DRAINING", False)
    reg = SandboxVerifierRegistry()
    reg.register_verifier(
        "sympy",
        lambda code, *, timeout_seconds, require_assertion=False: ProverCheckResult(
            prover="sympy",
            engine_used="sympy-ast-subprocess",
            code=code,
            status="VERIFIED",
            stdout="ok",
            stderr="",
            duration_ms=1.0,
        ),
        lambda: {"available": True},
    )
    client = TestClient(sandbox_server.create_app(registry=reg))
    resp = client.post("/v1/verify", json={"prover": "sympy", "code": "assert 1 == 1"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "VERIFIED"
    assert "code" not in body


# ---------------------------------------------------------------------------
# P1-35: BudgetGuard NaN/inf, ablation harness, grader, baseline, runner
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_35_budget_guard_rejects_nan_and_inf() -> None:
    with pytest.raises(ValueError, match="finite positive"):
        BudgetGuard(agent_ids=["a"], max_calls_per_agent=4, max_usd_budget=float("nan"))
    with pytest.raises(ValueError, match="finite positive"):
        BudgetGuard(agent_ids=["a"], max_calls_per_agent=4, max_usd_budget=float("inf"))


@pytest.mark.unit
def test_p1_35_ablation_harness_validation_dedup_and_aborted_table() -> None:
    assert ablation_harness.main(["--provider", "benchmark", "--max-usd-total", "nan"]) == 2
    assert ablation_harness.main(["--provider", "benchmark", "--max-usd-total", "inf"]) == 2
    assert ablation_harness.main(["--provider", "benchmark", "--max-usd-per-run", "nan"]) == 2
    assert ablation_harness.main(["--provider", "benchmark", "--timeout-seconds", "inf"]) == 2

    assert ablation_harness._split_csv("a, b, a, c, b") == ["a", "b", "c"]
    assert [a.name for a in list_eval_arms(["vpi_standard", "vpi_standard"])] == ["vpi_standard"]
    assert len(list_eval_cases(["casimir_plates_3d", "casimir_plates_3d"])) == 1

    report = EvalReport(
        is_live_run=True,
        provider="openai",
        model="gpt-4o",
        allow_arxiv=False,
        case_ids=["c1", "c2"],
        arm_names=["vpi_standard"],
        arm_summaries=[
            ArmSummary(
                arm_name="vpi_standard",
                mode="vpi",
                search_mode="standard",
                decorrelation_preset="uniform",
                cases_total=2,
                cases_completed=1,
                cases_failed=1,
                ground_truth_pass_count=1,
                ground_truth_pass_rate=0.5,
                symbolic_oracle_pass_rate=0.5,
                internal_verified_count=1,
                internal_verified_rate=0.5,
                false_positive_count=0,
                false_positive_rate=0.0,
                unverified_oracle_gap=0.0,
                mean_criteria_score=0.5,
                total_fallbacks=0,
                mean_calls=5.0,
                total_tokens=100,
                total_cost_usd=0.5,
                mean_cost_usd=0.25,
                mean_duration_seconds=1.0,
            )
        ],
        runs=[
            EvalRunResult(
                case_id="c1",
                arm_name="vpi_standard",
                mode="vpi",
                search_mode="standard",
                decorrelation_preset="uniform",
                provider="openai",
                model="gpt-4o",
                is_live_run=True,
                status="COMPLETED",
                ground_truth_passed=True,
                symbolic_oracle_status="PASSED",
            ),
            EvalRunResult(
                case_id="c2",
                arm_name="vpi_standard",
                mode="vpi",
                search_mode="standard",
                decorrelation_preset="uniform",
                provider="openai",
                model="gpt-4o",
                is_live_run=True,
                status="FAILED",
                error="Aborted: cumulative sweep USD ceiling ($0.50) reached.",
                symbolic_oracle_status="SKIPPED",
            ),
        ],
    )
    table = ablation_harness.render_value_add_table(report)
    assert "| Aborted |" in table
    assert "| 1 |" in table


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_35_ablation_dynamic_budget_reallocation(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_caps: list[float | None] = []
    cases = [get_eval_case("casimir_plates_3d"), get_eval_case("hawking_temperature_schwarzschild")]
    arms = list_eval_arms(["baseline_single"])

    async def _fake_baseline(*, case: EvalCase, arm: EvalArm, max_usd_budget: float | None = None, **_kw: Any) -> EvalRunResult:
        seen_caps.append(max_usd_budget)
        return EvalRunResult(
            case_id=case.case_id,
            arm_name=arm.name,
            mode=arm.mode,
            search_mode="single_model",
            decorrelation_preset="uniform",
            provider="openai",
            model="gpt-4o",
            is_live_run=True,
            status="COMPLETED",
            estimated_cost_usd=0.2,
        )

    monkeypatch.setattr(ablation_harness, "run_single_model_baseline", _fake_baseline)
    await ablation_harness.run_budgeted_ablation(
        cases=cases,
        arms=arms,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        max_usd_total=2.0,
    )
    # Pair 1 gets 2.0 / 2 = 1.0, spends 0.2; Pair 2 dynamically gets remaining 1.8 / 1 = 1.8!
    assert seen_caps[0] == pytest.approx(1.0)
    assert seen_caps[1] == pytest.approx(1.8)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_35_grader_fixes_and_semaphore(monkeypatch: pytest.MonkeyPatch) -> None:
    # Bare type annotation without value does not bind RESULT_EXPR
    assert has_result_expr_assignment("RESULT_EXPR: int\n") is False
    assert has_result_expr_assignment("RESULT_EXPR: int = 42\n") is True

    # Non-ASCII NFKC identifier rejected before strip_assertions
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        strip_assertions("ｘ = 1\nassert ｘ == 1\n")

    # run_oracle=False passes ground_truth_passed when required criteria pass
    case = EvalCase(
        case_id="test_c",
        title="T",
        domain="D",
        difficulty="foundational",
        problem="P",
        target_quantity="Q",
        expected_symbols=["x"],
        oracle_sympy_code="assert RESULT_EXPR == 1",
        criteria=[
            EvalCriterion(name="req", description="has keyword", pattern="photon", required=True)
        ],
    )
    outcome = grade_submission(case, EvalSubmission(title="photon"), run_oracle=False)
    assert outcome.ground_truth_passed is True
    assert outcome.symbolic_oracle_status == "SKIPPED"

    # grade_submission_async acquires get_verification_semaphore when run_oracle=True
    acquired = False

    class _SpySem:
        async def __aenter__(self) -> None:
            nonlocal acquired
            acquired = True

        async def __aexit__(self, *_a: Any) -> None:
            return None

    monkeypatch.setattr("backend.evals.grader.get_verification_semaphore", lambda: _SpySem())
    await grade_submission_async(case, EvalSubmission(title="photon", sympy_code=""), run_oracle=True)
    assert acquired is True


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_35_baseline_max_calls_below_4_and_strength_and_runner_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = get_eval_case("casimir_plates_3d")
    arm = EvalArm(
        name="baseline_small",
        description="small cap",
        mode="baseline",
        baseline_candidates=5,
        baseline_max_calls=2,
        max_repair_retries=0,
    )
    strength_called = 0

    def _spy_strength(verif: VerificationArtifact, ansatz: str = "") -> VerificationArtifact:
        nonlocal strength_called
        strength_called += 1
        return verif

    async def _fake_suite(code: str, *_a: Any, **_kw: Any) -> VerificationArtifact:
        return VerificationArtifact(code=code, status="VERIFIED", trust_level="SELF_VERIFIED")

    async def _fake_grade(*_a: Any, **_kw: Any) -> Any:
        from backend.evals.schemas import GradeOutcome

        return GradeOutcome(ground_truth_passed=True, symbolic_oracle_status="PASSED", criteria_score=1.0)

    monkeypatch.setattr("backend.evals.baseline.apply_verification_strength", _spy_strength)
    monkeypatch.setattr("backend.evals.baseline.run_verification_suite_async", _fake_suite)
    monkeypatch.setattr("backend.evals.baseline.grade_submission_async", _fake_grade)

    res = await run_single_model_baseline(
        case=case,
        arm=arm,
        llm_config=LLMConfig(provider="benchmark"),
    )
    assert res.status == "COMPLETED"
    assert res.total_calls <= 2
    assert strength_called >= 1

    # run_vpi_arm forwards timeout_seconds into DeliberationSession.verification_timeout_seconds
    seen_timeouts: list[float | None] = []
    orig_init = __import__("backend.orchestrator", fromlist=["DeliberationSession"]).DeliberationSession.__init__

    def _spy_init(self: Any, *args: Any, **kwargs: Any) -> None:
        seen_timeouts.append(kwargs.get("verification_timeout_seconds"))
        orig_init(self, *args, **kwargs)

    async def _fake_run_all(self: Any) -> None:
        return None

    monkeypatch.setattr("backend.evals.runner.DeliberationSession.__init__", _spy_init)
    monkeypatch.setattr("backend.evals.runner.DeliberationSession.run_all", _fake_run_all)
    monkeypatch.setattr("backend.evals.runner.grade_submission_async", _fake_grade)

    vpi_arm = list_eval_arms(["vpi_standard"])[0]
    await run_vpi_arm(
        case=case,
        arm=vpi_arm,
        llm_config=LLMConfig(provider="benchmark"),
        timeout_seconds=27.5,
    )
    assert seen_timeouts == [27.5]
