"""Verified Lemma Graph & Convention Registry (WS-4).

Decomposes derivations into an explicit DAG of lemmas sharing a frozen
`ConventionRegistry`. Each lemma is proved in bounded context (conventions +
direct dependencies only) and verified in the AST-validated SymPy sandbox with
its verified transitive dependencies prepended (upstream assertions stripped).
"""

from __future__ import annotations

import ast
import asyncio
import heapq
import keyword
from typing import Any

from agentic_science_core.schemas import (
    ArxivPaper,
    ProverCheckResult,
    VerificationStatus,
    VerificationTrustLevel,
)
from agentic_science_sandbox.sandbox import UnsafeVerificationCodeError, validate_verification_ast
from pydantic import BaseModel, Field

from vpi_physics.verifiers.suite import get_verification_semaphore
from vpi_physics.verifiers.sympy_prover import run_sympy_check

MIN_PLAN_LEMMAS = 2
MAX_PLAN_LEMMAS = 8
MAX_IDENTIFIER_LENGTH = 64


def _is_valid_identifier(value: str) -> bool:
    """Return True if `value` is a safe, non-keyword, non-dunder Python identifier."""
    if not value or len(value) > MAX_IDENTIFIER_LENGTH:
        return False
    if value.startswith("__") or keyword.iskeyword(value):
        return False
    return value.isidentifier()


class _AssertStripper(ast.NodeTransformer):
    """AST transformer replacing `assert` statements with `pass`."""

    def visit_Assert(self, node: ast.Assert) -> ast.AST:
        return ast.copy_location(ast.Pass(), node)


def _strip_assertions(code: str) -> str:
    """Return `code` with all `assert` statements replaced by `pass`."""
    tree = ast.parse(code, mode="exec")
    stripped = _AssertStripper().visit(tree)
    ast.fix_missing_locations(stripped)
    return ast.unparse(stripped)


class ConventionRegistry(BaseModel):
    """Shared physical conventions and symbol table frozen across a lemma DAG."""

    metric_signature: str = ""
    units: str = "natural (hbar = c = 1)"
    conventions: dict[str, str] = Field(default_factory=dict)
    symbol_definitions: dict[str, str] = Field(default_factory=dict)

    def to_prompt_block(self) -> str:
        """Render a compact, unambiguous convention block for LLM prompts."""
        lines: list[str] = ["Convention Registry:"]
        if self.metric_signature.strip():
            lines.append(f"- Metric signature: {self.metric_signature.strip()}")
        if self.units.strip():
            lines.append(f"- Units: {self.units.strip()}")
        if self.conventions:
            lines.append("- Conventions:")
            for key in sorted(self.conventions):
                lines.append(f"  * {key}: {self.conventions[key]}")
        if self.symbol_definitions:
            lines.append("- Symbol definitions:")
            for sym in sorted(self.symbol_definitions):
                lines.append(f"  * {sym}: {self.symbol_definitions[sym]}")
        return "\n".join(lines)


class LemmaNode(BaseModel):
    """A single verifiable lemma inside a `LemmaGraph`."""

    lemma_id: str
    title: str
    statement: str
    depends_on: list[str] = Field(default_factory=list)
    exported_expr_name: str = ""
    latex: str = ""
    sympy_code: str = ""
    verification_status: VerificationStatus = "PENDING"
    trust_level: VerificationTrustLevel = "UNVERIFIED"
    stdout: str = ""
    stderr: str = ""
    author_id: str = ""
    attempt_count: int = 0


class LemmaGraph(BaseModel):
    """Acyclic dependency graph of lemmas sharing a `ConventionRegistry`."""

    session_id: str = ""
    conventions: ConventionRegistry = Field(default_factory=ConventionRegistry)
    nodes: dict[str, LemmaNode] = Field(default_factory=dict)

    def add_lemma(self, node: LemmaNode) -> None:
        """Insert a lemma node after validating dependencies and DAG acyclicity."""
        for dep_id in node.depends_on:
            if dep_id != node.lemma_id and dep_id not in self.nodes:
                raise ValueError(
                    f"Unknown dependency '{dep_id}' referenced by lemma '{node.lemma_id}'."
                )

        had_prev = node.lemma_id in self.nodes
        prev_node = self.nodes.get(node.lemma_id)
        self.nodes[node.lemma_id] = node
        try:
            self.topological_order()
        except ValueError:
            if had_prev and prev_node is not None:
                self.nodes[node.lemma_id] = prev_node
            else:
                self.nodes.pop(node.lemma_id, None)
            raise

    def topological_order(self) -> list[str]:
        """Return lemma IDs in deterministic Kahn topological order preserving insertion order."""
        node_ids = list(self.nodes.keys())
        order_index = {lid: idx for idx, lid in enumerate(node_ids)}
        indegree: dict[str, int] = {lid: 0 for lid in node_ids}
        dependents: dict[str, list[str]] = {lid: [] for lid in node_ids}

        for lid, node in self.nodes.items():
            seen_deps: set[str] = set()
            for dep_id in node.depends_on:
                if dep_id not in self.nodes:
                    raise ValueError(
                        f"Unknown dependency '{dep_id}' referenced by lemma '{lid}'."
                    )
                if dep_id in seen_deps:
                    continue
                seen_deps.add(dep_id)
                indegree[lid] += 1
                dependents[dep_id].append(lid)

        heap: list[int] = [order_index[lid] for lid in node_ids if indegree[lid] == 0]
        heapq.heapify(heap)

        ordered: list[str] = []
        while heap:
            idx = heapq.heappop(heap)
            lid = node_ids[idx]
            ordered.append(lid)
            for child_id in dependents[lid]:
                indegree[child_id] -= 1
                if indegree[child_id] == 0:
                    heapq.heappush(heap, order_index[child_id])

        if len(ordered) != len(self.nodes):
            raise ValueError("Cycle detected in lemma dependency graph.")
        return ordered

    def transitive_dependencies(self, lemma_id: str) -> list[str]:
        """Return all upstream dependency IDs of `lemma_id` in topological order."""
        if lemma_id not in self.nodes:
            raise KeyError(f"Unknown lemma_id '{lemma_id}'.")

        ancestors: set[str] = set()
        stack: list[str] = list(self.nodes[lemma_id].depends_on)
        while stack:
            dep_id = stack.pop()
            if dep_id in ancestors or dep_id == lemma_id:
                continue
            if dep_id not in self.nodes:
                raise ValueError(
                    f"Unknown dependency '{dep_id}' referenced by lemma '{lemma_id}'."
                )
            ancestors.add(dep_id)
            stack.extend(self.nodes[dep_id].depends_on)

        topo = self.topological_order()
        return [lid for lid in topo if lid in ancestors]

    def ready_lemmas(self) -> list[LemmaNode]:
        """Return PENDING lemmas whose direct dependencies are all VERIFIED (in topological order)."""
        ready: list[LemmaNode] = []
        for lid in self.topological_order():
            node = self.nodes[lid]
            if node.verification_status == "PENDING" and all(
                self.nodes[dep_id].verification_status == "VERIFIED"
                for dep_id in node.depends_on
            ):
                ready.append(node)
        return ready

    def failing_lemmas(self) -> list[LemmaNode]:
        """Return FAILED lemmas whose direct dependencies are all VERIFIED (in topological order)."""
        failing: list[LemmaNode] = []
        for lid in self.topological_order():
            node = self.nodes[lid]
            if node.verification_status == "FAILED" and all(
                self.nodes[dep_id].verification_status == "VERIFIED"
                for dep_id in node.depends_on
            ):
                failing.append(node)
        return failing

    def build_dependency_context(self, lemma_id: str) -> str:
        """Build bounded prompt context containing ONLY conventions and direct dependencies."""
        if lemma_id not in self.nodes:
            raise KeyError(f"Unknown lemma_id '{lemma_id}'.")

        node = self.nodes[lemma_id]
        sections: list[str] = [self.conventions.to_prompt_block()]

        direct_ids = list(dict.fromkeys(node.depends_on))
        if not direct_ids:
            sections.append("Direct Dependencies: none")
        else:
            dep_lines: list[str] = ["Direct Dependencies:"]
            for dep_id in direct_ids:
                if dep_id not in self.nodes:
                    raise ValueError(
                        f"Unknown dependency '{dep_id}' referenced by lemma '{lemma_id}'."
                    )
                dep = self.nodes[dep_id]
                dep_lines.append(f"- [{dep.lemma_id}] {dep.title}")
                dep_lines.append(f"  Statement: {dep.statement}")
                if dep.latex.strip():
                    dep_lines.append(f"  LaTeX: {dep.latex.strip()}")
                if dep.exported_expr_name.strip():
                    dep_lines.append(
                        f"  Exported expression: {dep.exported_expr_name.strip()}"
                    )
            sections.append("\n".join(dep_lines))

        return "\n\n".join(sections)

    def assemble_sandbox_script(self, lemma_id: str) -> str:
        """Assemble executable SymPy script with AST-stripped verified upstream dependencies."""
        if lemma_id not in self.nodes:
            raise KeyError(f"Unknown lemma_id '{lemma_id}'.")

        node = self.nodes[lemma_id]
        parts: list[str] = []

        for dep_id in self.transitive_dependencies(lemma_id):
            dep = self.nodes[dep_id]
            if dep.verification_status == "VERIFIED" and dep.sympy_code.strip():
                stripped_dep = _strip_assertions(dep.sympy_code)
                parts.append(f"# --- Verified dependency: {dep.lemma_id} ---\n{stripped_dep}")

        target_code = node.sympy_code.strip()
        if target_code:
            parts.append(f"# --- Target lemma: {node.lemma_id} ---\n{target_code}")

        script = "\n\n".join(parts)
        validate_verification_ast(script, require_assertion=False)
        return script

    def compose_final_proposal_code(self, *, require_all_verified: bool = True) -> str:
        """Concatenate VERIFIED lemmas in topological order, keeping terminal assertions.

        When `require_all_verified` is True (default), returns an empty string if any lemma
        in the DAG is not VERIFIED or has empty verification code so incomplete DAGs cannot
        produce a passing composite script.
        """
        topo = self.topological_order()
        if not topo:
            return ""
        if require_all_verified and not all(
            self.nodes[lid].verification_status == "VERIFIED"
            and bool(self.nodes[lid].sympy_code.strip())
            for lid in topo
        ):
            return ""
        verified_ids = [
            lid
            for lid in topo
            if self.nodes[lid].verification_status == "VERIFIED"
            and self.nodes[lid].sympy_code.strip()
        ]
        if not verified_ids:
            return ""

        non_terminal: set[str] = set()
        for lid in verified_ids:
            for dep_id in self.nodes[lid].depends_on:
                if dep_id in verified_ids:
                    non_terminal.add(dep_id)

        parts: list[str] = []
        for lid in verified_ids:
            node = self.nodes[lid]
            if lid in non_terminal:
                body = _strip_assertions(node.sympy_code)
            else:
                body = node.sympy_code.strip()
            parts.append(f"# --- Lemma: {node.lemma_id} ({node.title}) ---\n{body}")

        return "\n\n".join(parts)


def build_lemma_plan_prompt(
    problem: str,
    directives: list[str],
    papers: list[ArxivPaper],
    constraint_spec_contract: str = "",
) -> str:
    """Build user prompt asking the planner LLM for a ConventionRegistry and 2-8 lemma DAG."""
    from agentic_science_core.orchestrator.prompts import NO_FORMAT_INSTRUCTION

    arxiv_constraints = [f"{p.arxiv_id}: {p.constraint_text}" for p in papers]
    spec_block = f"\n{constraint_spec_contract}" if constraint_spec_contract else ""
    return (
        f"Problem: {problem}\n"
        f"Chair Directives: {directives}\n"
        f"arXiv Constraints: {arxiv_constraints}\n"
        f"Decompose the derivation into a DAG of {MIN_PLAN_LEMMAS}-{MAX_PLAN_LEMMAS} ordered lemmas "
        "with a shared ConventionRegistry. The final lemma must export `RESULT_EXPR`.\n"
        "Return JSON with exact schema:\n"
        "{\n"
        '  "conventions": {\n'
        '    "metric_signature": "<e.g. (-,+,+,+) or (+,-,-,-)>",\n'
        '    "units": "<e.g. natural (hbar = c = 1)>",\n'
        '    "conventions": {"<name>": "<definition>"},\n'
        '    "symbol_definitions": {"<symbol>": "<meaning and units>"}\n'
        "  },\n"
        '  "lemmas": [\n'
        "    {\n"
        '      "lemma_id": "<valid identifier, e.g. L1>",\n'
        '      "title": "<short title>",\n'
        '      "statement": "<precise mathematical/physical claim>",\n'
        '      "depends_on": ["<upstream lemma_id>"],\n'
        '      "exported_expr_name": "<valid Python identifier; final lemma must use RESULT_EXPR>"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        f"{NO_FORMAT_INSTRUCTION}"
        f"{spec_block}"
    )


def build_lemma_prove_prompt(
    problem: str,
    node: LemmaNode,
    dep_context: str,
    *,
    max_scratchpad_turns: int = 0,
) -> str:
    """Build user prompt asking an agent to prove a single lemma in bounded context."""
    from agentic_science_core.orchestrator.prompts import NO_FORMAT_INSTRUCTION, scratchpad_instruction

    export_instruction = ""
    if node.exported_expr_name.strip():
        export_instruction = (
            f"Assign the verified SymPy expression for this lemma to `{node.exported_expr_name.strip()}`.\n"
        )
    return (
        f"Problem: {problem}\n\n"
        f"{dep_context}\n\n"
        f"Target Lemma: [{node.lemma_id}] {node.title}\n"
        f"Statement: {node.statement}\n"
        "Prove ONLY this target lemma using the conventions and direct dependencies above. "
        "Upstream verified dependencies will be prepended automatically in the sandbox.\n"
        f"{export_instruction}"
        "Include non-trivial `assert` statements in `sympy_code` that verify the lemma symbolically or numerically.\n"
        'Return JSON: {"latex": "<LaTeX derivation>", "sympy_code": "<Python/SymPy verification script>", '
        '"explanation": "<concise physical/mathematical explanation>"}.\n'
        f"{NO_FORMAT_INSTRUCTION}"
        f"{scratchpad_instruction(max_scratchpad_turns)}"
    )


def _parse_str_dict(raw: Any) -> dict[str, str] | None:
    """Validate and normalize a mapping of strings to strings."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        return None
    result: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip():
            return None
        if not isinstance(v, (str, int, float, bool)):
            return None
        result[k.strip()] = str(v).strip()
    return result


def parse_lemma_plan_payload(data: Any, *, session_id: str = "") -> LemmaGraph | None:
    """Safely parse and validate an untrusted LLM lemma-plan JSON payload into a `LemmaGraph`."""
    if not isinstance(data, dict):
        return None

    raw_lemmas = data.get("lemmas")
    if not isinstance(raw_lemmas, list) or not (
        MIN_PLAN_LEMMAS <= len(raw_lemmas) <= MAX_PLAN_LEMMAS
    ):
        return None

    raw_conv = data.get("conventions")
    if raw_conv is None:
        conventions = ConventionRegistry()
    elif isinstance(raw_conv, dict):
        metric_signature = raw_conv.get("metric_signature", "")
        units = raw_conv.get("units", "natural (hbar = c = 1)")
        if not isinstance(metric_signature, str) or not isinstance(units, str):
            return None
        conv_map = _parse_str_dict(raw_conv.get("conventions"))
        sym_map = _parse_str_dict(raw_conv.get("symbol_definitions"))
        if conv_map is None or sym_map is None:
            return None
        conventions = ConventionRegistry(
            metric_signature=metric_signature.strip(),
            units=units.strip() or "natural (hbar = c = 1)",
            conventions=conv_map,
            symbol_definitions=sym_map,
        )
    else:
        return None

    parsed_nodes: dict[str, LemmaNode] = {}
    for item in raw_lemmas:
        if not isinstance(item, dict):
            return None
        lemma_id = item.get("lemma_id")
        title = item.get("title")
        statement = item.get("statement")
        depends_on = item.get("depends_on", [])
        exported_expr_name = item.get("exported_expr_name", "")

        if not isinstance(lemma_id, str) or not _is_valid_identifier(lemma_id.strip()):
            return None
        lemma_id = lemma_id.strip()
        if lemma_id in parsed_nodes:
            return None

        if not isinstance(title, str) or not title.strip():
            return None
        if not isinstance(statement, str) or not statement.strip():
            return None

        if depends_on is None:
            depends_on = []
        if not isinstance(depends_on, list):
            return None
        clean_deps: list[str] = []
        for dep in depends_on:
            if not isinstance(dep, str) or not dep.strip():
                return None
            dep_clean = dep.strip()
            if dep_clean == lemma_id:
                return None
            if dep_clean not in clean_deps:
                clean_deps.append(dep_clean)

        if exported_expr_name is None:
            exported_expr_name = ""
        if not isinstance(exported_expr_name, str):
            return None
        exported_clean = exported_expr_name.strip()
        if exported_clean and not _is_valid_identifier(exported_clean):
            return None

        parsed_nodes[lemma_id] = LemmaNode(
            lemma_id=lemma_id,
            title=title.strip(),
            statement=statement.strip(),
            depends_on=clean_deps,
            exported_expr_name=exported_clean,
        )

    for lid, node in parsed_nodes.items():
        for dep_id in node.depends_on:
            if dep_id not in parsed_nodes:
                return None
            if dep_id == lid:
                return None

    graph = LemmaGraph(
        session_id=session_id,
        conventions=conventions,
        nodes=parsed_nodes,
    )
    try:
        graph.topological_order()
    except ValueError:
        return None
    return graph


def verify_lemma_node(
    graph: LemmaGraph,
    lemma_id: str,
    *,
    timeout_seconds: float | None = None,
) -> ProverCheckResult:
    """Assemble and verify a single lemma node via the SymPy AST sandbox."""
    if lemma_id not in graph.nodes:
        raise KeyError(f"Unknown lemma_id '{lemma_id}'.")

    node = graph.nodes[lemma_id]
    try:
        script = graph.assemble_sandbox_script(lemma_id)
    except (UnsafeVerificationCodeError, SyntaxError) as exc:
        result = ProverCheckResult(
            prover="sympy",
            engine_used="sympy-ast-subprocess",
            code=node.sympy_code,
            status="FAILED",
            stdout="",
            stderr=f"Assembly/AST Error: {exc}",
            duration_ms=0.0,
        )
        node.verification_status = "FAILED"
        node.trust_level = "UNVERIFIED"
        node.stdout = ""
        node.stderr = result.stderr
        node.attempt_count += 1
        return result

    result = run_sympy_check(
        script,
        timeout_seconds=timeout_seconds,
        require_assertion=True,
    )
    node.verification_status = result.status
    node.trust_level = "SELF_VERIFIED" if result.status == "VERIFIED" else "UNVERIFIED"
    node.stdout = result.stdout
    node.stderr = result.stderr
    node.attempt_count += 1
    return result


async def verify_lemma_node_async(
    graph: LemmaGraph,
    lemma_id: str,
    *,
    timeout_seconds: float | None = None,
) -> ProverCheckResult:
    """Run `verify_lemma_node` off the event loop, bounded by `get_verification_semaphore()`."""
    sem = get_verification_semaphore()
    async with sem:
        return await asyncio.to_thread(
            verify_lemma_node,
            graph,
            lemma_id,
            timeout_seconds=timeout_seconds,
        )
