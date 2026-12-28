"""Pillar 3 — Citation Integrity, Confounder Rigor, and Biosafety Policy Gate."""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from agentic_science_core.contracts import SafetyVerdict
from agentic_science_sandbox.models import ProverCheckResult, VerificationStatus
from pydantic import BaseModel, Field

from vibe_bio.bio_gateway import BioGatewayClient
from vibe_bio.safety import BiosafetyPolicyGate
from vibe_bio.schemas import BioTrustTier, ExperimentalValidationPlan

_POSITIVE_POLARITY_RE = re.compile(
    r"\b(activates?|promotes?|increases?|required\s+for|essential\s+for|sensitive\s+to|"
    r"induces?|upregulates?|enhances?|drives?|sufficient\s+for)\b",
    re.IGNORECASE,
)
_NEGATIVE_POLARITY_RE = re.compile(
    r"\b(inhibits?|suppresses?|decreases?|dispensable\s+for|independent\s+of|resistant\s+to|"
    r"fails?\s+to|no\s+effect\s+on|downregulates?|does\s+not\s+(?:require|activate|induce|affect)|"
    r"not\s+(?:required|essential|sensitive))\b",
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


class ContradictionFinding(BaseModel):
    """Detected mechanistic or directional conflict across two literature records."""

    shared_entity: str
    paper_a: str
    paper_b: str
    summary: str


class ContradictionReport(BaseModel):
    """Cross-paper contradiction analysis result (`CONTESTED_IN_LITERATURE`)."""

    contested: bool = False
    trust_tier: BioTrustTier = "CONSISTENT_WITH_PUBLIC_KB"
    findings: list[ContradictionFinding] = Field(default_factory=list)
    explicit_conflict_notes: list[str] = Field(default_factory=list)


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
    """Detect opposing directional claims on shared bio entities or explicit conflict notes across papers."""
    if not papers:
        return ContradictionReport()

    entity_pos: dict[str, list[str]] = {}
    entity_neg: dict[str, list[str]] = {}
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
        has_pos = _POSITIVE_POLARITY_RE.search(text) is not None
        has_neg = _NEGATIVE_POLARITY_RE.search(text) is not None
        for ent in entities:
            if has_pos and not has_neg:
                entity_pos.setdefault(ent, []).append(label)
            elif has_neg and not has_pos:
                entity_neg.setdefault(ent, []).append(label)

    findings: list[ContradictionFinding] = []
    for ent in sorted(set(entity_pos) & set(entity_neg)):
        pa = entity_pos[ent][0]
        pb = entity_neg[ent][0]
        if pa == pb:
            continue
        findings.append(
            ContradictionFinding(
                shared_entity=ent,
                paper_a=pa,
                paper_b=pb,
                summary=f"CONTESTED_IN_LITERATURE ({ent}): '{pa}' reports positive/required effect whereas '{pb}' reports inhibitory/independent/resistant effect.",
            )
        )

    contested = bool(findings or conflict_notes)
    return ContradictionReport(
        contested=contested,
        trust_tier="CONTESTED_IN_LITERATURE" if contested else "CONSISTENT_WITH_PUBLIC_KB",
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
    payload: Mapping[str, Any],
    gateway: BioGatewayClient,
    safety_gate: BiosafetyPolicyGate | None = None,
) -> ProverCheckResult:
    """Run Pillar 3 checks: biosafety gate, citation resolution, and confounder-hardened validation plan."""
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
        if not errors:
            notes.append("Validation plan includes dominant confounder, disambiguating control, and abort threshold.")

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
