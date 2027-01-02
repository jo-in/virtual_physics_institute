"""Workspace deployment, Dockerfile layering, and bundled wheel-asset static checks."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess  # nosec B404 - static syntax check runs fixed `sh -n` on local Dockerfile text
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
        "docker/Dockerfile.sandbox",
        "docker/Dockerfile.vpi-sandbox",
        "docker/Dockerfile.vibe-sandbox",
        "docker/Dockerfile.vci-sandbox",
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


@pytest.mark.static
def test_release_workflow_enforces_ordered_oidc_pypi_and_oci_publishing() -> None:
    wf_path = ROOT / ".github" / "workflows" / "release.yml"
    assert wf_path.is_file(), "Missing .github/workflows/release.yml"
    text = wf_path.read_text(encoding="utf-8")

    # Ordered PyPI Trusted Publishing (OIDC) jobs: sandbox -> core -> domains
    assert "id-token: write" in text
    assert "uv publish" in text
    assert "test.pypi.org/legacy/" in text
    assert "publish-sandbox:" in text
    assert "publish-core:" in text
    assert "needs: [publish-sandbox]" in text
    assert "publish-domains:" in text
    assert "needs: [publish-core]" in text

    # OCI sandbox image targets
    for image_name in ("asc-sandbox-base", "vpi-sandbox", "vibe-sandbox", "vci-sandbox"):
        assert image_name in text, f"Missing OCI target {image_name} in release.yml"


@pytest.mark.static
def test_root_static_and_migrations_stay_synced_with_packages() -> None:
    """Prevent drift between canonical package assets and root compatibility copies (no symlinks on Windows)."""
    root_mig = ROOT / "migrations"
    core_mig = CORE_SRC / "migrations"
    root_sql = {p.name: p.read_bytes() for p in root_mig.glob("*.sql")}
    core_sql = {p.name: p.read_bytes() for p in core_mig.glob("*.sql")}
    assert set(root_sql) == set(core_sql), (
        f"Migration file set mismatch: root-only={set(root_sql) - set(core_sql)}, "
        f"core-only={set(core_sql) - set(root_sql)}"
    )
    for name, core_bytes in core_sql.items():
        assert root_sql[name] == core_bytes, f"Root migrations/{name} drifted from core package copy"

    root_static = ROOT / "static"
    core_static = CORE_SRC / "static"
    for core_file in sorted(core_static.rglob("*")):
        if not core_file.is_file():
            continue
        rel = core_file.relative_to(core_static)
        if "vendor" in rel.parts:
            continue
        root_file = root_static / rel
        assert root_file.is_file(), f"Missing root static/{rel.as_posix()}"
        assert root_file.read_bytes() == core_file.read_bytes(), (
            f"Root static/{rel.as_posix()} drifted from core package copy"
        )

    vpi_domain_js = (
        ROOT / "packages" / "vpi-physics" / "src" / "vpi_physics" / "static" / "domain_physics.js"
    )
    root_domain_js = root_static / "js" / "domain_physics.js"
    assert vpi_domain_js.is_file() and root_domain_js.is_file()
    assert root_domain_js.read_bytes() == vpi_domain_js.read_bytes(), (
        "Root static/js/domain_physics.js drifted from packages/vpi-physics copy"
    )
    domain_js_text = vpi_domain_js.read_text(encoding="utf-8")
    assert '"/static/js/state.js"' in domain_js_text
    assert '"./state.js"' not in domain_js_text


@pytest.mark.static
def test_sandbox_dockerfiles_pin_dependencies_and_avoid_editable_installs() -> None:
    root_df = (ROOT / "docker" / "Dockerfile.sandbox").read_text(encoding="utf-8")
    for stub in (
        "packages/agentic-science-core/pyproject.toml",
        "packages/vibe-bio/pyproject.toml",
        "packages/vci-chemistry/pyproject.toml",
    ):
        assert stub in root_df, f"docker/Dockerfile.sandbox missing workspace manifest {stub}"
    assert "--no-editable" in root_df
    assert "uv sync --frozen --no-default-groups --no-install-project --only-group sandbox --no-editable" in root_df
    assert "--no-deps --no-cache ./packages/vpi-physics" in root_df

    layered_df = (ROOT / "docker" / "Dockerfile.vpi-sandbox").read_text(
        encoding="utf-8"
    )
    assert "uv export --frozen --no-default-groups --only-group sandbox --no-emit-workspace" in layered_df
    assert '"sympy>=1.12"' not in layered_df
    assert layered_df.count('CMD ["asc-sandbox"]') == 2
    assert 'CMD ["python", "-m", "sandbox_service"]' not in layered_df
    assert "ARG INSTALL_LEAN4=1" in layered_df
    assert "ARG ELAN_SHA256_AMD64=" in layered_df
    assert "ARG ELAN_SHA256_ARM64=" in layered_df
    assert "ARG PHYSLEAN_REPO=" in layered_df
    assert "ARG PHYSLEAN_REV=" in layered_df
    assert "lake exe cache get" in layered_df
    assert "lake exe get_cache --no-mathlib --no-alpha" in layered_df
    assert "lake build ${PHYSLEAN_BUILD_TARGETS}" in layered_df
    assert "/opt/physlean/.lake/build/lib/lean" in layered_df
    assert "/opt/physlean/.lake/packages/mathlib/.lake/build/lib/lean" in layered_df
    assert "lake env lean --stdin" in layered_df

    base_df = (ROOT / "docker" / "Dockerfile.sandbox-base").read_text(encoding="utf-8")
    assert "uv export --frozen --package agentic-science-sandbox --no-dev --no-emit-workspace" in base_df

    for rel, plugin_id in (
        ("docker/Dockerfile.vci-sandbox", "chemistry"),
        ("docker/Dockerfile.vibe-sandbox", "vibe"),
    ):
        df = (ROOT / rel).read_text(encoding="utf-8")
        assert f"r.load_plugin('{plugin_id}')" in df, rel
        assert "find_spec('agentic_science_core')" in df, rel

    vibe_df = (ROOT / "docker" / "Dockerfile.vibe-sandbox").read_text(encoding="utf-8")
    assert "uv export --frozen --no-default-groups --only-group vibe-sandbox --no-emit-workspace" in vibe_df
    assert '"biopython>=1.84,<2.0"' not in vibe_df
    assert '"rdkit>=2024.3.5"' not in vibe_df

    # Ensure no Dockerfile uses unlocked version-specifier arguments with `uv pip install`.
    unlocked_uv_pip_re = re.compile(r'uv pip install[^\n]*["\'][A-Za-z0-9_.-]+(?:>=|<=|~=|!=|>|<)[^"\']+["\']')
    for df_path in sorted((ROOT / "docker").glob("Dockerfile*")):
        df_text = df_path.read_text(encoding="utf-8")
        assert unlocked_uv_pip_re.search(df_text) is None, (
            f"Unlocked `uv pip install` package specifier found in {df_path.name}"
        )

    rel_wf = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "\n            asc-sandbox-base:local\n" not in rel_wf
    assert "BASE_IMAGE=asc-sandbox-base:local" not in rel_wf


@pytest.mark.static
def test_sandbox_dockerfiles_full_stage_case_syntax_and_ci_smoke_coverage() -> None:
    """Prevent shell syntax regressions in the full sandbox stage and keep CI smoke coverage complete."""
    sh_bin = shutil.which("sh")
    for df_rel in ("docker/Dockerfile.sandbox", "docker/Dockerfile.vpi-sandbox"):
        text = (ROOT / df_rel).read_text(encoding="utf-8")
        assert 'Unsupported TARGETARCH=${TARGETARCH} for elan" >&2; exit 1; };' not in text, df_rel
        assert '*) echo "ERROR: Unsupported TARGETARCH=${TARGETARCH} for elan" >&2; exit 1 ;;' in text, df_rel

        if sh_bin:
            match = re.search(
                r'RUN (if \[ "\$\{INSTALL_LEAN4\}" = "1" \]; then.*?^\s*fi)\s*$',
                text,
                flags=re.MULTILINE | re.DOTALL,
            )
            assert match is not None, f"Missing INSTALL_LEAN4 RUN block in {df_rel}"
            script = re.sub(r"\\\r?\n", "\n", match.group(1))
            # nosec B603 - fixed local `sh -n` syntax check with no shell=True
            subprocess.run([sh_bin, "-n"], input=script, text=True, check=True)

            if df_rel == "docker/Dockerfile.vpi-sandbox":
                smoke_match = re.search(
                    r'RUN (\[ "\$\{INSTALL_LEAN4\}" != "1" \] \|\| .*?lake env lean --stdin\))',
                    text,
                    flags=re.DOTALL,
                )
                assert smoke_match is not None, "Missing non-root Lean4 smoke RUN in Dockerfile.vpi-sandbox"
                smoke_script = re.sub(r"\\\r?\n", "\n", smoke_match.group(1))
                # nosec B603 - fixed local `sh -n` syntax check with no shell=True
                subprocess.run([sh_bin, "-n"], input=smoke_script, text=True, check=True)

    ci_wf = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for required_snippet in (
        "docker build -f docker/Dockerfile ",
        "docker build -f docker/Dockerfile.sandbox --target full ",
        "docker build -f docker/Dockerfile.vpi-sandbox --target full ",
        "docker build -f docker/Dockerfile.vibe-sandbox ",
        "docker build -f docker/Dockerfile.vci-sandbox ",
    ):
        assert required_snippet in ci_wf, f"CI docker-sandbox-smoke missing: {required_snippet}"


@pytest.mark.static
def test_domain_plugin_init_modules_stay_sandbox_importable() -> None:
    """Domain plugin __init__.py must not eagerly import core-dependent modules at top level."""
    for init_rel in (
        "packages/vibe-bio/src/vibe_bio/__init__.py",
        "packages/vci-chemistry/src/vci_chemistry/__init__.py",
        "packages/vpi-physics/src/vpi_physics/__init__.py",
    ):
        tree = ast.parse((ROOT / init_rel).read_text(encoding="utf-8"), filename=init_rel)
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("agentic_science_core"), (
                        f"{init_rel} eagerly imports {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod not in {"plugin", "safety"} and not mod.startswith("agentic_science_core"), (
                    f"{init_rel} eagerly imports from {mod!r}"
                )

    from vci_chemistry import ChemistryDomainPlugin, ChemSafetyPolicyGate
    from vibe_bio import BiosafetyPolicyGate, VibeDomainPlugin

    assert VibeDomainPlugin is not None and BiosafetyPolicyGate is not None
    assert ChemistryDomainPlugin is not None and ChemSafetyPolicyGate is not None
