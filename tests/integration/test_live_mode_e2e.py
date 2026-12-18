"""End-to-end live-mode regression tests on novel custom physics problems (zero blueprint bleed)."""

from __future__ import annotations

import json
import re

import pytest

from backend.orchestrator import DeliberationSession
from backend.schemas import ArxivPaper, LLMConfig, PhaseId

CASIMIR_PROBLEM = "Derive the Casimir energy per unit area between parallel conducting plates in 3+1D."
FORBIDDEN_BLUEPRINT_TERMS = ("k-string", "Douglas-Shenker", "Casimir-Sine", "Page curve", "Bekenstein")

VALID_CASIMIR_SYMPY = (
    "import sympy as sp\n"
    "a = sp.Symbol('a', positive=True)\n"
    "E = -sp.pi**2 / (720 * a**3)\n"
    "assert sp.zeta(-3) == sp.Rational(1, 120)\n"
    "assert sp.simplify(sp.diff(E, a) - sp.pi**2 / (240 * a**4)) == 0\n"
    "print('CASIMIR_VERIFIED')\n"
)


def _casimir_proposal_payload(title: str, sympy_code: str = VALID_CASIMIR_SYMPY) -> str:
    return json.dumps(
        {
            "title": title,
            "physical_regime": "3+1D free electromagnetic field between parallel PEC plates",
            "assumptions": [
                "Perfectly conducting plates at separation a",
                "Analytic zeta regularization of transverse waveguide modes",
            ],
            "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Quantize transverse EM modes between conducting boundaries.",
                    "latex": r"\omega_{n, k_\perp} = c \sqrt{k_\perp^2 + (n\pi/a)^2}",
                },
                {
                    "step_number": 2,
                    "statement": "Regularize zero-point mode sum using zeta(-3) = 1/120.",
                    "latex": r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
                },
            ],
            "limiting_cases": ["As a -> infinity, vacuum energy density shift vanishes."],
            "falsifiable_prediction": "Attractive pressure F/A = -pi^2 hbar c / (240 a^4).",
            "sympy_code": sympy_code,
        }
    )


def _live_arxiv_paper() -> list[ArxivPaper]:
    return [
        ArxivPaper(
            arxiv_id="2405.12345",
            title="Zeta Regularization of Casimir Cavities",
            authors=["E. Regularizer"],
            published="2024-05-10",
            primary_category="hep-th",
            summary="Casimir force per unit area equals -pi^2/(240 a^4) from zeta(-3)=1/120.",
            key_constraint="",
            url="https://arxiv.org/abs/2405.12345",
        )
    ]


def _assert_no_blueprint_bleed(session: DeliberationSession) -> None:
    assert session.report is not None
    blobs = [
        json.dumps([p.model_dump() for p in session.proposals]),
        json.dumps([c.model_dump() for c in session.critiques]),
        json.dumps([e.model_dump() for e in session.events]),
        session.report.to_combined_markdown(),
    ]
    for blob in blobs:
        for term in FORBIDDEN_BLUEPRINT_TERMS:
            assert term not in blob, f"Unexpected blueprint bleed '{term}'"


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_live_custom_mcts_deliberation_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem=CASIMIR_PROBLEM,
        scenario_key="custom",
        budget_per_agent=25,
        max_generations=2,
        search_mode="mcts",
        mcts_rollouts=2,
        max_repair_retries=2,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-e2e"),
        pace_seconds=0.0,
    )

    async def _fake_arxiv(problem: str, max_results: int = 4) -> list[ArxivPaper]:
        return _live_arxiv_paper()

    monkeypatch.setattr("backend.orchestrator.fetch_arxiv_papers", _fake_arxiv)

    recorded: dict[str, list[str]] = {
        "phase1": [],
        "phase2_audit": [],
        "phase3_critique": [],
        "mcts_score": [],
        "phase5_comp": [],
        "phase5_referee": [],
    }
    repair_attempts = 0
    mcts_rollout_count = 0

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal repair_attempts, mcts_rollout_count

        if "Propose an independent physics derivation graph" in user_prompt:
            recorded["phase1"].append(user_prompt)
            if "Dr. Lev Landau" in system_prompt:
                raise RuntimeError("computational provider timeout")
            if "Dr. Emmy Noether" in system_prompt:
                return _casimir_proposal_payload(
                    title="Zeta-Regularized Casimir Plate Energy",
                    sympy_code="import sympy as sp\nassert 1 == 2, 'wrong prefactor'",
                )
            if "Dr. Vera Rubin" in system_prompt:
                return _casimir_proposal_payload("Experimental Casimir Pressure Bound")
            return _casimir_proposal_payload("Worldline Casimir Path Integral")

        if "Diagnose and repair broken symbolic/formal verification scripts" in system_prompt:
            repair_attempts += 1
            if repair_attempts == 1:
                return json.dumps(
                    {
                        "explanation": "Attempt 1: normalized cavity area",
                        "new_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{360 a^3}",
                        "patched_sympy_code": "import sympy as sp\nassert 2 == 3, 'still wrong'",
                    }
                )
            return json.dumps(
                {
                    "explanation": "Attempt 2: fixed zeta(-3)=1/120 prefactor to 720",
                    "new_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
                    "patched_sympy_code": VALID_CASIMIR_SYMPY,
                }
            )

        if user_prompt.startswith("Verification Digest:"):
            recorded["phase2_audit"].append(user_prompt)
            return json.dumps(
                {
                    "fatal_flags": ["Verify UV cutoff independence across P1, P3, P4"],
                    "summary": "Audited Casimir SymPy checks; P1 rescued on attempt 2.",
                }
            )

        if "Return JSON: {target_step_number, severity," in user_prompt:
            recorded["phase3_critique"].append(user_prompt)
            is_pauli = "Dr. Wolfgang Pauli" in system_prompt
            return json.dumps(
                {
                    "target_step_number": 2,
                    "severity": "FATAL" if is_pauli else "MINOR",
                    "objection": "Confirm exponential UV cutoff cancellation via Euler-Maclaurin.",
                    "suggested_fix_latex": r"\sum_{n=1}^{\infty} n^3 e^{-\epsilon n}",
                    "rebuttal": "Pending.",
                    "resolved": False,
                }
            )

        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps(
                {
                    "rebuttal": "Cutoff-dependent terms are absorbed into plate-local renormalization.",
                    "resolved": True,
                }
            )

        if "Score ONLY these non-self proposals:" in user_prompt:
            ballots = []
            for pid in ("P1", "P3", "P4", "P-MCTS-1", "P-MCTS-2"):
                if f"'{pid}'" in user_prompt:
                    sc = 9.7 if pid == "P-MCTS-2" else 7.4
                    ballots.append(
                        {
                            "target_proposal_id": pid,
                            "mathematical_consistency": sc,
                            "limiting_case_recovery": sc,
                            "empirical_compatibility": sc,
                            "falsifiability": sc,
                            "rationale": f"Evaluated Casimir derivation {pid}",
                        }
                    )
            return json.dumps({"ballots": ballots})

        if "Checkpointed Blackboard" in user_prompt:
            mcts_rollout_count += 1
            return _casimir_proposal_payload(
                f"Casimir MCTS Refinement Branch {mcts_rollout_count}"
            )

        if "Candidate MCTS Branch:" in user_prompt:
            recorded["mcts_score"].append(user_prompt)
            sc = 9.1 if "P-MCTS-2" in user_prompt else 8.2
            return json.dumps(
                {
                    "score": sc,
                    "rationale": f"Verified Casimir derivative check for branch ({sc}/10).",
                }
            )

        if user_prompt.startswith("Final Verification Digest:"):
            recorded["phase5_comp"].append(user_prompt)
            return json.dumps(
                {
                    "verified": True,
                    "summary": "Verified Casimir SymPy checks in real sandbox.",
                }
            )

        if "Return JSON: {ste100_markdown}" in user_prompt:
            return json.dumps(
                {
                    "ste100_markdown": (
                        "### 1. What Problem We Studied\n"
                        "Two flat metal plates attract in empty space.\n\n"
                        "### 2. Competing Ideas Tested\n"
                        "Researchers tested zeta regularization and worldline integrals.\n\n"
                        "### 3. Why the Winning Solution Passed Verification\n"
                        "The symbolic solver checked the energy derivative exactly.\n\n"
                        "### 4. How Scientists Can Test It\n"
                        "Measure the plate force at micron separations.\n"
                    )
                }
            )

        if "Return JSON: {title, technical_paper_markdown}" in user_prompt:
            return json.dumps(
                {
                    "title": "Casimir Energy Between Parallel Conducting Plates",
                    "technical_paper_markdown": (
                        "### Abstract\n"
                        "We derive the parallel-plate Casimir energy density.\n\n"
                        "### 1. Governing Equations\n"
                        "$$\n\\mathcal{E}(a) = -\\frac{\\pi^2 \\hbar c}{720 a^3}\n$$\n"
                    ),
                }
            )

        if "Manuscript Digest:" in user_prompt:
            recorded["phase5_referee"].append(user_prompt)
            return json.dumps(
                {
                    "approved": True,
                    "caveats": ["Assumes zero-temperature ideal PEC plates."],
                }
            )

        raise AssertionError(f"Unexpected live prompt: {user_prompt[:200]}")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.run_all()

    assert session.phase == PhaseId.COMPLETED
    assert session.report is not None
    assert session.is_preset_scenario is False
    assert session.benchmark_only_notice == ""

    # 1. Zero blueprint bleed
    _assert_no_blueprint_bleed(session)

    # 2. Live arXiv constraint_text propagation
    assert len(recorded["phase1"]) == 4
    assert all(
        "2405.12345: Casimir force per unit area equals -pi^2/(240 a^4)" in p
        for p in recorded["phase1"]
    )
    assert not any(p.author_id == "computational" and p.generation == 1 for p in session.proposals)

    # 3. Generalized multi-retry Phase 2 repair on P1
    p1 = next(p for p in session.proposals if p.proposal_id == "P1")
    assert p1.verification.status == "VERIFIED"
    assert p1.verification.repair_attempts == 2
    assert p1.verification.patched_by == "Leo Alvarez"

    # 4. Dynamic Phase 3 debate across 2 rounds
    assert len(session.critiques) == 6
    assert any(c.round_number == 2 for c in session.critiques)
    assert any(c.severity == "FATAL" for c in session.critiques)
    assert any(c.severity == "MINOR" for c in session.critiques)
    prop_authors = {p.proposal_id: p.author_id for p in session.proposals}
    for c in session.critiques:
        assert c.reviewer_id != prop_authors[c.target_proposal_id]
    assert any("Prior Critiques" in p for p in recorded["phase3_critique"])

    # 5. Context-grounded orchestration calls
    assert len(recorded["phase2_audit"]) == 1 and "P1" in recorded["phase2_audit"][0]
    assert session.audit_flags == ["Verify UV cutoff independence across P1, P3, P4"]
    assert len(recorded["mcts_score"]) == 2
    assert all("Casimir MCTS Refinement Branch" in p for p in recorded["mcts_score"])
    assert len(recorded["phase5_comp"]) == 1 and "CASIMIR_VERIFIED" in recorded["phase5_comp"][0]
    assert session.agents["computational"].last_speech == "Verified Casimir SymPy checks in real sandbox."
    assert len(recorded["phase5_referee"]) == 1
    assert "Assumes zero-temperature ideal PEC plates." in session.report.final_verification_caveat
    assert "Assumes zero-temperature ideal PEC plates." in session.report.technical_paper_markdown

    # Verify STE-100 sentence conciseness
    ste_lines = [
        ln.strip()
        for ln in session.report.ste100_plain_english_markdown.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    for line in ste_lines:
        for sent in re.split(r"[.!?]+", line):
            words = [w for w in sent.strip().split() if w]
            assert len(words) <= 26

    # 6. Hard equal quota invariant
    for aid, stats in session.budget.snapshot().items():
        assert stats["max"] == 25
        assert 0 <= stats["used"] <= 25, f"Agent {aid} exceeded quota 25"


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_live_custom_standard_gen2_bridge_and_phase5_drafter_failure_e2e(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem=CASIMIR_PROBLEM,
        scenario_key="custom",
        budget_per_agent=20,
        max_generations=2,
        search_mode="standard",
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-e2e"),
        pace_seconds=0.0,
    )

    async def _fake_arxiv(problem: str, max_results: int = 4) -> list[ArxivPaper]:
        return _live_arxiv_paper()

    monkeypatch.setattr("backend.orchestrator.fetch_arxiv_papers", _fake_arxiv)

    bridge_prompts: list[str] = []
    gen2_synth_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Propose an independent physics derivation graph" in user_prompt:
            return _casimir_proposal_payload("Gen-1 Zeta Casimir Ansatz")

        if user_prompt.startswith("Verification Digest:"):
            return json.dumps({"fatal_flags": [], "summary": "All Gen-1 Casimir checks verified."})

        if "Return JSON: {target_step_number, severity," in user_prompt:
            return json.dumps(
                {
                    "target_step_number": 1,
                    "severity": "MAJOR",
                    "objection": "Show heat-kernel equivalence explicitly.",
                    "suggested_fix_latex": r"\int_0^\infty dt\, t^{-3/2} \theta_3",
                    "rebuttal": "Pending.",
                    "resolved": False,
                }
            )

        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps({"rebuttal": "Acknowledged for Gen-2.", "resolved": False})

        if "Score ONLY these non-self proposals:" in user_prompt:
            ballots = []
            for pid in ("P1", "P2", "P3", "P4", "P1-G2"):
                if f"'{pid}'" in user_prompt:
                    sc = 9.4 if pid == "P1-G2" else 8.0
                    ballots.append(
                        {
                            "target_proposal_id": pid,
                            "mathematical_consistency": sc,
                            "limiting_case_recovery": sc,
                            "empirical_compatibility": sc,
                            "falsifiability": sc,
                            "rationale": f"Scored {pid}",
                        }
                    )
            return json.dumps({"ballots": ballots})

        if "Open Unresolved Critiques:" in user_prompt:
            bridge_prompts.append(user_prompt)
            return json.dumps(
                {
                    "bridge_idea": "Mellin zeta-heat-kernel Casimir bridge",
                    "suggested_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                }
            )

        if "Synthesize an upgraded evolutionary proposal" in user_prompt:
            gen2_synth_prompts.append(user_prompt)
            return _casimir_proposal_payload("Gen-2 Mellin-Unified Casimir Derivation")

        if user_prompt.startswith("Final Verification Digest:"):
            return json.dumps({"verified": True, "summary": "Final Casimir verification passed."})

        if "Return JSON: {ste100_markdown}" in user_prompt:
            raise RuntimeError("ste100 drafter unavailable")

        if "Return JSON: {title, technical_paper_markdown}" in user_prompt:
            return json.dumps(
                {
                    "title": "Unified Mellin-Zeta Casimir Framework",
                    "technical_paper_markdown": (
                        "### Abstract\n"
                        "Unified Casimir plate energy derivation.\n\n"
                        "$$\n\\mathcal{E}(a) = -\\frac{\\pi^2}{720 a^3}\n$$\n"
                    ),
                }
            )

        if "Manuscript Digest:" in user_prompt:
            return json.dumps({"approved": True, "caveats": []})

        raise AssertionError(f"Unexpected live prompt: {user_prompt[:200]}")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.run_all()

    assert session.phase == PhaseId.COMPLETED
    assert session.generation == 2
    assert session.report is not None
    _assert_no_blueprint_bleed(session)

    assert len(bridge_prompts) == 1
    assert "Show heat-kernel equivalence explicitly." in bridge_prompts[0]
    assert len(gen2_synth_prompts) == 1
    assert "Mellin zeta-heat-kernel Casimir bridge" in gen2_synth_prompts[0]

    assert session.report.final_verification_subject == session.winning_proposal_id
    assert session.report.final_verification.status == "VERIFIED"
    assert "Part I (ASD-STE100) was assembled from session state" in session.report.final_verification_caveat

    for aid, stats in session.budget.snapshot().items():
        assert stats["max"] == 20
        assert 0 <= stats["used"] <= 20, f"Agent {aid} exceeded quota 20"
