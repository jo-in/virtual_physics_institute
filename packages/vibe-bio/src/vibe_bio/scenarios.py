"""Preset benchmark scenarios for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

from typing import Any

from .schemas import (
    BioConstraintSpec,
    BioDecisionCard,
    BioFrozenCheck,
    CanonicalBioEntity,
    ExperimentalValidationPlan,
)

EBNA1_BL_CHL_KEY = "ebna1_bl_vs_chl"

EBNA1_BL_CHL_SPEC = BioConstraintSpec(
    title="EBNA1 Mechanisms in Burkitt Lymphoma (Latency I) vs. Classical Hodgkin Lymphoma (Latency II)",
    ncbi_taxid=9606,
    organism_name="Homo sapiens",
    tissue_uberon_id="UBERON:0000029",  # lymph node
    cell_type_cl_id="CL:0000236",  # B cell
    compartment="nucleus",
    canonical_entities=[
        CanonicalBioEntity(
            entity_type="gene",
            symbol_or_name="MYC",
            registry="HGNC",
            accession="HGNC:7553",
            notes="Canonical driver translocation target in classic Burkitt lymphoma.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="USP7",
            registry="UniProt",
            accession="Q93009",
            notes="Human ubiquitin-specific protease interacting with EBNA1 and competing with p53.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="TP53",
            registry="UniProt",
            accession="P04637",
            notes="Tumor suppressor modulated indirectly via EBNA1-USP7 competition.",
        ),
        CanonicalBioEntity(
            entity_type="virus_strain",
            symbol_or_name="EBV (Human gammaherpesvirus 4, B95-8 ref)",
            registry="NCBI_Tax",
            accession="10376",
            notes="Explicitly declare strain when reporting EBNA1 residue numbering.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="EBNA1 (B95-8)",
            registry="UniProt",
            accession="P03211",
            notes="Only EBNA consistently expressed in both Latency I BL and Latency II cHL.",
        ),
    ],
    physiological_bounds={
        "temperature_K": "310.15",
        "pH": "7.2-7.4",
        "bl_latency_program": "Latency I (EBNA1 only; Wp-restricted BL variant expresses EBNA3A/B/C/LP + BHRF1)",
        "chl_latency_program": "Latency II (EBNA1 + LMP1 + LMP2A/B)",
    },
    target_observable="Selective dependency fold-change (EBV+ vs. EBV- matched lymphoma lines)",
    target_variable="RESULT_METRIC",
    frozen_checks=[
        BioFrozenCheck(
            check_id="latency_program_consistency",
            category="entity_ontology_grounding",
            code_or_rule="BL classic must NOT claim EBNA2/LMP1 expression; cHL must account for LMP1/LMP2A co-expression.",
            comparison="exact",
            severity="ERROR",
            description="Prevents Latency I / II / III conflation.",
        ),
        BioFrozenCheck(
            check_id="ebna1_strain_numbering",
            category="sequence_residue_grounding",
            code_or_rule="Residue coordinates must specify EBV strain (e.g., B95-8 UniProt P03211) because Gly-Ala repeat length varies.",
            comparison="exact",
            severity="ERROR",
            description="Prevents cross-strain residue index shifts.",
        ),
        BioFrozenCheck(
            check_id="ebv_negative_counterscreen",
            category="assay_control_rigor",
            code_or_rule="Experimental plan must include an EBV-negative matched lymphoma counter-screen for off-target toxicity.",
            comparison="exact",
            severity="ERROR",
            description="Rules out non-specific cytotoxicity confounding EBNA1 perturbation readouts.",
        ),
    ],
    frozen=True,
    authored_by="vibe-preset",
)

EBNA1_BL_CHL_DECISION_CARD = BioDecisionCard(
    hypothesis_summary=(
        "EBNA1 represents the cleanest shared viral vulnerability across classic Burkitt lymphoma "
        "(Latency I) and classical Hodgkin lymphoma (Latency II), but MYC dosage in BL and LMP1/LMP2A "
        "co-expression plus TME dilution in cHL create distinct confounders that require EBV-negative "
        "counter-screens and cell-type-resolved measurements."
    ),
    trust_tier="CONTESTED_IN_LITERATURE",
    contradictions_and_unknowns=[
        "Classic BL expresses only EBNA1 (Latency I), whereas Wp-restricted BL also expresses EBNA3A/B/C/LP + BHRF1; cell-line mislabeling confounds literature comparisons.",
        "In cHL, bulk RNA-seq heavily dilutes rare Reed-Sternberg (HRS) cells (~1% of tumor mass) with TME immune transcripts.",
        "Relative contribution of EBNA1 episome loss vs. direct host-chromatin/MYC-axis modulation vs. USP7-p53 competition varies by cell line and MYC status.",
    ],
    top_failure_modes=[
        "Off-target cytotoxicity of EBNA1 small-molecule inhibitors appearing as selective BL/cHL death without an EBV-negative matched control.",
        "Conflating Latency I/II/III expression programs across cell lines (e.g., assuming EBNA2 or LMP1 is expressed in classic BL).",
        "Cross-strain EBNA1 residue numbering mismatch (B95-8 vs. Akata/Mutu) when interpreting structural/binding-site mutations.",
    ],
    fragile_parameters=[
        "Intracellular free inhibitor concentration vs. EBNA1 nuclear occupancy Kd",
        "Baseline MYC expression fold-change across EBV+ vs. EBV- BL pairs",
        "HRS-cell fraction in cHL bulk transcriptomic cohorts",
    ],
    next_decisive_experiment=ExperimentalValidationPlan(
        assay_type="Dose-response viability + episome copy-number qPCR + cleaved-caspase readout",
        model_system="Isogenic EBV+ vs. EBV- BL pairs (e.g., Akata, Mutu I) paired with latency-typed verification",
        perturbation="EBNA1 DNA-binding domain inhibitor (e.g., VK-2019 class) or inducible CRISPRi/degron",
        positive_control="Validated MYC-suppression or reference apoptosis control in both EBV+ and EBV- lines",
        negative_control="Vehicle (DMSO) and non-targeting sgRNA",
        dominant_confounder="Non-specific compound cytotoxicity or MYC-level drift independent of EBNA1 depletion",
        disambiguating_control="Matched EBV-negative lymphoma counter-screen + MYC protein/RT-qPCR quantification + RT-qPCR confirmation of Latency I (EBNA1+, EBNA2-, LMP1-)",
        quantitative_readout="IC50 ratio (EBV- / EBV+) and EBV episome copy-number loss prior to viability drop",
        falsification_criterion="IC50 ratio < 2x between EBV+ and matched EBV- lines, or viability drops without prior episome/target engagement.",
        abort_threshold="Halt expansion to cHL models if EBV- counter-screen shows comparable toxicity (ratio < 1.5x) or latency typing reveals Latency III drift.",
        replicates_and_power=">= 3 biological replicates x 3 technical replicates per dose point; power analysis tied to pilot CV.",
        estimated_cost_time_note="Low-moderate (~2-3 weeks in established BL lines prior to any primary/cHL co-culture work).",
    ),
)

PRESET_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "key": EBNA1_BL_CHL_KEY,
        "title": "EBNA1 in Burkitt Lymphoma vs. Classical Hodgkin Lymphoma",
        "subfield": "cancer_virology_comparative_mechanisms",
        "problem": (
            "Compare the mechanistic role, viral latency constraints, and selective targetability of "
            "EBNA1 in classic Burkitt lymphoma (Latency I) versus classical Hodgkin lymphoma (Latency II). "
            "Explicitly separate established facts from contested/unknown parameters, identify dominant "
            "confounders (MYC dosage in BL, LMP1/LMP2A co-expression and HRS dilution in cHL, Wp-restricted "
            "BL variants, and cross-strain EBNA1 numbering), and propose the smallest decisive validation "
            "experiment with an EBV-negative counter-screen."
        ),
        "spec": EBNA1_BL_CHL_SPEC.model_dump(),
        "decision_card": EBNA1_BL_CHL_DECISION_CARD.model_dump(),
    },
)

_SCENARIO_MAP: dict[str, dict[str, Any]] = {item["key"]: item for item in PRESET_SCENARIOS}


def is_preset_scenario(scenario_key: str) -> bool:
    return scenario_key in _SCENARIO_MAP


def get_preset_scenarios() -> dict[str, dict[str, Any]]:
    return {key: dict(val) for key, val in _SCENARIO_MAP.items()}


def _build_vibe_blueprint_scaffold(
    scenario_key: str,
    problem: str,
    *,
    spec: dict[str, Any],
    decision_card: dict[str, Any],
) -> dict[str, Any]:
    """Return a VIBE blueprint dict containing all keys required by core orchestrator phases."""
    proposer_slots = (
        ("P1", "structural_biologist", "Dr. Structural Bio", False),
        ("P2", "biochemist_modeler", "Dr. Quant Bio", False),
        ("P3", "systems_immunologist", "Dr. Systems Immuno", False),
        ("P4", "scholar_1", "Dr. Wildcard Fellow", True),
    )
    proposals_gen1 = [
        {
            "proposal_id": pid,
            "author_id": aid,
            "author_name": name,
            "is_wildcard_scholar": is_scholar,
            "title": f"Bioengineering Proposal {pid}: {problem[:80]}",
            "physical_regime": "Biological context (awaiting live LLM formulation)",
            "assumptions": [],
            "core_ansatz_latex": "",
            "steps": [],
            "limiting_cases": [],
            "falsifiable_prediction": "",
            "sympy_code": "",
            "cadabra_code": "",
            "lean4_code": "",
        }
        for pid, aid, name, is_scholar in proposer_slots
    ]
    return {
        "scenario_key": scenario_key,
        "problem": problem,
        "spec": spec,
        "decision_card": decision_card,
        "proposals_gen1": proposals_gen1,
        "critiques": [],
        "gen2_refined_proposal": {
            "proposal_id": "P1-G2",
            "author_id": "structural_biologist",
            "author_name": "Dr. Structural Bio",
            "is_wildcard_scholar": False,
            "title": f"Refined Biological Framework: {problem[:72]}",
            "physical_regime": "Biological context (awaiting live LLM formulation)",
            "assumptions": [],
            "core_ansatz_latex": "",
            "steps": [],
            "limiting_cases": [],
            "falsifiable_prediction": "",
            "sympy_code": "",
            "cadabra_code": "",
            "lean4_code": "",
        },
        "ste100_report": (
            f"### 1. Problem Studied\n{problem}\n\n"
            "No live DBTL Decision Card summary was generated for this session."
        ),
        "technical_paper": (
            f"### Abstract\n{problem}\n\n"
            "No live mechanistic analysis report was generated for this session."
        ),
    }


def get_benchmark_blueprint(scenario_key: str, problem: str) -> dict[str, Any]:
    scenario = _SCENARIO_MAP.get(scenario_key)
    if scenario is not None:
        return _build_vibe_blueprint_scaffold(
            scenario_key,
            problem or scenario["problem"],
            spec=dict(scenario["spec"]),
            decision_card=dict(scenario["decision_card"]),
        )
    return get_custom_problem_scaffold(problem)


def get_custom_problem_scaffold(problem: str) -> dict[str, Any]:
    return _build_vibe_blueprint_scaffold(
        "custom",
        problem,
        spec=BioConstraintSpec(title=problem[:120] or "Custom VIBE Bioengineering Problem").model_dump(),
        decision_card=BioDecisionCard(hypothesis_summary=problem[:300]).model_dump(),
    )
