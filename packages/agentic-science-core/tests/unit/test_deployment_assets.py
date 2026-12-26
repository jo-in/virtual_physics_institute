"""Workspace deployment, Dockerfile layering, and bundled wheel-asset static checks."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
CORE_SRC = ROOT / "packages" / "agentic-science-core" / "src" / "agentic_science_core"


@pytest.mark.static
def test_workspace_pyproject_and_sandbox_dockerfiles_enforce_minimal_surface() -> None:
    root_toml = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.uv.workspace]" in root_toml
    assert 'members = ["packages/*"]' in root_toml

    sandbox_toml = (ROOT / "packages" / "agentic-science-sandbox" / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    for forbidden in ("httpx", "fastapi", "python-dotenv", "sympy", "scipy", "mpmath"):
        assert forbidden not in sandbox_toml

    core_toml = (ROOT / "packages" / "agentic-science-core" / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    for forbidden in ("sympy", "scipy", "mpmath", "biopython", "rdkit", "cobra"):
        assert forbidden not in core_toml

    for df_rel in (
        "docker/Dockerfile.sandbox-base",
        "Dockerfile.sandbox",
        "packages/vpi-physics/Dockerfile.sandbox",
        "packages/vibe-bio/Dockerfile.sandbox",
        "packages/vci-chemistry/Dockerfile.sandbox",
    ):
        df = (ROOT / df_rel).read_text(encoding="utf-8")
        assert "USER 65532:65532" in df, df_rel
        assert "find_spec('httpx')" in df, df_rel
        assert "find_spec('fastapi')" in df, df_rel
        assert "find_spec('dotenv')" in df, df_rel


@pytest.mark.static
def test_core_package_bundles_migrations_and_vendored_katex() -> None:
    mig_dir = CORE_SRC / "migrations"
    sql_files = sorted(p.name for p in mig_dir.glob("*.sql"))
    assert "001_initial_schema.sql" in sql_files
    assert "017_domain_id_and_safety_audit.sql" in sql_files

    static_dir = CORE_SRC / "static"
    assert (static_dir / "index.html").is_file()
    assert (static_dir / "vendor" / "katex" / "katex.min.js").is_file()
    assert (static_dir / "vendor" / "katex" / "katex.min.css").is_file()
    assert not (static_dir / "js" / "domain_physics.js").exists()
