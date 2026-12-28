"""Pillar 1 Parameter-Sensitivity Sweep Analyzer (`FRAGILE_TO_UNKNOWNS` / `UNCERTAINTY_QUANTIFIED`)."""

from __future__ import annotations

import ast
import asyncio
import json
import math
import secrets
from typing import Any

from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import get_verification_semaphore
from pydantic import BaseModel, Field

from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.schemas import BioTrustTier

_SKIP_PARAM_NAMES: frozenset[str] = frozenset(
    {"RESULT_METRIC", "RESULT_EXPR", "pi", "e", "inf", "nan"}
)


class ParameterPerturbationResult(BaseModel):
    """Outcome of perturbing a single scalar parameter by a multiplicative factor."""

    parameter: str
    baseline_value: float
    multiplier: float
    perturbed_value: float
    perturbed_metric: float | None = None
    assertion_failed: bool = False
    sign_or_threshold_flipped: bool = False
    detail: str = ""


class SensitivityReport(BaseModel):
    """Aggregated parameter-sensitivity assessment for a quantitative bio-modeling script."""

    baseline_metric: float | None = None
    parameters_swept: list[str] = Field(default_factory=list)
    fragile_parameters: list[str] = Field(default_factory=list)
    fragile_to_unknowns: bool = False
    trust_tier: BioTrustTier = "MODEL_CONSERVATION_CHECKED"
    perturbations: list[ParameterPerturbationResult] = Field(default_factory=list)
    summary: str = ""


def _extract_numeric_literal(node: ast.AST) -> float | None:
    """Return float value if `node` is a plain numeric literal (excluding bool)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        val = float(node.value)
        return val if math.isfinite(val) else None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        inner = _extract_numeric_literal(node.operand)
        if inner is None:
            return None
        return -inner if isinstance(node.op, ast.USub) else inner
    return None


def extract_scalar_parameters(code: str, *, max_params: int = 6) -> list[tuple[str, float]]:
    """Extract top-level non-zero scalar numeric parameter assignments eligible for sensitivity sweeps."""
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError:
        return []
    found: list[tuple[str, float]] = []
    seen: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            name = stmt.targets[0].id
            if name in _SKIP_PARAM_NAMES or name.startswith("_") or name in seen:
                continue
            val = _extract_numeric_literal(stmt.value)
            if val is not None and val != 0.0:
                seen.add(name)
                found.append((name, val))
                if len(found) >= max_params:
                    break
    return found


def _rewrite_parameter_value(code: str, param_name: str, new_value: float) -> str:
    """Return `code` with the first top-level assignment to `param_name` replaced by `new_value`."""
    tree = ast.parse(code, mode="exec")
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            if stmt.targets[0].id == param_name:
                stmt.value = ast.Constant(value=float(new_value))
                break
    ast.fix_missing_locations(tree)
    return ast.unparse(tree)


async def _eval_metric_with_asserts(
    code: str,
    *,
    timeout_seconds: float,
) -> tuple[bool, float | None, str]:
    """Run `code` with assertions active and extract numeric `RESULT_METRIC` via a random sentinel."""
    token = f"__VIBE_SENS_{secrets.token_hex(10)}__="
    snippet = (
        f"{code.strip()}\n\n"
        "import json as _vsjson\n"
        f"print('{token}' + _vsjson.dumps(float(RESULT_METRIC)))\n"
    )
    sem = get_verification_semaphore()
    async with sem:
        res = await asyncio.to_thread(
            run_bio_compute,
            snippet,
            timeout_seconds=timeout_seconds,
            require_assertion=False,
        )
    if res.status != "VERIFIED":
        return False, None, (res.stderr or "Execution/assertion failed under perturbation.").strip()[:240]
    for line in reversed((res.stdout or "").splitlines()):
        if line.startswith(token):
            try:
                val = float(json.loads(line[len(token) :].strip()))
                return (True, val, "") if math.isfinite(val) else (False, None, "Non-finite RESULT_METRIC")
            except (ValueError, TypeError):
                return False, None, "Unparseable RESULT_METRIC"
    return True, None, "RESULT_METRIC not printed"


def _is_qualitative_flip(baseline: float, perturbed: float) -> bool:
    """Detect sign flip or fold-change crossing 1.0 under parameter perturbation."""
    if baseline > 0.0 and perturbed <= 0.0:
        return True
    if baseline < 0.0 and perturbed >= 0.0:
        return True
    if baseline > 1.0 and perturbed < 1.0:
        return True
    if 0.0 < baseline < 1.0 and perturbed > 1.0:
        return True
    return False


async def analyze_parameter_sensitivity_async(
    code: str,
    *,
    multipliers: tuple[float, ...] = (0.2, 5.0),
    max_params: int = 4,
    timeout_seconds: float = 10.0,
) -> SensitivityReport:
    """Perturb top-level numeric parameters over plausible ranges and flag `FRAGILE_TO_UNKNOWNS`."""
    if not code or not code.strip() or "RESULT_METRIC" not in code:
        return SensitivityReport(
            trust_tier="MODEL_CONSERVATION_CHECKED",
            summary="No RESULT_METRIC contract found for parameter sensitivity sweep.",
        )

    params = extract_scalar_parameters(code, max_params=max_params)
    if not params:
        return SensitivityReport(
            trust_tier="MODEL_CONSERVATION_CHECKED",
            summary="No top-level scalar numeric parameters found to sweep.",
        )

    base_ok, base_metric, base_err = await _eval_metric_with_asserts(code, timeout_seconds=timeout_seconds)
    if not base_ok or base_metric is None:
        return SensitivityReport(
            trust_tier="UNVERIFIED",
            summary=f"Baseline script failed before sensitivity sweep: {base_err}",
        )

    perturbations: list[ParameterPerturbationResult] = []
    fragile_set: list[str] = []

    for pname, orig_val in params:
        for mult in multipliers:
            new_val = orig_val * mult
            rewritten = _rewrite_parameter_value(code, pname, new_val)
            ok, pert_metric, detail = await _eval_metric_with_asserts(
                rewritten, timeout_seconds=timeout_seconds
            )
            assert_failed = not ok
            flipped = (
                _is_qualitative_flip(base_metric, pert_metric)
                if (ok and pert_metric is not None)
                else False
            )
            if (assert_failed or flipped) and pname not in fragile_set:
                fragile_set.append(pname)
            perturbations.append(
                ParameterPerturbationResult(
                    parameter=pname,
                    baseline_value=orig_val,
                    multiplier=mult,
                    perturbed_value=new_val,
                    perturbed_metric=pert_metric,
                    assertion_failed=assert_failed,
                    sign_or_threshold_flipped=flipped,
                    detail=detail or (f"RESULT_METRIC={pert_metric:.4g}" if pert_metric is not None else ""),
                )
            )

    is_fragile = bool(fragile_set)
    tier: BioTrustTier = "FRAGILE_TO_UNKNOWNS" if is_fragile else "UNCERTAINTY_QUANTIFIED"
    summary = (
        f"FRAGILE_TO_UNKNOWNS: conclusion flips or assertions fail when perturbing {', '.join(fragile_set)} "
        f"across multipliers {list(multipliers)} — prioritize measuring these constants first."
        if is_fragile
        else f"UNCERTAINTY_QUANTIFIED: conclusion held across {len(params)} parameter(s) x {len(multipliers)} perturbation(s)."
    )
    return SensitivityReport(
        baseline_metric=base_metric,
        parameters_swept=[p for p, _ in params],
        fragile_parameters=fragile_set,
        fragile_to_unknowns=is_fragile,
        trust_tier=tier,
        perturbations=perturbations,
        summary=summary,
    )


def sensitivity_report_to_check(report: SensitivityReport) -> ProverCheckResult:
    """Convert a `SensitivityReport` into a Pillar-1 `ProverCheckResult`."""
    status: Any = "WARNING" if report.fragile_to_unknowns else "VERIFIED"
    return ProverCheckResult(
        prover="bio_sensitivity",
        engine_used="vibe-sensitivity-sweep",
        code=f"params={report.parameters_swept}",
        status=status,
        stdout=report.summary,
        stderr=report.summary if report.fragile_to_unknowns else "",
    )
