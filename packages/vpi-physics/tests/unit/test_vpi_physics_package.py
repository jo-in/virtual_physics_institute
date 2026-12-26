"""Unit tests verifying the standalone vpi-physics workspace package."""

from __future__ import annotations

import os
import runpy
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from agentic_science_core.evals.schemas import EvalReport
from agentic_science_core.registry import load_domain_plugin
from agentic_science_core.schemas import LLMConfig
from agentic_science_sandbox.registry import SandboxVerifierRegistry
from vpi_physics.evals.arms import PHYSICS_EVAL_ARMS
from vpi_physics.evals.cases import list_eval_cases
from vpi_physics.plugin import PhysicsDomainPlugin


@pytest.mark.unit
def test_vpi_physics_domain_and_sandbox_entry_points() -> None:
    plugin = load_domain_plugin("physics")
    assert isinstance(plugin, PhysicsDomainPlugin)
    assert plugin.manifest.domain_id == "physics"
    assert plugin.manifest.frontend_module_url == "/static/domain/domain_physics.js"

    static_dir = plugin.static_dir()
    assert static_dir is not None
    assert (static_dir / "domain_physics.js").is_file()

    reg = SandboxVerifierRegistry()
    reg.load_plugin("physics")
    assert {"sympy", "cadabra2", "lean4"}.issubset(set(reg.registered_names()))


@pytest.mark.unit
def test_vpi_physics_evals_and_cases_exported() -> None:
    assert "vpi_mcts" in PHYSICS_EVAL_ARMS
    assert len(list_eval_cases()) >= 1


@pytest.mark.unit
def test_vpi_physics_verifiers_load_without_core_or_http_deps() -> None:
    """Simulate minimal vpi-sandbox container where agentic_science_core/fastapi/httpx/dotenv are absent."""
    script = """
import sys

FORBIDDEN = ("agentic_science_core", "fastapi", "httpx", "dotenv")

class _Blocker:
    def find_spec(self, fullname, path=None, target=None):
        top = fullname.split(".", 1)[0]
        if top in FORBIDDEN:
            raise ImportError(f"Blocked in minimal sandbox test: {fullname}")
        return None

sys.meta_path.insert(0, _Blocker())

from agentic_science_sandbox.registry import SandboxVerifierRegistry
from vpi_physics.verifiers.sympy_prover import run_sympy_check

reg = SandboxVerifierRegistry()
reg.load_plugin("physics")
assert {"sympy", "cadabra2", "lean4"} == set(reg.registered_names())
res = run_sympy_check("assert 2 + 2 == 4")
assert res.status == "VERIFIED", res.stderr
"""
    env = {**os.environ, "VPI_DISABLE_DOTENV": "1", "VPI_VERIFIER_MODE": "subprocess"}
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


@pytest.mark.unit
def test_backend_worker_module_cli_sets_physics_domain_and_runs_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agentic_science_core.worker as core_worker

    called: list[str | None] = []

    async def _fake_cli_worker() -> None:
        called.append(os.environ.get("ASC_DOMAIN"))

    monkeypatch.delenv("ASC_DOMAIN", raising=False)
    monkeypatch.delenv("VPI_DOMAIN", raising=False)
    monkeypatch.setattr(core_worker, "_run_cli_worker", _fake_cli_worker)
    monkeypatch.delitem(sys.modules, "backend.worker", raising=False)

    runpy.run_module("backend.worker", run_name="__main__")
    assert called == ["physics"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_backend_evals_runner_forwards_custom_verifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.evals import runner as backend_runner

    captured: list[Any] = []

    async def _fake_core_run_eval(*_args: Any, **kwargs: Any) -> EvalReport:
        captured.append(kwargs.get("verifier"))
        return EvalReport(
            is_live_run=False,
            provider="benchmark",
            model="benchmark",
            allow_arxiv=False,
            case_ids=[],
            arm_names=[],
            arm_summaries=[],
            runs=[],
        )

    async def _custom_verifier(*_args: Any, **_kwargs: Any) -> Any:
        return None

    monkeypatch.setattr(backend_runner._core_runner, "run_evaluation", _fake_core_run_eval)

    await backend_runner.run_evaluation([], [], LLMConfig(), verifier=_custom_verifier)
    await backend_runner.run_evaluation([], [], LLMConfig())
    assert captured[0] is _custom_verifier
    assert captured[1] is backend_runner.run_verification_suite_async


@pytest.mark.unit
def test_backend_app_import_creates_only_vpi_tables_when_asc_domain_unset(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "boot.db"
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("ASC_DOMAIN", "VPI_DOMAIN", "DATABASE_URL", "ASC_DATABASE_URL")
    }
    env["VPI_DISABLE_DOTENV"] = "1"
    env["VPI_DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"

    proc = subprocess.run(
        [sys.executable, "-c", "import backend.app as a; a.STORE.close()"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"

    conn = sqlite3.connect(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    finally:
        conn.close()
    assert "vpi_sessions" in tables
    assert not any(t.startswith("asc_") for t in tables), f"Unexpected asc_* tables: {sorted(tables)}"
