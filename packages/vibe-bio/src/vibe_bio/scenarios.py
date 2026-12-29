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
KRAS_G12C_KEY = "kras_g12c_covalent_escape"
ECOLI_TYR_KEY = "ecoli_tyrosine_feedback_relief"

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
        target_step_id="M2",
        replicates_and_power=">= 3 biological replicates x 3 technical replicates per dose point; power analysis tied to pilot CV.",
        planned_sample_size=6,
        target_effect_size=2.0,
        power_analysis_code=(
            "n_per_group = 6\n"
            "effect_d = 2.0\n"
            "ncp = effect_d * ((n_per_group / 2.0) ** 0.5)\n"
            "assert ncp > 2.80, f'Underpowered: ncp={ncp:.2f}'\n"
        ),
        estimated_cost_time_note="Low-moderate (~2-3 weeks in established BL lines prior to any primary/cHL co-culture work).",
    ),
)

KRAS_G12C_SPEC = BioConstraintSpec(
    title="KRAS G12C GDP-State Covalent Trapping & Adaptive RTK-SHP2-SOS1 Reactivation",
    ncbi_taxid=9606,
    organism_name="Homo sapiens",
    tissue_uberon_id="UBERON:0002048",  # lung
    cell_type_cl_id="CL:0000066",  # epithelial cell
    compartment="plasma membrane inner leaflet",
    canonical_entities=[
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="KRAS4B (G12C)",
            registry="UniProt",
            accession="P01116",
            mutations=["G12C"],
            notes="Canonical codon 12 Gly->Cys creates nucleophilic switch-II covalent target.",
        ),
        CanonicalBioEntity(
            entity_type="gene",
            symbol_or_name="KRAS",
            registry="HGNC",
            accession="HGNC:6407",
            notes="Human KRAS proto-oncogene.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="SHP2 (PTPN11)",
            registry="UniProt",
            accession="Q06124",
            notes="Phosphatase mediating RTK-driven SOS1 activation and adaptive MAPK rebound.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="SOS1",
            registry="UniProt",
            accession="Q07889",
            notes="RAS guanine nucleotide exchange factor accelerating GDP->GTP cycling.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="KRAS G12C-sotorasib GDP complex",
            registry="PDB",
            accession="6OIM",
            notes="Crystal structure confirming switch-II pocket binding in GDP-bound state.",
        ),
    ],
    physiological_bounds={
        "temperature_K": "310.15",
        "pH": "7.2-7.4",
        "k_hyd_min_inv": "0.01-0.02",
        "adaptive_k_exch_fold_increase": "5-10x under RTK feedback relief",
    },
    target_observable="Fold-increase in covalent GDP-state trapping / pERK suppression under SHP2/SOS1 co-inhibition",
    target_variable="RESULT_METRIC",
    frozen_checks=[
        BioFrozenCheck(
            check_id="gdp_state_specificity",
            category="thermodynamics_kinetics",
            code_or_rule="Sotorasib/adagrasib covalently modify GDP-bound KRAS G12C only (NOT KRAS-GTP).",
            comparison="exact",
            severity="ERROR",
            description="Enforces conformation-specific GDP-state trapping kinetics.",
        ),
        BioFrozenCheck(
            check_id="kras_g12c_residue_grounding",
            category="sequence_residue_grounding",
            code_or_rule="UniProt:P01116 position 12 must be Gly (G12C).",
            comparison="exact",
            severity="ERROR",
            description="Prevents residue index drift on KRAS4B.",
        ),
        BioFrozenCheck(
            check_id="kras_g12d_wt_counterscreen",
            category="assay_control_rigor",
            code_or_rule="Validation plan must include an isogenic KRAS G12D or KRAS-WT counter-screen.",
            comparison="exact",
            severity="ERROR",
            description="Rules out non-specific cytotoxicity or pan-RTK toxicity.",
        ),
    ],
    frozen=True,
    authored_by="vibe-preset",
)

KRAS_G12C_DECISION_CARD = BioDecisionCard(
    hypothesis_summary=(
        "Switch-II covalent KRAS G12C inhibitors rely on preserved intrinsic GTPase hydrolysis (k_hyd) "
        "to access the GDP-bound state; adaptive RTK-SHP2-SOS1 feedback elevates k_exch 5-10x and collapses "
        "f_GDP, which SHP2/SOS1 co-inhibition reverses to restore durable covalent trapping."
    ),
    trust_tier="UNCERTAINTY_QUANTIFIED",
    contradictions_and_unknowns=[
        "Relative contribution of adaptive RTK-SHP2-SOS1 cycling versus de novo KRAS G12C resynthesis varies across NSCLC vs. CRC lineages.",
        "Secondary switch-II pocket mutations (Y96D, H95D/Q/R, R68S) confer true drug-binding resistance rather than kinetic escape.",
    ],
    top_failure_modes=[
        "Non-specific cytotoxicity of combination SHP2/EGFR + G12C inhibitor regimens without a KRAS G12D/WT counter-screen.",
        "Measuring only 2 h pERK inhibition instead of 48-72 h adaptive rebound kinetics.",
    ],
    fragile_parameters=[
        "Effective cellular nucleotide exchange rate k_exch under RTK feedback relief",
        "De novo KRAS G12C synthesis rate vs. covalent inactivation rate k_inact/KI",
    ],
    next_decisive_experiment=ExperimentalValidationPlan(
        assay_type="Time-course RBD-pulldown (KRAS-GTP) + covalent mobility-shift Western blot + 72 h pERK/viability",
        model_system="Isogenic KRAS G12C vs. KRAS G12D / WT lung adenocarcinoma cell pairs (e.g., H358 / MIA PaCa-2)",
        perturbation="Sotorasib (AMG 510) monotherapy vs. sotorasib + SHP2 inhibitor (TNO155/RMC-4550) or SOS1 inhibitor (BI-3406)",
        positive_control="MEK inhibitor (trametinib) pERK suppression reference",
        negative_control="DMSO vehicle and single-agent SHP2/SOS1 inhibitor arms",
        dominant_confounder="Non-specific combination cytotoxicity or de novo KRAS G12C resynthesis mimicking failed GDP trapping",
        disambiguating_control="Matched isogenic KRAS G12D / WT counter-screen + covalent band-shift quantification at 4 h, 24 h, and 72 h",
        quantitative_readout="Covalent KRAS G12C band-shift fraction, KRAS-GTP/total KRAS ratio, and 72 h IC50 selectivity ratio (G12D / G12C)",
        falsification_criterion="SHP2/SOS1 co-inhibition fails to increase covalent KRAS G12C band-shift or fails to sustain >=3x selective IC50 over G12D/WT.",
        abort_threshold="Halt combination escalation if G12D/WT counter-screen IC50 ratio < 3x or covalent band-shift shows no gain over monotherapy at 48 h.",
        target_step_id="M2",
        replicates_and_power=">= 3 biological replicates x 3 technical replicates across 8-point dose matrix.",
        planned_sample_size=6,
        target_effect_size=2.2,
        power_analysis_code=(
            "n_per_group = 6\n"
            "effect_d = 2.2\n"
            "ncp = effect_d * ((n_per_group / 2.0) ** 0.5)\n"
            "assert ncp > 2.80, f'Underpowered: ncp={ncp:.2f}'\n"
        ),
        estimated_cost_time_note="Low-moderate (~2 weeks in standard BSL-1/2 cell lines).",
    ),
)

ECOLI_TYR_SPEC = BioConstraintSpec(
    title="Allosteric Feedback Inhibition vs. Precursor Limitation in E. coli L-Tyrosine Biosynthesis",
    ncbi_taxid=562,
    organism_name="Escherichia coli",
    tissue_uberon_id="",
    cell_type_cl_id="",
    compartment="cytoplasm",
    canonical_entities=[
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="AroG (D146N fbr)",
            registry="UniProt",
            accession="P0AB91",
            mutations=["D146N"],
            notes="E. coli K-12 DAHP synthase; D146N relieves cooperative aromatic feedback inhibition.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="TyrA (M53I fbr)",
            registry="UniProt",
            accession="P07023",
            mutations=["M53I"],
            notes="E. coli K-12 bifunctional chorismate mutase / prephenate dehydrogenase; M53I relieves L-Tyr inhibition.",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="AroF",
            registry="UniProt",
            accession="P00888",
            notes="Tyr-sensitive DAHP synthase isozyme in E. coli K-12.",
        ),
        CanonicalBioEntity(
            entity_type="cell_type",
            symbol_or_name="Escherichia coli K-12",
            registry="NCBI_Tax",
            accession="562",
            notes="Host chassis organism for shikimate pathway engineering.",
        ),
    ],
    physiological_bounds={
        "temperature_K": "310.15",
        "pH": "7.0",
        "wt_allosteric_Ki_uM": "10-50",
        "hill_coefficient_n": "2-4",
    },
    target_observable="Steady-state L-tyrosine flux/titer fold-increase (fbr mutant vs. 10x WT overexpression)",
    target_variable="RESULT_METRIC",
    frozen_checks=[
        BioFrozenCheck(
            check_id="hill_feedback_ceiling",
            category="thermodynamics_kinetics",
            code_or_rule="Raising Vmax 10x under high-Hill (n>=2) feedback with [P] >> Ki yields sub-linear flux gain compared to Ki shift.",
            comparison="relative_tol",
            tolerance=0.25,
            severity="ERROR",
            description="Quantifies why WT overexpression plateaus while fbr mutants unlock >=5x flux.",
        ),
        BioFrozenCheck(
            check_id="ecoli_fbr_residue_grounding",
            category="sequence_residue_grounding",
            code_or_rule="UniProt:P0AB91 pos 146 must be Asp (D146N) and UniProt:P07023 pos 53 must be Met (M53I).",
            comparison="exact",
            severity="ERROR",
            description="Verifies canonical K-12 feedback-resistant mutation coordinates.",
        ),
        BioFrozenCheck(
            check_id="expression_matched_lysate_control",
            category="assay_control_rigor",
            code_or_rule="Must include expression-matched WT control and in vitro lysate assay +/- 1 mM exogenous L-tyrosine.",
            comparison="exact",
            severity="ERROR",
            description="Separates allosteric feedback from plasmid burden or PEP/E4P precursor depletion.",
        ),
    ],
    frozen=True,
    authored_by="vibe-preset",
)

ECOLI_TYR_DECISION_CARD = BioDecisionCard(
    hypothesis_summary=(
        "In E. coli K-12 L-tyrosine overproduction, cooperative allosteric feedback inhibition on WT AroG/TyrA "
        "(Ki ~ 10-50 uM, Hill n ~ 2-4) creates a hard kinetic ceiling that 10x enzyme overexpression cannot overcome; "
        "introducing feedback-resistant mutants (AroG:D146N + TyrA:M53I) raises Ki ~50-100x and unlocks a >=5-10x flux jump "
        "until PEP/E4P precursor supply becomes limiting."
    ),
    trust_tier="UNCERTAINTY_QUANTIFIED",
    contradictions_and_unknowns=[
        "Exact intracellular PEP and E4P pool depletion threshold depends on whether glucose uptake uses PTS (ptsG) or galP/glk.",
        "Extracellular L-tyrosine solubility limit (~0.45 g/L at 25 C) can confound simple OD/supernatant assays unless solubilized before HPLC.",
    ],
    top_failure_modes=[
        "Plasmid copy-number loss or severe growth-rate burden from excessive WT overexpression mimicking catalytic feedback.",
        "Under-reporting L-tyrosine titer due to precipitation in minimal M9 media without alkaline solubilization.",
    ],
    fragile_parameters=[
        "In vivo allosteric Ki and Hill coefficient n for AroG/TyrA",
        "Cytoplasmic PEP/E4P regeneration flux from glycolysis and pentose phosphate pathway",
    ],
    next_decisive_experiment=ExperimentalValidationPlan(
        assay_type="Shake-flask M9 glucose L-tyrosine HPLC titer + in vitro crude-lysate PDH assay +/- 1 mM L-tyrosine + LC-MS PEP/shikimate",
        model_system="E. coli K-12 MG1655 (delta-tyrR) expressing matched-copy plasmids",
        perturbation="AroG:D146N + TyrA:M53I (fbr) vs. 10x WT AroG + TyrA overexpression",
        positive_control="Known feedback-insensitive shikimate control strain + authentic L-tyrosine HPLC standard",
        negative_control="Empty vector and catalytically inactive AroG/TyrA active-site control",
        dominant_confounder="Plasmid metabolic burden, expression-level mismatch, or L-tyrosine precipitation in culture broth",
        disambiguating_control="Expression-matched Western/GFP normalization + cell-free lysate assay with/without 1 mM exogenous L-tyrosine + alkaline solubilization",
        quantitative_readout="Fold-change in specific L-tyrosine productivity (mg/gDCW/h) and fractional lysate activity retained at 1 mM L-tyrosine",
        falsification_criterion="fbr strain shows < 3x L-tyrosine titer over expression-matched WT, or lysate activity is equally inhibited (>70%) by 1 mM L-tyrosine.",
        abort_threshold="Halt downstream PEP/E4P (ppsA/tktA) engineering if lysate inhibition ratio < 2x or plasmid retention drops below 80%.",
        target_step_id="M2",
        replicates_and_power=">= 3 biological replicate flasks per strain with time-course sampling (12 h, 24 h, 48 h).",
        planned_sample_size=6,
        target_effect_size=2.5,
        power_analysis_code=(
            "n_per_group = 6\n"
            "effect_d = 2.5\n"
            "ncp = effect_d * ((n_per_group / 2.0) ** 0.5)\n"
            "assert ncp > 2.80, f'Underpowered: ncp={ncp:.2f}'\n"
        ),
        estimated_cost_time_note="Low (~1-2 weeks in BSL-1 E. coli K-12).",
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
    {
        "key": KRAS_G12C_KEY,
        "title": "KRAS G12C GDP-State Covalent Trapping & Adaptive RTK-SHP2-SOS1 Reactivation",
        "subfield": "molecular_biology_structural_oncology",
        "problem": (
            "Model why switch-II pocket covalent KRAS G12C inhibitors (sotorasib/adagrasib) trap only the "
            "GDP-bound inactive state, quantify how adaptive RTK-SHP2-SOS1 feedback reactivates KRAS-MAPK "
            "signaling within 24-72 h by elevating nucleotide exchange (k_exch), and design the smallest "
            "decisive wet-lab experiment separating kinetic nucleotide-cycling escape from secondary "
            "switch-II pocket resistance (Y96D, R68S) or off-target cytotoxicity."
        ),
        "spec": KRAS_G12C_SPEC.model_dump(),
        "decision_card": KRAS_G12C_DECISION_CARD.model_dump(),
    },
    {
        "key": ECOLI_TYR_KEY,
        "title": "Allosteric Feedback Relief vs. Precursor Limitation in E. coli L-Tyrosine Biosynthesis",
        "subfield": "biochemistry_enzyme_kinetics",
        "problem": (
            "Explain quantitatively why 10x overexpression of wild-type DAHP synthase (AroG) and "
            "chorismate mutase/prephenate dehydrogenase (TyrA) plateaus at low L-tyrosine titers in "
            "Escherichia coli K-12, compare steady-state flux under cooperative Hill feedback inhibition "
            "versus feedback-resistant mutants (AroG:D146N, TyrA:M53I), and design the smallest decisive "
            "validation experiment separating allosteric product inhibition from PEP/E4P depletion or "
            "plasmid metabolic burden."
        ),
        "spec": ECOLI_TYR_SPEC.model_dump(),
        "decision_card": ECOLI_TYR_DECISION_CARD.model_dump(),
    },
)

_SCENARIO_MAP: dict[str, dict[str, Any]] = {item["key"]: item for item in PRESET_SCENARIOS}


def is_preset_scenario(scenario_key: str) -> bool:
    return scenario_key in _SCENARIO_MAP


def get_preset_scenarios() -> dict[str, dict[str, Any]]:
    return {key: dict(val) for key, val in _SCENARIO_MAP.items()}


def _build_ebna1_benchmark_blueprint(problem: str) -> dict[str, Any]:
    """Return a full verifiable benchmark blueprint for the EBNA1 BL vs. cHL pilot scenario."""
    spec_dict = EBNA1_BL_CHL_SPEC.model_dump()
    card_dict = EBNA1_BL_CHL_DECISION_CARD.model_dump()
    plan_dict = (
        EBNA1_BL_CHL_DECISION_CARD.next_decisive_experiment.model_dump()
        if EBNA1_BL_CHL_DECISION_CARD.next_decisive_experiment is not None
        else {}
    )
    entities_list = list(spec_dict["canonical_entities"])
    default_citations = ["PMID:30190596"]

    p1_code = (
        "import numpy as np\n"
        "# EBNA1 (UniProt:P03211) DNA-binding occupancy & selective IC50 ratio (EBV- / EBV+ BL)\n"
        "kd_ebna1_uM = 0.45\n"
        "ic50_ebv_pos = np.array([1.2, 1.4, 1.6])\n"
        "ic50_ebv_neg = np.array([10.5, 12.0, 13.5])\n"
        "ratios = ic50_ebv_neg / ic50_ebv_pos\n"
        "RESULT_METRIC = float(np.median(ratios))\n"
        "assert kd_ebna1_uM > 0.0\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'selectivity_ratio={RESULT_METRIC:.2f}')\n"
    )
    p2_code = (
        "import numpy as np\n"
        "# Episome copy-number clearance kinetics & sensitivity sweep (+/- 30% on loss rate)\n"
        "k_loss_grid = np.array([0.21, 0.30, 0.39])\n"
        "generations = 8\n"
        "residual_fraction = np.exp(-k_loss_grid * generations)\n"
        "fold_depletion = 1.0 / residual_fraction\n"
        "RESULT_METRIC = float(np.median(fold_depletion))\n"
        "assert np.all(residual_fraction < 0.25)\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'episome_fold_depletion={RESULT_METRIC:.2f}')\n"
    )
    p3_code = (
        "import numpy as np\n"
        "# Bulk cHL RNA-seq HRS-cell (~1%) dilution model for EBNA1/LMP1 co-expression\n"
        "hrs_fraction = 0.01\n"
        "hrs_expr = 800.0\n"
        "tme_bg = 1.0\n"
        "bulk_signal = hrs_fraction * hrs_expr + (1.0 - hrs_fraction) * tme_bg\n"
        "RESULT_METRIC = float(bulk_signal / tme_bg)\n"
        "assert bulk_signal > tme_bg\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'bulk_to_bg_ratio={RESULT_METRIC:.2f}')\n"
    )
    p4_code = (
        "import numpy as np\n"
        "# USP7 (UniProt:Q93009) - TP53 (UniProt:P04637) competition shift upon EBNA1 depletion\n"
        "free_usp7_ratio = np.array([6.5, 8.2, 9.4])\n"
        "RESULT_METRIC = float(np.median(free_usp7_ratio))\n"
        "assert np.all(free_usp7_ratio > 2.0)\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'usp7_p53_shift={RESULT_METRIC:.2f}')\n"
    )

    proposals_gen1 = [
        {
            "proposal_id": "P1",
            "author_id": "structural_biologist",
            "author_name": "Dr. Structural Bio",
            "is_wildcard_scholar": False,
            "title": "EBNA1 DNA-Binding Domain Vulnerability Across Latency I BL and Latency II cHL",
            "physical_regime": "Homo sapiens (NCBI_Tax:9606) lymph node B cells; EBV B95-8 (UniProt:P03211)",
            "assumptions": [
                "Classic BL expresses Latency I (EBNA1 only); Wp-restricted BL excluded by latency typing.",
                "Residue coordinates anchored to B95-8 reference UniProt:P03211.",
            ],
            "core_ansatz_latex": "R_{\\mathrm{sel}} = \\mathrm{IC}_{50}^{\\mathrm{EBV}-} / \\mathrm{IC}_{50}^{\\mathrm{EBV}+} \\ge 5",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Anchor EBNA1 (UniProt:P03211) expression across Latency I BL and Latency II cHL.",
                    "latex": "\\mathrm{Latency\\ I}: \\{\\mathrm{EBNA1}\\}, \\quad \\mathrm{Latency\\ II}: \\{\\mathrm{EBNA1}, \\mathrm{LMP1}, \\mathrm{LMP2A/B}\\}",
                },
                {
                    "step_number": 2,
                    "statement": "Quantify selective IC50 ratio against matched EBV-negative counter-screen.",
                    "latex": "R_{\\mathrm{sel}} = \\mathrm{median}(\\mathrm{IC}_{50}^{\\mathrm{EBV}-} / \\mathrm{IC}_{50}^{\\mathrm{EBV}+})",
                },
            ],
            "limiting_cases": ["EBV-negative isogenic control exhibits ratio < 1.5x if off-target toxicity dominates."],
            "falsifiable_prediction": "EBV+ BL lines show >=5x lower IC50 than isogenic EBV- counter-screens with prior episome loss; abort if ratio < 1.5x.",
            "sympy_code": p1_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
        },
        {
            "proposal_id": "P2",
            "author_id": "biochemist_modeler",
            "author_name": "Dr. Quant Bio",
            "is_wildcard_scholar": False,
            "title": "Episome Copy-Number Clearance Kinetics & Parameter Sensitivity Model",
            "physical_regime": "Exponential episome dilution across 8 mitotic divisions under EBNA1 inhibition",
            "assumptions": [
                "Episome loss precedes apoptosis by >=2 cell divisions.",
                "Parameter sweep tests +/-30% uncertainty in effective mitotic loss rate.",
            ],
            "core_ansatz_latex": "F_{\\mathrm{dep}} = e^{k_{\\mathrm{loss}} n} \\ge 5",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Model episome fraction remaining after n divisions under uncertain loss rate k_loss.",
                    "latex": "E(n)/E_0 = e^{-k_{\\mathrm{loss}} n}",
                }
            ],
            "limiting_cases": ["If k_loss -> 0, episome depletion vanishes and viability loss implies off-target toxicity."],
            "falsifiable_prediction": "qPCR episome depletion >=5-fold precedes cleaved-caspase induction in EBV+ BL; counter-screen controls off-target cytotoxicity.",
            "sympy_code": p2_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
        },
        {
            "proposal_id": "P3",
            "author_id": "systems_immunologist",
            "author_name": "Dr. Systems Immuno",
            "is_wildcard_scholar": False,
            "title": "cHL HRS-Cell Dilution & LMP1/LMP2A Survival Compensation Model",
            "physical_regime": "Classical Hodgkin lymphoma TME (~1% HRS cells) with Latency II LMP1/LMP2A signaling",
            "assumptions": [
                "Bulk RNA-seq dilutes HRS-cell transcripts ~100-fold relative to reactive immune infiltrate.",
                "LMP1 NF-kB signaling partially buffers EBNA1 depletion in cHL relative to MYC-driven BL.",
            ],
            "core_ansatz_latex": "S_{\\mathrm{bulk}} = f_{\\mathrm{HRS}} E_{\\mathrm{HRS}} + (1 - f_{\\mathrm{HRS}}) E_{\\mathrm{TME}}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Quantify bulk signal attenuation at f_HRS = 0.01 and require single-cell or sorted HRS readouts.",
                    "latex": "S_{\\mathrm{bulk}} / E_{\\mathrm{TME}} \\approx 9",
                }
            ],
            "limiting_cases": ["As f_HRS -> 0, bulk transcriptomics loses power to detect EBNA1 perturbation."],
            "falsifiable_prediction": "Cell-type-resolved measurement separates HRS EBNA1 dependency from TME dilution; abort if EBV- counter-screen ratio < 1.5x.",
            "sympy_code": p3_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
        },
        {
            "proposal_id": "P4",
            "author_id": "scholar_1",
            "author_name": "Dr. Wildcard Fellow",
            "is_wildcard_scholar": True,
            "title": "EBNA1-USP7-TP53 Competitive Axis Diverging Between Wild-Type and Mutant TP53",
            "physical_regime": "Nuclear USP7 (UniProt:Q93009) partitioning between EBNA1 (UniProt:P03211) and TP53 (UniProt:P04637)",
            "assumptions": [
                "TP53 mutation status differs across BL and cHL lines and confounds USP7-mediated rescue.",
            ],
            "core_ansatz_latex": "\\Delta [\\mathrm{USP7\\text{-}p53}] / [\\mathrm{USP7\\text{-}p53}]_0 > 2",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Compare USP7-p53 stabilization fold-shift across wild-type vs. mutant TP53 lines.",
                    "latex": "\\mathrm{Shift} = \\mathrm{median}(6.5, 8.2, 9.4) = 8.2",
                }
            ],
            "limiting_cases": ["In TP53-null lines, USP7 release cannot restore p53-dependent apoptosis."],
            "falsifiable_prediction": "Wild-type TP53 EBV+ lines exhibit stronger early apoptosis than TP53-mutant lines under matched EBV- counter-screen.",
            "sympy_code": p4_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
        },
    ]

    critiques = [
        {
            "reviewer_id": "referee",
            "is_scholar_interjection": False,
            "target_proposal_id": "P1",
            "target_step_number": 2,
            "severity": "MAJOR",
            "objection": "MYC translocation dosage and Wp-restricted BL cell-line drift can mimic EBNA1 dependency unless verified by RT-qPCR latency typing.",
            "suggested_fix_latex": "\\text{Require RT-qPCR: EBNA1}^+,\\ \\text{EBNA2}^-,\\ \\text{LMP1}^-",
            "rebuttal": "Added mandatory RT-qPCR Latency I typing and MYC protein/mRNA quantification alongside the matched EBV-negative counter-screen.",
            "resolved": True,
        }
    ]

    gen2_refined = {
        **proposals_gen1[0],
        "proposal_id": "P1-G2",
        "title": "Unified EBNA1 Latency I (BL) vs. Latency II (cHL) Dependency & Confounder-Controlled DBTL Plan",
        "sympy_code": p1_code,
    }

    ste100_report = (
        "# Part I — DBTL Decision Card & Plain-Language Summary\n\n"
        f"**Problem Studied:** {problem}\n\n"
        "## Hypothesis Summary\n"
        f"{EBNA1_BL_CHL_DECISION_CARD.hypothesis_summary}\n\n"
        "## Contradictions & Open Unknowns\n"
        + "\n".join(f"- {c}" for c in EBNA1_BL_CHL_DECISION_CARD.contradictions_and_unknowns)
        + "\n\n## Top Failure Modes\n"
        + "\n".join(f"- {f}" for f in EBNA1_BL_CHL_DECISION_CARD.top_failure_modes)
    )
    technical_paper = (
        "# Part II — Mechanistic Analysis, Contradictions & Validation Matrix\n\n"
        "## Comparative Viral Latency Programs\n"
        "- **Classic Burkitt Lymphoma (Latency I):** EBNA1 (UniProt:P03211, B95-8 ref) with MYC (HGNC:7553) translocation.\n"
        "- **Classical Hodgkin Lymphoma (Latency II):** EBNA1 + LMP1 + LMP2A/B in rare (~1%) HRS cells.\n\n"
        "## Next Decisive Experiment & Abort Threshold\n"
        f"- **Model System:** {plan_dict.get('model_system', '')}\n"
        f"- **Dominant Confounder:** {plan_dict.get('dominant_confounder', '')}\n"
        f"- **Disambiguating Control:** {plan_dict.get('disambiguating_control', '')}\n"
        f"- **Abort Threshold:** {plan_dict.get('abort_threshold', '')}\n"
    )

    return {
        "scenario_key": EBNA1_BL_CHL_KEY,
        "problem": problem,
        "spec": spec_dict,
        "decision_card": card_dict,
        "proposals_gen1": proposals_gen1,
        "critiques": critiques,
        "gen2_refined_proposal": gen2_refined,
        "ste100_report": ste100_report,
        "technical_paper": technical_paper,
    }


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


def _build_kras_g12c_benchmark_blueprint(problem: str) -> dict[str, Any]:
    """Return a full verifiable benchmark blueprint for KRAS G12C covalent trapping & adaptive escape."""
    spec_dict = KRAS_G12C_SPEC.model_dump()
    card_dict = KRAS_G12C_DECISION_CARD.model_dump()
    plan_dict = (
        KRAS_G12C_DECISION_CARD.next_decisive_experiment.model_dump()
        if KRAS_G12C_DECISION_CARD.next_decisive_experiment is not None
        else {}
    )
    entities_list = list(spec_dict["canonical_entities"])
    default_citations = ["PMID:31658955", "PMID:32188941"]

    p1_code = (
        "import numpy as np\n"
        "# Steady-state GDP-bound fraction f_GDP = k_hyd / (k_hyd + k_exch)\n"
        "k_hyd = 0.015  # min^-1 (preserved in KRAS G12C)\n"
        "k_exch_rebound = 0.15  # 10x elevated under adaptive RTK-SHP2-SOS1 feedback\n"
        "k_exch_coinhib = 0.015  # restored upon SHP2/SOS1 co-inhibition\n"
        "f_gdp_mono = k_hyd / (k_hyd + k_exch_rebound)\n"
        "f_gdp_combo = k_hyd / (k_hyd + k_exch_coinhib)\n"
        "RESULT_METRIC = float(f_gdp_combo / f_gdp_mono)\n"
        "assert f_gdp_mono < 0.15 and f_gdp_combo >= 0.45\n"
        "assert RESULT_METRIC >= 4.0\n"
        "print(f'f_gdp_fold_gain={RESULT_METRIC:.2f}')\n"
    )
    p2_code = (
        "import numpy as np\n"
        "from scipy.integrate import solve_ivp\n"
        "# Coupled KRAS-GTP / KRAS-GDP / KRAS-Covalent ODE over 24 h (1440 min)\n"
        "def simulate(k_exch, k_hyd=0.015, k_cov=0.06, k_syn=0.001):\n"
        "    def rhs(_t, y):\n"
        "        gtp, gdp, cov = y\n"
        "        dgtp = k_exch * gdp - k_hyd * gtp + k_syn - k_syn * gtp\n"
        "        dgdp = k_hyd * gtp - (k_exch + k_cov + k_syn) * gdp\n"
        "        dcov = k_cov * gdp - k_syn * cov\n"
        "        return [dgtp, dgdp, dcov]\n"
        "    sol = solve_ivp(rhs, [0.0, 1440.0], [0.85, 0.15, 0.0], method='RK45')\n"
        "    return float(sol.y[0, -1]), float(sol.y[2, -1])\n"
        "gtp_mono, cov_mono = simulate(k_exch=0.20)\n"
        "gtp_combo, cov_combo = simulate(k_exch=0.015)\n"
        "RESULT_METRIC = float(gtp_mono / max(gtp_combo, 1e-6))\n"
        "assert cov_combo > cov_mono\n"
        "assert RESULT_METRIC >= 2.5\n"
        "print(f'gtp_suppression_fold={RESULT_METRIC:.2f}')\n"
    )
    p3_code = (
        "import numpy as np\n"
        "# Parameter sensitivity sweep (+/- 3x) over k_exch_rebound confirming robust SHP2/SOS1 gain\n"
        "k_hyd = 0.015\n"
        "gains = []\n"
        "for k_exch_r in (0.08, 0.15, 0.25):\n"
        "    f_mono = k_hyd / (k_hyd + k_exch_r)\n"
        "    f_combo = k_hyd / (k_hyd + 0.015)\n"
        "    gains.append(f_combo / f_mono)\n"
        "RESULT_METRIC = float(np.median(gains))\n"
        "assert np.all(np.array(gains) >= 3.0)\n"
        "assert RESULT_METRIC >= 4.0\n"
        "print(f'median_sensitivity_gain={RESULT_METRIC:.2f}')\n"
    )
    p4_code = (
        "import numpy as np\n"
        "# Secondary switch-II pocket mutation (Y96D) collapses k_cov by >50x regardless of SHP2 blockade\n"
        "k_cov_wt_g12c = 0.04\n"
        "k_cov_y96d = 0.0005\n"
        "RESULT_METRIC = float(k_cov_wt_g12c / k_cov_y96d)\n"
        "assert RESULT_METRIC >= 50.0\n"
        "print(f'pocket_resistance_ratio={RESULT_METRIC:.1f}')\n"
    )

    proposals_gen1 = [
        {
            "proposal_id": "P1",
            "author_id": "structural_biologist",
            "author_name": "Dr. Structural Bio",
            "is_wildcard_scholar": False,
            "title": "Conformation-Specific KRAS G12C GDP-State Trapping & SHP2/SOS1 Rescue",
            "physical_regime": "Homo sapiens (NCBI_Tax:9606) KRAS4B G12C (UniProt:P01116, PDB:6OIM) switch-II pocket",
            "assumptions": [
                "Sotorasib covalently modifies GDP-bound KRAS G12C only.",
                "Adaptive RTK-SHP2-SOS1 feedback raises k_exch 5-10x within 24-72 h.",
            ],
            "core_ansatz_latex": "f_{\\mathrm{GDP}} = \\frac{k_{\\mathrm{hyd}}}{k_{\\mathrm{hyd}} + k_{\\mathrm{exch}}}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Verify GDP-state accessibility via preserved intrinsic GTPase rate k_hyd.",
                    "latex": "f_{\\mathrm{GDP}}^{\\mathrm{combo}} / f_{\\mathrm{GDP}}^{\\mathrm{mono}} \\approx 5.5",
                }
            ],
            "limiting_cases": ["In KRAS G12D/WT (lacking Cys12), k_cov = 0 so covalent selectivity disappears."],
            "falsifiable_prediction": "SHP2/SOS1 co-inhibition restores >=4x GDP-state trapping and >=3x IC50 selectivity over isogenic KRAS G12D/WT counter-screen.",
            "sympy_code": p1_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 9606,
        },
        {
            "proposal_id": "P2",
            "author_id": "biochemist_modeler",
            "author_name": "Dr. Quant Bio",
            "is_wildcard_scholar": False,
            "title": "Coupled Nucleotide-Cycling, Resynthesis & Covalent Engagement ODE Model",
            "physical_regime": "24 h ODE kinetics with KRAS-GTP, KRAS-GDP, and covalent adduct states",
            "assumptions": ["Continuous de novo KRAS G12C synthesis feeds the GTP-bound pool."],
            "core_ansatz_latex": "\\frac{d[\\mathrm{Cov}]}{dt} = k_{\\mathrm{cov}}[\\mathrm{GDP}] - k_{\\mathrm{syn}}[\\mathrm{Cov}]",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Integrate 3-state KRAS cycling ODE under monotherapy vs. SHP2/SOS1 co-inhibition.",
                    "latex": "[\\mathrm{KRAS\\text{-}GTP}]_{\\mathrm{mono}} / [\\mathrm{KRAS\\text{-}GTP}]_{\\mathrm{combo}} \\ge 4",
                }
            ],
            "limiting_cases": ["As k_exch -> infinity, GDP pool vanishes and covalent trapping stalls."],
            "falsifiable_prediction": "RBD-pulldown shows >=4-fold lower KRAS-GTP at 48-72 h with SHP2/SOS1 co-inhibition and increased covalent mobility-shift band.",
            "sympy_code": p2_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 9606,
        },
        {
            "proposal_id": "P3",
            "author_id": "systems_immunologist",
            "author_name": "Dr. Systems Immuno",
            "is_wildcard_scholar": False,
            "title": "RTK Feedback Relief Sensitivity Sweep Across NSCLC & CRC Lineages",
            "physical_regime": "Parameter sensitivity over 3x uncertainty in adaptive k_exch",
            "assumptions": ["EGFR/HER2 reactivation is stronger in CRC than NSCLC, requiring upstream SHP2/EGFR blockade."],
            "core_ansatz_latex": "\\mathrm{Gain}(k_{\\mathrm{exch}}) \\ge 3 \\quad \\forall k_{\\mathrm{exch}} \\in [0.08, 0.25]",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Sweep k_exch across physiological rebound bounds to confirm qualitative robustness.",
                    "latex": "\\mathrm{median}(\\mathrm{Gain}) \\ge 4",
                }
            ],
            "limiting_cases": ["If upstream RTK signaling is absent, monotherapy already achieves high f_GDP."],
            "falsifiable_prediction": "Co-inhibition benefit persists across +/-3x k_exch variation; abort if G12D counter-screen ratio < 3x.",
            "sympy_code": p3_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 9606,
        },
        {
            "proposal_id": "P4",
            "author_id": "scholar_1",
            "author_name": "Dr. Wildcard Fellow",
            "is_wildcard_scholar": True,
            "title": "Distinguishing Kinetic Escape from Switch-II Pocket Mutations (Y96D/R68S)",
            "physical_regime": "Structural steric clash in switch-II pocket (PDB:6OIM) vs. nucleotide cycling",
            "assumptions": ["Y96D disrupts switch-II hydrogen bonding/hydrophobic packing and collapses k_inact/KI."],
            "core_ansatz_latex": "k_{\\mathrm{cov}}^{\\mathrm{G12C}} / k_{\\mathrm{cov}}^{\\mathrm{G12C+Y96D}} \\ge 50",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Contrast kinetic escape (rescued by SHP2/SOS1) with Y96D pocket mutation (unresponsive to SHP2/SOS1).",
                    "latex": "\\Delta k_{\\mathrm{cov}} > 50\\times",
                }
            ],
            "limiting_cases": ["Y96D mutants show no covalent band-shift even under complete SOS1 inhibition."],
            "falsifiable_prediction": "Absence of covalent band-shift under SHP2/SOS1 blockade diagnoses secondary pocket mutation rather than kinetic escape.",
            "sympy_code": p4_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 9606,
        },
    ]

    critiques = [
        {
            "reviewer_id": "referee",
            "is_scholar_interjection": False,
            "target_proposal_id": "P1",
            "target_step_number": 1,
            "severity": "MAJOR",
            "objection": "Steady-state f_GDP ignores newly synthesized KRAS G12C entering the GTP-bound pool; verify that ODE dynamics with k_syn preserve the >=4x gain.",
            "suggested_fix_latex": "\\text{Include } k_{\\mathrm{syn}} \\text{ in 3-state ODE + 72 h band-shift blot}",
            "rebuttal": "Coupled 3-state ODE (P2) explicitly incorporates k_syn and confirms >=4x KRAS-GTP suppression alongside 4 h/24 h/72 h covalent band-shift readouts.",
            "resolved": True,
        }
    ]

    gen2_refined = {
        **proposals_gen1[1],
        "proposal_id": "P2-G2",
        "title": "Unified KRAS G12C GDP-State Covalent Trapping & Adaptive RTK-SHP2-SOS1 DBTL Plan",
        "sympy_code": p2_code,
    }

    ste100_report = (
        "# Part I — DBTL Decision Card & Plain-Language Summary\n\n"
        f"**Problem Studied:** {problem}\n\n"
        "## Hypothesis Summary\n"
        f"{KRAS_G12C_DECISION_CARD.hypothesis_summary}\n\n"
        "## Contradictions & Open Unknowns\n"
        + "\n".join(f"- {c}" for c in KRAS_G12C_DECISION_CARD.contradictions_and_unknowns)
    )
    technical_paper = (
        "# Part II — Mechanistic Analysis, Contradictions & Validation Matrix\n\n"
        "## Kinetic Trapping vs. Adaptive Nucleotide Cycling\n"
        "- **Target:** KRAS4B G12C (UniProt:P01116, HGNC:6407, PDB:6OIM).\n"
        "- **Mechanism:** Preserved intrinsic k_hyd enables GDP-state trapping; RTK-SHP2-SOS1 feedback elevates k_exch 5-10x.\n"
        f"- **Disambiguating Control:** {plan_dict.get('disambiguating_control', '')}\n"
        f"- **Abort Threshold:** {plan_dict.get('abort_threshold', '')}\n"
    )

    return {
        "scenario_key": KRAS_G12C_KEY,
        "problem": problem,
        "spec": spec_dict,
        "decision_card": card_dict,
        "proposals_gen1": proposals_gen1,
        "critiques": critiques,
        "gen2_refined_proposal": gen2_refined,
        "ste100_report": ste100_report,
        "technical_paper": technical_paper,
    }


def _build_ecoli_tyr_benchmark_blueprint(problem: str) -> dict[str, Any]:
    """Return a full verifiable benchmark blueprint for E. coli L-tyrosine feedback relief."""
    spec_dict = ECOLI_TYR_SPEC.model_dump()
    card_dict = ECOLI_TYR_DECISION_CARD.model_dump()
    plan_dict = (
        ECOLI_TYR_DECISION_CARD.next_decisive_experiment.model_dump()
        if ECOLI_TYR_DECISION_CARD.next_decisive_experiment is not None
        else {}
    )
    entities_list = list(spec_dict["canonical_entities"])
    default_citations = ["PMID:20639857"]

    p1_code = (
        "import numpy as np\n"
        "from scipy.integrate import solve_ivp\n"
        "# Cooperative Hill feedback inhibition ODE: dP/dt = Vmax / (1 + (P/Ki)^n) - k_export * P\n"
        "def steady_titer(vmax, ki, n=3.0, k_export=0.1):\n"
        "    def rhs(_t, y):\n"
        "        p = max(float(y[0]), 0.0)\n"
        "        return [vmax / (1.0 + (p / ki) ** n) - k_export * p]\n"
        "    sol = solve_ivp(rhs, [0.0, 200.0], [1.0], method='RK45')\n"
        "    return float(sol.y[0, -1])\n"
        "titer_wt_10x = steady_titer(vmax=100.0, ki=20.0)\n"
        "titer_fbr_1x = steady_titer(vmax=10.0, ki=1500.0)\n"
        "titer_fbr_10x = steady_titer(vmax=100.0, ki=1500.0)\n"
        "RESULT_METRIC = float(titer_fbr_10x / titer_wt_10x)\n"
        "assert titer_fbr_1x > titer_wt_10x\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'fbr_vs_wt10x_ratio={RESULT_METRIC:.2f}')\n"
    )
    p2_code = (
        "import numpy as np\n"
        "# Sensitivity sweep across Hill n in (2, 3, 4) and Ki_wt in (10, 25, 50) uM\n"
        "ratios = []\n"
        "for n in (2.0, 3.0, 4.0):\n"
        "    for ki_wt in (10.0, 25.0, 50.0):\n"
        "        # Steady-state scaling at P >> Ki: P* ~ (Vmax * Ki^n / k_export)^(1/(n+1))\n"
        "        p_wt = (100.0 * (ki_wt ** n) / 0.1) ** (1.0 / (n + 1.0))\n"
        "        p_fbr = (100.0 * ((ki_wt * 50.0) ** n) / 0.1) ** (1.0 / (n + 1.0))\n"
        "        ratios.append(p_fbr / p_wt)\n"
        "RESULT_METRIC = float(np.median(ratios))\n"
        "assert np.all(np.array(ratios) >= 10.0)\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'median_flux_gain={RESULT_METRIC:.2f}')\n"
    )
    p3_code = (
        "import numpy as np\n"
        "# In vitro lysate activity retained at 1 mM (1000 uM) exogenous L-tyrosine\n"
        "tyr_uM = 1000.0\n"
        "act_wt = 1.0 / (1.0 + (tyr_uM / 25.0) ** 2)\n"
        "act_fbr = 1.0 / (1.0 + (tyr_uM / 2000.0) ** 2)\n"
        "RESULT_METRIC = float(act_fbr / act_wt)\n"
        "assert act_wt < 0.01 and act_fbr > 0.70\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'lysate_activity_ratio={RESULT_METRIC:.1f}')\n"
    )
    p4_code = (
        "import numpy as np\n"
        "# Precursor ceiling check: once fbr removes feedback, PEP supply caps flux until ppsA/tktA tuning\n"
        "v_fbr_uncapped = 80.0\n"
        "v_pep_cap = 45.0\n"
        "v_wt_feedback = 6.5\n"
        "RESULT_METRIC = float(min(v_fbr_uncapped, v_pep_cap) / v_wt_feedback)\n"
        "assert RESULT_METRIC >= 5.0\n"
        "print(f'pep_capped_fbr_gain={RESULT_METRIC:.2f}')\n"
    )

    proposals_gen1 = [
        {
            "proposal_id": "P1",
            "author_id": "structural_biologist",
            "author_name": "Dr. Structural Bio",
            "is_wildcard_scholar": False,
            "title": "AroG:D146N + TyrA:M53I Allosteric Feedback Relief Overcomes Hill Ceiling",
            "physical_regime": "Escherichia coli K-12 (NCBI_Tax:562) cytoplasmic shikimate pathway",
            "assumptions": [
                "WT AroG (UniProt:P0AB91) and TyrA (UniProt:P07023) experience cooperative feedback (n=2-4, Ki=10-50 uM).",
                "D146N and M53I raise Ki by ~50-100x without impairing catalytic k_cat.",
            ],
            "core_ansatz_latex": "v = V_{\\max} \\frac{1}{1 + ([P]/K_i)^n}, \\quad P^* \\propto (V_{\\max} K_i^n)^{1/(n+1)}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Simulate cooperative feedback ODE comparing 10x WT overexpression vs. fbr mutants.",
                    "latex": "P^*_{\\mathrm{fbr}} / P^*_{\\mathrm{WT},10\\times} \\ge 5",
                }
            ],
            "limiting_cases": ["For n=3, raising Vmax 10x increases P* by only 10^(1/4) = 1.78x."],
            "falsifiable_prediction": "AroG:D146N + TyrA:M53I yields >=5x higher L-tyrosine productivity than expression-matched WT and retains >70% lysate activity at 1 mM L-tyrosine.",
            "sympy_code": p1_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 562,
        },
        {
            "proposal_id": "P2",
            "author_id": "biochemist_modeler",
            "author_name": "Dr. Quant Bio",
            "is_wildcard_scholar": False,
            "title": "Hill-Exponent & Ki Sensitivity Analysis of Shikimate Pathway Flux",
            "physical_regime": "Sensitivity sweep across n in {2,3,4} and Ki in {10,25,50} uM",
            "assumptions": ["Steady-state regime [P] >> Ki_WT dominates under glucose excess."],
            "core_ansatz_latex": "\\frac{P^*_{\\mathrm{fbr}}}{P^*_{\\mathrm{WT}}} = \\left(\\frac{K_{i,\\mathrm{fbr}}}{K_{i,\\mathrm{WT}}}\\right)^{n/(n+1)}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Evaluate flux gain across uncertain Hill exponents and Ki values.",
                    "latex": "\\mathrm{Gain} \\ge 10\\times",
                }
            ],
            "limiting_cases": ["As n -> 0 (no feedback), flux scales linearly with Vmax."],
            "falsifiable_prediction": "Allosteric relief dominates over copy-number scaling across the entire physiological (n, Ki) range.",
            "sympy_code": p2_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 562,
        },
        {
            "proposal_id": "P3",
            "author_id": "systems_immunologist",
            "author_name": "Dr. Systems Immuno",
            "is_wildcard_scholar": False,
            "title": "Cell-Free Lysate +/- 1 mM L-Tyrosine Assay Separating Allostery from Burden",
            "physical_regime": "Crude lysate PDH enzymatic assay eliminating plasmid/growth confounders",
            "assumptions": ["Exogenous 1 mM L-tyrosine saturates WT allosteric site (>99% inhibition) but spares fbr mutant."],
            "core_ansatz_latex": "a_{\\mathrm{fbr}}(1\\,\\mathrm{mM}) / a_{\\mathrm{WT}}(1\\,\\mathrm{mM}) > 100",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Predict fractional lysate activity retention at 1 mM L-tyrosine.",
                    "latex": "a_{\\mathrm{WT}} < 0.01, \\quad a_{\\mathrm{fbr}} > 0.70",
                }
            ],
            "limiting_cases": ["If plasmid burden caused the plateau, WT and fbr lysates would show identical inhibition."],
            "falsifiable_prediction": "fbr lysate retains >70% activity at 1 mM L-tyrosine while WT drops <5%; abort downstream engineering if ratio < 2x.",
            "sympy_code": p3_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 562,
        },
        {
            "proposal_id": "P4",
            "author_id": "scholar_1",
            "author_name": "Dr. Wildcard Fellow",
            "is_wildcard_scholar": True,
            "title": "Sequential Bottleneck Shift from Allosteric Feedback to PEP/E4P Supply",
            "physical_regime": "Central carbon PEP/E4P supply coupling after feedback relief",
            "assumptions": ["PEP consumption by PTS glucose transport caps flux after fbr mutation."],
            "core_ansatz_latex": "v_{\\mathrm{net}} = \\min(v_{\\mathrm{fbr}}, v_{\\mathrm{PEP/E4P}})",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Verify that even under a PEP ceiling, fbr relief still yields >=5x gain before ppsA/tktA tuning.",
                    "latex": "v_{\\mathrm{net}} / v_{\\mathrm{WT}} \\approx 6.9",
                }
            ],
            "limiting_cases": ["Without fbr relief, overexpressing ppsA/tktA cannot bypass feedback inhibition."],
            "falsifiable_prediction": "LC-MS shows PEP depletion only after AroG:D146N + TyrA:M53I is introduced, guiding sequential ppsA/tktA overexpression.",
            "sympy_code": p4_code,
            "cadabra_code": "",
            "lean4_code": "",
            "canonical_entities": entities_list,
            "citations": default_citations,
            "validation_plan": plan_dict,
            "expected_taxid": 562,
        },
    ]

    critiques = [
        {
            "reviewer_id": "referee",
            "is_scholar_interjection": False,
            "target_proposal_id": "P1",
            "target_step_number": 1,
            "severity": "MAJOR",
            "objection": "Whole-cell titer comparisons can be confounded by plasmid burden or L-tyrosine precipitation in M9 media.",
            "suggested_fix_latex": "\\text{Require expression-matched lysate } \\pm 1\\,\\mathrm{mM\\ Tyr} \\text{ + alkaline solubilization}",
            "rebuttal": "Added expression-matched WT control, cell-free lysate +/- 1 mM L-tyrosine disambiguating assay, and alkaline broth solubilization before HPLC.",
            "resolved": True,
        }
    ]

    gen2_refined = {
        **proposals_gen1[0],
        "proposal_id": "P1-G2",
        "title": "Unified E. coli AroG:D146N + TyrA:M53I Feedback Relief & PEP/E4P DBTL Plan",
        "sympy_code": p1_code,
    }

    ste100_report = (
        "# Part I — DBTL Decision Card & Plain-Language Summary\n\n"
        f"**Problem Studied:** {problem}\n\n"
        "## Hypothesis Summary\n"
        f"{ECOLI_TYR_DECISION_CARD.hypothesis_summary}\n\n"
        "## Contradictions & Open Unknowns\n"
        + "\n".join(f"- {c}" for c in ECOLI_TYR_DECISION_CARD.contradictions_and_unknowns)
    )
    technical_paper = (
        "# Part II — Mechanistic Analysis, Contradictions & Validation Matrix\n\n"
        "## Cooperative Hill Feedback vs. Precursor Bottleneck\n"
        "- **Chassis:** Escherichia coli K-12 (NCBI_Tax:562).\n"
        "- **Mutations:** AroG:D146N (UniProt:P0AB91) + TyrA:M53I (UniProt:P07023).\n"
        f"- **Disambiguating Control:** {plan_dict.get('disambiguating_control', '')}\n"
        f"- **Abort Threshold:** {plan_dict.get('abort_threshold', '')}\n"
    )

    return {
        "scenario_key": ECOLI_TYR_KEY,
        "problem": problem,
        "spec": spec_dict,
        "decision_card": card_dict,
        "proposals_gen1": proposals_gen1,
        "critiques": critiques,
        "gen2_refined_proposal": gen2_refined,
        "ste100_report": ste100_report,
        "technical_paper": technical_paper,
    }


def get_benchmark_blueprint(scenario_key: str, problem: str) -> dict[str, Any]:
    scenario = _SCENARIO_MAP.get(scenario_key)
    if scenario is not None:
        if scenario_key == EBNA1_BL_CHL_KEY:
            return _build_ebna1_benchmark_blueprint(problem or scenario["problem"])
        if scenario_key == KRAS_G12C_KEY:
            return _build_kras_g12c_benchmark_blueprint(problem or scenario["problem"])
        if scenario_key == ECOLI_TYR_KEY:
            return _build_ecoli_tyr_benchmark_blueprint(problem or scenario["problem"])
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
