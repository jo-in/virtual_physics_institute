"""Unit & static tests for Phase 3 zero-egress sandbox, SandboxProfile, and SandboxVerifierRegistry split."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from starlette.testclient import TestClient

from backend.core.contracts import SandboxProfile
from backend.provers import remote_client, sandbox, scratchpad
from backend.schemas import ProverCheckResult
from sandbox_service import server
from sandbox_service.registry import SandboxVerifierRegistry

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_validate_verification_ast_with_custom_sandbox_profile() -> None:
    chem_profile = SandboxProfile(
        domain_id="chemistry",
        allowed_modules=frozenset({"math", "json", "scipy"}),
        forbidden_submodules=frozenset({"math.nonexistent"}),
        forbidden_names=frozenset({"custom_banned_fn"}),
    )
    # Allowed module in custom profile passes
    sandbox.validate_verification_ast("import json\nassert json.dumps([1]) == '[1]'", require_assertion=True, profile=chem_profile)
    # Disallowed physics module rejected under chemistry profile
    with pytest.raises(sandbox.UnsafeVerificationCodeError, match="Disallowed import"):
        sandbox.validate_verification_ast("import sympy\nassert True", require_assertion=True, profile=chem_profile)
    # Mandatory core security blocklist still enforced even with custom profile
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        sandbox.validate_verification_ast("import scipy.io\nassert True", require_assertion=True, profile=chem_profile)
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        sandbox.validate_verification_ast(
            "match 1:\n    case int():\n        pass\nassert True",
            require_assertion=True,
            profile=chem_profile,
        )
    with pytest.raises(sandbox.UnsafeVerificationCodeError):
        sandbox.validate_verification_ast("x = custom_banned_fn()\nassert x", require_assertion=True, profile=chem_profile)


@pytest.mark.unit
def test_get_sandbox_python_and_sandbox_has_no_physics_prover_imports() -> None:
    exe = sandbox.get_sandbox_python(("math",))
    assert exe
    src = (ROOT / "backend" / "provers" / "sandbox.py").read_text(encoding="utf-8")
    assert "from .cadabra_prover" not in src
    assert "from .lean4_prover" not in src


@pytest.mark.unit
def test_sandbox_verifier_registry_and_server_dynamic_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    warmed: list[str] = []
    reg = SandboxVerifierRegistry()
    reg.register_verifier(
        "rdkit",
        lambda code, *, timeout_seconds, require_assertion=False: ProverCheckResult(
            prover="rdkit",
            engine_used="rdkit-valency",
            code=code,
            status="VERIFIED",
            stdout="CCO valid",
            duration_ms=1.2,
        ),
        lambda: {"available": True, "version": "2024.09", "executable": "/secret/path"},
        is_native=False,
        warmup=lambda: warmed.append("rdkit"),
    )
    assert reg.registered_names() == ("rdkit",)
    assert reg.native_verifier_names() == ()
    reg.warmup()
    assert warmed == ["rdkit"]

    monkeypatch.setattr(server, "_AUTH_TOKEN", b"tok-secret")
    monkeypatch.setattr(server, "_MAX_REQUESTS_THRESHOLD", 0)
    monkeypatch.setattr(server, "_DRAINING", False)

    client = TestClient(server.create_app(registry=reg))
    tc_resp = client.get("/toolchains", headers={"X-Sandbox-Token": "tok-secret"})
    assert tc_resp.status_code == 200
    assert "rdkit" in tc_resp.json()["toolchains"]
    assert "executable" not in tc_resp.json()["toolchains"]["rdkit"]

    ok_resp = client.post(
        "/v1/verify",
        json={"prover": "rdkit", "code": "CCO", "timeout_seconds": 5.0},
        headers={"X-Sandbox-Token": "tok-secret"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "VERIFIED"
    assert ok_resp.json()["engine_used"] == "rdkit-valency"

    bad_resp = client.post(
        "/v1/verify",
        json={"prover": "unknown_verifier", "code": "x = 1", "timeout_seconds": 5.0},
        headers={"X-Sandbox-Token": "tok-secret"},
    )
    assert bad_resp.status_code == 400
    assert "Unsupported prover" in bad_resp.json()["error"]


@pytest.mark.unit
def test_remote_client_accepts_non_physics_prover_and_allowed_engines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ASC_VERIFIER_URL", "https://sandbox.internal:8091")
    monkeypatch.delenv("VPI_VERIFIER_URL", raising=False)
    monkeypatch.delenv("ASC_SANDBOX_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("VPI_SANDBOX_AUTH_TOKEN", raising=False)

    body = json.dumps(
        {
            "prover": "rdkit",
            "status": "VERIFIED",
            "stdout": "ok",
            "stderr": "",
            "duration_ms": 2.5,
            "engine_used": "rdkit-valency",
        }
    ).encode("utf-8")

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.iter_bytes.return_value = [body]
    fake_cm = MagicMock()
    fake_cm.__enter__.return_value = fake_resp
    fake_cm.__exit__.return_value = False
    fake_client = MagicMock()
    fake_client.stream.return_value = fake_cm

    monkeypatch.setattr(remote_client, "_get_client", lambda: fake_client)

    res = remote_client.run_remote_verification(
        "rdkit",
        "CCO",
        timeout_seconds=5.0,
        allowed_engines={"rdkit-valency"},
    )
    assert res.status == "VERIFIED"
    assert res.prover == "rdkit"
    assert res.engine_used == "rdkit-valency"

    # Spoofed engine outside allowed_engines falls back to `<prover>-sandbox`
    res_spoof = remote_client.run_remote_verification(
        "rdkit",
        "CCO",
        timeout_seconds=5.0,
        allowed_engines={"other-engine"},
    )
    assert res_spoof.engine_used == "rdkit-sandbox"
    remote_client.close_remote_sandbox_client()


@pytest.mark.unit
def test_scratchpad_uses_injectable_runner_and_has_no_sympy_import() -> None:
    src = (ROOT / "backend" / "provers" / "scratchpad.py").read_text(encoding="utf-8")
    assert "sympy_prover" not in src

    res = scratchpad.run_compute_step(
        "print(42)",
        runner=lambda code, *, timeout_seconds, require_assertion=False: ProverCheckResult(
            prover="toy",
            engine_used="toy-repl",
            code=code,
            status="VERIFIED",
            stdout="42",
            duration_ms=0.5,
        ),
    )
    assert res.status == "VERIFIED"
    assert res.stdout == "42"


@pytest.mark.static
def test_server_and_dockerfile_sandbox_base_invariants() -> None:
    server_src = (ROOT / "sandbox_service" / "server.py").read_text(encoding="utf-8")
    for forbidden in ("sympy_prover", "cadabra_prover", "lean4_prover", "import sympy"):
        assert forbidden not in server_src

    base_df = (ROOT / "docker" / "Dockerfile.sandbox-base").read_text(encoding="utf-8")
    assert "USER 65532:65532" in base_df
    assert "OPENBLAS_MAIN_FREE=1" in base_df
    assert "VECLIB_MAXIMUM_THREADS=1" in base_df
    assert "find_spec('httpx')" in base_df
    assert "find_spec('fastapi')" in base_df
    assert "find_spec('dotenv')" in base_df
