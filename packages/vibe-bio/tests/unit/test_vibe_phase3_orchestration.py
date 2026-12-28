"""Unit tests for VIBE Phase 3 MechanismDAG, triangulation, report fallbacks, and plugin hooks."""

from __future__ import annotations

import pytest
from agentic_science_core.contracts import EvidenceDAGProtocol
from agentic_science_sandbox.models import ProverCheckResult, VerificationArtifact
from vibe_bio.mechanism_dag import MechanismDAG, deserialize_mechanism_dag
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.schemas import MechanismStepNode
from vibe_bio.triangulation import assign_bio_methodology_tracks, evaluate_track_convergence


@pytest.mark.unit
def test_mechanism_dag_protocol_and_cycle_detection() -> None:
    dag = MechanismDAG(
        session_id="s-ebna1",
        nodes={
            "s1": MechanismStepNode(
                step_id="s1",
                stage="molecular_event",
                title="EBNA1 DNA binding",
                statement="EBNA1 binds oriP/host loci in BL and cHL.",
                entities_involved=["P03211"],
                evidence_grade="ESTABLISHED",
            ),
            "s2": MechanismStepNode(
                step_id="s2",
                stage="cellular_pathway",
                title="Episome maintenance",
                statement="Maintains EBV episome copy number during B-cell mitosis.",
                depends_on=["s1"],
                evidence_grade="ESTABLISHED",
            ),
        },
    )
    assert isinstance(dag, EvidenceDAGProtocol)
    assert dag.node_count() == 2
    assert dag.has_cycle() is False
    assert dag.missing_dependencies() == []

    roundtripped = deserialize_mechanism_dag(dag.to_dict())
    assert roundtripped.node_count() == 2

    cyclic = MechanismDAG(
        session_id="s-cyc",
        nodes={
            "a": MechanismStepNode(step_id="a", stage="molecular_event", title="A", statement="A", depends_on=["b"]),
            "b": MechanismStepNode(step_id="b", stage="molecular_event", title="B", statement="B", depends_on=["a"]),
        },
    )
    assert cyclic.has_cycle() is True


@pytest.mark.unit
def test_bio_triangulation_tracks_and_convergence_labels() -> None:
    tracks = assign_bio_methodology_tracks(
        {
            "structural_biologist": "formal_theorist",
            "biochemist_modeler": "computational",
            "systems_immunologist": "phenomenologist",
            "referee": "referee",
        }
    )
    assert tracks == {
        "structural_biologist": "structural_evolutionary",
        "biochemist_modeler": "biochemical_kinetic",
        "systems_immunologist": "systems_omics_pathway",
    }

    conv = evaluate_track_convergence({"biochemical_kinetic": 6.0, "structural_evolutionary": 5.5})
    assert conv["converged_in_silico"] is True
    assert conv["trust_tier"] == "TRACKS_CONVERGED_IN_SILICO"

    div = evaluate_track_convergence({"biochemical_kinetic": 6.0, "systems_omics_pathway": -1.2})
    assert div["converged_in_silico"] is False
    assert div["trust_tier"] == "CONTESTED_IN_LITERATURE"


@pytest.mark.unit
def test_vibe_plugin_report_fallbacks_and_dag_hook() -> None:
    plugin = VibeDomainPlugin()
    verif = VerificationArtifact(
        code="assert True",
        status="VERIFIED",
        trust_level="SELF_VERIFIED",
        checks=[
            ProverCheckResult(prover="bio_compute", engine_used="vibe-python-sandbox", code="", status="VERIFIED"),
            ProverCheckResult(prover="bio_kb", engine_used="vibe-bio-gateway", code="", status="VERIFIED"),
            ProverCheckResult(prover="bio_rigor", engine_used="vibe-rigor-gate", code="", status="VERIFIED"),
        ],
    )
    winner = type("DummyWinner", (), {"title": "EBNA1 Latency I Dependency", "proposal_id": "p1"})()

    part1 = plugin.build_ste100_fallback(None, winner, verif)
    part2 = plugin.build_paper_fallback(None, winner, verif)
    assert "DBTL Decision Card" in part1
    assert "hypothesis prioritization, not experimental proof" in part1
    assert "bio_compute" in part2 and "bio_kb" in part2 and "bio_rigor" in part2
    assert "disambiguating control" in part2

    dag = plugin.deserialize_evidence_dag({"session_id": "s1", "nodes": {}})
    assert dag.node_count() == 0
