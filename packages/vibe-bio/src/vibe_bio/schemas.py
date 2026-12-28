"""Domain-specific Pydantic schemas for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

EvidenceGrade = Literal["ESTABLISHED", "INFERRED", "HYPOTHESIZED"]
BioTrustTier = Literal[
    "UNVERIFIED",
    "SELF_VERIFIED_WEAK",
    "MODEL_CONSERVATION_CHECKED",
    "FRAGILE_TO_UNKNOWNS",
    "CONSISTENT_WITH_PUBLIC_KB",
    "UNCERTAINTY_QUANTIFIED",
    "CONTESTED_IN_LITERATURE",
    "TRACKS_CONVERGED_IN_SILICO",
]
BioCheckCategory = Literal[
    "stoichiometry_mass_balance",
    "thermodynamics_kinetics",
    "sequence_residue_grounding",
    "entity_ontology_grounding",
    "assay_control_rigor",
    "biosafety",
]
BioComparisonMode = Literal["exact", "sign", "relative_tol", "range"]


class CanonicalBioEntity(BaseModel):
    """Structured reference to a biological entity in a canonical public registry."""

    entity_type: Literal["protein", "gene", "small_molecule", "virus_strain", "cell_type", "pathway"]
    symbol_or_name: str
    registry: Literal[
        "UniProt",
        "HGNC",
        "Ensembl",
        "PubChem",
        "ChEMBL",
        "PDB",
        "AlphaFold",
        "NCBI_Tax",
        "Uberon",
        "CL",
        "Reactome",
    ]
    accession: str
    mutations: list[str] = Field(default_factory=list)
    smiles: str = ""
    notes: str = ""


class BioFrozenCheck(BaseModel):
    """Typed executable check attached to a frozen Phase 0 BioConstraintSpec."""

    check_id: str = Field(min_length=1, max_length=64)
    category: BioCheckCategory
    code_or_rule: str
    comparison: BioComparisonMode = "exact"
    tolerance: float | None = Field(default=None, ge=0.0)
    severity: Literal["ERROR", "WARNING"] = "ERROR"
    description: str = ""


class BioConstraintSpec(BaseModel):
    """Frozen Phase 0 biological contract scoping organism, cell context, entities, and checks."""

    title: str
    ncbi_taxid: int = 9606
    organism_name: str = "Homo sapiens"
    tissue_uberon_id: str = ""
    cell_type_cl_id: str = ""
    compartment: str = ""
    canonical_entities: list[CanonicalBioEntity] = Field(default_factory=list)
    physiological_bounds: dict[str, str] = Field(default_factory=dict)
    target_observable: str = ""
    target_variable: str = "RESULT_METRIC"
    frozen_checks: list[BioFrozenCheck] = Field(default_factory=list)
    frozen: bool = True
    authored_by: str = ""


class MechanismStepNode(BaseModel):
    """Causal node in a VIBE MechanismDAG."""

    step_id: str
    stage: Literal["molecular_event", "cellular_pathway", "physiological_phenotype", "assay_readout"] = (
        "molecular_event"
    )
    title: str
    statement: str
    depends_on: list[str] = Field(default_factory=list)
    entities_involved: list[str] = Field(default_factory=list)
    evidence_grade: EvidenceGrade = "HYPOTHESIZED"
    supporting_citations: list[str] = Field(default_factory=list)
    quantitative_code: str = ""
    verification_status: str = "PENDING"
    trust_tier: BioTrustTier = "UNVERIFIED"
    trust_level: str = "UNVERIFIED"
    # Optional fields for core DAG orchestrator compatibility
    exported_expr_name: str = ""
    latex: str = ""
    sympy_code: str = ""
    stdout: str = ""
    stderr: str = ""
    author_id: str = ""
    attempt_count: int = 0

    @model_validator(mode="before")
    @classmethod
    def _coerce_core_lemma_fields(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if not data.get("step_id") and data.get("lemma_id"):
            data["step_id"] = str(data["lemma_id"])
        if not data.get("quantitative_code") and data.get("sympy_code"):
            data["quantitative_code"] = str(data["sympy_code"])
        if not data.get("trust_tier") and data.get("trust_level"):
            tl = str(data["trust_level"])
            valid_tiers = {
                "UNVERIFIED",
                "SELF_VERIFIED_WEAK",
                "MODEL_CONSERVATION_CHECKED",
                "FRAGILE_TO_UNKNOWNS",
                "CONSISTENT_WITH_PUBLIC_KB",
                "UNCERTAINTY_QUANTIFIED",
                "CONTESTED_IN_LITERATURE",
                "TRACKS_CONVERGED_IN_SILICO",
            }
            data["trust_tier"] = tl if tl in valid_tiers else "UNVERIFIED"
        return data

    @property
    def lemma_id(self) -> str:
        return self.step_id


class ExperimentalValidationPlan(BaseModel):
    """Confounder-hardened wet-lab validation plan with abort threshold."""

    assay_type: str
    model_system: str
    perturbation: str
    positive_control: str
    negative_control: str
    dominant_confounder: str
    disambiguating_control: str
    quantitative_readout: str
    falsification_criterion: str
    abort_threshold: str
    replicates_and_power: str = ""
    estimated_cost_time_note: str = ""


class BioDecisionCard(BaseModel):
    """DBTL-oriented summary highlighting contradictions, failure modes, and the next decisive experiment."""

    hypothesis_summary: str
    trust_tier: BioTrustTier = "UNVERIFIED"
    contradictions_and_unknowns: list[str] = Field(default_factory=list)
    top_failure_modes: list[str] = Field(default_factory=list)
    next_decisive_experiment: ExperimentalValidationPlan | None = None
    fragile_parameters: list[str] = Field(default_factory=list)
