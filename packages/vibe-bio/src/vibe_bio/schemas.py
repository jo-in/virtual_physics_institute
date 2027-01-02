"""Domain-specific Pydantic schemas for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

_SHA256_HEX_RE = re.compile(r"^[a-fA-F0-9]{64}$")
_SAFE_PROVENANCE_URI_RE = re.compile(r"^(?:https?://|s3://|gs://|doi:)\S+$", re.IGNORECASE)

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

    def to_vibe_constraint_spec(self) -> Any:
        """Convert this preset/domain BioConstraintSpec into a validated VibeConstraintSpec."""
        from .constraint_spec import validate_bio_constraint_spec

        return validate_bio_constraint_spec(self.model_dump())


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
    edge_evidence_grades: dict[str, EvidenceGrade] = Field(default_factory=dict)
    supporting_citations: list[str] = Field(default_factory=list)
    quantitative_code: str = ""
    verification_status: str = "PENDING"
    negative_result_notes: list[str] = Field(default_factory=list)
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


class MechanismEdgeAssessment(BaseModel):
    """Weakest-link evidence grading and experimental leverage for a directed MechanismDAG edge."""

    source_id: str
    target_id: str
    edge_evidence_grade: EvidenceGrade = "HYPOTHESIZED"
    propagated_evidence_grade: EvidenceGrade = "HYPOTHESIZED"
    propagated_trust_tier: BioTrustTier = "UNVERIFIED"
    downstream_reach: int = 1
    leverage_score: float = 0.0
    rationale: str = ""


class MechanismBottleneckReport(BaseModel):
    """Weakest-link DAG propagation and highest-leverage unverified edge report."""

    propagated_node_grades: dict[str, EvidenceGrade] = Field(default_factory=dict)
    propagated_node_trust_tiers: dict[str, BioTrustTier] = Field(default_factory=dict)
    edges: list[MechanismEdgeAssessment] = Field(default_factory=list)
    bottleneck_edge: MechanismEdgeAssessment | None = None
    weakest_overall_grade: EvidenceGrade = "HYPOTHESIZED"
    weakest_overall_trust_tier: BioTrustTier = "UNVERIFIED"
    summary: str = ""


class ExperimentalValidationPlan(BaseModel):
    """Confounder-hardened wet-lab validation plan with abort threshold and quantitative power binding."""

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
    target_step_id: str = ""
    replicates_and_power: str = ""
    power_analysis_code: str = ""
    planned_sample_size: int | None = Field(default=None, ge=1)
    target_effect_size: float | None = Field(default=None, gt=0.0)
    estimated_cost_time_note: str = ""


class BioDecisionCard(BaseModel):
    """DBTL-oriented summary highlighting contradictions, failure modes, and the next decisive experiment."""

    hypothesis_summary: str
    trust_tier: BioTrustTier = "UNVERIFIED"
    contradictions_and_unknowns: list[str] = Field(default_factory=list)
    top_failure_modes: list[str] = Field(default_factory=list)
    next_decisive_experiment: ExperimentalValidationPlan | None = None
    fragile_parameters: list[str] = Field(default_factory=list)


class EvidenceTableSummary(BaseModel):
    """Compact summary of a wet-lab or computational (e.g. Biomni) tabular artifact."""

    name: str = Field(min_length=1, max_length=128)
    row_count: int = Field(ge=0, le=10_000_000)
    columns: list[str] = Field(default_factory=list, max_length=128)
    summary_stats: dict[str, float] = Field(default_factory=dict)
    dataset_sha256: str = Field(default="", pattern=r"^(?:|[a-fA-F0-9]{64})$")

    @model_validator(mode="after")
    def _validate_summary_stats(self) -> EvidenceTableSummary:
        if len(self.summary_stats) > 64:
            raise ValueError("summary_stats may contain at most 64 entries.")
        for key in self.summary_stats:
            if len(key) > 128:
                raise ValueError(f"summary_stats key too long (>128 chars): {key[:32]!r}")
        return self


class QuantitativeReadoutItem(BaseModel):
    """Single quantitative experimental or computational readout metric."""

    metric_name: str = Field(min_length=1, max_length=128)
    value: float
    unit: str = Field(default="", max_length=64)
    p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    effect_size: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    sample_size: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _validate_ci_bounds(self) -> QuantitativeReadoutItem:
        if self.ci_low is not None and self.ci_high is not None and self.ci_low > self.ci_high:
            raise ValueError(f"ci_low ({self.ci_low}) must be <= ci_high ({self.ci_high}).")
        return self


class BioEvidenceBundle(BaseModel):
    """Typed ingestion contract for wet-lab readouts and external computational artifacts (e.g., Biomni)."""

    bundle_id: str = Field(min_length=1, max_length=128)
    source_tool: str = Field(default="wet_lab", min_length=1, max_length=64)
    tool_version: str = Field(default="", max_length=64)
    dataset_hashes: dict[str, str] = Field(default_factory=dict)
    readouts: list[QuantitativeReadoutItem] = Field(default_factory=list, max_length=256)
    tables: list[EvidenceTableSummary] = Field(default_factory=list, max_length=64)
    notes: str = Field(default="", max_length=16_000)
    provenance_uri: str = Field(default="", max_length=512)

    @model_validator(mode="after")
    def _validate_bundle_fields(self) -> BioEvidenceBundle:
        if len(self.dataset_hashes) > 64:
            raise ValueError("dataset_hashes may contain at most 64 entries.")
        for key, digest in self.dataset_hashes.items():
            if len(key) > 128:
                raise ValueError(f"dataset_hashes key too long (>128 chars): {key[:32]!r}")
            if not _SHA256_HEX_RE.fullmatch(digest.strip()):
                raise ValueError(f"dataset_hashes[{key!r}] must be a 64-character SHA-256 hex digest.")
        uri = self.provenance_uri.strip()
        if uri and not _SAFE_PROVENANCE_URI_RE.fullmatch(uri):
            raise ValueError(
                "provenance_uri must use an allowed scheme (http://, https://, s3://, gs://, or doi:)."
            )
        return self


class ExperimentOutcome(BaseModel):
    """Structured DBTL Test-phase outcome fed back into VIBE for Learn -> Redesign continuation."""

    outcome_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(default="", max_length=128)
    target_step_id: str = Field(default="", max_length=64)
    verdict: Literal["SUPPORTED", "FALSIFIED", "INCONCLUSIVE", "ABORTED"]
    observed_metric: float | None = None
    p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    effect_size: float | None = None
    abort_triggered: bool = False
    confounder_notes: str = Field(default="", max_length=4_000)
    updated_physiological_bounds: dict[str, str] = Field(default_factory=dict)
    evidence_bundle: BioEvidenceBundle | None = None
    summary: str = Field(default="", max_length=8_000)

    @model_validator(mode="after")
    def _validate_bounds_dict(self) -> ExperimentOutcome:
        if len(self.updated_physiological_bounds) > 64:
            raise ValueError("updated_physiological_bounds may contain at most 64 entries.")
        for key, val in self.updated_physiological_bounds.items():
            if len(key) > 128 or len(val) > 512:
                raise ValueError(f"updated_physiological_bounds[{key[:32]!r}] exceeds key/value length bounds.")
        return self


class Round2ContinuationPlan(BaseModel):
    """Result of applying a DBTL ExperimentOutcome to a prior MechanismDAG & BioConstraintSpec."""

    prior_session_id: str
    outcome_id: str
    verdict: Literal["SUPPORTED", "FALSIFIED", "INCONCLUSIVE", "ABORTED"]
    falsified_step_ids: list[str] = Field(default_factory=list)
    invalidated_downstream_step_ids: list[str] = Field(default_factory=list)
    surviving_step_ids: list[str] = Field(default_factory=list)
    updated_physiological_bounds: dict[str, str] = Field(default_factory=dict)
    negative_result_memory: list[str] = Field(default_factory=list)
    bottleneck_edge_summary: str = ""
    redesign_prompt: str = ""
