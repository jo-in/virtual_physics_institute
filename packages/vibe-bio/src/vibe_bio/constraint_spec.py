"""Phase 0 Frozen Biological Constraint Spec authoring, parsing, and sandbox evaluation."""

from __future__ import annotations

import ast
import asyncio
import json
import keyword
import math
import re
import secrets
from typing import Any, get_args

from agentic_science_core.orchestrator.prompts import NO_FORMAT_INSTRUCTION
from agentic_science_core.schemas import ArxivPaper, SpecCheckCategory, SpecCheckResult
from agentic_science_sandbox.sandbox import (
    FORBIDDEN_BUILTINS,
    FORBIDDEN_NAMES,
    UnsafeVerificationCodeError,
    get_verification_semaphore,
    validate_verification_ast,
)
from pydantic import BaseModel, Field, ValidationError, field_validator

from .sandbox_plugin import run_bio_compute
from .sandbox_profile import build_vibe_sandbox_profile
from .schemas import BioFrozenCheck, CanonicalBioEntity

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
    ncbi_taxid: int | None = None
    organism_name: str = ""
    tissue_uberon_id: str = ""
    cell_type_cl_id: str = ""
    compartment: str = ""
    canonical_entities: list[CanonicalBioEntity] = Field(default_factory=list)
    conventions: dict[str, str] = Field(default_factory=dict)
    target_quantity: str = ""
    target_variable: str = Field(default="RESULT_METRIC", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    expected_symbols: list[str] = Field(default_factory=list)
    symbol_assumptions: dict[str, str] = Field(default_factory=dict)
    checks: list[BioConstraintCheckSpec] = Field(default_factory=list)
    frozen_checks: list[BioFrozenCheck] = Field(default_factory=list)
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
        if self.organism_name or self.ncbi_taxid is not None:
            org_parts: list[str] = []
            if self.organism_name:
                org_parts.append(self.organism_name)
            if self.ncbi_taxid is not None:
                org_parts.append(f"NCBI_Tax:{self.ncbi_taxid}")
            lines.append("Organism Context: " + " ".join(org_parts))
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
        if self.canonical_entities:
            lines.append("Canonical Entities:")
            for ent in self.canonical_entities[:12]:
                lines.append(f"  - {ent.symbol_or_name} ({ent.registry}:{ent.accession})")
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
        if self.frozen_checks:
            lines.append("Frozen Biological Rules:")
            for fchk in self.frozen_checks:
                desc = f" — {fchk.description}" if fchk.description else ""
                lines.append(f"  - [{fchk.severity}] {fchk.check_id} ({fchk.category}): {fchk.code_or_rule}{desc}")
        return "\n".join(lines)


class BioSpecEvaluationOutcome(BaseModel):
    """Aggregated outcome of evaluating a candidate proposal against a frozen biological spec."""

    spec_pass_rate: float = 0.0
    checks_passed: int = 0
    checks_total: int = 0
    required_all_passed: bool = True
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
    """Parse and AST-validate an LLM-authored or BioConstraintSpec-formatted Phase 0 contract."""
    if not isinstance(raw, dict):
        return None

    title = str(raw.get("title") or "").strip()[:240]
    target_quantity = str(raw.get("target_quantity") or raw.get("target_observable") or "").strip()[:300]
    raw_target_var = str(raw.get("target_variable") or "RESULT_METRIC").strip()
    target_variable = raw_target_var if _is_safe_identifier(raw_target_var) else "RESULT_METRIC"

    raw_taxid = raw.get("ncbi_taxid")
    ncbi_taxid: int | None = (
        raw_taxid
        if isinstance(raw_taxid, int) and not isinstance(raw_taxid, bool) and raw_taxid > 0
        else None
    )
    organism_name = str(raw.get("organism_name") or "").strip()[:120]
    tissue_uberon_id = str(raw.get("tissue_uberon_id") or "").strip()[:64]
    cell_type_cl_id = str(raw.get("cell_type_cl_id") or "").strip()[:64]
    compartment = str(raw.get("compartment") or "").strip()[:120]

    canonical_entities: list[CanonicalBioEntity] = []
    raw_entities = raw.get("canonical_entities")
    if isinstance(raw_entities, list):
        for item in raw_entities[:32]:
            if isinstance(item, CanonicalBioEntity):
                canonical_entities.append(item)
            elif isinstance(item, dict):
                try:
                    canonical_entities.append(CanonicalBioEntity.model_validate(item))
                except ValidationError:
                    continue

    raw_conventions = raw.get("conventions")
    conventions: dict[str, str] = {}
    if isinstance(raw_conventions, dict):
        for k, v in list(raw_conventions.items())[:MAX_SPEC_CONVENTIONS]:
            key = str(k).strip()[:80]
            val = str(v).strip()[:400]
            if key and val:
                conventions[key] = val

    raw_bounds = raw.get("physiological_bounds")
    if isinstance(raw_bounds, dict):
        for k, v in raw_bounds.items():
            if len(conventions) >= MAX_SPEC_CONVENTIONS:
                break
            key = str(k).strip()[:80]
            val = str(v).strip()[:400]
            if key and val and key not in conventions:
                conventions[key] = val

    if ncbi_taxid is not None and "ncbi_taxid" not in conventions and len(conventions) < MAX_SPEC_CONVENTIONS:
        conventions["ncbi_taxid"] = f"NCBI_Tax:{ncbi_taxid}"
    if organism_name and "organism" not in conventions and len(conventions) < MAX_SPEC_CONVENTIONS:
        conventions["organism"] = organism_name
    if tissue_uberon_id and "tissue_uberon_id" not in conventions and len(conventions) < MAX_SPEC_CONVENTIONS:
        conventions["tissue_uberon_id"] = tissue_uberon_id
    if cell_type_cl_id and "cell_type_cl_id" not in conventions and len(conventions) < MAX_SPEC_CONVENTIONS:
        conventions["cell_type_cl_id"] = cell_type_cl_id
    if compartment and "compartment" not in conventions and len(conventions) < MAX_SPEC_CONVENTIONS:
        conventions["compartment"] = compartment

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

    raw_frozen = raw.get("frozen_checks")
    frozen_checks: list[BioFrozenCheck] = []
    if isinstance(raw_frozen, list):
        for item in raw_frozen[:MAX_SPEC_CHECKS]:
            parsed_fc: BioFrozenCheck | None = None
            if isinstance(item, BioFrozenCheck):
                parsed_fc = item
            elif isinstance(item, dict):
                try:
                    parsed_fc = BioFrozenCheck.model_validate(item)
                except ValidationError:
                    continue
            if parsed_fc is None:
                continue
            frozen_checks.append(parsed_fc)
            # Promote executable frozen checks containing an assertion into runnable `checks`.
            rule_code = parsed_fc.code_or_rule.strip()
            if rule_code and len(rule_code) <= MAX_SPEC_CHECK_CODE_CHARS and len(checks) < MAX_SPEC_CHECKS:
                try:
                    parsed_ast = ast.parse(rule_code, mode="exec")
                    if any(isinstance(n, ast.Assert) for n in ast.walk(parsed_ast)):
                        _validate_bio_code_ast(rule_code)
                        checks.append(
                            BioConstraintCheckSpec(
                                name=parsed_fc.check_id,
                                category="empirical_bound",
                                description=parsed_fc.description[:400],
                                sympy_code=rule_code,
                                required=(parsed_fc.severity == "ERROR"),
                            )
                        )
                except (SyntaxError, UnsafeVerificationCodeError):
                    pass

    if not checks and not frozen_checks:
        return None

    return VibeConstraintSpec(
        title=title,
        ncbi_taxid=ncbi_taxid,
        organism_name=organism_name,
        tissue_uberon_id=tissue_uberon_id,
        cell_type_cl_id=cell_type_cl_id,
        compartment=compartment,
        canonical_entities=canonical_entities,
        conventions=conventions,
        target_quantity=target_quantity,
        target_variable=target_variable,
        expected_symbols=expected_symbols,
        symbol_assumptions=symbol_assumptions,
        checks=checks,
        frozen_checks=frozen_checks,
        frozen=True,
        approved_by_user=False,
        authored_by=authored_by,
    )


def validate_bio_constraint_spec(raw: dict[str, Any]) -> VibeConstraintSpec:
    """Validate and AST-check a client- or DB-supplied biological constraint spec dict."""
    if not isinstance(raw, dict):
        raise ValueError("Constraint spec payload must be a JSON object.")
    parsed = parse_bio_constraint_spec_payload(
        raw,
        authored_by=str(raw.get("authored_by") or "user"),
    )
    if parsed is None:
        raise ValueError(
            "Constraint spec must contain at least one AST-safe executable check or frozen biological check."
        )
    parsed.approved_by_user = bool(raw.get("approved_by_user", False))
    parsed.frozen = True
    return parsed


async def _extract_candidate_metric_isolated(
    candidate_code: str,
    target_var: str,
    *,
    timeout_seconds: float,
) -> tuple[bool, str, str]:
    """Run candidate_code in an isolated sandbox to serialize `target_var` as a numeric/JSON literal."""
    token = f"__VIBE_SPEC_{secrets.token_hex(12)}__="
    bool_err = f"{target_var} cannot be bool"
    extract_script = (
        f"{candidate_code.strip()}\n\n"
        "import json as _vibe_json\n"
        f"_vibe_val = {target_var}\n"
        "if isinstance(_vibe_val, bool) or repr(_vibe_val) in ('True', 'False', 'np.True_', 'np.False_'):\n"
        f"    raise ValueError({bool_err!r})\n"
        "_vibe_out = float(_vibe_val)\n"
        f"print('{token}' + _vibe_json.dumps(_vibe_out))\n"
    )
    sem = get_verification_semaphore()
    async with sem:
        res = await asyncio.to_thread(
            run_bio_compute,
            extract_script,
            timeout_seconds=timeout_seconds,
            require_assertion=False,
        )
    if res.status == "UNAVAILABLE":
        return False, "UNAVAILABLE", res.stderr or "Sandbox unavailable."
    if res.status != "VERIFIED" or not res.stdout:
        return False, "FAILED", (res.stderr or f"Candidate script failed to compute `{target_var}`.").strip()
    for line in reversed(res.stdout.splitlines()):
        if line.startswith(token):
            raw_val = line[len(token) :].strip()
            try:
                parsed = json.loads(raw_val)
                fval = float(parsed)
                if not math.isfinite(fval):
                    return False, "FAILED", f"Candidate `{target_var}` is non-finite ({raw_val})."
                return True, repr(fval), ""
            except (ValueError, TypeError):
                return False, "FAILED", f"Could not parse numeric `{target_var}` value."
    return False, "FAILED", f"Candidate script did not assign finite numeric `{target_var}`."


async def evaluate_bio_proposal_against_spec_async(
    spec: VibeConstraintSpec,
    candidate_code: str,
    *,
    timeout_seconds: float | None = None,
) -> BioSpecEvaluationOutcome:
    """Evaluate a candidate proposal's quantitative script against each check in `spec` using two-process isolation."""
    if not spec.checks:
        return BioSpecEvaluationOutcome()

    timeout = float(timeout_seconds) if timeout_seconds is not None else 15.0
    target_var = spec.target_variable or "RESULT_METRIC"
    ok, extracted_or_status, extract_err = await _extract_candidate_metric_isolated(
        candidate_code, target_var, timeout_seconds=timeout
    )

    results: list[SpecCheckResult] = []
    passed = 0

    if not ok:
        fail_status = "UNAVAILABLE" if extracted_or_status == "UNAVAILABLE" else "FAILED"
        for chk in spec.checks:
            results.append(
                SpecCheckResult(
                    name=chk.name,
                    category=chk.category,
                    required=chk.required,
                    passed=False,
                    status=fail_status,  # type: ignore[arg-type]
                    detail=extract_err[:500],
                    duration_ms=0.0,
                )
            )
        req_ok = all(r.passed for r in results if r.required)
        return BioSpecEvaluationOutcome(
            spec_pass_rate=0.0,
            checks_passed=0,
            checks_total=len(results),
            required_all_passed=req_ok,
            results=results,
        )

    sem = get_verification_semaphore()
    for chk in spec.checks:
        isolated_check = (
            f"{target_var} = {extracted_or_status}\n\n"
            f"# --- Frozen Spec Check: {chk.name} ---\n"
            f"{chk.sympy_code.strip()}\n"
        )
        async with sem:
            check_res = await asyncio.to_thread(
                run_bio_compute,
                isolated_check,
                timeout_seconds=timeout,
                require_assertion=True,
            )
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
                required=chk.required,
                passed=is_passed,
                status=status,  # type: ignore[arg-type]
                detail=(check_res.stderr or check_res.stdout or "").strip()[:500],
                duration_ms=check_res.duration_ms,
            )
        )

    total = len(results)
    rate = round(passed / total, 4) if total > 0 else 0.0
    req_all_passed = all(r.passed for r in results if r.required)
    return BioSpecEvaluationOutcome(
        spec_pass_rate=rate,
        checks_passed=passed,
        checks_total=total,
        required_all_passed=req_all_passed,
        results=results,
    )
