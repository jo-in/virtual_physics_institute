"""Integration tests for Wave 2 P1 fixes (P1-28, P1-29, P1-30, P1-32, P1-33)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from backend.latex_extractor import PaperExtraction
from backend.lemma_graph import ConventionRegistry, LemmaGraph, LemmaNode
from backend.orchestrator import DeliberationSession
from backend.orchestrator.constraint_spec import ConstraintCheckSpec, PhysicsConstraintSpec
from backend.orchestrator.mcts_runner import (
    _execute_lemma_repair_rollout,
    checkpoint_fallback_template,
    execute_single_mcts_rollout,
    run_automated_mcts_search_batch,
)
from backend.orchestrator.search_runners import (
    run_beam_search_batch,
    run_sequential_halving_batch,
)
from backend.orchestrator.session import PhaseExecutionError
from backend.persistence import PersistenceStore
from backend.schemas import (
    ArxivPaper,
    DerivationStep,
    LLMConfig,
    PhaseId,
    Proposal,
    ProverCheckResult,
    VerificationArtifact,
)


def _live_session(
    *,
    search_mode: str = "standard",
    derivation_mode: str = "monolithic",
    max_generations: int = 2,
    max_repair_retries: int = 1,
    mcts_rollouts: int = 1,
    store: PersistenceStore | None = None,
    project_id: str = "",
) -> DeliberationSession:
    return DeliberationSession(
        problem="Derive relativistic dispersion relation omega^2 = k^2 + m^2.",
        scenario_key="custom_wave2",
        budget_per_agent=12,
        max_generations=max_generations,
        search_mode=search_mode,  # type: ignore[arg-type]
        mcts_rollouts=mcts_rollouts,
        max_repair_retries=max_repair_retries,
        max_scratchpad_turns=0,
        derivation_mode=derivation_mode,  # type: ignore[arg-type]
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        store=store,
        project_id=project_id,
    )


def _verified_artifact(code: str = "import sympy as sp\nx = sp.Symbol('x')\nassert x == x") -> VerificationArtifact:
    return VerificationArtifact(
        code=code,
        status="VERIFIED",
        trust_level="SELF_VERIFIED",
        checks=[
            ProverCheckResult(
                prover="sympy",
                engine_used="sympy-ast-subprocess",
                code=code,
                status="VERIFIED",
                stdout="ok",
                stderr="",
                duration_ms=1.0,
            )
        ],
    )


def _make_prop(
    proposal_id: str,
    title: str,
    *,
    author_id: str = "theorist",
    author_name: str = "Theory Chair",
    generation: int = 1,
    average_score: float = 0.0,
    methodology_track: str = "",
    core_ansatz_latex: str = r"\omega^2 = k^2 + m^2",
    steps: list[DerivationStep] | None = None,
    verification: VerificationArtifact | None = None,
) -> Proposal:
    return Proposal(
        proposal_id=proposal_id,
        title=title,
        author_id=author_id,
        author_name=author_name,
        generation=generation,
        methodology_track=methodology_track,
        physical_regime="Relativistic",
        assumptions=["Lorentz invariance"],
        core_ansatz_latex=core_ansatz_latex,
        steps=steps if steps is not None else [DerivationStep(step_number=1, statement="S1", latex="x")],
        limiting_cases=["m -> 0"],
        falsifiable_prediction="v_g < c",
        average_score=average_score,
        verification=verification if verification is not None else _verified_artifact(),
    )


# ---------------------------------------------------------------------------
# P1-28: Incomplete lemma_dag never VERIFIED; pruned computed after spec check
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p1_28_incomplete_lemma_dag_stays_failed_and_repair_prunes_after_spec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_session(derivation_mode="lemma_dag", search_mode="mcts", max_repair_retries=0)
    session.constraint_spec = PhysicsConstraintSpec(
        target_variable="RESULT_EXPR",
        expected_symbols=["x"],
        checks=[
            ConstraintCheckSpec(
                name="must_match",
                description="check",
                sympy_code="assert RESULT_EXPR == x**2",
                required=True,
            )
        ],
        approved_by_user=True,
    )
    graph = LemmaGraph(session_id=session.session_id, conventions=ConventionRegistry())
    graph.add_lemma(
        LemmaNode(
            lemma_id="L1",
            title="Base",
            statement="x",
            sympy_code="import sympy as sp\nx = sp.Symbol('x')\nassert x == x",
            verification_status="VERIFIED",
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L2",
            title="Final",
            statement="x^2",
            depends_on=["L1"],
            exported_expr_name="RESULT_EXPR",
            sympy_code="RESULT_EXPR = x\nassert False",
            verification_status="FAILED",
        )
    )
    session.lemma_graph = graph
    dag_prop = _make_prop(
        "P-DAG-1",
        "Incomplete DAG",
        generation=1,
        methodology_track="lemma_dag",
        verification=VerificationArtifact(code="", status="PENDING", trust_level="UNVERIFIED"),
    )
    session.proposals.append(dag_prop)
    session.mcts.ensure_root(session.problem, session._blackboard_dict())
    session.mcts.add_child_checkpoint(
        node_id="N-P-DAG-1",
        parent_node_id="root",
        branch_label="P-DAG-1",
        proposal=dag_prop,
        author_id="theorist",
        author_name="Theory Chair",
        blackboard_snapshot=session._blackboard_dict(),
    )

    # Phase 2 must NOT upgrade an incomplete lemma_dag to VERIFIED.
    async def _no_audit(*_args: Any, **_kwargs: Any) -> str:
        return json.dumps({"fatal_flags": [], "suspicious_proposal_ids": [], "summary": "ok"})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _no_audit)
    await session._run_phase2_formalize_and_verify()
    assert dag_prop.verification.status == "FAILED"

    # Now test _execute_lemma_repair_rollout: L2 verifies, but fails required spec check -> pruned=True!
    async def _repair_dispatch(_cfg: LLMConfig, _sys: str, _usr: str) -> str:
        return json.dumps(
            {
                "latex": r"R = x",
                "sympy_code": "RESULT_EXPR = x\nassert RESULT_EXPR == x",
                "explanation": "Fixed syntax",
            }
        )

    async def _fake_verify_lemma(g: LemmaGraph, lid: str, **_kw: Any) -> ProverCheckResult:
        g.nodes[lid].verification_status = "VERIFIED"
        return ProverCheckResult(
            prover="sympy", engine_used="mock", code="", status="VERIFIED", stdout="", stderr="", duration_ms=1.0
        )

    async def _fake_run_verif(code: str, *_a: Any, **_kw: Any) -> VerificationArtifact:
        return _verified_artifact(code)

    def _fake_spec_sympy(*_a: Any, **_kw: Any) -> ProverCheckResult:
        return ProverCheckResult(
            prover="sympy",
            engine_used="mock",
            code="",
            status="FAILED",
            stdout="",
            stderr="AssertionError",
            duration_ms=1.0,
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _repair_dispatch)
    monkeypatch.setattr("backend.orchestrator.mcts_runner.verify_lemma_node_async", _fake_verify_lemma)
    monkeypatch.setattr(session, "_run_verification", _fake_run_verif)
    monkeypatch.setattr("backend.orchestrator.constraint_spec.run_sympy_check", _fake_spec_sympy)

    node = await _execute_lemma_repair_rollout(session, ["theorist"])
    assert node is not None
    repaired_prop = session.proposals[-1]
    assert repaired_prop.verification.status == "FAILED"
    assert repaired_prop.pruned is True


# ---------------------------------------------------------------------------
# P1-29: _flush_persistence snapshots on event-loop thread before asyncio.to_thread
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p1_29_flush_persistence_snapshots_on_event_loop_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'flush.db'}")
    try:
        session = _live_session(store=store)
        main_tid = threading.get_ident()
        snapshot_tids: list[int] = []
        orig_take = session._take_persistence_batch

        def _wrapped_take() -> Any:
            snapshot_tids.append(threading.get_ident())
            return orig_take()

        monkeypatch.setattr(session, "_take_persistence_batch", _wrapped_take)
        session.add_directive("Check thread safety", flush=False)
        await session._flush_persistence()
        assert snapshot_tids == [main_tid]
    finally:
        store.close()


# ---------------------------------------------------------------------------
# P1-30: SPEC_VERIFIED exemptions, approve_constraint_spec, Phase 5 winner & paper_extractions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p1_30_spec_verified_exempt_and_approve_recomputes_convergence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_session(search_mode="standard")
    session.generation = 2
    session.constraint_spec = PhysicsConstraintSpec(
        target_variable="RESULT_EXPR",
        checks=[ConstraintCheckSpec(name="c1", description="d", sympy_code="assert True", required=True)],
        approved_by_user=True,
    )
    p1 = _make_prop(
        "P1",
        "Spec Verified",
        generation=2,
        average_score=9.2,
        verification=_verified_artifact(),
    )
    p1.verification.trust_level = "SPEC_VERIFIED"
    p1.verification.spec_checks_total = 1
    p1.verification.spec_checks_passed = 1
    p1.verification.spec_pass_rate = 1.0
    session.proposals.append(p1)

    async def _audit_dispatch(_cfg: LLMConfig, _sys: str, _usr: str) -> str:
        return json.dumps(
            {
                "fatal_flags": [],
                "suspicious_proposal_ids": ["P1"],
                "script_assessments": [],
                "adversarial_checks": [],
                "summary": "Flagged P1",
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _audit_dispatch)
    await session._run_phase2_formalize_and_verify()
    # P1 is SPEC_VERIFIED so bare suspicious_proposal_ids must NOT downgrade it!
    assert p1.verification.status == "VERIFIED"
    assert p1.verification.trust_level == "SPEC_VERIFIED"

    # Now test approve_constraint_spec() recomputing convergence on an unapproved spec
    session.constraint_spec.approved_by_user = False
    p1.verification.trust_level = "SELF_VERIFIED"
    session.winning_proposal_id = "P1"
    session.converged = False
    session.convergence_status = "UNCONFIRMED_CONSENSUS"
    session.approve_constraint_spec()
    assert p1.verification.trust_level == "SPEC_VERIFIED"
    assert session.converged is True
    assert session.convergence_status == "CONVERGED_SPEC_VERIFIED"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p1_30_phase5_preserves_weak_trust_respects_phase4_winner_and_restores_extractions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'p130.db'}")
    try:
        proj = store.create_project(title="Proj", core_question="Q")
        ref = store.upsert_project_reference(
            proj.project_id,
            ArxivPaper(
                arxiv_id="2501.12345",
                title="Ref",
                authors=["A"],
                published="2025-01-01",
                primary_category="hep-th",
                summary="s",
                key_constraint="k",
                url="https://arxiv.org/abs/2501.12345",
            ),
        )
        store.save_reference_extraction(
            PaperExtraction(
                reference_id=ref.reference_id,
                arxiv_id="2501.12345",
                source_format="plain_tex",
                equations=[{"equation_id": "eq1", "latex": "E = mc^2"}],  # type: ignore[list-item]
            )
        )
        session = _live_session(search_mode="standard", store=store, project_id=proj.project_id)
        session.generation = 2
        p1 = _make_prop(
            "P1",
            "MCTS Favorite",
            generation=2,
            average_score=8.0,
            verification=_verified_artifact(),
        )
        p2 = _make_prop(
            "P2",
            "Phase 4 Winner",
            author_id="phenomenologist",
            author_name="Wu",
            generation=2,
            average_score=9.1,
            verification=_verified_artifact(),
        )
        p2.verification.trust_level = "SELF_VERIFIED_WEAK"
        session.proposals.extend([p1, p2])
        session.mcts.ensure_root(session.problem, session._blackboard_dict())
        n1 = session.mcts.add_child_checkpoint(
            node_id="N-P1",
            parent_node_id="root",
            branch_label="P1",
            proposal=p1,
            author_id="theorist",
            author_name="Theory Chair",
            blackboard_snapshot=session._blackboard_dict(),
        )
        n1.intrinsic_value = 0.99
        session.mcts.add_child_checkpoint(
            node_id="N-P2",
            parent_node_id="root",
            branch_label="P2",
            proposal=p2,
            author_id="phenomenologist",
            author_name="Wu",
            blackboard_snapshot=session._blackboard_dict(),
        )
        session.winning_proposal_id = "P2"

        async def _fake_run_verif(code: str, *_a: Any, **_kw: Any) -> VerificationArtifact:
            return _verified_artifact(code)

        async def _phase5_dispatch(_cfg: LLMConfig, _sys: str, user_prompt: str) -> str:
            if "ste100_markdown" in user_prompt:
                return json.dumps({"ste100_markdown": "Plain summary."})
            if "technical_paper_markdown" in user_prompt:
                return json.dumps({"title": "Final Paper", "technical_paper_markdown": "Full paper."})
            if "approved" in user_prompt:
                return json.dumps({"approved": True, "caveats": []})
            return json.dumps({"verified": True, "summary": "ok"})

        monkeypatch.setattr(session, "_run_verification", _fake_run_verif)
        monkeypatch.setattr(session.llm, "_dispatch_provider", _phase5_dispatch)

        await session._run_phase5_synthesize_and_publish()
        # Outside MCTS mode, Phase 5 must NOT overwrite Phase 4 winner P2 with MCTS node P1!
        assert session.winning_proposal_id == "P2"
        assert session.report is not None
        assert session.report.winning_proposal_id == "P2"
        # SELF_VERIFIED_WEAK must be preserved onto final_verification!
        assert session.report.final_verification.trust_level == "SELF_VERIFIED_WEAK"
        assert session.convergence_status == "NOT_CONVERGED"

        await session._flush_persistence()
        restored = DeliberationSession.restore_from_store(session.session_id, store, pace_seconds=0.0)
        assert restored is not None
        assert len(restored.paper_extractions) == 1
        assert restored.paper_extractions[0].arxiv_id == "2501.12345"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# P1-32: Retries, rollback phase_changed, repeat mark_failed, empty gen2, UNAVAILABLE spec
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p1_32_phase3_retry_and_rollback_and_repeat_mark_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_session(search_mode="standard")
    session.phase = PhaseId.FORMALIZE_VERIFY
    session.proposals.extend(
        [
            _make_prop(
                "P1",
                "Prop 1",
                generation=1,
                steps=[DerivationStep(step_number=1, statement="S1", latex="x")],
                verification=_verified_artifact(),
            ),
            _make_prop(
                "P2",
                "Prop 2",
                author_id="phenomenologist",
                author_name="Wu",
                generation=1,
                steps=[DerivationStep(step_number=1, statement="S1", latex="y")],
                verification=_verified_artifact(),
            ),
        ]
    )

    fail_after_one = True
    reviewers_called: list[str] = []

    async def _debate_dispatch(_cfg: LLMConfig, sys_prompt: str, user_prompt: str) -> str:
        if "severity" not in user_prompt.lower():
            return json.dumps({"rebuttal": "Noted.", "resolved": True})
        if fail_after_one and len(reviewers_called) >= 1:
            raise PhaseExecutionError("Simulated mid-round failure")
        reviewers_called.append(sys_prompt.splitlines()[0])
        return json.dumps(
            {
                "target_step_number": 1,
                "severity": "MAJOR",
                "objection": "Check limit",
                "suggested_fix_latex": "x",
                "resolved": False,
            }
        )

    monkeypatch.setenv("VPI_LIVE_LLM_BREAKER_THRESHOLD", "1")
    monkeypatch.setattr(session.llm, "_dispatch_provider", _debate_dispatch)

    with pytest.raises(PhaseExecutionError):
        await session.advance_one_phase()

    # Rollback must restore FORMALIZE_VERIFY and emit phase_changed with rolled_back_from
    assert session.phase == PhaseId.FORMALIZE_VERIFY
    phase_events = [e for e in session.events if e.event_type == "phase_changed"]
    assert phase_events[-1].payload["phase"] == PhaseId.FORMALIZE_VERIFY.value
    assert phase_events[-1].payload["rolled_back_from"] == PhaseId.ADVERSARIAL_DEBATE.value

    # mark_failed reports the actual failed phase (adversarial_debate) and recompiles on repeat failure
    session.mark_failed("first failure", flush=False)
    assert session.report is not None and session.report.is_incomplete is True
    assert "first failure" in session.report.incomplete_notice
    assert "adversarial_debate" in session.report.incomplete_notice
    session.mark_failed("second failure", flush=False)
    assert "second failure" in session.report.incomplete_notice

    # Retry Phase 3: first reviewer is skipped and critique IDs remain unique
    fail_after_one = False
    await session.advance_one_phase()
    assert session.phase == PhaseId.ADVERSARIAL_DEBATE
    ids = [c.critique_id for c in session.critiques]
    assert len(ids) == len(set(ids))
    # Every reviewer posted at most once in round 1
    r1_reviewers = [c.reviewer_id for c in session.critiques if c.round_number == 1]
    assert len(r1_reviewers) == len(set(r1_reviewers))


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p1_32_empty_next_gen_synthesis_raises_and_spec_unavailable_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_session(search_mode="standard")
    session.phase = PhaseId.REFEREE_GATE_VOTE
    session.generation = 1
    prop = _make_prop(
        "P1",
        "Gen 1",
        generation=1,
        verification=_verified_artifact(),
    )
    session.proposals.append(prop)
    session.winning_proposal_id = "P1"

    # Spec check returning UNAVAILABLE must keep status UNAVAILABLE (not FAILED)
    session.constraint_spec = PhysicsConstraintSpec(
        target_variable="RESULT_EXPR",
        checks=[ConstraintCheckSpec(name="c1", description="d", sympy_code="assert True", required=True)],
    )

    def _unavail_sympy(*_a: Any, **_kw: Any) -> ProverCheckResult:
        return ProverCheckResult(
            prover="sympy", engine_used="mock", code="", status="UNAVAILABLE", stdout="", stderr="down", duration_ms=0.0
        )

    monkeypatch.setattr("backend.orchestrator.constraint_spec.run_sympy_check", _unavail_sympy)
    prop.verification.code = "import sympy as sp\nRESULT_EXPR = sp.Integer(1)"
    await session._apply_constraint_spec_check(prop)
    assert prop.verification.status == "UNAVAILABLE"

    # Empty next-gen synthesis must raise PhaseExecutionError and roll back generation
    async def _fail_dispatch(_cfg: LLMConfig, _sys: str, _usr: str) -> str:
        raise RuntimeError("transient outage")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fail_dispatch)
    with pytest.raises(PhaseExecutionError, match="synthesis failed"):
        await session.advance_one_phase()
    assert session.generation == 1
    assert session.phase == PhaseId.REFEREE_GATE_VOTE


# ---------------------------------------------------------------------------
# P1-33: MCTS/Beam/Halving WARNING handling, coupling check, no parent code bleed, max_generations=1
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p1_33_mcts_beam_halving_warning_coupling_no_bleed_and_max_gen_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_session(search_mode="mcts", max_generations=1, mcts_rollouts=1)
    p1 = _make_prop(
        "P1",
        "Parent",
        generation=1,
        core_ansatz_latex=r"\omega = \sqrt{k^2 + m^2}",
        verification=_verified_artifact("import sympy as sp\nassert 1 == 1"),
    )
    session.proposals.append(p1)
    session.mcts.ensure_root(session.problem, session._blackboard_dict())
    parent_node = session.mcts.add_child_checkpoint(
        node_id="N-P1",
        parent_node_id="root",
        branch_label="P1",
        proposal=p1,
        author_id="theorist",
        author_name="Theory Chair",
        blackboard_snapshot=session._blackboard_dict(),
    )

    # Live fallback template must NOT copy parent sympy_code
    tpl = checkpoint_fallback_template(session, parent_node, default_title="Child")
    assert tpl["sympy_code"] == ""
    built = session._build_proposal_from_data(
        proposal_id="P-LIVE-CHECK",
        author_id="theorist",
        author_name="Theory Chair",
        is_scholar=False,
        data={"title": "Child", "core_ansatz_latex": r"E = mc^2"},
        tpl={**tpl, "sympy_code": "assert 1 == 1", "_from_parent_snapshot": True},
    )
    assert built.verification.code == ""

    # MCTS rollout with WARNING must NOT be pruned as FAILED, and max_generations=1 must be respected
    async def _mcts_dispatch(_cfg: LLMConfig, _sys: str, user_prompt: str) -> str:
        if "Score this MCTS branch" in user_prompt:
            return json.dumps({"score": 7.5, "rationale": "warning branch"})
        if "ballots" in user_prompt.lower():
            return json.dumps(
                {
                    "ballots": [
                        {
                            "target_proposal_id": pid,
                            "mathematical_consistency": 8.0,
                            "limiting_case_recovery": 8.0,
                            "empirical_compatibility": 8.0,
                            "falsifiability": 8.0,
                            "rationale": "ok",
                        }
                        for pid in ("P1", "P2", "P-MCTS-1", "P-BEAM-D1-1", "P-SH-R1-1", "P-SH-R1-2")
                    ]
                }
            )
        return json.dumps(
            {
                "title": "Warning Branch",
                "physical_regime": "Relativistic",
                "assumptions": ["Lorentz"],
                "core_ansatz_latex": r"\omega^2 = k^2 + m^2",
                "steps": [{"step_number": 1, "statement": "S", "latex": r"\omega^2 = k^2 + m^2"}],
                "limiting_cases": ["m -> 0"],
                "falsifiable_prediction": "v_g < c",
                "sympy_code": "assert 1 == 1",
            }
        )

    async def _warning_verif(code: str, *_a: Any, **_kw: Any) -> VerificationArtifact:
        return VerificationArtifact(code=code, status="WARNING", trust_level="SELF_VERIFIED_WEAK")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _mcts_dispatch)
    monkeypatch.setattr(session, "_run_verification", _warning_verif)

    await run_automated_mcts_search_batch(session)
    assert session.generation == 1
    mcts_prop = next(p for p in session.proposals if p.proposal_id == "P-MCTS-1")
    assert mcts_prop.verification.status == "WARNING"
    assert mcts_prop.pruned is False

    # Beam search with max_generations=1 must NOT increment generation past 1
    beam_sess = _live_session(search_mode="beam_search", max_generations=1)
    beam_sess.proposals.append(p1.model_copy(deep=True))
    beam_sess.mcts.ensure_root(beam_sess.problem, beam_sess._blackboard_dict())
    monkeypatch.setattr(beam_sess.llm, "_dispatch_provider", _mcts_dispatch)
    monkeypatch.setattr(beam_sess, "_run_verification", _warning_verif)
    await run_beam_search_batch(beam_sess)
    assert beam_sess.generation == 1

    # Sequential Halving must prune replaced contenders when refined child outranks them and run live Phase 4 voting
    sh_sess = _live_session(search_mode="sequential_halving", max_generations=2)
    c1 = _make_prop(
        "P1",
        "Contender 1",
        generation=1,
        average_score=7.2,
        verification=_verified_artifact(),
    )
    c2 = _make_prop(
        "P2",
        "Contender 2",
        author_id="phenomenologist",
        author_name="Wu",
        generation=1,
        average_score=7.0,
        verification=_verified_artifact(),
    )
    sh_sess.proposals.extend([c1, c2])
    sh_sess.mcts.ensure_root(sh_sess.problem, sh_sess._blackboard_dict())
    for c in (c1, c2):
        sh_sess.mcts.add_child_checkpoint(
            node_id=f"N-{c.proposal_id}",
            parent_node_id="root",
            branch_label=c.proposal_id,
            proposal=c,
            author_id=c.author_id,
            author_name=c.author_name,
            blackboard_snapshot=sh_sess._blackboard_dict(),
        )

    phase4_called = False
    orig_p4 = sh_sess._run_phase4_referee_gate_and_vote

    async def _spy_p4() -> None:
        nonlocal phase4_called
        phase4_called = True
        await orig_p4()

    async def _ok_verif(code: str, *_a: Any, **_kw: Any) -> VerificationArtifact:
        return _verified_artifact(code)

    monkeypatch.setattr(sh_sess.llm, "_dispatch_provider", _mcts_dispatch)
    monkeypatch.setattr(sh_sess, "_run_verification", _ok_verif)
    monkeypatch.setattr(sh_sess, "_run_phase4_referee_gate_and_vote", _spy_p4)

    await run_sequential_halving_batch(sh_sess)
    assert phase4_called is True
    assert c1.pruned is True
    assert c2.pruned is True
    # Verify execute_single_mcts_rollout import used
    assert execute_single_mcts_rollout is not None
