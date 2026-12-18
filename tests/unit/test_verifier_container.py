"""Unit tests for container-based verification isolation configuration and flags."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from backend import verifier


@pytest.mark.unit
def test_build_container_command_includes_hardening_flags() -> None:
    cmd = verifier._build_container_command(
        runtime="docker",
        image="vpi-verifier:latest",
        workdir="/tmp/vpi-work",
        inner_cmd=["python3", "-I", "-B", "-"],
        memory_limit="1g",
        cpus="1",
        pids_limit=64,
        readonly_workdir=True,
    )
    assert cmd[:4] == ["docker", "run", "--rm", "-i"]
    assert "--network=none" in cmd
    assert "--read-only" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges" in cmd
    assert "--pids-limit=64" in cmd
    assert "--memory=1g" in cmd
    assert "--cpus=1" in cmd
    assert "/tmp:rw,noexec,nosuid,size=64m" in cmd
    assert "HOME=/tmp" in cmd
    assert "/tmp/vpi-work:/work:ro" in cmd


@pytest.mark.unit
def test_verifier_mode_and_require_container_enforcement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_VERIFIER_MODE", raising=False)
    monkeypatch.delenv("VPI_REQUIRE_CONTAINER_SANDBOX", raising=False)
    assert verifier.get_verifier_mode() == "subprocess"

    monkeypatch.setenv("VPI_VERIFIER_MODE", "container")
    assert verifier.get_verifier_mode() == "container"

    monkeypatch.setenv("VPI_VERIFIER_MODE", "subprocess")
    monkeypatch.setenv("VPI_REQUIRE_CONTAINER_SANDBOX", "1")
    with pytest.raises(RuntimeError, match="VPI_REQUIRE_CONTAINER_SANDBOX"):
        verifier.get_verifier_mode()

    failed = verifier.run_sympy_check("assert 1 + 1 == 2")
    assert failed.status == "FAILED"
    assert "VPI_REQUIRE_CONTAINER_SANDBOX" in failed.stderr


@pytest.mark.unit
def test_native_env_uses_scratch_home_not_host_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", "/Users/host-secret-home")
    monkeypatch.setenv("ELAN_HOME", "/opt/elan")
    env = verifier._native_env("/usr/bin/lean", home_dir="/tmp/vpi-scratch-home")
    assert env["HOME"] == "/tmp/vpi-scratch-home"
    assert env["HOME"] != "/Users/host-secret-home"
    assert env["ELAN_HOME"] == "/opt/elan"


@pytest.mark.unit
def test_execute_python_sandbox_container_mode_dispatches_to_container_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_VERIFIER_MODE", "container")
    monkeypatch.delenv("VPI_REQUIRE_CONTAINER_SANDBOX", raising=False)
    recorded: dict[str, Any] = {}

    def _fake_container(
        inner_cmd: list[str],
        *,
        timeout_seconds: float,
        workdir: str,
        stdin_text: str | None = None,
        memory_limit: str = "1g",
        cpus: str = "1",
        pids_limit: int = 64,
        readonly_workdir: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        recorded["inner_cmd"] = inner_cmd
        recorded["stdin_text"] = stdin_text
        recorded["readonly_workdir"] = readonly_workdir
        return subprocess.CompletedProcess(inner_cmd, 0, stdout="VERIFIED_OK", stderr="")

    monkeypatch.setattr(verifier, "_run_container_contained", _fake_container)
    result = verifier.run_sympy_check("assert 2 + 2 == 4")
    assert result.status == "VERIFIED"
    assert result.stdout == "VERIFIED_OK"
    assert recorded["readonly_workdir"] is True
    assert "assert 2 + 2 == 4" in str(recorded["stdin_text"])
