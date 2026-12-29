"""Causal MechanismDAG implementing core EvidenceDAGProtocol and DAG execution hooks."""

from __future__ import annotations

import ast
import asyncio
import heapq
from typing import Any

from agentic_science_core.orchestrator.prompts import NO_FORMAT_INSTRUCTION
from agentic_science_core.schemas import ArxivPaper
from agentic_science_sandbox.sandbox import (
    UnsafeVerificationCodeError,
    get_verification_semaphore,
    validate_verification_ast,
)
from pydantic import BaseModel, Field

from .sandbox_plugin import run_bio_compute
from .sandbox_profile import build_vibe_sandbox_profile
from .schemas import (
    BioConstraintSpec,
    BioTrustTier,
    EvidenceGrade,
    ExperimentOutcome,
    MechanismBottleneckReport,
    MechanismEdgeAssessment,
    MechanismStepNode,
    Round2ContinuationPlan,
)

MIN_PLAN_STEPS = 2
MAX_PLAN_STEPS = 8
_VALID_STAGES: frozenset[str] = frozenset(
    {"molecular_event", "cellular_pathway", "physiological_phenotype", "assay_readout"}
)
_EVIDENCE_GRADE_RANK: dict[EvidenceGrade, int] = {
    "HYPOTHESIZED": 0,
    "INFERRED": 1,
    "ESTABLISHED": 2,
}
_TRUST_TIER_RANK: dict[BioTrustTier, int] = {
    "UNVERIFIED": 0,
    "SELF_VERIFIED_WEAK": 1,
    "FRAGILE_TO_UNKNOWNS": 2,
    "CONTESTED_IN_LITERATURE": 3,
    "MODEL_CONSERVATION_CHECKED": 4,
    "CONSISTENT_WITH_PUBLIC_KB": 5,
    "UNCERTAINTY_QUANTIFIED": 6,
    "TRACKS_CONVERGED_IN_SILICO": 7,
}


def _min_evidence_grade(*grades: EvidenceGrade) -> EvidenceGrade:
    return min(grades, key=lambda g: _EVIDENCE_GRADE_RANK.get(g, 0))


def _min_trust_tier(*tiers: BioTrustTier) -> BioTrustTier:
    return min(tiers, key=lambda t: _TRUST_TIER_RANK.get(t, 0))


class _AssertStripper(ast.NodeTransformer):
    def visit_Assert(self, node: ast.Assert) -> ast.AST:
        return ast.copy_location(ast.Pass(), node)


def _strip_assertions(code: str) -> str:
    tree = ast.parse(code, mode="exec")
    stripped = _AssertStripper().visit(tree)
    ast.fix_missing_locations(stripped)
    return ast.unparse(stripped)


class BioConventionRegistry(BaseModel):
    """Shared biological conventions frozen across a MechanismDAG."""

    organism: str = "Homo sapiens (NCBI_Tax:9606)"
    conventions: dict[str, str] = Field(default_factory=dict)
    entity_definitions: dict[str, str] = Field(default_factory=dict)

    def to_prompt_block(self) -> str:
        lines: list[str] = ["Biological Convention Registry:"]
        if self.organism.strip():
            lines.append(f"- Organism: {self.organism.strip()}")
        if self.conventions:
            lines.append("- Conventions:")
            for key in sorted(self.conventions):
                lines.append(f"  * {key}: {self.conventions[key]}")
        if self.entity_definitions:
            lines.append("- Canonical Entities:")
            for ent in sorted(self.entity_definitions):
                lines.append(f"  * {ent}: {self.entity_definitions[ent]}")
        return "\n".join(lines)


class MechanismDAG(BaseModel):
    """Directed acyclic graph of molecular -> pathway -> phenotype -> assay causal steps."""

    session_id: str = ""
    conventions: BioConventionRegistry = Field(default_factory=BioConventionRegistry)
    nodes: dict[str, MechanismStepNode] = Field(default_factory=dict)

    def node_count(self) -> int:
        return len(self.nodes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "conventions": self.conventions.model_dump(),
            "nodes": {step_id: node.model_dump() for step_id, node in self.nodes.items()},
        }

    def has_cycle(self) -> bool:
        """Detect cycles in step dependencies using standard 3-color DFS."""
        state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

        def _visit(step_id: str) -> bool:
            st = state.get(step_id, 0)
            if st == 1:
                return True
            if st == 2:
                return False
            state[step_id] = 1
            node = self.nodes.get(step_id)
            if node is not None:
                for dep in node.depends_on:
                    if dep in self.nodes and _visit(dep):
                        return True
            state[step_id] = 2
            return False

        return any(_visit(sid) for sid in self.nodes)

    def missing_dependencies(self) -> list[tuple[str, str]]:
        missing: list[tuple[str, str]] = []
        for step_id, node in self.nodes.items():
            for dep in node.depends_on:
                if dep not in self.nodes:
                    missing.append((step_id, dep))
        return missing

    def topological_order(self) -> list[str]:
        """Deterministic Kahn's topological sort of step IDs."""
        in_degree: dict[str, int] = {sid: 0 for sid in self.nodes}
        children: dict[str, list[str]] = {sid: [] for sid in self.nodes}
        for sid, node in self.nodes.items():
            for dep in node.depends_on:
                if dep in self.nodes:
                    in_degree[sid] += 1
                    children[dep].append(sid)
        heap = [sid for sid, deg in in_degree.items() if deg == 0]
        heapq.heapify(heap)
        order: list[str] = []
        while heap:
            cur = heapq.heappop(heap)
            order.append(cur)
            for nxt in children[cur]:
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    heapq.heappush(heap, nxt)
        return order

    def ready_lemmas(self) -> list[MechanismStepNode]:
        """Return PENDING nodes whose dependencies are all VERIFIED."""
        return [
            node
            for node in self.nodes.values()
            if node.verification_status == "PENDING"
            and all(
                dep in self.nodes and self.nodes[dep].verification_status == "VERIFIED"
                for dep in node.depends_on
            )
        ]

    def failing_lemmas(self) -> list[MechanismStepNode]:
        return [node for node in self.nodes.values() if node.verification_status == "FAILED"]

    def falsified_steps(self) -> list[MechanismStepNode]:
        return [node for node in self.nodes.values() if node.verification_status == "FALSIFIED"]

    def surviving_steps(self) -> list[MechanismStepNode]:
        """Return steps that are neither FALSIFIED nor dependent on a FALSIFIED upstream step."""
        falsified_ids = {n.step_id for n in self.falsified_steps()}
        if not falsified_ids:
            return list(self.nodes.values())
        invalidated = set(falsified_ids)
        changed = True
        while changed:
            changed = False
            for sid, node in self.nodes.items():
                if sid not in invalidated and any(dep in invalidated for dep in node.depends_on):
                    invalidated.add(sid)
                    changed = True
        return [node for sid, node in self.nodes.items() if sid not in invalidated]

    def apply_experiment_outcome(self, outcome: ExperimentOutcome) -> tuple[list[str], list[str]]:
        """Apply a DBTL `ExperimentOutcome` to the DAG, returning `(falsified_ids, invalidated_downstream_ids)`."""
        target_id = outcome.target_step_id.strip()
        falsified_ids: list[str] = []
        invalidated_downstream: list[str] = []

        if target_id and target_id in self.nodes:
            node = self.nodes[target_id]
            note_parts = [f"[{outcome.outcome_id}] verdict={outcome.verdict}"]
            if outcome.observed_metric is not None:
                note_parts.append(f"observed={outcome.observed_metric:.4g}")
            if outcome.p_value is not None:
                note_parts.append(f"p={outcome.p_value:.4g}")
            if outcome.summary.strip():
                note_parts.append(outcome.summary.strip())
            if outcome.confounder_notes.strip():
                note_parts.append(f"confounder={outcome.confounder_notes.strip()}")
            note_text = "; ".join(note_parts)

            if outcome.verdict in ("FALSIFIED", "ABORTED"):
                node.verification_status = "FALSIFIED"
                node.trust_tier = "UNVERIFIED"
                node.trust_level = "UNVERIFIED"
                node.negative_result_notes.append(note_text)
                falsified_ids.append(target_id)
            elif outcome.verdict == "SUPPORTED":
                node.verification_status = "VERIFIED"
                node.evidence_grade = "ESTABLISHED"
                node.trust_tier = "CONSISTENT_WITH_PUBLIC_KB"
                node.trust_level = "SELF_VERIFIED"
            else:
                node.negative_result_notes.append(note_text)

        all_falsified = {n.step_id for n in self.falsified_steps()}
        if all_falsified:
            invalidated = set(all_falsified)
            changed = True
            while changed:
                changed = False
                for sid, node in self.nodes.items():
                    if sid not in invalidated and any(dep in invalidated for dep in node.depends_on):
                        invalidated.add(sid)
                        invalidated_downstream.append(sid)
                        changed = True
        return sorted(all_falsified), sorted(set(invalidated_downstream))

    def _downstream_reach(self, step_id: str) -> int:
        """Count nodes transitively reachable downstream from `step_id` (inclusive)."""
        children: dict[str, list[str]] = {sid: [] for sid in self.nodes}
        for sid, node in self.nodes.items():
            for dep in node.depends_on:
                if dep in children:
                    children[dep].append(sid)
        visited: set[str] = {step_id}
        stack = [step_id]
        while stack:
            cur = stack.pop()
            for nxt in children.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        return len(visited)

    def propagate_evidence_grades(self) -> tuple[dict[str, EvidenceGrade], dict[str, BioTrustTier]]:
        """Propagate weakest-link `EvidenceGrade` and `BioTrustTier` topologically down DAG edges."""
        if self.has_cycle():
            raise ValueError("MechanismDAG contains a cycle; cannot propagate evidence grades.")
        prop_grades: dict[str, EvidenceGrade] = {}
        prop_tiers: dict[str, BioTrustTier] = {}
        for sid in self.topological_order():
            node = self.nodes[sid]
            cur_grade: EvidenceGrade = node.evidence_grade
            cur_tier: BioTrustTier = node.trust_tier
            for dep_id in node.depends_on:
                if dep_id not in self.nodes:
                    continue
                edge_grade = node.edge_evidence_grades.get(dep_id, cur_grade)
                dep_grade = prop_grades.get(dep_id, self.nodes[dep_id].evidence_grade)
                dep_tier = prop_tiers.get(dep_id, self.nodes[dep_id].trust_tier)
                cur_grade = _min_evidence_grade(cur_grade, edge_grade, dep_grade)
                cur_tier = _min_trust_tier(cur_tier, dep_tier)
            prop_grades[sid] = cur_grade
            prop_tiers[sid] = cur_tier
        return prop_grades, prop_tiers

    def analyze_bottlenecks(self) -> MechanismBottleneckReport:
        """Grade every DAG edge by weakest-link evidence and surface the highest-leverage bottleneck."""
        if not self.nodes:
            return MechanismBottleneckReport(summary="MechanismDAG has no nodes.")
        if self.has_cycle():
            return MechanismBottleneckReport(summary="MechanismDAG contains a cycle; bottleneck analysis skipped.")

        prop_grades, prop_tiers = self.propagate_evidence_grades()
        edges: list[MechanismEdgeAssessment] = []
        for target_id in self.topological_order():
            target = self.nodes[target_id]
            reach = self._downstream_reach(target_id)
            for dep_id in dict.fromkeys(target.depends_on):
                if dep_id not in self.nodes:
                    continue
                src = self.nodes[dep_id]
                local_edge_grade = target.edge_evidence_grades.get(
                    dep_id, _min_evidence_grade(src.evidence_grade, target.evidence_grade)
                )
                edge_prop_grade = _min_evidence_grade(prop_grades[dep_id], local_edge_grade, target.evidence_grade)
                edge_prop_tier = _min_trust_tier(prop_tiers[dep_id], target.trust_tier)

                # Higher weakness weight for HYPOTHESIZED (3) > INFERRED (2) > ESTABLISHED (1),
                # boosted when either endpoint is not VERIFIED or trust tier is weak/unverified.
                grade_weakness = 3 - _EVIDENCE_GRADE_RANK.get(local_edge_grade, 0)
                unverified_bonus = 1.5 if (
                    target.verification_status != "VERIFIED" or src.verification_status != "VERIFIED"
                ) else 1.0
                tier_weakness = 1.0 + (7 - _TRUST_TIER_RANK.get(edge_prop_tier, 0)) / 7.0
                leverage = round(grade_weakness * unverified_bonus * tier_weakness * (1.0 + reach), 3)

                edges.append(
                    MechanismEdgeAssessment(
                        source_id=dep_id,
                        target_id=target_id,
                        edge_evidence_grade=local_edge_grade,
                        propagated_evidence_grade=edge_prop_grade,
                        propagated_trust_tier=edge_prop_tier,
                        downstream_reach=reach,
                        leverage_score=leverage,
                        rationale=(
                            f"Edge {dep_id} -> {target_id}: local={local_edge_grade}, "
                            f"propagated={edge_prop_grade}/{edge_prop_tier}, reach={reach}."
                        ),
                    )
                )

        # Prioritize unverified / non-ESTABLISHED edges for experimental testing.
        unverified_or_weak = [
            e
            for e in edges
            if e.edge_evidence_grade != "ESTABLISHED"
            or self.nodes[e.target_id].verification_status != "VERIFIED"
            or self.nodes[e.source_id].verification_status != "VERIFIED"
        ]
        candidates = unverified_or_weak or edges
        bottleneck = max(candidates, key=lambda e: (e.leverage_score, e.downstream_reach)) if candidates else None

        weakest_grade = _min_evidence_grade(*prop_grades.values())
        weakest_tier = _min_trust_tier(*prop_tiers.values())
        summary = (
            f"Highest-leverage bottleneck edge: {bottleneck.source_id} -> {bottleneck.target_id} "
            f"(grade={bottleneck.edge_evidence_grade}, propagated={bottleneck.propagated_evidence_grade}, "
            f"reach={bottleneck.downstream_reach}, leverage={bottleneck.leverage_score:.2f})."
            if bottleneck is not None
            else f"No directed edges in MechanismDAG (weakest grade={weakest_grade})."
        )
        return MechanismBottleneckReport(
            propagated_node_grades=prop_grades,
            propagated_node_trust_tiers=prop_tiers,
            edges=edges,
            bottleneck_edge=bottleneck,
            weakest_overall_grade=weakest_grade,
            weakest_overall_trust_tier=weakest_tier,
            summary=summary,
        )

    def _transitive_deps(self, step_id: str) -> list[str]:
        seen: set[str] = set()
        order: list[str] = []

        def _walk(cur: str) -> None:
            node = self.nodes.get(cur)
            if node is None:
                return
            for dep in node.depends_on:
                if dep in self.nodes and dep not in seen:
                    seen.add(dep)
                    _walk(dep)
                    order.append(dep)

        _walk(step_id)
        return order

    def build_dependency_context(self, step_id: str) -> str:
        """Render bounded upstream context (conventions + verified direct dependencies)."""
        lines = [self.conventions.to_prompt_block()]
        node = self.nodes.get(step_id)
        if node is None or not node.depends_on:
            return "\n".join(lines)
        lines.append("\nVerified Upstream Mechanism Steps:")
        for dep_id in node.depends_on:
            dep = self.nodes.get(dep_id)
            if dep is None:
                continue
            lines.append(f"- [{dep.step_id}] {dep.title}: {dep.statement}")
            if dep.sympy_code.strip():
                lines.append(f"  Code:\n{dep.sympy_code.strip()}")
        return "\n".join(lines)

    def compose_final_proposal_code(self, *, require_all_verified: bool = True) -> str:
        """Assemble composite executable script from topologically ordered MechanismDAG steps."""
        order = self.topological_order()
        if not order:
            return ""
        if require_all_verified and any(
            self.nodes[sid].verification_status != "VERIFIED" for sid in order
        ):
            return ""
        verified_ids = [sid for sid in order if self.nodes[sid].verification_status == "VERIFIED"]
        if not verified_ids:
            return ""
        parts: list[str] = []
        for idx, sid in enumerate(verified_ids):
            node = self.nodes[sid]
            code = (node.sympy_code or node.quantitative_code).strip()
            if not code:
                continue
            is_last = idx == len(verified_ids) - 1
            if is_last:
                parts.append(f"# --- Terminal mechanism step: {sid} ---\n{code}")
            else:
                try:
                    parts.append(f"# --- Verified mechanism step: {sid} ---\n{_strip_assertions(code)}")
                except SyntaxError:
                    parts.append(f"# --- Verified mechanism step: {sid} ---\n{code}")
        return "\n\n".join(parts)


def build_round2_continuation_plan(
    dag: MechanismDAG,
    outcome: ExperimentOutcome,
    spec: BioConstraintSpec | None = None,
) -> Round2ContinuationPlan:
    """Apply a DBTL `ExperimentOutcome`, update bounds, prune falsified branches, and prepare Round-2 redesign."""
    falsified_ids, invalidated_downstream = dag.apply_experiment_outcome(outcome)
    surviving = dag.surviving_steps()
    surviving_ids = sorted(n.step_id for n in surviving)

    updated_bounds: dict[str, str] = {}
    if spec is not None:
        spec.physiological_bounds.update(outcome.updated_physiological_bounds)
        updated_bounds = dict(spec.physiological_bounds)
    else:
        updated_bounds = dict(outcome.updated_physiological_bounds)

    neg_memory: list[str] = []
    for node in dag.nodes.values():
        for note in node.negative_result_notes:
            neg_memory.append(f"[{node.step_id}] {note}")
    if outcome.verdict in ("FALSIFIED", "ABORTED") and not neg_memory and outcome.summary.strip():
        neg_memory.append(f"[{outcome.outcome_id}] {outcome.summary.strip()}")

    bottleneck_summary = ""
    if surviving and not dag.has_cycle():
        surviving_dag = MechanismDAG(
            session_id=dag.session_id,
            conventions=dag.conventions,
            nodes={n.step_id: n for n in surviving},
        )
        bottleneck_summary = surviving_dag.analyze_bottlenecks().summary

    prompt_lines = [
        f"DBTL ROUND-2 REDESIGN (prior session: {dag.session_id or outcome.session_id}):",
        f"- Prior outcome [{outcome.outcome_id}]: verdict={outcome.verdict} on step '{outcome.target_step_id or 'unspecified'}'.",
    ]
    if falsified_ids:
        prompt_lines.append(
            f"- FALSIFIED steps (DO NOT re-propose): {', '.join(falsified_ids)}."
        )
    if invalidated_downstream:
        prompt_lines.append(
            f"- Invalidated downstream steps: {', '.join(invalidated_downstream)}."
        )
    if surviving_ids:
        prompt_lines.append(
            f"- Surviving/alternative steps to prioritize: {', '.join(surviving_ids)}."
        )
    if updated_bounds:
        bounds_str = ", ".join(f"{k}={v}" for k, v in sorted(updated_bounds.items()))
        prompt_lines.append(f"- Updated physiological bounds: {bounds_str}.")
    if neg_memory:
        prompt_lines.append("- Negative-result memory:")
        for item in neg_memory[:10]:
            prompt_lines.append(f"  * {item}")
    if bottleneck_summary:
        prompt_lines.append(f"- Next surviving bottleneck: {bottleneck_summary}")

    return Round2ContinuationPlan(
        prior_session_id=dag.session_id or outcome.session_id,
        outcome_id=outcome.outcome_id,
        verdict=outcome.verdict,
        falsified_step_ids=falsified_ids,
        invalidated_downstream_step_ids=invalidated_downstream,
        surviving_step_ids=surviving_ids,
        updated_physiological_bounds=updated_bounds,
        negative_result_memory=neg_memory,
        bottleneck_edge_summary=bottleneck_summary,
        redesign_prompt="\n".join(prompt_lines),
    )


def deserialize_mechanism_dag(raw: dict[str, Any]) -> MechanismDAG:
    """Deserialize a persisted MechanismDAG dictionary."""
    raw_conv = raw.get("conventions") or {}
    raw_nodes = raw.get("nodes") or {}
    nodes = {
        str(step_id): MechanismStepNode.model_validate(node_dict)
        for step_id, node_dict in raw_nodes.items()
    }
    return MechanismDAG(
        session_id=str(raw.get("session_id", "")),
        conventions=BioConventionRegistry.model_validate(raw_conv)
        if isinstance(raw_conv, dict)
        else BioConventionRegistry(),
        nodes=nodes,
    )


def build_bio_lemma_plan_prompt(
    problem: str,
    directives: list[str] | None = None,
    papers: list[ArxivPaper] | None = None,
    *,
    constraint_spec_contract: str = "",
) -> str:
    """Prompt the planner to decompose a biological question into an acyclic MechanismDAG."""
    parts = [
        "Decompose the following bioengineering problem into a dependency-ordered Causal Mechanism DAG "
        f"({MIN_PLAN_STEPS}–{MAX_PLAN_STEPS} steps).",
        "",
        f"PROBLEM:\n{problem.strip()}",
    ]
    if constraint_spec_contract.strip():
        parts.append(f"\n{constraint_spec_contract.strip()}")
    if directives:
        parts.append("\nUSER DIRECTIVES:")
        for d in directives:
            parts.append(f"- {d}")
    if papers:
        parts.append("\nPINNED REFERENCES:")
        for p in papers[:10]:
            parts.append(f"- {p.title} ({p.url})")
    parts.extend(
        [
            "",
            "Return JSON matching the schema with `conventions` and `lemmas` (ordered from "
            "molecular events -> cellular pathway -> physiological phenotype -> assay readout). "
            "Each lemma must have unique `lemma_id`, `title`, `statement`, `depends_on`, and "
            "`exported_expr_name`, and may optionally include `evidence_grade` "
            "(`ESTABLISHED`, `INFERRED`, or `HYPOTHESIZED`) and `edge_evidence_grades` "
            "(mapping upstream `depends_on` IDs to `ESTABLISHED`, `INFERRED`, or `HYPOTHESIZED`).",
            NO_FORMAT_INSTRUCTION,
        ]
    )
    return "\n".join(parts)


def parse_bio_lemma_plan_payload(
    raw: Any,
    *,
    session_id: str = "",
) -> MechanismDAG | None:
    """Parse an LLM-generated DAG plan JSON into a validated acyclic `MechanismDAG`."""
    if not isinstance(raw, dict):
        return None
    raw_lemmas = raw.get("lemmas") or raw.get("nodes") or []
    if isinstance(raw_lemmas, dict):
        raw_items = list(raw_lemmas.values())
    elif isinstance(raw_lemmas, list):
        raw_items = raw_lemmas
    else:
        return None

    raw_conv = raw.get("conventions") or {}
    conventions = BioConventionRegistry()
    if isinstance(raw_conv, dict):
        if isinstance(raw_conv.get("units"), str) and raw_conv["units"].strip():
            conventions.organism = raw_conv["units"].strip()
        if isinstance(raw_conv.get("conventions"), dict):
            conventions.conventions = {
                str(k): str(v) for k, v in raw_conv["conventions"].items()
            }
        if isinstance(raw_conv.get("symbol_definitions"), dict):
            conventions.entity_definitions = {
                str(k): str(v) for k, v in raw_conv["symbol_definitions"].items()
            }

    nodes: dict[str, MechanismStepNode] = {}
    stages_cycle = ("molecular_event", "cellular_pathway", "physiological_phenotype", "assay_readout")
    for idx, item in enumerate(raw_items[:MAX_PLAN_STEPS]):
        if not isinstance(item, dict):
            continue
        sid = str(item.get("lemma_id") or item.get("step_id") or f"M{idx + 1}").strip()
        title = str(item.get("title") or sid).strip()
        statement = str(item.get("statement") or title).strip()
        if not sid or sid in nodes:
            continue
        raw_stage = str(item.get("stage") or stages_cycle[min(idx, len(stages_cycle) - 1)])
        stage = raw_stage if raw_stage in _VALID_STAGES else stages_cycle[min(idx, len(stages_cycle) - 1)]
        deps = [str(d).strip() for d in (item.get("depends_on") or []) if str(d).strip() and str(d).strip() != sid]
        raw_grade = str(item.get("evidence_grade") or "HYPOTHESIZED").strip().upper()
        evidence_grade: EvidenceGrade = (
            raw_grade if raw_grade in _EVIDENCE_GRADE_RANK else "HYPOTHESIZED"
        )
        raw_edge_grades = item.get("edge_evidence_grades")
        edge_grades: dict[str, EvidenceGrade] = {}
        if isinstance(raw_edge_grades, dict):
            for dep_k, g_val in raw_edge_grades.items():
                dep_key = str(dep_k).strip()
                g_norm = str(g_val or "").strip().upper()
                if dep_key and dep_key != sid and g_norm in _EVIDENCE_GRADE_RANK:
                    edge_grades[dep_key] = g_norm
        nodes[sid] = MechanismStepNode(
            step_id=sid,
            stage=stage,  # type: ignore[arg-type]
            title=title,
            statement=statement,
            depends_on=deps,
            evidence_grade=evidence_grade,
            edge_evidence_grades=edge_grades,
            exported_expr_name=str(item.get("exported_expr_name") or "").strip(),
        )

    if len(nodes) < MIN_PLAN_STEPS:
        return None
    # Prune dangling dependency references (and matching edge grades)
    for node in nodes.values():
        node.depends_on = [d for d in node.depends_on if d in nodes]
        valid_deps = set(node.depends_on)
        node.edge_evidence_grades = {
            k: v for k, v in node.edge_evidence_grades.items() if k in valid_deps
        }

    dag = MechanismDAG(session_id=session_id, conventions=conventions, nodes=nodes)
    if dag.has_cycle():
        return None
    return dag


def build_bio_lemma_prove_prompt(
    problem: str,
    node: MechanismStepNode,
    dep_context: str,
    *,
    max_scratchpad_turns: int = 0,
) -> str:
    """Prompt an agent to formalize and quantitatively verify a single MechanismDAG step."""
    scratch_hint = (
        f"\nYou may run up to {max_scratchpad_turns} scratchpad calculation turns before committing."
        if max_scratchpad_turns > 0
        else ""
    )
    export_hint = (
        f"Export the key quantity as `{node.exported_expr_name}`."
        if node.exported_expr_name
        else "Expose `RESULT_METRIC` if this step computes a numeric observable."
    )
    return (
        f"Verify Mechanism DAG Step [{node.step_id}]: {node.title}\n"
        f"Stage: {node.stage}\n"
        f"Statement: {node.statement}\n\n"
        f"Problem Context:\n{problem.strip()}\n\n"
        f"{dep_context.strip()}\n\n"
        f"Write a self-contained, AST-safe Python verification script (math/numpy/scipy/sympy/mpmath only) "
        f"with explicit assertions checking consistency, physiological bounds, or sensitivity. "
        f"{export_hint}{scratch_hint}\n"
        f"Return JSON with `latex`, `sympy_code`, and `explanation`.{NO_FORMAT_INSTRUCTION}"
    )


async def verify_bio_lemma_node_async(
    graph: MechanismDAG,
    step_id: str,
    *,
    timeout_seconds: float | None = None,
) -> MechanismStepNode:
    """Verify a MechanismDAG node in VIBE's `bio_compute` sandbox with upstream code prepended."""
    node = graph.nodes[step_id]
    node.attempt_count += 1
    code = (node.sympy_code or node.quantitative_code).strip()
    if not code:
        node.verification_status = "FAILED"
        node.trust_tier = "UNVERIFIED"
        node.stderr = "No quantitative verification code provided for mechanism step."
        return node

    profile = build_vibe_sandbox_profile()
    preamble_parts: list[str] = []
    for dep_id in graph._transitive_deps(step_id):
        dep = graph.nodes.get(dep_id)
        if dep is None or dep.verification_status != "VERIFIED":
            continue
        dep_code = (dep.sympy_code or dep.quantitative_code).strip()
        if not dep_code:
            continue
        try:
            preamble_parts.append(f"# --- Upstream verified step: {dep_id} ---\n{_strip_assertions(dep_code)}")
        except SyntaxError:
            continue

    combined = "\n\n".join([*preamble_parts, f"# --- Current step: {step_id} ---\n{code}"])
    try:
        validate_verification_ast(combined, require_assertion=True, profile=profile)
    except (SyntaxError, UnsafeVerificationCodeError) as exc:
        node.verification_status = "FAILED"
        node.trust_tier = "UNVERIFIED"
        node.stderr = f"AST safety validation failed: {exc}"
        return node

    timeout = float(timeout_seconds) if timeout_seconds is not None else 15.0
    sem = get_verification_semaphore()
    async with sem:
        res = await asyncio.to_thread(
            run_bio_compute,
            combined,
            timeout_seconds=timeout,
            require_assertion=True,
        )
    node.stdout = res.stdout
    node.stderr = res.stderr
    node.quantitative_code = code
    if res.status == "VERIFIED":
        node.verification_status = "VERIFIED"
        node.trust_tier = "MODEL_CONSERVATION_CHECKED"
        node.trust_level = "SELF_VERIFIED"
    elif res.status == "UNAVAILABLE":
        node.verification_status = "UNAVAILABLE"
        node.trust_tier = "UNVERIFIED"
        node.trust_level = "UNVERIFIED"
    else:
        node.verification_status = "FAILED"
        node.trust_tier = "UNVERIFIED"
        node.trust_level = "UNVERIFIED"
    return node
