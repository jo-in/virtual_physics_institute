"""Phase 0 Frozen Biological Constraint Spec authoring, parsing, and sandbox evaluation."""

from __future__ import annotations

import asyncio
import keyword
import re
from typing import Any, get_args

from agentic_science_core.orchestrator.prompts import NO_FORMAT_INSTRUCTION
from agentic_science_core.schemas import ArxivPaper, SpecCheckCategory, SpecCheckResult
from agentic_science_sandbox.sandbox import (
    FORBIDDEN_BUILTINS,
    FORBIDDEN_NAMES,
    UnsafeVerificationCodeError,
    validate_verification_ast,
)
from pydantic import BaseModel, Field, field_validator

from .sandbox_plugin import run_bio_compute
from .sandbox_profile import build_vibe_sandbox_profile

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VALID_SPEC_CATEGORIES: frozenset[str] = frozenset(get_args(SpecCheckCategory))
MAX_SPEC_CHECKS = 20
MAX_SPEC_CHECK_CODE_CHARS = 8_000
MAX_SPEC_EXPECTED_SYMBOLS = 24
MAX_SPEC_CONVENTIONS = 20
_DEFAULT_SYMBOL_ASSUMPTION = "real=True"
_ALLOWED_ASSUMPTIONS: frozenset[str] = frozenset(
    {"positive=True", "real=True", "nonnegative=True", "integer=True"}
)


def _is_safe_identifier(name: str) -> bool:
    """Return True iff `name` is a valid, non-keyword, AST-sandbox-safe Python identifier."""
    return bool(
        _IDENT_RE.match(name)
        and not keyword.iskeyword(name)
        and not name.startswith("__")
        and name not in FORBIDDEN_BUILTINS
        and name not in FORBIDDEN_NAMES
    )


def _sanitize_assumption(raw: Any) -> str:
    if not isinstance(raw, str):
        return _DEFAULT_SYMBOL_ASSUMPTION
    tokens: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = re.sub(r"\s+", "", part.strip())
        if cleaned in _ALLOWED_ASSUMPTIONS and cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)
    return ", ".join(tokens) if tokens else _DEFAULT_SYMBOL_ASSUMPTION


def _validate_bio_code_ast(code: str) -> None:
    profile = build_vibe_sandbox_profile()
    validate_verification_ast(code, require_assertion=False, profile=profile)


class BioConstraintCheckSpec(BaseModel):
    """A single frozen executable check belonging to a VIBE Phase 0 constraint spec."""

    name: str
    category: SpecCheckCategory = "empirical_bound"
    description: str = ""
    sympy_code: str
    required: bool = True


class VibeConstraintSpec(BaseModel):
    """Frozen Phase 0 biological contract against which candidate proposals are evaluated."""

    title: str = ""
    conventions: dict[str, str] = Field(default_factory=dict)
    target_quantity: str = ""
    target_variable: str = Field(default="RESULT_METRIC", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    expected_symbols: list[str] = Field(default_factory=list)
    symbol_assumptions: dict[str, str] = Field(default_factory=dict)
    checks: list[BioConstraintCheckSpec] = Field(default_factory=list)
    frozen: bool = True
    approved_by_user: bool = False
    authored_by: str = ""

    @field_validator("target_variable")
    @classmethod
    def _validate_target_variable(cls, value: str) -> str:
        if not _is_safe_identifier(value):
            raise ValueError(
                f"target_variable {value!r} must be a valid non-keyword, sandbox-safe identifier."
            )
        return value

    def prompt_contract(self) -> str:
        """Render the frozen contract so proposers know the exact variable, conventions, and checks."""
        lines: list[str] = []
        header = (
            f"Frozen Biological Constraint Spec: {self.title}"
            if self.title
            else "Frozen Biological Constraint Spec"
        )
        lines.append(header)
        if self.target_quantity:
            lines.append(f"Target Observable: {self.target_quantity}")
        lines.append(
            f"Target Variable Contract: Assign your primary quantitative metric/fold-change/expression "
            f"to `{self.target_variable}` at top level in your verification Python code."
        )
        if self.conventions:
            lines.append("Biological Conventions (organism, strain, latency program, accessions):")
            for key in sorted(self.conventions):
                lines.append(f"  - {key}: {self.conventions[key]}")
        if self.expected_symbols:
            lines.append("Expected Symbols / Parameters:")
            for sym in self.expected_symbols:
                assumption = self.symbol_assumptions.get(sym, _DEFAULT_SYMBOL_ASSUMPTION)
                lines.append(f"  - {sym} ({assumption})")
        if self.checks:
            lines.append("Frozen Checks:")
            for chk in self.checks:
                req = "REQUIRED" if chk.required else "OPTIONAL"
                desc = f" — {chk.description}" if chk.description else ""
                lines.append(f"  - [{req}] {chk.name} ({chk.category}){desc}")
        return "\n".join(lines)


class BioSpecEvaluationOutcome(BaseModel):
    """Aggregated outcome of evaluating a candidate proposal against a frozen biological spec."""

    spec_pass_rate: float = 0.0
    checks_passed: int = 0
    checks_total: int = 0
    results: list[SpecCheckResult] = Field(default_factory=list)


def build_bio_phase0_spec_system_prompt(author_name: str, role_title: str) -> str:
    return (
        f"You are {author_name}, {role_title}. "
        "Formalize an independent, executable Biological Constraint Spec for Phase 0. "
        "Prioritize organism/strain/latency accuracy, canonical registry IDs, dominant confounders, "
        "and quantitative falsifiability bounds."
    )


def build_bio_phase0_spec_prompt(
    problem: str,
    directives: list[str] | None = None,
    papers: list[ArxivPaper] | None = None,
    *,
    literature_grounding: str = "",
) -> str:
    """Build the Phase 0 prompt asking the lead biologist to emit a frozen JSON constraint spec."""
    parts: list[str] = [
        "Compile a Phase 0 Frozen Biological Constraint Spec for the following bioengineering question.",
        "",
        f"PROBLEM:\n{problem.strip()}",
    ]
    if directives:
        parts.append("\nUSER DIRECTIVES:")
        for d in directives:
            parts.append(f"- {d}")
    if papers:
        parts.append("\nPINNED REFERENCES:")
        for p in papers[:10]:
            parts.append(f"- {p.title} ({p.url})")
    if literature_grounding.strip():
        parts.append(f"\nLITERATURE GROUNDING:\n{literature_grounding.strip()}")
    parts.extend(
        [
            "",
            "REQUIREMENTS:",
            "- Assign `conventions` covering organism/taxid, tissue/cell type, viral strain/isoform, "
            "latency program, and canonical accession IDs (UniProt/HGNC/PDB/ChEMBL).",
            "- Set `target_quantity` to the primary comparative metric (e.g., selective dependency fold-change "
            "or occupancy ratio).",
            "- Provide 2–6 executable Python checks using only safe math/numpy/scipy/sympy/mpmath "
            "assertions that test candidate code exposing `RESULT_METRIC` (e.g., positivity, physiological "
            "bounds, sensitivity limits, or counter-screen selectivity).",
            "- Each check `category` must be one of: dimensional, symmetry, limit, positivity_causality, "
            "empirical_bound.",
            "- Never use network calls, filesystem I/O, or OS imports.",
            NO_FORMAT_INSTRUCTION,
        ]
    )
    return "\n".join(parts)


def parse_bio_constraint_spec_payload(
    raw: Any,
    *,
    authored_by: str = "",
) -> VibeConstraintSpec | None:
    """Parse and AST-validate an LLM-authored Phase 0 biological constraint spec JSON payload."""
    if not isinstance(raw, dict):
        return None

    title = str(raw.get("title") or "").strip()[:240]
    target_quantity = str(raw.get("target_quantity") or "").strip()[:300]

    raw_conventions = raw.get("conventions")
    conventions: dict[str, str] = {}
    if isinstance(raw_conventions, dict):
        for k, v in list(raw_conventions.items())[:MAX_SPEC_CONVENTIONS]:
            key = str(k).strip()[:80]
            val = str(v).strip()[:400]
            if key and val:
                conventions[key] = val

    raw_syms = raw.get("expected_symbols")
    expected_symbols: list[str] = []
    if isinstance(raw_syms, list):
        for item in raw_syms[:MAX_SPEC_EXPECTED_SYMBOLS]:
            sym = str(item).strip()
            if _is_safe_identifier(sym) and sym not in expected_symbols:
                expected_symbols.append(sym)

    raw_assumptions = raw.get("symbol_assumptions")
    symbol_assumptions: dict[str, str] = {}
    if isinstance(raw_assumptions, dict):
        for k, v in raw_assumptions.items():
            sym = str(k).strip()
            if sym in expected_symbols:
                symbol_assumptions[sym] = _sanitize_assumption(v)

    raw_checks = raw.get("checks")
    checks: list[BioConstraintCheckSpec] = []
    if isinstance(raw_checks, list):
        for item in raw_checks[:MAX_SPEC_CHECKS]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:120]
            code = str(item.get("sympy_code") or "").strip()
            if not name or not code or len(code) > MAX_SPEC_CHECK_CODE_CHARS:
                continue
            try:
                _validate_bio_code_ast(code)
            except (SyntaxError, UnsafeVerificationCodeError):
                continue
            raw_cat = str(item.get("category") or "empirical_bound").strip()
            cat: SpecCheckCategory = (
                raw_cat if raw_cat in _VALID_SPEC_CATEGORIES else "empirical_bound"
            )
            checks.append(
                BioConstraintCheckSpec(
                    name=name,
                    category=cat,
                    description=str(item.get("description") or "").strip()[:400],
                    sympy_code=code,
                    required=bool(item.get("required", True)),
                )
            )

    if not checks:
        return None

    return VibeConstraintSpec(
        title=title,
        conventions=conventions,
        target_quantity=target_quantity,
        target_variable="RESULT_METRIC",
        expected_symbols=expected_symbols,
        symbol_assumptions=symbol_assumptions,
        checks=checks,
        frozen=True,
        approved_by_user=False,
        authored_by=authored_by,
    )


async def evaluate_bio_proposal_against_spec_async(
    spec: VibeConstraintSpec,
    candidate_code: str,
    *,
    timeout_seconds: float | None = None,
) -> BioSpecEvaluationOutcome:
    """Evaluate a candidate proposal's quantitative script against each check in `spec`."""
    if not spec.checks:
        return BioSpecEvaluationOutcome()

    timeout = float(timeout_seconds) if timeout_seconds is not None else 15.0
    loop = asyncio.get_running_loop()
    results: list[SpecCheckResult] = []
    passed = 0

    for chk in spec.checks:
        combined = f"{candidate_code.strip()}\n\n# --- Frozen Spec Check: {chk.name} ---\n{chk.sympy_code.strip()}\n"

        def _run_check(code: str = combined) -> Any:
            return run_bio_compute(code, timeout_seconds=timeout, require_assertion=True)

        check_res = await loop.run_in_executor(None, _run_check)
        if check_res.status == "VERIFIED":
            status = "VERIFIED"
            is_passed = True
            passed += 1
        elif check_res.status == "UNAVAILABLE":
            status = "UNAVAILABLE"
            is_passed = False
        else:
            status = "FAILED"
            is_passed = False
        results.append(
            SpecCheckResult(
                name=chk.name,
                category=chk.category,
                passed=is_passed,
                status=status,  # type: ignore[arg-type]
                detail=(check_res.stderr or check_res.stdout or "").strip()[:500],
                duration_ms=check_res.duration_ms,
            )
        )

    total = len(results)
    rate = round(passed / total, 4) if total > 0 else 0.0
    return BioSpecEvaluationOutcome(
        spec_pass_rate=rate,
        checks_passed=passed,
        checks_total=total,
        results=results,
    )
