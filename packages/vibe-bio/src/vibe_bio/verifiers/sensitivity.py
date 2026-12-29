"""Pillar 1 Parameter-Sensitivity Sweep Analyzer (`FRAGILE_TO_UNKNOWNS` / `UNCERTAINTY_QUANTIFIED`).

Supports 1D local sweeps, log-space order-of-magnitude sweeps (0.1x–10x), coupled/correlated
biological parameter pair perturbations (e.g., joint `k_on`/`k_off`, `Km`/`Vmax`), and
deterministic Latin Hypercube Sampling (LHS) multi-parameter perturbations.
"""

from __future__ import annotations

import ast
import asyncio
import json
import math
import secrets
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import numpy as np
from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import get_verification_semaphore
from pydantic import BaseModel, Field

from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.schemas import BioTrustTier

_SKIP_PARAM_NAMES: frozenset[str] = frozenset(
    {"RESULT_METRIC", "RESULT_EXPR", "pi", "e", "inf", "nan"}
)

# Canonical coupled kinetic / pharmacological parameter pairs whose anti-correlated draws
# frequently expose ratio/threshold fragility missed by 1D sweeps.
_CORRELATED_PAIR_PATTERNS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("kon", "k_on", "ka", "k_a"), ("koff", "k_off", "kd", "k_d")),
    (("km", "k_m"), ("vmax", "v_max")),
    (("kcat", "k_cat"), ("km", "k_m")),
    (("ic50", "ic_50"), ("ec50", "ec_50")),
    (("kprod", "k_prod", "ksyn", "k_syn"), ("kdeg", "k_deg")),
    (("kin", "k_in"), ("kout", "k_out")),
    (("dose", "cmax", "c_max"), ("kd", "k_d", "cl", "clearance")),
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
    sweep_kind: Literal["local_1d", "log_order_of_magnitude"] = "local_1d"
    detail: str = ""


class JointPerturbationResult(BaseModel):
    """Outcome of simultaneously perturbing multiple parameters (correlated pair or LHS draw)."""

    sample_index: int
    strategy: Literal["correlated_pair", "lhs_joint"]
    multipliers: dict[str, float]
    perturbed_values: dict[str, float]
    perturbed_metric: float | None = None
    assertion_failed: bool = False
    sign_or_threshold_flipped: bool = False
    detail: str = ""


class SensitivityReport(BaseModel):
    """Aggregated parameter-sensitivity assessment for a quantitative bio-modeling script."""

    baseline_metric: float | None = None
    parameters_swept: list[str] = Field(default_factory=list)
    fragile_parameters: list[str] = Field(default_factory=list)
    log_space_fragile_parameters: list[str] = Field(default_factory=list)
    correlated_pairs_swept: list[tuple[str, str]] = Field(default_factory=list)
    interaction_fragile: bool = False
    fragile_to_unknowns: bool = False
    runs_executed: int = 0
    budget_exhausted: bool = False
    trust_tier: BioTrustTier = "MODEL_CONSERVATION_CHECKED"
    perturbations: list[ParameterPerturbationResult] = Field(default_factory=list)
    joint_perturbations: list[JointPerturbationResult] = Field(default_factory=list)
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


def _rewrite_parameters(code: str, updates: Mapping[str, float]) -> str:
    """Return `code` with first top-level assignments in `updates` replaced by new float values."""
    tree = ast.parse(code, mode="exec")
    remaining = dict(updates)
    for stmt in tree.body:
        if not remaining:
            break
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            name = stmt.targets[0].id
            if name in remaining:
                stmt.value = ast.Constant(value=float(remaining.pop(name)))
    ast.fix_missing_locations(tree)
    return ast.unparse(tree)


def _rewrite_parameter_value(code: str, param_name: str, new_value: float) -> str:
    """Return `code` with the first top-level assignment to `param_name` replaced by `new_value`."""
    return _rewrite_parameters(code, {param_name: new_value})


def _matches_alias(name_lower: str, aliases: tuple[str, ...]) -> str | None:
    """Return suffix if `name_lower` equals an alias or starts with `<alias>_`, else None."""
    for alias in aliases:
        if name_lower == alias:
            return ""
        if name_lower.startswith(alias + "_"):
            return name_lower[len(alias) + 1 :]
    return None


def detect_correlated_parameter_pairs(param_names: Sequence[str]) -> list[tuple[str, str]]:
    """Identify coupled biological parameter pairs (e.g., `k_on`/`k_off`, `Km`/`Vmax`) among `param_names`."""
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    lower_map = [(p, p.lower()) for p in param_names]

    for left_aliases, right_aliases in _CORRELATED_PAIR_PATTERNS:
        left_matches: list[tuple[str, str]] = []
        right_matches: list[tuple[str, str]] = []
        for orig, low in lower_map:
            suf_l = _matches_alias(low, left_aliases)
            if suf_l is not None:
                left_matches.append((orig, suf_l))
            suf_r = _matches_alias(low, right_aliases)
            if suf_r is not None:
                right_matches.append((orig, suf_r))
        for p_left, suf_l in left_matches:
            for p_right, suf_r in right_matches:
                if p_left == p_right:
                    continue
                if suf_l != suf_r and suf_l != "" and suf_r != "":
                    continue
                key = (p_left, p_right) if p_left < p_right else (p_right, p_left)
                if key not in seen:
                    seen.add(key)
                    pairs.append((p_left, p_right))
    return pairs


def generate_lhs_multipliers(
    param_names: Sequence[str],
    *,
    n_samples: int = 4,
    log10_span: float = 1.0,
    seed: int = 42,
) -> list[dict[str, float]]:
    """Generate deterministic log-space Latin Hypercube Sampling (LHS) multiplier draws in `10^[-span, +span]`."""
    if not param_names or n_samples <= 0 or log10_span <= 0.0:
        return []
    rng = np.random.default_rng(seed)
    n_dims = len(param_names)
    # Stratified draws in [0, 1) per dimension, then independently permuted per column.
    base = np.arange(n_samples, dtype=float)
    unit_samples = np.empty((n_samples, n_dims), dtype=float)
    for col in range(n_dims):
        jitter = rng.random(n_samples)
        strata = (base + jitter) / float(n_samples)
        rng.shuffle(strata)
        unit_samples[:, col] = strata

    exponents = (2.0 * unit_samples - 1.0) * float(log10_span)
    mult_matrix = np.power(10.0, exponents)
    return [
        {name: round(float(mult_matrix[row, col]), 6) for col, name in enumerate(param_names)}
        for row in range(n_samples)
    ]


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
    log_space_multipliers: tuple[float, ...] = (0.1, 10.0),
    lhs_samples: int = 4,
    lhs_log10_span: float = 1.0,
    include_correlated_pairs: bool = True,
    max_params: int = 4,
    max_total_runs: int = 12,
    max_total_seconds: float = 20.0,
    timeout_seconds: float = 10.0,
    seed: int = 42,
) -> SensitivityReport:
    """Perturb top-level numeric parameters via 1D, log-space, correlated-pair, and LHS sweeps.

    Runs local 1D sweeps first, skips redundant log-space order-of-magnitude sweeps for parameters
    already flagged as fragile in 1D, and enforces overall `max_total_runs` and `max_total_seconds`
    budgets to keep live verification and CI fast.
    """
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

    deadline = time.monotonic() + max(1.0, float(max_total_seconds))
    remaining_budget_s = max(1.0, deadline - time.monotonic())
    base_ok, base_metric, base_err = await _eval_metric_with_asserts(
        code, timeout_seconds=min(timeout_seconds, remaining_budget_s)
    )
    if not base_ok or base_metric is None:
        return SensitivityReport(
            trust_tier="UNVERIFIED",
            summary=f"Baseline script failed before sensitivity sweep: {base_err}",
        )

    param_map = dict(params)
    param_names = [p for p, _ in params]
    run_cap = max(0, int(max_total_runs))
    runs_used = 0
    budget_exhausted = False

    # Stage 1: local 1D sweep specs.
    local_1d_specs: list[tuple[str, float, float, Literal["local_1d", "log_order_of_magnitude"]]] = []
    seen_per_param: dict[str, list[float]] = {p: [] for p in param_names}
    for pname, orig_val in params:
        for mult in multipliers:
            if mult > 0.0 and not any(math.isclose(mult, m, rel_tol=1e-9) for m in seen_per_param[pname]):
                seen_per_param[pname].append(mult)
                local_1d_specs.append((pname, orig_val, mult, "local_1d"))

    async def _run_1d(
        spec: tuple[str, float, float, Literal["local_1d", "log_order_of_magnitude"]],
    ) -> ParameterPerturbationResult:
        pname, orig_val, mult, kind = spec
        new_val = orig_val * mult
        rewritten = _rewrite_parameter_value(code, pname, new_val)
        rem = max(0.5, deadline - time.monotonic())
        ok, pert_metric, detail = await _eval_metric_with_asserts(
            rewritten, timeout_seconds=min(timeout_seconds, rem)
        )
        assert_failed = not ok
        flipped = _is_qualitative_flip(base_metric, pert_metric) if (ok and pert_metric is not None) else False
        return ParameterPerturbationResult(
            parameter=pname,
            baseline_value=orig_val,
            multiplier=mult,
            perturbed_value=new_val,
            perturbed_metric=pert_metric,
            assertion_failed=assert_failed,
            sign_or_threshold_flipped=flipped,
            sweep_kind=kind,
            detail=detail or (f"RESULT_METRIC={pert_metric:.4g}" if pert_metric is not None else ""),
        )

    async def _run_joint(
        spec: tuple[int, Literal["correlated_pair", "lhs_joint"], dict[str, float]],
    ) -> JointPerturbationResult:
        idx, strategy, mult_dict = spec
        pert_vals = {k: param_map[k] * v for k, v in mult_dict.items()}
        rewritten = _rewrite_parameters(code, pert_vals)
        rem = max(0.5, deadline - time.monotonic())
        ok, pert_metric, detail = await _eval_metric_with_asserts(
            rewritten, timeout_seconds=min(timeout_seconds, rem)
        )
        assert_failed = not ok
        flipped = _is_qualitative_flip(base_metric, pert_metric) if (ok and pert_metric is not None) else False
        return JointPerturbationResult(
            sample_index=idx,
            strategy=strategy,
            multipliers=mult_dict,
            perturbed_values=pert_vals,
            perturbed_metric=pert_metric,
            assertion_failed=assert_failed,
            sign_or_threshold_flipped=flipped,
            detail=detail or (f"RESULT_METRIC={pert_metric:.4g}" if pert_metric is not None else ""),
        )

    perturbations: list[ParameterPerturbationResult] = []
    if local_1d_specs:
        if time.monotonic() >= deadline or runs_used >= run_cap:
            budget_exhausted = True
        else:
            allowed_1d = local_1d_specs[: max(0, run_cap - runs_used)]
            if len(allowed_1d) < len(local_1d_specs):
                budget_exhausted = True
            runs_used += len(allowed_1d)
            perturbations.extend(await asyncio.gather(*(_run_1d(s) for s in allowed_1d)))

    fragile_1d = {
        p_res.parameter
        for p_res in perturbations
        if p_res.assertion_failed or p_res.sign_or_threshold_flipped
    }

    # Stage 2: log-space order-of-magnitude sweeps (skip parameters already fragile in local 1D).
    log_1d_specs: list[tuple[str, float, float, Literal["local_1d", "log_order_of_magnitude"]]] = []
    for pname, orig_val in params:
        if pname in fragile_1d:
            continue
        for mult in log_space_multipliers:
            if mult > 0.0 and not any(math.isclose(mult, m, rel_tol=1e-9) for m in seen_per_param[pname]):
                seen_per_param[pname].append(mult)
                log_1d_specs.append((pname, orig_val, mult, "log_order_of_magnitude"))

    if log_1d_specs:
        if time.monotonic() >= deadline or runs_used >= run_cap:
            budget_exhausted = True
        else:
            allowed_log = log_1d_specs[: max(0, run_cap - runs_used)]
            if len(allowed_log) < len(log_1d_specs):
                budget_exhausted = True
            runs_used += len(allowed_log)
            perturbations.extend(await asyncio.gather(*(_run_1d(s) for s in allowed_log)))

    # Stage 3: multi-parameter joint specs (correlated pairs prioritized before LHS draws).
    correlated_pairs = detect_correlated_parameter_pairs(param_names) if include_correlated_pairs else []
    joint_specs: list[tuple[int, Literal["correlated_pair", "lhs_joint"], dict[str, float]]] = []
    sample_idx = 0
    for p_left, p_right in correlated_pairs:
        for m_left, m_right in ((0.25, 4.0), (4.0, 0.25)):
            joint_specs.append((sample_idx, "correlated_pair", {p_left: m_left, p_right: m_right}))
            sample_idx += 1

    if len(param_names) >= 2 and lhs_samples > 0:
        for draw in generate_lhs_multipliers(
            param_names, n_samples=lhs_samples, log10_span=lhs_log10_span, seed=seed
        ):
            joint_specs.append((sample_idx, "lhs_joint", draw))
            sample_idx += 1

    joint_perturbations: list[JointPerturbationResult] = []
    if joint_specs:
        if time.monotonic() >= deadline or runs_used >= run_cap:
            budget_exhausted = True
        else:
            allowed_joint = joint_specs[: max(0, run_cap - runs_used)]
            if len(allowed_joint) < len(joint_specs):
                budget_exhausted = True
            runs_used += len(allowed_joint)
            joint_perturbations = list(await asyncio.gather(*(_run_joint(s) for s in allowed_joint)))

    fragile_set: list[str] = []
    log_fragile_set: list[str] = []
    for p_res in perturbations:
        if p_res.assertion_failed or p_res.sign_or_threshold_flipped:
            if p_res.parameter not in fragile_set:
                fragile_set.append(p_res.parameter)
            if p_res.sweep_kind == "log_order_of_magnitude" and p_res.parameter not in log_fragile_set:
                log_fragile_set.append(p_res.parameter)

    interaction_fragile = False
    for j_res in joint_perturbations:
        if j_res.assertion_failed or j_res.sign_or_threshold_flipped:
            interaction_fragile = True
            for pname in j_res.multipliers:
                if pname not in fragile_set:
                    fragile_set.append(pname)

    is_fragile = bool(fragile_set) or interaction_fragile
    tier: BioTrustTier = "FRAGILE_TO_UNKNOWNS" if is_fragile else "UNCERTAINTY_QUANTIFIED"

    if is_fragile:
        reasons: list[str] = []
        if fragile_set:
            reasons.append(f"parameters [{', '.join(fragile_set)}]")
        if interaction_fragile:
            reasons.append("joint LHS/correlated-pair parameter interactions")
        if log_fragile_set:
            reasons.append(f"log-space order-of-magnitude bounds on [{', '.join(log_fragile_set)}]")
        summary = (
            f"FRAGILE_TO_UNKNOWNS: conclusion flips or assertions fail under {'; '.join(reasons)} "
            f"— prioritize measuring these constants first."
        )
    else:
        summary = (
            f"UNCERTAINTY_QUANTIFIED: conclusion held across {len(params)} parameter(s) "
            f"({len(perturbations)} 1D/log-space + {len(joint_perturbations)} joint LHS/correlated draws)."
        )

    return SensitivityReport(
        baseline_metric=base_metric,
        parameters_swept=param_names,
        fragile_parameters=fragile_set,
        log_space_fragile_parameters=log_fragile_set,
        correlated_pairs_swept=correlated_pairs,
        interaction_fragile=interaction_fragile,
        fragile_to_unknowns=is_fragile,
        runs_executed=runs_used,
        budget_exhausted=budget_exhausted,
        trust_tier=tier,
        perturbations=perturbations,
        joint_perturbations=joint_perturbations,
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
