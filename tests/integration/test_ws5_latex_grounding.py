"""Integration tests for WS-5 Deep arXiv LaTeX Grounding & Phase C eval/preset wiring."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.evals.runner import DEFAULT_ARMS, get_eval_arm
from backend.latex_extractor import (
    ExtractedEquation,
    LatexExtractionError,
    PaperExtraction,
    fetch_and_extract_arxiv_source,
)
from backend.llm_provider import DECORRELATION_PRESET_SPECS, LLMCallResult
from backend.orchestrator import DeliberationSession
from backend.persistence import (
    _FALLBACK_REFERENCE_EXTRACTIONS_DDL,
    MIGRATIONS_DIR,
    PersistenceStore,
    _split_sql_statements,
)
from backend.schemas import ArxivPaper, LLMConfig


def _build_tar_gz_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.integration
def test_migration_013_matches_fallback_ddl() -> None:
    sql_path = MIGRATIONS_DIR / "013_reference_extractions.sql"
    assert sql_path.is_file(), "migrations/013_reference_extractions.sql is missing"
    file_stmts = _split_sql_statements(sql_path.read_text(encoding="utf-8"))
    fallback_stmts = _split_sql_statements(_FALLBACK_REFERENCE_EXTRACTIONS_DDL)
    assert file_stmts == fallback_stmts


@pytest.mark.integration
def test_reference_extraction_persistence_roundtrip_and_cascade_delete(tmp_path: Path) -> None:
    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'ws5_persist.db'}")
    try:
        assert "013_reference_extractions" in store.applied_migrations()
        project = store.create_project(
            title="Casimir Grounding Test",
            core_question="Derive the Casimir energy per unit area.",
        )
        paper = ArxivPaper(
            arxiv_id="2401.12345",
            title="Casimir Effect Conventions",
            authors=["A. Author"],
            published="2024-01-15",
            primary_category="hep-th",
            summary="Study of Casimir energy.",
            key_constraint="Natural units hbar = c = 1.",
            url="https://arxiv.org/abs/2401.12345",
        )
        saved_ref = store.upsert_project_reference(project.project_id, paper)
        assert saved_ref.reference_id

        extraction = PaperExtraction(
            arxiv_id="2401.12345",
            reference_id=saved_ref.reference_id,
            sections=["Introduction", "Casimir Energy"],
            conventions=["We work in natural units \\hbar = c = 1 and signature (+,-,-,-)."],
            equations=[
                ExtractedEquation(
                    equation_id="eq-1",
                    label="eq:casimir",
                    environment="equation",
                    latex=r"E/A = -\frac{\pi^2}{720 a^3}",
                    context="Casimir energy per unit area between conducting plates.",
                    section="Casimir Energy",
                )
            ],
            source_format="tar_gz",
        )
        store.save_reference_extraction(extraction)

        loaded = store.load_reference_extraction(saved_ref.reference_id)
        assert loaded is not None
        assert loaded.arxiv_id == "2401.12345"
        assert loaded.reference_id == saved_ref.reference_id
        assert loaded.source_format == "tar_gz"
        assert len(loaded.equations) == 1
        assert loaded.equations[0].label == "eq:casimir"

        listed = store.list_project_reference_extractions(project.project_id)
        assert len(listed) == 1
        assert listed[0].reference_id == saved_ref.reference_id

        assert store.delete_project_reference(project.project_id, saved_ref.reference_id) is True
        assert store.load_reference_extraction(saved_ref.reference_id) is None
        assert store.list_project_reference_extractions(project.project_id) == []
    finally:
        store.close()


@pytest.mark.integration
async def test_fetch_and_extract_arxiv_source_mocked_http_and_ssrf_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tex_source = rb"""
\documentclass{article}
\begin{document}
\section{Conventions}
We use natural units $\hbar = c = 1$ and metric signature $(+,-,-,-)$.
\section{Casimir Energy}
The regularized vacuum energy per unit area between parallel plates is
\begin{equation}
\label{eq:casimir}
\frac{E}{A} = -\frac{\pi^2}{720 a^3}
\end{equation}
\end{document}
"""
    archive_bytes = _build_tar_gz_bytes({"main.tex": tex_source})

    async def _allow_public_host(host: str) -> None:
        if host in {"127.0.0.1", "localhost", "169.254.169.254"}:
            from backend.paper_resolver import PaperResolutionError

            raise PaperResolutionError("Private host rejected.")

    monkeypatch.setattr("backend.latex_extractor._assert_public_host", _allow_public_host)

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "arxiv.org"
        return httpx.Response(200, content=archive_bytes, headers={"content-type": "application/x-eprint-tar"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler)) as client:
        ext = await fetch_and_extract_arxiv_source(
            "2401.12345",
            reference_id="ref0123456789",
            http_client=client,
        )
    assert ext.source_format == "tar_gz"
    assert ext.reference_id == "ref0123456789"
    assert any(eq.label == "eq:casimir" for eq in ext.equations)
    assert any("natural units" in c.lower() for c in ext.conventions)

    # Redirect to private/loopback IP must be rejected by SSRF guard.
    def _ssrf_redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret.tar.gz"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ssrf_redirect_handler)) as client:
        with pytest.raises(LatexExtractionError):
            await fetch_and_extract_arxiv_source("2401.12345", http_client=client)


@pytest.mark.integration
async def test_phase0_phase1_phase2_inject_extracted_equations_and_conventions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'ws5_phases.db'}")
    try:
        project = store.create_project(
            title="Casimir Plate Energy",
            core_question="Derive the Casimir vacuum energy per unit area E/A for separation a.",
        )
        paper = ArxivPaper(
            arxiv_id="2401.99999",
            title="Casimir Conventions Paper",
            authors=["H. Casimir"],
            published="2024-01-01",
            primary_category="hep-th",
            summary="Casimir energy derivation.",
            key_constraint="E/A scales as 1/a^3.",
            url="https://arxiv.org/abs/2401.99999",
        )
        saved_ref = store.upsert_project_reference(project.project_id, paper)
        extraction = PaperExtraction(
            arxiv_id="2401.99999",
            reference_id=saved_ref.reference_id,
            sections=["Conventions", "Casimir Energy"],
            conventions=["We adopt natural units hbar = c = 1 and metric signature (+,-,-,-)."],
            equations=[
                ExtractedEquation(
                    equation_id="eq-1",
                    label="eq:casimir",
                    environment="equation",
                    latex=r"\frac{E}{A} = -\frac{\pi^2}{720 a^3}",
                    context="Casimir vacuum energy per unit area between conducting plates at separation a.",
                    section="Casimir Energy",
                )
            ],
            source_format="tar_gz",
        )
        store.save_reference_extraction(extraction)

        async def _empty_arxiv(_query: str, _max_results: int) -> list[ArxivPaper]:
            return []

        session = DeliberationSession(
            problem="Derive the Casimir vacuum energy per unit area E/A for separation a.",
            scenario_key="custom",
            budget_per_agent=10,
            max_generations=1,
            search_mode="standard",
            llm_config=LLMConfig(provider="benchmark"),
            pace_seconds=0.0,
            max_repair_retries=0,
            max_scratchpad_turns=0,
            enable_phase0_spec=True,
            store=store,
            project_id=project.project_id,
            arxiv_fetcher=_empty_arxiv,
        )

        captured_prompts: dict[str, list[str]] = {
            "phase0": [],
            "phase1": [],
            "phase2": [],
        }

        monkeypatch.setattr(type(session.llm), "is_live_provider", property(lambda self: True))
        monkeypatch.setattr(session.llm, "is_live_for_agent", lambda _aid: True)

        async def _fake_call_agent_json_ex(
            *,
            agent_id: str,
            agent_Role_prompt: str,
            phase: str,
            generation: int,
            purpose: str,
            user_prompt: str,
            fallback_payload: dict[str, Any],
            allow_reserve: bool = False,
            **_extra: Any,
        ) -> LLMCallResult:
            record = session.budget.consume(
                agent_id,
                phase=phase,
                generation=generation,
                purpose=purpose,
                allow_reserve=allow_reserve,
            )
            if "Phase-0" in purpose:
                captured_prompts["phase0"].append(user_prompt)
                return LLMCallResult(
                    data={
                        "title": "Casimir Constraint Spec",
                        "conventions": {"units": "natural units hbar = c = 1"},
                        "target_quantity": "E/A",
                        "expected_symbols": ["a"],
                        "symbol_assumptions": {"a": "positive"},
                        "checks": [
                            {
                                "name": "negativity",
                                "category": "positivity_causality",
                                "description": "Casimir energy is negative for a > 0",
                                "sympy_code": "assert float(RESULT_EXPR.subs(a, 1)) < 0",
                                "required": True,
                            }
                        ],
                    },
                    record=record,
                    fallback_reason=None,
                )
            if "Brainstorm" in purpose:
                captured_prompts["phase1"].append(user_prompt)
                return LLMCallResult(
                    data={
                        "title": "Zeta-Regularized Casimir Energy",
                        "physical_regime": "1+3D QED parallel plates",
                        "assumptions": ["Perfect conductors", "hbar = c = 1"],
                        "core_ansatz_latex": r"\frac{E}{A} = -\frac{\pi^2}{720 a^3}",
                        "steps": [
                            {
                                "step_number": 1,
                                "statement": "Evaluate zeta(-3) = 1/120 to obtain E/A.",
                                "latex": r"\frac{E}{A} = -\frac{\pi^2}{720 a^3}",
                            }
                        ],
                        "limiting_cases": ["E/A -> 0 as a -> oo"],
                        "falsifiable_prediction": "Force per unit area F/A = -pi^2 / (240 a^4).",
                        "sympy_code": (
                            "import sympy as sp\n"
                            "a = sp.Symbol('a', positive=True)\n"
                            "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
                            "assert sp.limit(RESULT_EXPR, a, sp.oo) == 0\n"
                        ),
                    },
                    record=record,
                    fallback_reason=None,
                )
            if "Audit" in purpose:
                captured_prompts["phase2"].append(user_prompt)
                return LLMCallResult(
                    data={
                        "fatal_flags": [],
                        "summary": "All Casimir checks consistent with pinned conventions.",
                        "suspicious_proposal_ids": [],
                        "adversarial_checks": [],
                    },
                    record=record,
                    fallback_reason=None,
                )
            return LLMCallResult(data=dict(fallback_payload), record=record, fallback_reason=None)

        async def _fake_call_agent_json(**kwargs: Any) -> tuple[dict[str, Any], Any]:
            res = await _fake_call_agent_json_ex(**kwargs)
            return res.data, res.record

        monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_call_agent_json_ex)
        monkeypatch.setattr(session.llm, "call_agent_json", _fake_call_agent_json)

        # Phase 0 runs literature loading and frozen spec formalization.
        await session.advance_one_phase()
        assert session.phase.value == "spec_formalization"
        assert session.snapshot()["paper_extractions_count"] == 1
        assert captured_prompts["phase0"], "Phase 0 spec prompt was not invoked"
        assert captured_prompts["phase1"] == []
        for prompt in captured_prompts["phase0"]:
            assert "eq:casimir" in prompt
            assert "natural units hbar = c = 1" in prompt

        # Phase 1 runs isolated brainstorming with grounded equations & frozen spec.
        await session.advance_one_phase()
        assert session.phase.value == "grounding_and_brainstorm"
        assert captured_prompts["phase1"], "Phase 1 brainstorm prompt was not invoked"
        for prompt in captured_prompts["phase1"]:
            assert "eq:casimir" in prompt
            assert "natural units hbar = c = 1" in prompt

        # Phase 2 runs verification and Pauli audit.
        await session.advance_one_phase()
        assert session.phase.value == "formalize_and_verify"
        assert captured_prompts["phase2"], "Phase 2 audit prompt was not invoked"
        assert "eq:casimir" in captured_prompts["phase2"][0]
        assert "natural units hbar = c = 1" in captured_prompts["phase2"][0]
    finally:
        store.close()


@pytest.mark.integration
def test_phase_c_eval_arm_and_reasoning_tiered_preset() -> None:
    assert "reasoning_tiered" in DECORRELATION_PRESET_SPECS
    preset = DECORRELATION_PRESET_SPECS["reasoning_tiered"]
    assert "assignments" in preset
    assert "theorist" in preset["assignments"]
    assert "referee" in preset["assignments"]

    assert "vpi_phase_c_full" in DEFAULT_ARMS
    arm = get_eval_arm("vpi_phase_c_full")
    assert arm.decorrelation_preset == "reasoning_tiered"
    assert arm.budget_policy == "compute_heavy"
    assert arm.enable_phase0_spec is True
    assert arm.enable_triangulation is True
    assert arm.max_scratchpad_turns == 3
    assert arm.skip_ste100 is True
