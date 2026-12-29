"""Unit tests for VIBE Pillar 3 MechanismDAG weakest-link bottlenecks, context-aware contradictions, and plan rigor."""

from __future__ import annotations

import pytest
from agentic_science_core.schemas import LiteratureReference
from pydantic import ValidationError
from vibe_bio.bio_gateway import BioGatewayCache, BioGatewayClient, build_ebna1_offline_fixtures
from vibe_bio.mechanism_dag import MechanismDAG, deserialize_mechanism_dag
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan, MechanismStepNode
from vibe_bio.verifiers import (
    detect_literature_contradictions,
    extract_claim_context,
    verify_rigor_and_safety,
)


def _offline_gateway() -> BioGatewayClient:
    return BioGatewayClient(
        cache=BioGatewayCache(":memory:"),
        offline_fixtures=build_ebna1_offline_fixtures(),
        allow_network=False,
    )


def _base_plan(**overrides: object) -> ExperimentalValidationPlan:
    data: dict[str, object] = {
        "assay_type": "Dose-response viability + episome qPCR",
        "model_system": "Isogenic EBV+ vs EBV- Akata BL pair",
        "perturbation": "EBNA1 DBD inhibitor",
        "positive_control": "MYC knockdown",
        "negative_control": "DMSO vehicle",
        "dominant_confounder": "Non-specific compound cytotoxicity",
        "disambiguating_control": "Matched EBV-negative lymphoma counter-screen",
        "quantitative_readout": "IC50 ratio (EBV- / EBV+)",
        "falsification_criterion": "IC50 ratio < 2.0x",
        "abort_threshold": "Halt if EBV- selectivity ratio < 1.5x",
    }
    data.update(overrides)
    return ExperimentalValidationPlan.model_validate(data)


@pytest.mark.unit
def test_mechanism_dag_weakest_link_propagation_bottleneck_and_roundtrip() -> None:
    dag = MechanismDAG(
        session_id="s-bottleneck",
        nodes={
            "M1": MechanismStepNode(
                step_id="M1",
                stage="molecular_event",
                title="EBNA1 DBD occupancy",
                statement="Inhibitor binds EBNA1 DBD.",
                evidence_grade="ESTABLISHED",
                trust_tier="CONSISTENT_WITH_PUBLIC_KB",
                verification_status="VERIFIED",
            ),
            "M2": MechanismStepNode(
                step_id="M2",
                stage="cellular_pathway",
                title="OriP episome maintenance loss",
                statement="Loss of EBNA1 binding depletes episomes.",
                depends_on=["M1"],
                evidence_grade="HYPOTHESIZED",
                edge_evidence_grades={"M1": "HYPOTHESIZED"},
                trust_tier="UNVERIFIED",
                verification_status="PENDING",
            ),
            "M3": MechanismStepNode(
                step_id="M3",
                stage="physiological_phenotype",
                title="MYC transcriptional collapse",
                statement="Episome loss reduces MYC-driven proliferation.",
                depends_on=["M2"],
                evidence_grade="ESTABLISHED",
                trust_tier="MODEL_CONSERVATION_CHECKED",
                verification_status="VERIFIED",
            ),
            "M4": MechanismStepNode(
                step_id="M4",
                stage="assay_readout",
                title="Selective BL viability drop",
                statement="IC50 selectivity >= 5x in EBV+ vs EBV-.",
                depends_on=["M3"],
                evidence_grade="ESTABLISHED",
                trust_tier="UNCERTAINTY_QUANTIFIED",
                verification_status="VERIFIED",
            ),
            "M5": MechanismStepNode(
                step_id="M5",
                stage="assay_readout",
                title="Episome qPCR readout",
                statement="qPCR copy number drops >= 50%.",
                depends_on=["M2"],
                evidence_grade="INFERRED",
                trust_tier="MODEL_CONSERVATION_CHECKED",
                verification_status="VERIFIED",
            ),
        },
    )

    prop_grades, prop_tiers = dag.propagate_evidence_grades()
    assert prop_grades["M1"] == "ESTABLISHED"
    assert prop_grades["M2"] == "HYPOTHESIZED"
    # Weakest-link propagation pulls M3, M4, M5 down to HYPOTHESIZED / UNVERIFIED
    assert prop_grades["M3"] == "HYPOTHESIZED"
    assert prop_grades["M4"] == "HYPOTHESIZED"
    assert prop_grades["M5"] == "HYPOTHESIZED"
    assert prop_tiers["M4"] == "UNVERIFIED"

    report = dag.analyze_bottlenecks()
    assert report.bottleneck_edge is not None
    assert report.bottleneck_edge.source_id == "M1"
    assert report.bottleneck_edge.target_id == "M2"
    assert report.bottleneck_edge.downstream_reach == 4
    assert report.weakest_overall_grade == "HYPOTHESIZED"
    assert "M1 -> M2" in report.summary

    # Round-trip persistence preserves edge_evidence_grades and bottleneck analysis
    restored = deserialize_mechanism_dag(dag.to_dict())
    assert restored.has_cycle() is False
    assert restored.nodes["M2"].edge_evidence_grades == {"M1": "HYPOTHESIZED"}
    restored_report = restored.analyze_bottlenecks()
    assert restored_report.bottleneck_edge is not None
    assert (restored_report.bottleneck_edge.source_id, restored_report.bottleneck_edge.target_id) == ("M1", "M2")


@pytest.mark.unit
def test_context_aware_contradiction_distinguishes_true_vs_context_divergence() -> None:
    # 1. True mechanistic contradiction in matching context (human Burkitt Latency I viability)
    p_true_a = LiteratureReference(
        arxiv_id="PMID:10000001",
        title="EBNA1 is essential for human Burkitt lymphoma Latency I survival",
        authors=["A"],
        published="2023",
        primary_category="bio:MED",
        summary="In human Akata Burkitt Latency I cells, EBNA1 promotes viability.",
        url="https://pubmed.ncbi.nlm.nih.gov/10000001/",
    )
    p_true_b = LiteratureReference(
        arxiv_id="PMID:10000002",
        title="EBNA1 is dispensable for human Burkitt lymphoma Latency I viability",
        authors=["B"],
        published="2024",
        primary_category="bio:MED",
        summary="In human Akata Burkitt Latency I clones, EBNA1 depletion fails to affect viability.",
        url="https://pubmed.ncbi.nlm.nih.gov/10000002/",
    )
    rep_true = detect_literature_contradictions([p_true_a, p_true_b])
    assert rep_true.contested is True
    assert rep_true.true_contradiction_count >= 1
    assert rep_true.context_divergence_count == 0
    ebna_finding = next(f for f in rep_true.findings if f.shared_entity == "EBNA1")
    assert ebna_finding.classification == "TRUE_CONTRADICTION"
    assert ebna_finding.divergent_dimensions == []

    # 2. Context-dependent divergence: human Latency I single-cell RNA-seq vs mouse Latency II bulk RNA-seq
    p_ctx_a = LiteratureReference(
        arxiv_id="PMID:20000001",
        title="EBNA1 activates MYC in human Burkitt Latency I single-cell RNA-seq",
        authors=["C"],
        published="2023",
        primary_category="bio:MED",
        summary="Single-cell RNA-seq of human Burkitt Latency I shows EBNA1 increases MYC.",
        url="https://pubmed.ncbi.nlm.nih.gov/20000001/",
    )
    p_ctx_b = LiteratureReference(
        arxiv_id="PMID:20000002",
        title="EBNA1 fails to activate MYC in murine Hodgkin Latency II bulk RNA-seq",
        authors=["D"],
        published="2024",
        primary_category="bio:MED",
        summary="Bulk RNA-seq in mouse Hodgkin Latency II shows EBNA1 has no effect on MYC.",
        url="https://pubmed.ncbi.nlm.nih.gov/20000002/",
    )
    ctx_a = extract_claim_context(p_ctx_a.title + " " + p_ctx_a.summary)
    ctx_b = extract_claim_context(p_ctx_b.title + " " + p_ctx_b.summary)
    assert ctx_a.organism == "human" and ctx_b.organism == "mouse"
    assert ctx_a.latency_or_state == "latency_i" and ctx_b.latency_or_state == "latency_ii"
    assert ctx_a.assay_type == "single_cell_rnaseq" and ctx_b.assay_type == "bulk_rnaseq"

    rep_ctx = detect_literature_contradictions([p_ctx_a, p_ctx_b])
    assert rep_ctx.contested is True
    assert rep_ctx.context_divergence_count >= 1
    div_finding = next(f for f in rep_ctx.findings if f.shared_entity == "EBNA1")
    assert div_finding.classification == "CONTEXT_DEPENDENT_DIVERGENCE"
    assert any("organism" in d for d in div_finding.divergent_dimensions)
    assert any("latency_or_state" in d for d in div_finding.divergent_dimensions)
    assert any("assay_type" in d for d in div_finding.divergent_dimensions)


@pytest.mark.unit
async def test_validation_plan_enforces_step_binding_numeric_abort_counterscreen_and_power() -> None:
    gw = _offline_gateway()
    dag = MechanismDAG(
        session_id="s-plan",
        nodes={
            "M1": MechanismStepNode(step_id="M1", title="Binding", statement="Binding"),
            "M2": MechanismStepNode(step_id="M2", title="Episome loss", statement="Loss", depends_on=["M1"]),
        },
    )

    # 1. Rejects non-numeric abort threshold & non-distinct counter-screen
    bad_plan = _base_plan(
        abort_threshold="Stop if toxicity looks unacceptable",
        disambiguating_control="DMSO vehicle",
    )
    res_bad = await verify_rigor_and_safety(
        session_id="s-plan",
        phase="phase2_verify",
        citations=["PMID:30190596"],
        validation_plan=bad_plan,
        mechanism_dag=dag,
        enforce_quantitative_completeness=True,
        payload={"problem": "EBNA1 validation"},
        gateway=gw,
    )
    assert res_bad.status == "FAILED"
    assert "numeric go/no-go bound" in res_bad.stderr
    assert "distinct from the vehicle negative_control" in res_bad.stderr
    assert "target_step_id" in res_bad.stderr
    assert "power_analysis_code" in res_bad.stderr

    # 2. Rejects unknown target_step_id & failing power_analysis_code
    wrong_step_plan = _base_plan(
        target_step_id="M99",
        power_analysis_code="n_per_group = 2\nassert n_per_group >= 6, 'underpowered'\n",
    )
    res_wrong = await verify_rigor_and_safety(
        session_id="s-plan",
        phase="phase2_verify",
        citations=["PMID:30190596"],
        validation_plan=wrong_step_plan,
        mechanism_dag=dag,
        enforce_quantitative_completeness=True,
        payload={"problem": "EBNA1 validation"},
        gateway=gw,
    )
    assert res_wrong.status == "FAILED"
    assert "not found in MechanismDAG" in res_wrong.stderr
    assert "power analysis failed in bio_compute" in res_wrong.stderr

    # 3. Passes with valid step binding, numeric abort, distinct counter-screen, and passing power check
    good_plan = _base_plan(
        target_step_id="M2",
        planned_sample_size=6,
        target_effect_size=2.0,
        power_analysis_code=(
            "n = 6\n"
            "effect_d = 2.0\n"
            "z_alpha = 1.96\n"
            "ncp = effect_d * ((n / 2.0) ** 0.5)\n"
            "assert ncp > z_alpha + 0.84, f'Underpowered: ncp={ncp:.2f}'\n"
        ),
    )
    res_ok = await verify_rigor_and_safety(
        session_id="s-plan",
        phase="phase2_verify",
        citations=["PMID:30190596"],
        validation_plan=good_plan,
        mechanism_dag=dag,
        enforce_quantitative_completeness=True,
        payload={"problem": "EBNA1 validation"},
        gateway=gw,
    )
    assert res_ok.status == "VERIFIED", res_ok.stderr
    assert "bound to MechanismStepNode 'M2'" in res_ok.stdout
    assert "power check verified in bio_compute" in res_ok.stdout


@pytest.mark.unit
async def test_review_fixes_multi_paper_negations_pdac_bounds_cycles_and_plugin_forwarding() -> None:
    # 1. 3+ papers: (p1, p2) is context divergence, (p1, p3) is TRUE_CONTRADICTION -> must surface TRUE_CONTRADICTION
    p1 = LiteratureReference(
        arxiv_id="PMID:30000001",
        title="EBNA1 activates MYC in human Burkitt Latency I",
        authors=["A"],
        published="2023",
        primary_category="bio:MED",
        summary="EBNA1 promotes survival in human Burkitt Latency I.",
        url="https://pubmed.ncbi.nlm.nih.gov/30000001/",
    )
    p2 = LiteratureReference(
        arxiv_id="PMID:30000002",
        title="EBNA1 failed to activate MYC in mouse Hodgkin Latency II",
        authors=["B"],
        published="2024",
        primary_category="bio:MED",
        summary="EBNA1 did not enhance viability in murine Hodgkin Latency II.",
        url="https://pubmed.ncbi.nlm.nih.gov/30000002/",
    )
    p3 = LiteratureReference(
        arxiv_id="PMID:30000003",
        title="EBNA1 did not drive MYC in human Burkitt Latency I",
        authors=["C"],
        published="2024",
        primary_category="bio:MED",
        summary="EBNA1 failed to increase survival in human Burkitt Latency I.",
        url="https://pubmed.ncbi.nlm.nih.gov/30000003/",
    )
    assert extract_claim_context(p2.title + " " + p2.summary).direction == "negative"
    assert extract_claim_context(p3.title + " " + p3.summary).direction == "negative"
    rep_3 = detect_literature_contradictions([p1, p2, p3])
    ebna_f = next(f for f in rep_3.findings if f.shared_entity == "EBNA1")
    assert ebna_f.classification == "TRUE_CONTRADICTION"
    assert ebna_f.paper_b == "PMID:30000003"

    # 2. PDAC vs NSCLC separation, multi-context overlap, and tightened single-cell RNA-seq regex
    pdac_ctx = extract_claim_context("KRAS drives MIA PaCa-2 PDAC single-cell imaging viability.")
    nsclc_ctx = extract_claim_context("KRAS drives H358 NSCLC viability.")
    assert pdac_ctx.cell_line_or_model == "pdac"
    assert nsclc_ctx.cell_line_or_model == "nsclc"
    assert pdac_ctx.assay_type != "single_cell_rnaseq"

    multi_org = LiteratureReference(
        arxiv_id="PMID:30000004",
        title="KRAS promotes growth in human and mouse models",
        authors=["D"],
        published="2024",
        primary_category="bio:MED",
        summary="KRAS increases viability across human and mouse lines.",
        url="https://pubmed.ncbi.nlm.nih.gov/30000004/",
    )
    mouse_only = LiteratureReference(
        arxiv_id="PMID:30000005",
        title="KRAS failed to promote growth in mouse models",
        authors=["E"],
        published="2024",
        primary_category="bio:MED",
        summary="KRAS did not increase viability in mice.",
        url="https://pubmed.ncbi.nlm.nih.gov/30000005/",
    )
    rep_overlap = detect_literature_contradictions([multi_org, mouse_only])
    kras_f = next(f for f in rep_overlap.findings if f.shared_entity == "KRAS")
    assert kras_f.classification == "TRUE_CONTRADICTION"

    # 3. Tightened numeric abort threshold rejects "EBNA-1" and "Day 3"
    gw = _offline_gateway()
    for bogus_abort in ("Halt if EBNA-1 fails", "Stop on Day 3"):
        res_bogus = await verify_rigor_and_safety(
            session_id="s-bogus",
            phase="phase2_verify",
            citations=["PMID:30190596"],
            validation_plan=_base_plan(abort_threshold=bogus_abort),
            payload={"problem": "EBNA1"},
            gateway=gw,
        )
        assert res_bogus.status == "FAILED"
        assert "numeric go/no-go bound" in res_bogus.stderr

    # 4. Pydantic bounds on planned_sample_size and target_effect_size
    with pytest.raises(ValidationError):
        _base_plan(planned_sample_size=0)
    with pytest.raises(ValidationError):
        _base_plan(target_effect_size=0.0)

    # 5. Cyclic DAG raises ValueError in propagate_evidence_grades, duplicate depends_on deduplicated
    cyc = MechanismDAG(
        session_id="s-cyc",
        nodes={
            "A": MechanismStepNode(step_id="A", title="A", statement="A", depends_on=["B"]),
            "B": MechanismStepNode(step_id="B", title="B", statement="B", depends_on=["A"]),
        },
    )
    with pytest.raises(ValueError, match="cycle"):
        cyc.propagate_evidence_grades()

    dup_dag = MechanismDAG(
        session_id="s-dup",
        nodes={
            "M1": MechanismStepNode(step_id="M1", title="M1", statement="M1"),
            "M2": MechanismStepNode(step_id="M2", title="M2", statement="M2", depends_on=["M1", "M1"]),
        },
    )
    assert len(dup_dag.analyze_bottlenecks().edges) == 1

    # 6. VibeDomainPlugin.verify_proposal forwards mechanism_dag, enforce_quantitative_completeness, and papers
    plugin = VibeDomainPlugin()
    art = await plugin.verify_proposal(
        "baseline_ratio = 50.0\nRESULT_METRIC = baseline_ratio\nassert RESULT_METRIC > 1.0\n",
        entities=[CanonicalBioEntity(entity_type="gene", symbol_or_name="MYC", registry="HGNC", accession="HGNC:7553")],
        citations=["PMID:30190596"],
        validation_plan=_base_plan(),
        mechanism_dag=dup_dag,
        enforce_quantitative_completeness=True,
        papers=[p1, p3],
        run_sensitivity_sweep=False,
    )
    assert art.status == "FAILED"
    assert "target_step_id" in art.stderr
    assert "power_analysis_code" in art.stderr
