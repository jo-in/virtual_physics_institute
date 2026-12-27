"""Targeted regression tests for Medium-priority issues #36, #37, and #38."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest
from agentic_science_core.logging_config import configure_logging, redact_text
from agentic_science_core.schemas import VerificationArtifact
from vpi_physics.verifiers import lean4_prover
from vpi_physics.verifiers.coupling import (
    analyze_verification_strength,
    apply_verification_strength,
)

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Issue #36: Workspace package logger redaction & generalized session cookie scrubbing
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("Cookie: vpi_session=secret-vpi-123; other=ok", "secret-vpi-123"),
        ("Cookie: vibe_session=secret-vibe-456; path=/", "secret-vibe-456"),
        ("Cookie: vci_oidc_bind=secret-vci-789", "secret-vci-789"),
        ("Cookie: asc_session=secret-asc-000", "secret-asc-000"),
        ("Cookie: vibe_token=secret-tok-111", "secret-tok-111"),
    ],
)
def test_issue36_redact_text_scrubs_all_domain_namespace_cookies(raw: str, secret: str) -> None:
    redacted = redact_text(raw)
    assert secret not in redacted
    assert "[REDACTED]" in redacted


@pytest.mark.unit
def test_issue36_configure_logging_redacts_workspace_and_plugin_loggers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging(force=True)
    with caplog.at_level(logging.INFO):
        logging.getLogger("agentic_science_core.test_mod").info(
            "Core error with Bearer super-secret-jwt-123 and vibe_session=abc999"
        )
        logging.getLogger("agentic_science_sandbox.test_mod").info(
            "Sandbox error with sk-secret123456789"
        )
        logging.getLogger("vpi_physics.test_mod").info(
            "Physics error with postgresql://user:dbpass99@db.local/app"
        )

    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "super-secret-jwt-123" not in joined
    assert "abc999" not in joined
    assert "sk-secret123456789" not in joined
    assert "dbpass99" not in joined


@pytest.mark.unit
def test_issue36_extra_roots_redacts_plugin_logger_without_root_handlers() -> None:
    import io

    from agentic_science_core.logging_config import _RedactingFilter

    root_logger = logging.getLogger()
    saved_root_handlers = list(root_logger.handlers)
    for h in saved_root_handlers:
        root_logger.removeHandler(h)
    try:
        configure_logging(force=True, extra_roots=("vpi_physics",))
        assert isinstance(logging.lastResort, logging.Handler)
        assert any(isinstance(f, _RedactingFilter) for f in logging.lastResort.filters)
        assert logging.getLogger("sandbox_service").handlers

        buf = io.StringIO()
        plugin_root = logging.getLogger("vpi_physics")
        assert plugin_root.handlers
        for h in plugin_root.handlers:
            if isinstance(h, logging.StreamHandler):
                h.setStream(buf)

        logging.getLogger("vpi_physics.arxiv_client").error(
            "Upstream error sk-plugin-secret-999 vibe_session=tok-xyz-777"
        )
        output = buf.getvalue()
        assert "sk-plugin-secret-999" not in output
        assert "tok-xyz-777" not in output
        assert "[REDACTED]" in output
    finally:
        for h in saved_root_handlers:
            root_logger.addHandler(h)


# ---------------------------------------------------------------------------
# Issue #37: Root conftest.py & PR CI wheel-isolation / docker-sandbox-smoke jobs
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_issue37_root_conftest_and_ci_wheel_docker_smoke_jobs_present() -> None:
    root_conftest = (ROOT / "conftest.py").read_text(encoding="utf-8")
    assert 'os.environ["VPI_DISABLE_DOTENV"] = "1"' in root_conftest
    assert "PYTEST_XDIST_WORKER" in root_conftest
    assert "def pytest_collection_modifyitems" in root_conftest

    ci_yml = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "wheel-isolation:" in ci_yml
    assert "uv build --package agentic-science-sandbox" in ci_yml
    assert "uv build --package agentic-science-core" in ci_yml
    assert "test_core_standalone.py" in ci_yml
    assert "docker-sandbox-smoke:" in ci_yml
    assert "docker/Dockerfile.sandbox-base" in ci_yml
    assert "Dockerfile.sandbox" in ci_yml


# ---------------------------------------------------------------------------
# Issue #38: Empty code_syms coupling check & Lean 4 section...end / axiom-report coverage
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue38_empty_code_syms_still_flagged_as_uncoupled_and_weak() -> None:
    code = "import sympy as sp\nassert sp.simplify(sp.sin(sp.pi)**2 + sp.cos(sp.pi)**2 - 1) == 0\n"
    ansatz = r"\omega^2 = k^2 + m^2"
    strength = analyze_verification_strength(code, ansatz)
    assert strength.uses_symbolic_math is True
    assert strength.code_symbols == []
    assert strength.weak_self_check is True
    assert any("shares no symbolic variables" in w for w in strength.warnings)

    art = VerificationArtifact(code=code, status="VERIFIED", trust_level="SELF_VERIFIED")
    apply_verification_strength(art, ansatz)
    assert art.trust_level == "SELF_VERIFIED_WEAK"


@pytest.mark.unit
def test_issue38_lean4_extract_qualified_decls_handles_section_inside_namespace() -> None:
    code = (
        "namespace Foo\n"
        "section\n"
        "  theorem A : 1 = 1 := rfl\n"
        "end\n"
        "theorem B : 2 = 2 := rfl\n"
        "section Helper\n"
        "  lemma C : 3 = 3 := rfl\n"
        "end Helper\n"
        "theorem D : 4 = 4 := rfl\n"
        "end Foo\n"
        "theorem Top : 5 = 5 := rfl\n"
    )
    decls = lean4_prover._extract_qualified_lean_decls(code)
    assert decls == ["Foo.A", "Foo.B", "Foo.C", "Foo.D", "Top"]

    multi_ns = (
        "namespace A.B\n"
        "  theorem T1 : 1 = 1 := rfl\n"
        "end B\n"
        "theorem T2 : 2 = 2 := rfl\n"
        "end A\n"
        "namespace X.Y\n"
        "  theorem T3 : 3 = 3 := rfl\n"
        "end X.Y\n"
        "theorem T4 : 4 = 4 := rfl\n"
    )
    assert lean4_prover._extract_qualified_lean_decls(multi_ns) == [
        "A.B.T1",
        "A.T2",
        "X.Y.T3",
        "T4",
    ]


@pytest.mark.unit
def test_issue38_lean4_verifies_axiom_report_coverage_and_accepts_zero_axiom_proofs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lean4_prover, "resolve_verifier_hook", lambda _n, d: d)
    monkeypatch.setattr(lean4_prover, "_resolve_lean4_binary", lambda: ("/usr/bin/lean", None))

    lean_code = "namespace Foo\nsection\nend\ntheorem T : 1 = 1 := rfl\nend Foo\n"

    # 1. Missing #print axioms report -> MUST FAIL
    monkeypatch.setattr(
        lean4_prover,
        "_run_native_contained",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            args=["lean"], returncode=0, stdout="", stderr=""
        ),
    )
    res_missing = lean4_prover.run_lean4_verification(lean_code)
    assert res_missing.status == "FAILED"
    assert "missing #print axioms report" in res_missing.stderr
    assert "Foo.T" in res_missing.stderr

    # 2. Pure constructive proof ('Foo.T' does not depend on any axioms) -> VERIFIED
    monkeypatch.setattr(
        lean4_prover,
        "_run_native_contained",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            args=["lean"],
            returncode=0,
            stdout="'Foo.T' does not depend on any axioms\n",
            stderr="",
        ),
    )
    res_ok: Any = lean4_prover.run_lean4_verification(lean_code)
    assert res_ok.status == "VERIFIED", res_ok.stderr
