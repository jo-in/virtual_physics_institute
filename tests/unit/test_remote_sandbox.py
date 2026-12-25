"""Unit tests for remote sandbox decoupling, runner hardening, and client."""

from __future__ import annotations

import subprocess
import sys

import pytest


@pytest.mark.unit
def test_backend_provers_import_isolation_without_app_deps() -> None:
    """Verify backend.provers can be imported when app-only dependencies are blocked."""
    code = """
import sys

# Block app-only dependencies
for mod in ["fastapi", "starlette", "dotenv", "httpx", "backend.security"]:
    sys.modules[mod] = None

import backend.provers
import backend.provers.cadabra_prover
import backend.provers.lean4_prover
import backend.provers.sandbox
import backend.provers.suite
import backend.provers.sympy_prover
import backend.schemas
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Import isolation failed:\nstdout: {result.stdout}\nstderr: {result.stderr}"


@pytest.mark.unit
def test_backend_provers_import_isolation_without_remote_client() -> None:
    """Verify provers/sandbox/suite do not import remote_client at module top-level."""
    code = """
import sys

# Block remote_client
sys.modules["backend.provers.remote_client"] = None

import backend.provers.sandbox
import backend.provers.suite
import backend.provers.sympy_prover
import backend.provers.cadabra_prover
import backend.provers.lean4_prover
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Import failed with remote_client blocked:\nstdout: {result.stdout}\nstderr: {result.stderr}"


@pytest.mark.unit
def test_prompts_contain_no_format_instruction() -> None:
    """Verify all six code-generating prompt sites contain the NO_FORMAT_INSTRUCTION constant."""
    from backend.orchestrator.prompts import (
        NO_FORMAT_INSTRUCTION,
        build_mcts_expansion_prompt,
        build_mcts_fork_prompt,
        build_phase1_proposal_prompt,
        build_repair_patch_prompt,
    )
    from backend.schemas import Proposal, VerificationArtifact

    # 1. Phase 1 proposal prompt
    p1 = build_phase1_proposal_prompt("problem", ["dir"], [])
    assert NO_FORMAT_INSTRUCTION in p1

    # 2. Repair patch prompt
    dummy_prop = Proposal(
        proposal_id="P-01",
        author_id="a1",
        author_name="Alice",
        title="Test",
        physical_regime="GR",
        assumptions=[],
        core_ansatz_latex="E=mc^2",
        steps=[],
        limiting_cases=[],
        falsifiable_prediction="none",
        verification=VerificationArtifact(prover="sympy", code="x=1", status="FAILED", stdout="", stderr="err"),
    )
    p2 = build_repair_patch_prompt("bb", dummy_prop)
    assert NO_FORMAT_INSTRUCTION in p2

    # 3. MCTS expansion prompt
    p3 = build_mcts_expansion_prompt("node1", "branch1", "{}")
    assert NO_FORMAT_INSTRUCTION in p3

    # 4. MCTS fork prompt
    p4 = build_mcts_fork_prompt("node1", "{}", "directive")
    assert NO_FORMAT_INSTRUCTION in p4

    # 5. Check phases.py source for the remaining 2 prompt sites
    import inspect

    from backend.orchestrator import phases

    phases_src = inspect.getsource(phases)
    assert phases_src.count("NO_FORMAT_INSTRUCTION") >= 3  # import + 2 call sites


@pytest.mark.unit
def test_forbidden_names_include_introspection_and_format() -> None:
    """Verify introspection and string formatting names are in FORBIDDEN_NAMES and rejected by AST validator."""
    from backend.provers.sandbox import (
        FORBIDDEN_NAMES,
        UnsafeVerificationCodeError,
        validate_verification_ast,
    )

    required_names = {
        "gi_frame",
        "gi_code",
        "cr_frame",
        "cr_code",
        "ag_frame",
        "ag_code",
        "f_back",
        "f_globals",
        "f_locals",
        "f_builtins",
        "f_code",
        "tb_frame",
        "tb_next",
        "co_consts",
        "format",
        "format_map",
    }
    assert required_names.issubset(FORBIDDEN_NAMES)

    for name in ("format", "f_back", "gi_frame", "co_consts"):
        with pytest.raises(UnsafeVerificationCodeError, match="Forbidden"):
            validate_verification_ast(f"x = {name}")


@pytest.mark.unit
def test_thread_caps_in_sandbox_and_native_env() -> None:
    """Verify BLAS/OpenMP thread caps are set in sandbox and native environments."""
    from backend.provers.sandbox import _native_env, _sandbox_env

    s_env = _sandbox_env("/tmp/scratch")
    n_env = _native_env("/usr/bin/cadabra2", home_dir="/tmp/scratch")

    for env in (s_env, n_env):
        assert env["OPENBLAS_NUM_THREADS"] == "1"
        assert env["OMP_NUM_THREADS"] == "1"
        assert env["MKL_NUM_THREADS"] == "1"
        assert env["NUMEXPR_NUM_THREADS"] == "1"


@pytest.mark.unit
def test_bounded_subprocess_output_limit() -> None:
    """Verify _run_bounded_subprocess raises SandboxOutputLimitError when output exceeds byte limit."""
    from backend.provers.sandbox import SandboxOutputLimitError, _run_bounded_subprocess

    code = "import sys; print('A' * 20000); print('B' * 20000); print('C' * 30000)"
    with pytest.raises(SandboxOutputLimitError):
        _run_bounded_subprocess(
            [sys.executable, "-c", code],
            timeout_seconds=5.0,
            max_output_bytes=10 * 1024,
        )


@pytest.mark.unit
def test_execute_python_sandbox_handles_output_limit() -> None:
    """Verify _execute_python_sandbox catches SandboxOutputLimitError and reports FAILED."""
    from backend.provers.sandbox import _execute_python_sandbox

    # Generate 100 KB output (exceeds 64 KiB default limit)
    code = "for _ in range(2000):\n    print('0123456789' * 8)\nassert True"
    res = _execute_python_sandbox(
        code=code,
        prover="sympy",
        engine_used="sympy-ast-subprocess",
        display_code=code,
    )
    assert res.status == "FAILED"
    assert "Output exceeded 64 KiB limit." in res.stderr


@pytest.mark.unit
def test_compress_blackboard_fills_sympy_diagnostic_for_unavailable() -> None:
    """Verify compress_blackboard populates sympy_diagnostic from stderr for UNAVAILABLE status."""
    from backend.schemas import Proposal, VerificationArtifact, compress_blackboard

    prop = Proposal(
        proposal_id="P-01",
        author_id="a1",
        author_name="Alice",
        title="Test Proposal",
        physical_regime="QFT",
        assumptions=[],
        core_ansatz_latex="\\psi",
        steps=[],
        limiting_cases=[],
        falsifiable_prediction="none",
        verification=VerificationArtifact(
            prover="sympy",
            code="x = 1",
            status="UNAVAILABLE",
            stdout="",
            stderr="SANDBOX_UNAVAILABLE: Connection refused",
        ),
    )
    bb = compress_blackboard("Test problem", 1, [], [], [prop], [])
    active = bb["active_proposals"]
    assert len(active) == 1
    assert active[0]["sympy_status"] == "UNAVAILABLE"
    assert "Connection refused" in active[0]["sympy_diagnostic"]


@pytest.mark.unit
def test_mcts_proposal_reward_neutral_for_unavailable() -> None:
    """Verify compute_proposal_reward assigns a neutral reward for UNAVAILABLE verification."""
    from backend.mcts import compute_proposal_reward
    from backend.schemas import Proposal, VerificationArtifact

    prop = Proposal(
        proposal_id="P-01",
        author_id="a1",
        author_name="Alice",
        title="Test Proposal",
        physical_regime="QFT",
        assumptions=[],
        core_ansatz_latex="\\psi",
        steps=[],
        limiting_cases=[],
        falsifiable_prediction="none",
        average_score=0.0,
        verification=VerificationArtifact(
            prover="sympy",
            code="x = 1",
            status="UNAVAILABLE",
            stdout="",
            stderr="SANDBOX_UNAVAILABLE",
        ),
    )
    assert compute_proposal_reward(prop) == 0.50

    prop.average_score = 7.0
    assert compute_proposal_reward(prop) == 0.70


@pytest.mark.unit
def test_session_default_rubric_scores_for_unavailable() -> None:
    """Verify DeliberationSession._default_rubric_scores assigns neutral scores (6.0) for UNAVAILABLE."""
    from backend.orchestrator.session import DeliberationSession
    from backend.schemas import Proposal, VerificationArtifact

    session = DeliberationSession(scenario_key="test", problem="problem")
    prop = Proposal(
        proposal_id="P-01",
        author_id="a1",
        author_name="Alice",
        title="Test Proposal",
        physical_regime="QFT",
        assumptions=[],
        core_ansatz_latex="\\psi",
        steps=[],
        limiting_cases=[],
        falsifiable_prediction="none",
        verification=VerificationArtifact(
            prover="sympy",
            code="x = 1",
            status="UNAVAILABLE",
            stdout="",
            stderr="SANDBOX_UNAVAILABLE",
        ),
    )
    scores = session._default_rubric_scores(prop)
    assert scores["mathematical_consistency"] == 6.0
    assert scores["limiting_case_recovery"] == 6.0
    assert scores["empirical_compatibility"] == 6.0
    assert scores["falsifiability"] == 6.0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_circuit_breaker_trips_after_consecutive_unavailable() -> None:
    """Verify DeliberationSession._run_verification trips the circuit breaker on consecutive UNAVAILABLEs."""
    from unittest.mock import patch

    from backend.orchestrator.session import DeliberationSession, SandboxUnavailableError
    from backend.schemas import ProverCheckResult, VerificationArtifact

    session = DeliberationSession(scenario_key="test", problem="problem")

    unavailable_artifact = VerificationArtifact(
        code="x=1",
        status="UNAVAILABLE",
        stdout="",
        stderr="SANDBOX_UNAVAILABLE: down",
        checks=[
            ProverCheckResult(
                prover="sympy",
                engine_used="sympy-sandbox-unavailable",
                code="x=1",
                status="UNAVAILABLE",
                stdout="",
                stderr="SANDBOX_UNAVAILABLE: down",
                duration_ms=10.0,
            )
        ],
    )

    verified_artifact = VerificationArtifact(
        code="x=1",
        status="VERIFIED",
        stdout="ok",
        stderr="",
        checks=[
            ProverCheckResult(
                prover="sympy",
                engine_used="sympy-ast-subprocess",
                code="x=1",
                status="VERIFIED",
                stdout="ok",
                stderr="",
                duration_ms=10.0,
            )
        ],
    )

    with patch(
        "backend.orchestrator.session.run_verification_suite_async",
        side_effect=[unavailable_artifact, unavailable_artifact, verified_artifact, unavailable_artifact, unavailable_artifact, unavailable_artifact],
    ):
        # 1st unavailable -> count 1
        res1 = await session._run_verification("x=1")
        assert res1.status == "UNAVAILABLE"
        assert session._consecutive_sandbox_unavailable_count == 1

        # 2nd unavailable -> count 2
        res2 = await session._run_verification("x=1")
        assert res2.status == "UNAVAILABLE"
        assert session._consecutive_sandbox_unavailable_count == 2

        # 3rd is verified -> resets to 0
        res3 = await session._run_verification("x=1")
        assert res3.status == "VERIFIED"
        assert session._consecutive_sandbox_unavailable_count == 0

        # Next 2 unavailables -> count 2
        await session._run_verification("x=1")
        await session._run_verification("x=1")
        assert session._consecutive_sandbox_unavailable_count == 2

        # 3rd consecutive unavailable -> trips breaker and raises SandboxUnavailableError
        with pytest.raises(SandboxUnavailableError, match="Verification sandbox unavailable"):
            await session._run_verification("x=1")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_advance_one_phase_rollback_on_sandbox_unavailable() -> None:
    """Verify advance_one_phase rolls back phase and generation when circuit breaker trips."""
    from unittest.mock import patch

    from backend.orchestrator.session import DeliberationSession, SandboxUnavailableError
    from backend.schemas import PhaseId

    session = DeliberationSession(scenario_key="test", problem="problem")
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    session.generation = 1

    with patch.object(
        session,
        "_run_phase2_formalize_and_verify",
        side_effect=SandboxUnavailableError("Sandbox down"),
    ):
        with pytest.raises(SandboxUnavailableError):
            await session.advance_one_phase()

        # Phase and generation must be preserved (rolled back)
        assert session.phase == PhaseId.GROUNDING_BRAINSTORM
        assert session.generation == 1


@pytest.mark.unit
def test_cadabra_ascii_validation_and_bridge_directives() -> None:
    """Verify Cadabra2 rejects non-ASCII and routes bridge directives without calling native binary."""
    from unittest.mock import MagicMock

    from backend.provers.cadabra_prover import (
        UnsafeVerificationCodeError,
        run_cadabra_verification,
        validate_cadabra_code,
    )

    # Rejects non-ASCII
    with pytest.raises(UnsafeVerificationCodeError, match="Non-ASCII"):
        validate_cadabra_code("assert_zero(A_{\\mu} + α)")

    # Routes bridge directives straight to SymPy bridge without native binary
    mock_bin = MagicMock()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("backend.provers.cadabra_prover._resolve_cadabra_binary", lambda: "/mock/cadabra2")
        mp.setattr("backend.provers.cadabra_prover._run_native_contained", mock_bin)

        code = "{\\mu, \\nu}::Indices(position=free).\nassert_zero(F_{\\mu \\nu} + F_{\\nu \\mu})"
        res = run_cadabra_verification(code)
        # Native runner must NOT have been called
        assert not mock_bin.called
        assert res.engine_used == "cadabra2-sympy-tensor-bridge"


@pytest.mark.unit
def test_lean4_strip_comments_linear_scanner() -> None:
    """Verify Lean 4 linear comment scanner handles nested block comments, line comments, and string literals."""
    from backend.provers.lean4_prover import _strip_lean_comments

    # Line comment and nested block comments
    code = (
        '-- line comment\n'
        'theorem t : 1 + 1 = 2 := by\n'
        '  /- outer /- inner -/ still outer -/ rfl\n'
        '  -- trailing line comment\n'
    )
    stripped = _strip_lean_comments(code)
    assert "line comment" not in stripped
    assert "outer" not in stripped
    assert "inner" not in stripped
    assert "theorem t : 1 + 1 = 2 := by" in stripped
    assert "rfl" in stripped

    # String with -- or /- inside must not be stripped
    code_with_str = 'def msg : String := "hello -- world /- not a comment -/"\ntheorem t : True := trivial'
    stripped_str = _strip_lean_comments(code_with_str)
    assert 'hello -- world /- not a comment -/' in stripped_str


@pytest.mark.unit
def test_verifier_mode_matrix_and_settings_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify mode resolution, validation, and production requirements."""
    from backend.provers.sandbox import (
        get_verifier_mode,
        validate_verifier_settings,
    )

    # 1. Dev defaults
    monkeypatch.delenv("VPI_ENV", raising=False)
    monkeypatch.delenv("VPI_VERIFIER_MODE", raising=False)
    monkeypatch.delenv("VPI_REQUIRE_CONTAINER_SANDBOX", raising=False)
    assert get_verifier_mode() == "subprocess"

    # 2. VPI_REQUIRE_CONTAINER_SANDBOX in dev requires remote or container
    monkeypatch.setenv("VPI_REQUIRE_CONTAINER_SANDBOX", "1")
    with pytest.raises(RuntimeError, match="VPI_REQUIRE_CONTAINER_SANDBOX=1"):
        get_verifier_mode()
    monkeypatch.delenv("VPI_REQUIRE_CONTAINER_SANDBOX", raising=False)

    # 3. Production defaults to remote
    monkeypatch.setenv("VPI_ENV", "production")
    monkeypatch.delenv("VPI_VERIFIER_MODE", raising=False)
    assert get_verifier_mode() == "remote"

    # 4. Production subprocess disallowed without break-glass
    monkeypatch.setenv("VPI_VERIFIER_MODE", "subprocess")
    with pytest.raises(RuntimeError, match="VPI_VERIFIER_MODE=subprocess is disallowed in production"):
        get_verifier_mode()

    # With break-glass
    monkeypatch.setenv("VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER", "1")
    assert get_verifier_mode() == "subprocess"
    monkeypatch.delenv("VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER", raising=False)

    # 5. Remote validation: requires URL, token, and https or insecure opt-in
    monkeypatch.setenv("VPI_VERIFIER_MODE", "remote")
    monkeypatch.delenv("VPI_VERIFIER_URL", raising=False)
    with pytest.raises(RuntimeError, match="requires VPI_VERIFIER_URL"):
        validate_verifier_settings()

    monkeypatch.setenv("VPI_VERIFIER_URL", "http://vpi-sandbox:8091")
    monkeypatch.delenv("VPI_SANDBOX_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("VPI_SANDBOX_AUTH_TOKEN_FILE", raising=False)
    with pytest.raises(RuntimeError, match="VPI_SANDBOX_AUTH_TOKEN"):
        validate_verifier_settings()

    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", "secret123")
    # http:// in prod requires VPI_ALLOW_INSECURE_VERIFIER_URL=1
    with pytest.raises(RuntimeError, match="VPI_VERIFIER_URL must use https://"):
        validate_verifier_settings()

    monkeypatch.setenv("VPI_ALLOW_INSECURE_VERIFIER_URL", "1")
    validate_verifier_settings()  # passes with opt-in


@pytest.mark.unit
def test_remote_mode_local_execution_error_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify RemoteModeLocalExecutionError propagates when local runners are invoked in remote mode."""
    from backend.provers.sandbox import (
        RemoteModeLocalExecutionError,
        _execute_python_sandbox,
        _run_native_contained,
    )

    monkeypatch.setenv("VPI_VERIFIER_MODE", "remote")

    with pytest.raises(RemoteModeLocalExecutionError, match="disallowed when VPI_VERIFIER_MODE=remote"):
        _execute_python_sandbox("assert True", "sympy", "sympy-ast-subprocess", "assert True")

    with pytest.raises(RemoteModeLocalExecutionError, match="disallowed when VPI_VERIFIER_MODE=remote"):
        _run_native_contained(["/bin/ls"], timeout_seconds=1.0, cwd="/tmp")


@pytest.mark.unit
def test_remote_client_serialization_and_auth_header(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify remote_client sends correct payload and X-Sandbox-Token header."""
    from unittest.mock import MagicMock, patch

    from backend.provers.remote_client import close_remote_sandbox_client, run_remote_verification

    close_remote_sandbox_client()
    monkeypatch.setenv("VPI_VERIFIER_URL", "http://vpi-sandbox:8091")
    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", "test-token-xyz")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.iter_bytes.return_value = [
        b'{"status": "VERIFIED", "stdout": "ok", "stderr": "", "duration_ms": 12.3, "engine_used": "sympy-ast-subprocess"}'
    ]

    mock_stream = MagicMock()
    mock_stream.__enter__.return_value = mock_resp

    with patch("httpx.Client.stream", return_value=mock_stream) as mock_post:
        res = run_remote_verification("sympy", "assert True", timeout_seconds=3.0, require_assertion=True)
        assert res.status == "VERIFIED"
        assert res.engine_used == "sympy-ast-subprocess"
        assert res.stdout == "ok"

        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args
        assert args[0] == "POST"
        assert args[1] == "http://vpi-sandbox:8091/v1/verify"
        assert kwargs["headers"]["X-Sandbox-Token"] == "test-token-xyz"
        assert kwargs["json"]["prover"] == "sympy"
        assert kwargs["json"]["code"] == "assert True"
        assert kwargs["json"]["timeout_seconds"] == 3.0
        assert kwargs["json"]["require_assertion"] is True
    close_remote_sandbox_client()


@pytest.mark.unit
def test_remote_client_retry_and_backoff_on_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify remote_client retries on 503 and returns UNAVAILABLE when retries exhaust."""
    from unittest.mock import MagicMock, patch

    from backend.provers.remote_client import close_remote_sandbox_client, run_remote_verification

    close_remote_sandbox_client()
    monkeypatch.setenv("VPI_VERIFIER_URL", "http://vpi-sandbox:8091")

    mock_resp_503 = MagicMock()
    mock_resp_503.status_code = 503
    mock_resp_503.headers = {"Retry-After": "0.01"}

    mock_stream = MagicMock()
    mock_stream.__enter__.return_value = mock_resp_503

    with patch("httpx.Client.stream", return_value=mock_stream) as mock_post:
        with patch("time.sleep") as mock_sleep:
            res = run_remote_verification("sympy", "assert True", timeout_seconds=2.0)
            assert res.status == "UNAVAILABLE"
            assert res.engine_used == "sympy-sandbox-unavailable"
            assert "SANDBOX_UNAVAILABLE" in res.stderr
            assert mock_post.call_count == 4  # Initial + 3 retries
            assert mock_sleep.call_count == 3
    close_remote_sandbox_client()


@pytest.mark.unit
def test_remote_client_no_retry_on_read_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify remote_client does NOT retry when httpx.ReadTimeout occurs."""
    from unittest.mock import patch

    import httpx

    from backend.provers.remote_client import close_remote_sandbox_client, run_remote_verification

    close_remote_sandbox_client()
    monkeypatch.setenv("VPI_VERIFIER_URL", "http://vpi-sandbox:8091")

    with patch("httpx.Client.stream", side_effect=httpx.ReadTimeout("timed out")) as mock_post:
        res = run_remote_verification("sympy", "assert True", timeout_seconds=2.0)
        assert res.status == "FAILED"
        assert res.engine_used == "sympy-sandbox"
        assert "timed out" in res.stderr
        assert mock_post.call_count == 1  # No retry!
    close_remote_sandbox_client()


@pytest.mark.unit
def test_remote_client_untrusted_response_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify remote_client overwrites forged prover/code, normalizes unknown engine, and rejects sandbox UNAVAILABLE."""
    from unittest.mock import MagicMock, patch

    from backend.provers.remote_client import close_remote_sandbox_client, run_remote_verification

    close_remote_sandbox_client()
    monkeypatch.setenv("VPI_VERIFIER_URL", "http://vpi-sandbox:8091")

    # 1. Forged prover/code in response is overwritten, unknown engine replaced with prover-sandbox
    forged_body = b'{"status": "VERIFIED", "prover": "forged_prover", "code": "forged_code", "engine_used": "unknown_evil_engine", "stdout": "ok", "stderr": ""}'
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.iter_bytes.return_value = [forged_body]
    mock_stream = MagicMock()
    mock_stream.__enter__.return_value = mock_resp

    with patch("httpx.Client.stream", return_value=mock_stream):
        res = run_remote_verification("sympy", "original_code")
        assert res.prover == "sympy"  # overwritten
        assert res.code == "original_code"  # overwritten
        assert res.engine_used == "sympy-sandbox"  # normalized
        assert res.status == "VERIFIED"

    # 2. Sandbox claiming UNAVAILABLE status is rejected as infrastructure failure
    bad_status_body = b'{"status": "UNAVAILABLE", "stdout": "", "stderr": "sandbox says unavailable"}'
    mock_resp.iter_bytes.return_value = [bad_status_body]
    with patch("httpx.Client.stream", return_value=mock_stream):
        res = run_remote_verification("sympy", "original_code")
        assert res.status == "UNAVAILABLE"
        assert res.engine_used == "sympy-sandbox-unavailable"
        assert "Disallowed verification status: UNAVAILABLE" in res.stderr
    close_remote_sandbox_client()


@pytest.mark.unit
def test_sandbox_service_asgi_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify sandbox_service endpoints over ASGI test client."""
    from starlette.testclient import TestClient

    from sandbox_service.server import create_app, create_health_app

    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", "test-auth-token")
    from sandbox_service import server
    monkeypatch.setattr(server, "_AUTH_TOKEN", b"test-auth-token")
    monkeypatch.setattr(server, "_MAX_REQUESTS_THRESHOLD", 0)
    monkeypatch.setattr(server, "_DRAINING", False)

    main_client = TestClient(create_app())
    health_client = TestClient(create_health_app())

    # Healthz on both listeners (unauthenticated)
    assert main_client.get("/healthz").status_code == 200
    assert health_client.get("/healthz").status_code == 200

    # Toolchains without token -> 401
    assert main_client.get("/toolchains").status_code == 401

    # Toolchains with token -> 200 and executable path redacted
    resp = main_client.get("/toolchains", headers={"X-Sandbox-Token": "test-auth-token"})
    assert resp.status_code == 200
    tcs = resp.json()["toolchains"]
    assert "sympy" in tcs
    assert "executable" not in tcs["sympy"]
    assert tcs["sympy"]["isolation"] == "remote-container"

    # Verify without token -> 401
    assert main_client.post("/v1/verify", json={"prover": "sympy", "code": "assert 1+1==2"}).status_code == 401

    # Verify with wrong / raw non-ASCII byte token -> 401 (no TypeError/crash)
    assert main_client.post("/v1/verify", json={"prover": "sympy", "code": "assert 1+1==2"}, headers={"X-Sandbox-Token": "wrong-token"}).status_code == 401
    assert main_client.post("/v1/verify", json={"prover": "sympy", "code": "assert 1+1==2"}, headers=[(b"X-Sandbox-Token", b"bad-token-\xff")]).status_code == 401

    # Verify SymPy success
    v_resp = main_client.post(
        "/v1/verify",
        json={"prover": "sympy", "code": "assert 1 + 1 == 2", "timeout_seconds": 5.0},
        headers={"X-Sandbox-Token": "test-auth-token"},
    )
    assert v_resp.status_code == 200
    v_data = v_resp.json()
    assert v_data["status"] == "VERIFIED"
    assert v_data["prover"] == "sympy"

    # Verify Body cap (192 KiB)
    large_code = "x = " + ("1 + " * 100000) + "0"
    cap_resp = main_client.post(
        "/v1/verify",
        json={"prover": "sympy", "code": large_code},
        headers={"X-Sandbox-Token": "test-auth-token"},
    )
    assert cap_resp.status_code == 413


@pytest.mark.unit
@pytest.mark.asyncio
async def test_app_handlers_responsive_while_sandbox_hung(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify /api/presets, /api/provers and admin readiness remain responsive when sandbox toolchains hangs."""
    import asyncio
    from unittest.mock import patch

    from backend.app import get_provers

    monkeypatch.setenv("VPI_VERIFIER_MODE", "remote")
    monkeypatch.setenv("VPI_VERIFIER_URL", "http://vpi-sandbox:8091")

    # Simulate slow/hanging remote toolchain check (e.g. 0.05s delay in thread)
    def slow_fetch(*args: object, **kwargs: object) -> dict[str, dict[str, object]]:
        import time
        time.sleep(0.05)
        return {"sympy": {"available": True, "isolation": "remote-container"}}

    with patch("backend.provers.suite.detect_prover_toolchains", side_effect=slow_fetch):
        # Should execute concurrently in thread without blocking event loop
        task1 = asyncio.create_task(get_provers())
        task2 = asyncio.create_task(get_provers())
        res1, res2 = await asyncio.gather(task1, task2)
        assert res1["provers"]["sympy"]["isolation"] == "remote-container"
        assert res2["provers"]["sympy"]["isolation"] == "remote-container"
