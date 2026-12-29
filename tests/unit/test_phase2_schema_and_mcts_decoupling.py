"""Unit tests for Phase 2 schema, payload, block-field, and MCTS decoupling."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.core.contracts import RubricAxisSpec
from backend.domains.physics.plugin import PhysicsDomainPlugin
from backend.domains.physics.roster import DEFAULT_PHYSICS_ROSTER
from backend.domains.physics.scoring import compute_physics_proposal_reward
from backend.mcts import MCTSDerivationTree, compute_proposal_reward
from backend.payloads import coerce_ballots
from backend.schemas import (
    DEFAULT_ROSTER,
    AgentProfile,
    ArxivPaper,
    CreateResearcherRequest,
    DualFormatReport,
    LiteratureReference,
    Proposal,
    ProverCheckResult,
    RubricVote,
    VerificationArtifact,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_non_physics_prover_and_verification_code_artifacts_sync() -> None:
    chk = ProverCheckResult(
        prover="rdkit",
        engine_used="rdkit-valency-check",
        code="from rdkit import Chem",
        status="VERIFIED",
    )
    assert chk.prover == "rdkit"

    art = VerificationArtifact(
        code="assert True",
        code_artifacts={"cadabra2": "cdb_code", "lean4": "lean_code", "rdkit": "mol_code"},
    )
    assert art.cadabra_code == "cdb_code"
    assert art.lean4_code == "lean_code"
    assert art.code_artifacts["rdkit"] == "mol_code"

    legacy_art = VerificationArtifact(code="assert True", cadabra_code="c2", lean4_code="l4")
    assert legacy_art.code_artifacts["cadabra2"] == "c2"
    assert legacy_art.code_artifacts["lean4"] == "l4"


@pytest.mark.unit
def test_proposal_domain_payload_and_custom_report_headers() -> None:
    art = VerificationArtifact(code="assert True", status="VERIFIED", trust_level="SPEC_VERIFIED")
    prop = Proposal(
        proposal_id="P-BIO-1",
        title="CRISPR Promoter Design",
        author_id="bio_1",
        author_name="Dr. Bio",
        domain_payload={"organism": "E. coli", "gc_content": 0.52},
        verification=art,
    )
    assert prop.physical_regime == ""
    assert prop.domain_payload["organism"] == "E. coli"

    phys_prop = Proposal(
        proposal_id="P-PHYS-1",
        title="QCD String",
        author_id="theorist",
        author_name="Theory Chair",
        physical_regime="Large-Nc",
        core_ansatz_latex="\\sigma_k",
        limiting_cases=["k=1"],
        verification=art,
    )
    assert phys_prop.domain_payload["physical_regime"] == "Large-Nc"
    assert phys_prop.domain_payload["core_ansatz_latex"] == "\\sigma_k"
    assert phys_prop.domain_payload["limiting_cases"] == ["k=1"]

    report = DualFormatReport(
        title="Bio Report",
        winning_proposal_id="P-BIO-1",
        contributors=["Dr. Bio"],
        generations_completed=1,
        total_llm_calls_used=4,
        ste100_plain_english_markdown="Plain summary.",
        technical_paper_markdown="Technical protocol.",
        final_verification=art,
        ai_disclaimer="Verify all wet-lab protocols independently.",
        report_section_headers={
            "spec": "Phase 0 Biosafety & Design Spec",
            "part1": "Part I — Executive Summary",
            "part2": "Part II — Bioengineering Protocol",
        },
    )
    md = report.to_combined_markdown()
    assert "## Part I — Executive Summary" in md
    assert "## Part II — Bioengineering Protocol" in md
    assert "Verify all wet-lab protocols independently." in md


@pytest.mark.unit
def test_rubric_vote_dynamic_axes_and_legacy_compatibility() -> None:
    legacy = RubricVote(
        voter_id="v1",
        voter_name="Voter 1",
        target_proposal_id="P1",
        generation=1,
        mathematical_consistency=8.0,
        limiting_case_recovery=7.0,
        empirical_compatibility=9.0,
        falsifiability=8.0,
        rationale="Solid.",
    )
    assert legacy.raw_total == 8.0
    assert legacy.axes["mathematical_consistency"] == 8.0

    dynamic = RubricVote(
        voter_id="v2",
        voter_name="Voter 2",
        target_proposal_id="P2",
        generation=1,
        axes={"synthetic_feasibility": 9.0, "safety": 6.0},
        rationale="Good yield, moderate hazard.",
    )
    dynamic.validate_against_axes(
        [
            RubricAxisSpec(axis_id="synthetic_feasibility", label="Feasibility", weight=1.0),
            RubricAxisSpec(axis_id="safety", label="Safety", weight=2.0),
        ]
    )
    assert dynamic.raw_total == 7.0

    with pytest.raises(ValidationError):
        RubricVote(
            voter_id="v3",
            voter_name="Voter 3",
            target_proposal_id="P3",
            generation=1,
            rationale="Missing axes",
        )


@pytest.mark.unit
def test_dynamic_ballot_coercion_and_physics_plugin_payloads() -> None:
    plugin = PhysicsDomainPlugin()
    assert "proposal" in plugin.block_fields()
    assert "proposal" in plugin.json_schemas()
    assert "constraint_spec" in plugin.json_schemas()

    raw = [
        {
            "target_proposal_id": "P-1",
            "axes": {"yield": 8.5, "toxicity": "bad"},
            "rationale": "Looks promising.",
        }
    ]
    defaults = {"P-1": {"axes": {"yield": 5.0, "toxicity": 7.0}, "rationale": "default"}}
    coerced = coerce_ballots(raw, defaults, axis_ids=("yield", "toxicity"))
    assert coerced["P-1"]["axes"] == {"yield": 8.5, "toxicity": 7.0}
    assert coerced["P-1"]["rationale"] == "Looks promising."


@pytest.mark.unit
def test_generalized_zone_role_roster_and_literature_reference() -> None:
    req = CreateResearcherRequest(
        agent_id="chemist_1",
        name="Dr. Curie",
        role_title="Synthetic Chemist",
        specialty="Catalysis",
        role="synthetic_chemist",
        home_zone="synthesis_bench",
        initials="MC",
    )
    assert req.role == "synthetic_chemist"
    assert req.home_zone == "synthesis_bench"

    profile = AgentProfile(
        agent_id="chemist_1",
        name="Dr. Curie",
        role_title="Synthetic Chemist",
        specialty="Catalysis",
        home_zone="synthesis_bench",
        avatar_color="#60a5fa",
        initials="MC",
        role="synthetic_chemist",
    )
    assert profile.home_zone == "synthesis_bench"
    assert DEFAULT_ROSTER == DEFAULT_PHYSICS_ROSTER
    assert ArxivPaper is LiteratureReference


@pytest.mark.unit
def test_mcts_reward_scorer_injection_and_zero_physics_provers_in_mcts() -> None:
    mcts_source = (ROOT / "backend" / "mcts.py").read_text(encoding="utf-8")
    assert "cadabra2" not in mcts_source
    assert "lean4" not in mcts_source

    prop = Proposal(
        proposal_id="P-1",
        title="Test",
        author_id="a1",
        author_name="Agent 1",
        average_score=8.0,
        verification=VerificationArtifact(
            code="assert True",
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            checks=[
                ProverCheckResult(prover="cadabra2", engine_used="cadabra2-native", code="c", status="VERIFIED"),
                ProverCheckResult(prover="lean4", engine_used="lean4-native", code="l", status="VERIFIED"),
            ],
        ),
    )
    # Physics scorer adds +0.03 each for cadabra2 and lean4; generic core scorer does not.
    assert compute_physics_proposal_reward(prop) == pytest.approx(compute_proposal_reward(prop) + 0.06, abs=1e-4)

    custom_tree = MCTSDerivationTree(session_id="s-custom", reward_scorer=lambda _p: 0.42)
    custom_tree.ensure_root("problem", {})
    node = custom_tree.add_child_checkpoint(
        node_id="N-1",
        parent_node_id="root",
        branch_label="Branch 1",
        proposal=prop,
        author_id="a1",
        author_name="Agent 1",
        blackboard_snapshot={},
    )
    assert node.intrinsic_value == 0.42
    assert custom_tree.score_proposal(prop) == 0.42
