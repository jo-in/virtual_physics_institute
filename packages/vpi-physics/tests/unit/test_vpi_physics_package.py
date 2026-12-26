"""Unit tests verifying the standalone vpi-physics workspace package."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from agentic_science_core.registry import load_domain_plugin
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
