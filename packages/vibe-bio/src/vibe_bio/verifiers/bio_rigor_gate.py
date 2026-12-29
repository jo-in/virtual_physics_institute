"""Pillar 3 — Citation Integrity, Context-Aware Contradictions, Confounder & Power Rigor, and Biosafety Gate."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from agentic_science_core.contracts import SafetyVerdict
from agentic_science_sandbox.models import ProverCheckResult, VerificationStatus
from agentic_science_sandbox.sandbox import get_verification_semaphore
from pydantic import BaseModel, Field

from vibe_bio.bio_gateway import BioGatewayClient
from vibe_bio.safety import BiosafetyPolicyGate
from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.schemas import BioTrustTier, ExperimentalValidationPlan

if TYPE_CHECKING:
    from vibe_bio.mechanism_dag import MechanismDAG

_POSITIVE_POLARITY_RE = re.compile(
    r"\b(activates?|promotes?|increases?|required\s+for|essential\s+for|sensitive\s+to|"
    r"induces?|upregulates?|enhances?|drives?|sufficient\s+for)\b",
    re.IGNORECASE,
)
_NEGATIVE_POLARITY_RE = re.compile(
    r"\b(inhibits?|suppresses?|decreases?|dispensable\s+for|independent\s+of|resistant\s+to|"
    r"fails?\s+to(?:\s+(?:activate|promote|increase|induce|upregulate|enhance|drive|affect|inhibit))?|"
    r"no\s+effect\s+on|downregulates?|does\s+not\s+(?:require|activate|induce|affect|promote|increase)|"
    r"not\s+(?:required|essential|sensitive|sufficient))\b",
    re.IGNORECASE,
)
_EXPLICIT_CONFLICT_RE = re.compile(
    r"\b(contradict(?:s|ory|ion)?|conflicting|controversial|cell[- ]line\s+dependent|"
    r"species[- ]specific|discrepanc(?:y|ies)|inconsistent\s+with)\b",
    re.IGNORECASE,
)
_BIO_ENTITY_TOKEN_RE = re.compile(r"\b(?:[A-Z][A-Z0-9]{2,9}|UniProt:[A-Z0-9]+|HGNC:\d+)\b")
_STOP_ENTITY_TOKENS: frozenset[str] = frozenset(
    {"DNA", "RNA", "PCR", "THE", "AND", "FOR", "WITH", "FROM", "THAT", "THIS", "INTO", "OVER", "PMID", "DOI"}
)
_NUMERIC_THRESHOLD_RE = re.compile(r"(?:^|[^A-Za-z])\d+(?:\.\d+)?(?:\s*(?:%|x|fold|nM|uM|mM|M|SD|SEM|p\s*[<>=]))?", re.IGNORECASE)

# Context extraction patterns to separate true mechanistic contradictions from context-dependent divergence.
_ORGANISM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("human", re.compile(r"\b(human|homo\s+sapiens|patient(?:s|-derived)?)\b", re.IGNORECASE)),
    ("mouse", re.compile(r"\b(mouse|mice|murine|mus\s+musculus)\b", re.IGNORECASE)),
    ("rat", re.compile(r"\b(rat|rats|rattus)\b", re.IGNORECASE)),
    ("ecoli", re.compile(r"\b(e\.\s*coli|escherichia\s+coli)\b", re.IGNORECASE)),
    ("yeast", re.compile(r"\b(yeast|s\.\s*cerevisiae)\b", re.IGNORECASE)),
)
_CELL_MODEL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("burkitt_lymphoma", re.compile(r"\b(burkitt(?:\s+lymphoma)?|akata|mutu|raji)\b", re.IGNORECASE)),
    ("hodgkin_lymphoma", re.compile(r"\b(hodgkin(?:\s+lymphoma)?|reed[- ]sternberg|l428|kmh2)\b", re.IGNORECASE)),
    ("nsclc", re.compile(r"\b(nsclc|lung\s+adenocarcinoma|h358|a549|mia\s*paca)\b", re.IGNORECASE)),
    ("xenograft", re.compile(r"\b(xenograft|pdx|in\s+vivo\s+tumor)\b", re.IGNORECASE)),
    ("organoid", re.compile(r"\b(organoid|3d\s+spheroid)\b", re.IGNORECASE)),
)
_STATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("latency_iii", re.compile(r"\blatency\s*iii\b", re.IGNORECASE)),
    ("latency_ii", re.compile(r"\blatency\s*ii\b", re.IGNORECASE)),
    ("latency_i", re.compile(r"\blatency\s*i\b", re.IGNORECASE)),
    ("wp_restricted", re.compile(r"\bwp[- ]restricted\b", re.IGNORECASE)),
    ("gdp_bound", re.compile(r"\bgdp[- ]bound\b", re.IGNORECASE)),
    ("gtp_bound", re.compile(r"\bgtp[- ]bound\b", re.IGNORECASE)),
)
_ASSAY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("single_cell_rnaseq", re.compile(r"\b(single[- ]cell\s+rna[- ]?seq|scrna[- ]?seq|single[- ]cell)\b", re.IGNORECASE)),
    ("bulk_rnaseq", re.compile(r"\b(bulk\s+rna[- ]?seq|bulk\s+transcriptom)\b", re.IGNORECASE)),
    ("crispr_screen", re.compile(r"\b(crispr|cas9|knockout\s+screen)\b", re.IGNORECASE)),
    ("viability", re.compile(r"\b(viability|ic50|proliferation|cell\s+death|survival)\b", re.IGNORECASE)),
    ("chip_seq", re.compile(r"\b(chip[- ]?seq|cut&run|chromatin\s+immunoprecipitation)\b", re.IGNORECASE)),
    ("qpcr", re.compile(r"\b(q?rt[- ]?pcr|qpcr)\b", re.IGNORECASE)),
)


class ClaimContext(BaseModel):
    """Structured biological context extracted from a literature claim."""

    organism: str = ""
    cell_line_or_model: str = ""
    latency_or_state: str = ""
    assay_type: str = ""
    direction: Literal["positive", "negative", "mixed", "neutral"] = "neutral"


class ContradictionFinding(BaseModel):
    """Detected mechanistic contradiction or context-dependent divergence across two papers."""

    shared_entity: str
    paper_a: str
    paper_b: str
    classification: Literal["TRUE_CONTRADICTION", "CONTEXT_DEPENDENT_DIVERGENCE"] = "TRUE_CONTRADICTION"
    context_a: ClaimContext = Field(default_factory=ClaimContext)
    context_b: ClaimContext = Field(default_factory=ClaimContext)
    divergent_dimensions: list[str] = Field(default_factory=list)
    summary: str


class ContradictionReport(BaseModel):
    """Cross-paper contradiction analysis result (`CONTESTED_IN_LITERATURE`)."""

    contested: bool = False
    trust_tier: BioTrustTier = "CONSISTENT_WITH_PUBLIC_KB"
    true_contradiction_count: int = 0
    context_divergence_count: int = 0
    findings: list[ContradictionFinding] = Field(default_factory=list)
    explicit_conflict_notes: list[str] = Field(default_factory=list)


def _first_match(text: str, patterns: tuple[tuple[str, re.Pattern[str]], ...]) -> str:
    for label, rx in patterns:
        if rx.search(text) is not None:
            return label
    return ""


def extract_claim_context(text: str) -> ClaimContext:
    """Extract organism, cell/model system, biological state, assay type, and polarity direction."""
    has_neg = _NEGATIVE_POLARITY_RE.search(text) is not None
    # Strip negated spans before checking positive polarity so phrases like "fails to activate"
    # or "does not require" are classified as negative rather than mixed.
    residual_text = _NEGATIVE_POLARITY_RE.sub(" ", text) if has_neg else text
    has_pos = _POSITIVE_POLARITY_RE.search(residual_text) is not None
    direction: Literal["positive", "negative", "mixed", "neutral"]
    if has_pos and not has_neg:
        direction = "positive"
    elif has_neg and not has_pos:
        direction = "negative"
    elif has_pos and has_neg:
        direction = "mixed"
    else:
        direction = "neutral"

    return ClaimContext(
        organism=_first_match(text, _ORGANISM_PATTERNS),
        cell_line_or_model=_first_match(text, _CELL_MODEL_PATTERNS),
        latency_or_state=_first_match(text, _STATE_PATTERNS),
        assay_type=_first_match(text, _ASSAY_PATTERNS),
        direction=direction,
    )


def _compare_claim_contexts(ctx_a: ClaimContext, ctx_b: ClaimContext) -> list[str]:
    """Return list of biological context dimensions that are explicitly specified in both claims and differ."""
    divergent: list[str] = []
    for dim in ("organism", "cell_line_or_model", "latency_or_state", "assay_type"):
        va = str(getattr(ctx_a, dim, "") or "").strip()
        vb = str(getattr(ctx_b, dim, "") or "").strip()
        if va and vb and va != vb:
            divergent.append(f"{dim} ({va} vs {vb})")
    return divergent


def _paper_text_and_label(paper: Any, idx: int) -> tuple[str, str]:
    if isinstance(paper, Mapping):
        label = str(paper.get("arxiv_id") or paper.get("identifier") or paper.get("title") or f"paper_{idx}")
        text = " ".join(
            str(paper.get(k) or "") for k in ("title", "summary", "abstract", "key_constraint")
        )
        return label[:100], text
    label = str(
        getattr(paper, "arxiv_id", "")
        or getattr(paper, "identifier", "")
        or getattr(paper, "title", "")
        or f"paper_{idx}"
    )
    text = " ".join(
        str(getattr(paper, k, "") or "") for k in ("title", "summary", "key_constraint")
    )
    return label[:100], text


def detect_literature_contradictions(papers: Sequence[Any]) -> ContradictionReport:
    """Detect opposing claims on shared bio entities and classify true contradiction vs. context divergence."""
    if not papers:
        return ContradictionReport()

    entity_pos: dict[str, list[tuple[str, ClaimContext]]] = {}
    entity_neg: dict[str, list[tuple[str, ClaimContext]]] = {}
    conflict_notes: list[str] = []

    for idx, paper in enumerate(papers, start=1):
        label, text = _paper_text_and_label(paper, idx)
        if not text.strip():
            continue
        if _EXPLICIT_CONFLICT_RE.search(text) is not None:
            conflict_notes.append(f"{label}: explicit literature conflict/context-dependence noted.")

        entities = {
            tok
            for tok in _BIO_ENTITY_TOKEN_RE.findall(text)
            if tok not in _STOP_ENTITY_TOKENS
        }
        ctx = extract_claim_context(text)
        for ent in entities:
            if ctx.direction == "positive":
                entity_pos.setdefault(ent, []).append((label, ctx))
            elif ctx.direction == "negative":
                entity_neg.setdefault(ent, []).append((label, ctx))

    findings: list[ContradictionFinding] = []
    true_count = 0
    ctx_count = 0
    for ent in sorted(set(entity_pos) & set(entity_neg)):
        pa, ctx_a = entity_pos[ent][0]
        pb, ctx_b = entity_neg[ent][0]
        if pa == pb:
            continue
        divergent = _compare_claim_contexts(ctx_a, ctx_b)
        if divergent:
            classification: Literal["TRUE_CONTRADICTION", "CONTEXT_DEPENDENT_DIVERGENCE"] = (
                "CONTEXT_DEPENDENT_DIVERGENCE"
            )
            ctx_count += 1
            summary = (
                f"CONTESTED_IN_LITERATURE ({ent}, CONTEXT_DEPENDENT_DIVERGENCE): '{pa}' and '{pb}' "
                f"report opposing effects across differing contexts [{', '.join(divergent)}]."
            )
        else:
            classification = "TRUE_CONTRADICTION"
            true_count += 1
            summary = (
                f"CONTESTED_IN_LITERATURE ({ent}, TRUE_CONTRADICTION): '{pa}' reports positive/required "
                f"effect whereas '{pb}' reports inhibitory/independent/resistant effect in compatible context."
            )
        findings.append(
            ContradictionFinding(
                shared_entity=ent,
                paper_a=pa,
                paper_b=pb,
                classification=classification,
                context_a=ctx_a,
                context_b=ctx_b,
                divergent_dimensions=divergent,
                summary=summary,
            )
        )

    contested = bool(findings or conflict_notes)
    return ContradictionReport(
        contested=contested,
        trust_tier="CONTESTED_IN_LITERATURE" if contested else "CONSISTENT_WITH_PUBLIC_KB",
        true_contradiction_count=true_count,
        context_divergence_count=ctx_count,
        findings=findings,
        explicit_conflict_notes=conflict_notes,
    )


_REQUIRED_PLAN_FIELDS: tuple[str, ...] = (
    "assay_type",
    "model_system",
    "perturbation",
    "positive_control",
    "negative_control",
    "dominant_confounder",
    "disambiguating_control",
    "quantitative_readout",
    "falsification_criterion",
    "abort_threshold",
)


async def verify_rigor_and_safety(
    *,
    session_id: str,
    phase: str,
    citations: Sequence[str],
    validation_plan: ExperimentalValidationPlan | None,
    require_validation_plan: bool = True,
    papers: Sequence[Any] = (),
    mechanism_dag: MechanismDAG | None = None,
    enforce_quantitative_completeness: bool = False,
    payload: Mapping[str, Any],
    gateway: BioGatewayClient,
    safety_gate: BiosafetyPolicyGate | None = None,
) -> ProverCheckResult:
    """Run Pillar 3 checks: biosafety gate, citation resolution, contradictions, and quantitative validation plan."""
    started = time.perf_counter()
    gate = safety_gate if safety_gate is not None else BiosafetyPolicyGate()
    decision = gate.evaluate(session_id=session_id, phase=phase, payload=payload)
    if decision.verdict == SafetyVerdict.BLOCK:
        return ProverCheckResult(
            prover="bio_rigor",
            engine_used="vibe-rigor-gate",
            code=f"phase={phase}",
            status="FAILED",
            stdout="",
            stderr=f"[{decision.rule_id}] {decision.reason}",
            duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )

    notes: list[str] = [f"Biosafety gate: {decision.verdict.value} ({decision.rule_id})."]
    errors: list[str] = []
    warnings: list[str] = []

    for cit in citations:
        rec = await gateway.resolve_citation(cit)
        if rec is None or not rec.get("resolved"):
            errors.append(f"Unresolved citation identifier: {cit}.")
        else:
            notes.append(f"Citation resolved: {cit}.")

    if validation_plan is None:
        if require_validation_plan:
            errors.append("Missing ExperimentalValidationPlan.")
        else:
            warnings.append("No structured ExperimentalValidationPlan attached for Pillar 3 audit.")
    else:
        for field_name in _REQUIRED_PLAN_FIELDS:
            val = str(getattr(validation_plan, field_name, "")).strip()
            if not val:
                errors.append(f"ExperimentalValidationPlan missing required field: {field_name}.")

        # 1. Numeric abort / go-no-go threshold check.
        abort_text = validation_plan.abort_threshold.strip()
        if abort_text and _NUMERIC_THRESHOLD_RE.search(abort_text) is None:
            errors.append(
                f"ExperimentalValidationPlan.abort_threshold must specify a numeric go/no-go bound (got {abort_text!r})."
            )

        # 2. Distinct negative control + confounder-disambiguating counter-screen.
        neg_ctrl = validation_plan.negative_control.strip().lower()
        disambig_ctrl = validation_plan.disambiguating_control.strip().lower()
        if neg_ctrl and disambig_ctrl and neg_ctrl == disambig_ctrl:
            errors.append(
                "ExperimentalValidationPlan.disambiguating_control must specify a confounder counter-screen "
                "distinct from the vehicle negative_control."
            )

        # 3. MechanismStepNode binding when MechanismDAG or strict completeness is active.
        step_id = validation_plan.target_step_id.strip()
        if mechanism_dag is not None or enforce_quantitative_completeness:
            if not step_id:
                errors.append(
                    "ExperimentalValidationPlan.target_step_id must bind explicitly to a MechanismStepNode.step_id."
                )
            elif mechanism_dag is not None and step_id not in mechanism_dag.nodes:
                errors.append(
                    f"ExperimentalValidationPlan.target_step_id '{step_id}' not found in MechanismDAG "
                    f"(known steps: {sorted(mechanism_dag.nodes)})."
                )
            elif step_id:
                notes.append(f"Validation plan bound to MechanismStepNode '{step_id}'.")

        # 4. Sample-size / effect-size power check verified in bio_compute.
        power_code = validation_plan.power_analysis_code.strip()
        if power_code:
            sem = get_verification_semaphore()
            async with sem:
                power_res = await asyncio.to_thread(
                    run_bio_compute,
                    power_code,
                    timeout_seconds=10.0,
                    require_assertion=True,
                )
            if power_res.status != "VERIFIED":
                errors.append(
                    f"ExperimentalValidationPlan power analysis failed in bio_compute: "
                    f"{(power_res.stderr or 'assertion failed').strip()[:200]}"
                )
            else:
                notes.append("Validation plan sample-size/effect-size power check verified in bio_compute.")
        elif enforce_quantitative_completeness:
            errors.append(
                "ExperimentalValidationPlan requires a bio_compute-verified power_analysis_code script "
                "checking sample-size / effect-size statistical power."
            )

        if not errors:
            notes.append("Validation plan includes dominant confounder, disambiguating control, and numeric abort threshold.")

    if papers:
        contradictions = detect_literature_contradictions(papers)
        if contradictions.contested:
            for finding in contradictions.findings:
                notes.append(finding.summary)
                warnings.append(finding.summary)
            for cnote in contradictions.explicit_conflict_notes:
                notes.append(f"CONTESTED_IN_LITERATURE: {cnote}")
                warnings.append(f"CONTESTED_IN_LITERATURE: {cnote}")

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    status: VerificationStatus = "FAILED" if errors else ("WARNING" if warnings else "VERIFIED")
    return ProverCheckResult(
        prover="bio_rigor",
        engine_used="vibe-rigor-gate",
        code=f"citations={len(citations)}",
        status=status,
        stdout="\n".join(notes),
        stderr="\n".join(errors or warnings),
        duration_ms=elapsed_ms,
    )
