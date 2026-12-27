"""Integration tests: containment of native cadabra2 / lean subprocesses (scratch cwd, scrubbed env, rlimits)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from backend import verifier
from backend.scenarios import get_benchmark_blueprint

_REPORT_SCRIPT = """\
import json, os, resource, sys
print(json.dumps({
    "cwd": os.path.realpath(os.getcwd()),
    "env_keys": sorted(os.environ),
    "argv": sys.argv[1:],
    "cpu": resource.getrlimit(resource.RLIMIT_CPU)[0],
    "fsize": resource.getrlimit(resource.RLIMIT_FSIZE)[0],
    "core": resource.getrlimit(resource.RLIMIT_CORE)[0],
    "scratch_listing": sorted(os.listdir(".")),
}))
"""

_LEAN_REPORT_SCRIPT = _REPORT_SCRIPT + """\
import pathlib, re
for _arg in sys.argv[1:]:
    _p = pathlib.Path(_arg)
    if _p.suffix == ".lean" and _p.is_file():
        for _ln in _p.read_text(encoding="utf-8").splitlines():
            _m = re.match(r"^#print\\s+axioms\\s+(\\S+)\\s*$", _ln.strip())
            if _m:
                print(f"'{_m.group(1)}' does not depend on any axioms")
"""


def _fake_binary(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret")
    monkeypatch.setenv("VPI_API_TOKEN", "token-test-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "gm-test-secret")


def _assert_no_secrets(env_keys: list[str]) -> None:
    for key in env_keys:
        assert not key.startswith("VPI_"), key
        assert not any(marker in key for marker in ("API_KEY", "TOKEN", "SECRET", "PASSWORD")), key


@pytest.mark.integration
def test_run_native_contained_scrubs_env_limits_resources_and_uses_scratch_cwd(
    tmp_path: Path, secret_env: None
) -> None:
    binary = _fake_binary(tmp_path, "fakeprover", _REPORT_SCRIPT)
    with tempfile.TemporaryDirectory() as scratch:
        proc = verifier._run_native_contained([binary, "arg1"], timeout_seconds=5.0, cwd=scratch)
        assert proc.returncode == 0, proc.stderr
        report = json.loads(proc.stdout)
        assert report["cwd"] == os.path.realpath(scratch)
    assert report["argv"] == ["arg1"]
    _assert_no_secrets(report["env_keys"])
    assert report["fsize"] == verifier._NATIVE_FSIZE_BYTES
    assert report["core"] == 0
    assert report["cpu"] == 5 + 2


@pytest.mark.integration
def test_run_native_contained_blocks_oversized_writes(tmp_path: Path) -> None:
    body = (
        "with open('big.bin', 'wb') as fh:\n"
        "    fh.write(b'x' * (verifier_limit * 2))\n"
    ).replace("verifier_limit", str(verifier._NATIVE_FSIZE_BYTES))
    binary = _fake_binary(tmp_path, "writer", body)
    with tempfile.TemporaryDirectory() as scratch:
        proc = verifier._run_native_contained([binary], timeout_seconds=10.0, cwd=scratch)
        assert proc.returncode != 0
        written = Path(scratch, "big.bin")
        assert not written.exists() or written.stat().st_size <= verifier._NATIVE_FSIZE_BYTES


@pytest.mark.integration
def test_run_native_contained_enforces_timeout(tmp_path: Path) -> None:
    binary = _fake_binary(tmp_path, "sleeper", "import time\ntime.sleep(30)\n")
    with tempfile.TemporaryDirectory() as scratch, pytest.raises(subprocess.TimeoutExpired):
        verifier._run_native_contained([binary], timeout_seconds=1.0, cwd=scratch)


@pytest.mark.integration
def test_cadabra_native_runs_in_scratch_dir_with_scrubbed_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secret_env: None
) -> None:
    binary = _fake_binary(tmp_path, "cadabra2", _REPORT_SCRIPT)
    monkeypatch.setattr(verifier, "_resolve_cadabra_binary", lambda: binary)
    cdb = "{a, b, c, d}::Indices.\nR_{a b c d}::RiemannTensor.\nex := R_{a b c d} + R_{a c d b} + R_{a d b c};\ncanonicalise(ex);\nassert ex == 0\n"

    result = verifier.run_cadabra_verification(cdb)

    assert result.status == "VERIFIED", result.stderr
    assert result.engine_used == "cadabra2-native"
    report = json.loads(result.stdout)
    assert Path(report["cwd"]).name.startswith("vpi-cadabra-")
    assert report["cwd"] != os.path.realpath(os.getcwd())
    assert report["scratch_listing"] == ["check.cdb"]
    assert Path(report["argv"][0]).name == "check.cdb"
    _assert_no_secrets(report["env_keys"])
    assert not Path(report["cwd"]).exists()  # scratch dir is removed afterwards


@pytest.mark.integration
def test_cadabra_native_timeout_is_reported_as_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = _fake_binary(tmp_path, "cadabra2", "import time\ntime.sleep(30)\n")
    monkeypatch.setattr(verifier, "_resolve_cadabra_binary", lambda: binary)
    cdb = "{a, b, c, d}::Indices.\nR_{a b c d}::RiemannTensor.\nex := R_{a b c d};\ncanonicalise(ex);\nassert ex == 0\n"

    result = verifier.run_cadabra_verification(cdb, timeout_seconds=1.0)

    assert result.status == "FAILED"
    assert "timed out" in result.stderr


@pytest.mark.integration
def test_lean_native_runs_in_scratch_dir_with_scrubbed_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secret_env: None
) -> None:
    binary = _fake_binary(tmp_path, "lean", _LEAN_REPORT_SCRIPT)
    monkeypatch.setattr(verifier, "_resolve_lean4_binary", lambda: (binary, None))
    monkeypatch.delenv("PHYSLEAN_PROJECT_DIR", raising=False)
    lean = get_benchmark_blueprint("qcd_k_string", "x")["gen2_refined_proposal"]["lean4_code"]

    result = verifier.run_lean4_verification(lean)

    assert result.status == "VERIFIED", result.stderr
    assert result.engine_used == "lean4-native"
    report = json.loads(result.stdout.splitlines()[0])
    assert Path(report["cwd"]).name.startswith("vpi-lean-")
    assert report["scratch_listing"] == ["Check.lean"]
    _assert_no_secrets(report["env_keys"])
    assert report["fsize"] == verifier._NATIVE_FSIZE_BYTES


@pytest.mark.integration
def test_lean_with_physlean_project_keeps_project_cwd_but_scrubs_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secret_env: None
) -> None:
    project = tmp_path / "physlean"
    project.mkdir()
    (project / "lakefile.lean").write_text("-- fake lakefile\n")
    lean_bin = _fake_binary(tmp_path, "lean", "")
    # `lake env lean <file>` is the command line for the PhysLean case; the fake lake reports its state.
    lake_bin = _fake_binary(tmp_path, "lake", _LEAN_REPORT_SCRIPT)
    monkeypatch.setattr(verifier, "_resolve_lean4_binary", lambda: (lean_bin, lake_bin))
    monkeypatch.setenv("PHYSLEAN_PROJECT_DIR", str(project))
    lean = get_benchmark_blueprint("qcd_k_string", "x")["gen2_refined_proposal"]["lean4_code"]

    result = verifier.run_lean4_verification(lean)

    assert result.status == "VERIFIED", result.stderr
    assert result.engine_used == "lean4-lake-physlean"
    report: dict[str, Any] = json.loads(result.stdout.splitlines()[0])
    assert report["cwd"] == os.path.realpath(project)
    assert report["argv"][:2] == ["env", "lean"]
    _assert_no_secrets(report["env_keys"])
