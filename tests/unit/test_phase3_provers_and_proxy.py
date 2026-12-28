"""Unit and static tests for Phase 3 prover containment, Cadabra bridge, and proxy allow-IPs."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from backend import verifier
from backend.provers import cadabra_prover, sandbox
from backend.schemas import ProverCheckResult


@pytest.mark.unit
def test_container_timeout_triggers_force_remove(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier, "_resolve_container_runtime", lambda: "docker")
    monkeypatch.setattr(sandbox, "_resolve_container_runtime", lambda: "docker")
    calls: list[list[str]] = []

    def _fake_bounded(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        raise subprocess.TimeoutExpired(cmd=argv, timeout=1.0)

    def _fake_rm(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(verifier, "_run_bounded_subprocess", _fake_bounded)
    monkeypatch.setattr(sandbox, "_run_bounded_subprocess", _fake_bounded)
    monkeypatch.setattr(sandbox.subprocess, "run", _fake_rm)

    with pytest.raises(subprocess.TimeoutExpired):
        sandbox._run_container_contained(
            ["python3", "-c", "pass"],
            timeout_seconds=1.0,
            workdir="/tmp/work",
        )

    assert len(calls) == 2
    run_cmd, rm_cmd = calls
    assert "--name" in run_cmd
    cname = run_cmd[run_cmd.index("--name") + 1]
    assert cname.startswith("vpi-verify-")
    assert rm_cmd == ["docker", "rm", "-f", cname]


@pytest.mark.unit
def test_run_native_contained_mounts_external_lean_file_in_container_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    physlean_dir = tmp_path / "physlean"
    physlean_dir.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    check_lean = scratch / "Check.lean"
    check_lean.write_text("theorem t : 1 = 1 := rfl\n", encoding="utf-8")

    monkeypatch.setenv("VPI_VERIFIER_MODE", "container")
    monkeypatch.delenv("VPI_REQUIRE_CONTAINER_SANDBOX", raising=False)
    recorded: dict[str, Any] = {}

    def _fake_container(
        inner_cmd: list[str],
        *,
        timeout_seconds: float,
        workdir: str,
        memory_limit: str = "1g",
        extra_mounts: list[tuple[str, str, str]] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        recorded["inner_cmd"] = inner_cmd
        recorded["workdir"] = workdir
        recorded["extra_mounts"] = extra_mounts
        return subprocess.CompletedProcess(inner_cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(verifier, "_run_container_contained", _fake_container)
    monkeypatch.setattr(sandbox, "_run_container_contained", _fake_container)

    proc = sandbox._run_native_contained(
        ["/usr/bin/lake", "env", "lean", str(check_lean)],
        timeout_seconds=5.0,
        cwd=str(physlean_dir),
    )
    assert proc.returncode == 0
    assert recorded["workdir"] == str(physlean_dir)
    assert recorded["extra_mounts"] == [(os.path.realpath(scratch), "/work-input-2", "ro")]
    assert recorded["inner_cmd"] == ["lake", "env", "lean", "/work-input-2/Check.lean"]


@pytest.mark.unit
def test_cadabra_bridge_directive_falls_back_when_native_lacks_macro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier, "_resolve_cadabra_binary", lambda: "/usr/bin/cadabra2python")
    monkeypatch.setattr(cadabra_prover, "_resolve_cadabra_binary", lambda: "/usr/bin/cadabra2python")

    def _native_missing_macro(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            ["cadabra2python", "check.cdb"],
            1,
            stdout="",
            stderr="NameError: name 'fierz_chiral_check' is not defined",
        )

    monkeypatch.setattr(cadabra_prover, "_run_native_contained", _native_missing_macro)
    recorded: dict[str, Any] = {}

    def _fake_sandbox(
        *,
        code: str,
        prover: str,
        engine_used: str,
        display_code: str,
        timeout_seconds: float = 5.0,
    ) -> ProverCheckResult:
        recorded["code"] = code
        recorded["engine_used"] = engine_used
        return ProverCheckResult(
            prover="cadabra2",
            engine_used=engine_used,
            code=display_code,
            status="VERIFIED",
            stdout="ok",
            stderr="",
            duration_ms=1.0,
        )

    monkeypatch.setattr(cadabra_prover, "_execute_python_sandbox", _fake_sandbox)
    result = cadabra_prover.run_cadabra_verification("fierz_chiral_check(-1);")
    assert result.status == "VERIFIED"
    assert result.engine_used == "cadabra2-sympy-tensor-bridge"
    assert "4D Chiral LL Fierz" in recorded["code"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "script",
    [
        "canonicalise(1+1);",
        "canonicalise(R_{a});\nassert_zero(R);",
        "young_project_tensor(a b);\ncanonicalise(x);",
        "bianchi_reduce(x-y);\ncanonicalise(x);",
        "assert_zero(x + 1);",
        "assert_zero();",
    ],
)
def test_cadabra_transpile_rejects_invalid_directive_identifiers(script: str) -> None:
    with pytest.raises(sandbox.UnsafeVerificationCodeError, match="Invalid identifier"):
        cadabra_prover._transpile_cadabra_to_python(script)


@pytest.mark.static
def test_dockerfile_and_compose_configure_forwarded_allow_ips() -> None:
    root = Path(__file__).resolve().parents[2]
    df = (root / "docker" / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "--forwarded-allow-ips" in df
    assert "VPI_FORWARDED_ALLOW_IPS" in df
    assert "VPI_FORWARDED_ALLOW_IPS" in compose
