#!/usr/bin/env python3
"""DOLLAR-CONSUMING LIVE ABLATION HARNESS (Standalone — Outside pytest).

==============================================================================
WARNING: REAL API SPEND / DOLLAR-CONSUMING BENCHMARK HARNESS
==============================================================================
When invoked with a live LLM provider (`--provider anthropic|openai|gemini|
deepseek|openai_compatible`), this script makes real paid LLM API calls across
multiple single-model baselines and multi-agent VPI arms.

Safety invariants:
  1. Lives in `benchmarks/` (outside `tests/`), so `pytest` NEVER discovers or
     executes it during unit, integration, or e2e test runs.
  2. Defaults to `--provider benchmark` (zero-dollar dry-run).
  3. Any live provider run FAILS CLOSED unless BOTH:
       - `--confirm-paid-run` is passed (or `VPI_ALLOW_PAID_BENCHMARK=1`), AND
       - `--max-usd-total` (> 0, default $5.00) caps cumulative sweep spend.

Default Tier 2 physics problems (exact SymPy ground-truth oracles):
  - `qcd_beta_2loop_caswell`:
      2-Loop SU(N_c) Yang-Mills Beta-Function Coefficient (Caswell-Jones)
  - `holographic_rt_interval_cft2`:
      Finite-Temperature 2D CFT Ryu-Takayanagi / Calabrese-Cardy Entropy

Usage:
  # Zero-dollar dry-run (verifies wiring & oracle grading with 0 API spend):
  .venv/bin/python benchmarks/ablation_harness.py --provider benchmark

  # Paid live comparison against a single strong model with budget-matched retries:
  .venv/bin/python benchmarks/ablation_harness.py \\
      --provider anthropic --model claude-sonnet-5-6 \\
      --confirm-paid-run --max-usd-total 5.0
"""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

# Ensure repository root is importable when invoked as `python benchmarks/ablation_harness.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from agentic_science_core.evals.baseline import run_single_model_baseline  # noqa: E402
from agentic_science_core.evals.report import render_markdown_report, write_eval_artifacts  # noqa: E402
from agentic_science_core.evals.runner import (  # noqa: E402
    list_eval_arms,
    run_vpi_arm,
    summarize_arm,
)
from agentic_science_core.evals.schemas import EvalArm, EvalCase, EvalReport, EvalRunResult  # noqa: E402
from agentic_science_core.schemas import LLMConfig, LLMProviderName  # noqa: E402
from vpi_physics.evals.arms import PHYSICS_EVAL_ARMS as DEFAULT_ARMS  # noqa: E402
from vpi_physics.evals.cases import list_eval_cases  # noqa: E402
from vpi_physics.evals.grader import grade_submission_async  # noqa: E402
from vpi_physics.plugin import PhysicsDomainPlugin  # noqa: E402
from vpi_physics.verifiers.coupling import apply_verification_strength  # noqa: E402
from vpi_physics.verifiers.suite import run_verification_suite_async  # noqa: E402

DEFAULT_TIER2_CASES: tuple[str, ...] = (
    "qcd_beta_2loop_caswell",
    "holographic_rt_interval_cft2",
)

DEFAULT_ABLATION_ARMS: tuple[str, ...] = (
    "baseline_single",
    "baseline_retry",
    "baseline_budget_matched",
    "vpi_standard",
    "vpi_mcts",
)

_VALID_PROVIDERS: tuple[str, ...] = (
    "benchmark",
    "anthropic",
    "gemini",
    "openai",
    "deepseek",
    "ollama",
    "openai_compatible",
)
_VALID_EFFORTS: tuple[str, ...] = ("", "low", "medium", "high")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="benchmarks/ablation_harness.py",
        description=(
            "[DOLLAR-CONSUMING LIVE HARNESS] Compare single-model baselines "
            "(1-shot, verify-repair, and cost-/call-matched best-of-N) against "
            "multi-agent VPI arms on Tier 2 physics problems with exact SymPy oracles."
        ),
    )
    parser.add_argument(
        "--cases",
        default=",".join(DEFAULT_TIER2_CASES),
        help=f"Comma-separated case IDs (default: {','.join(DEFAULT_TIER2_CASES)}).",
    )
    parser.add_argument(
        "--arms",
        default=",".join(DEFAULT_ABLATION_ARMS),
        help=f"Comma-separated arm names (default: {','.join(DEFAULT_ABLATION_ARMS)}).",
    )
    parser.add_argument(
        "--provider",
        default="benchmark",
        choices=_VALID_PROVIDERS,
        help="LLM provider backend (default: benchmark zero-dollar dry-run).",
    )
    parser.add_argument(
        "--model",
        default="",
        help="Optional model override for the chosen provider.",
    )
    parser.add_argument(
        "--base-url",
        default="",
        help="Optional custom base URL (for ollama or openai_compatible proxies).",
    )
    parser.add_argument(
        "--reasoning-effort",
        default="",
        choices=_VALID_EFFORTS,
        help="Optional reasoning effort hint (low, medium, high).",
    )
    parser.add_argument(
        "--confirm-paid-run",
        action="store_true",
        help=(
            "REQUIRED for any live provider (--provider != benchmark). Acknowledges "
            "that real LLM API dollars will be spent. Can also set VPI_ALLOW_PAID_BENCHMARK=1."
        ),
    )
    parser.add_argument(
        "--max-usd-total",
        type=float,
        default=5.0,
        help="Hard cumulative USD ceiling across the entire sweep (default: $5.00).",
    )
    parser.add_argument(
        "--max-usd-per-run",
        type=float,
        default=None,
        help="Optional per-(case, arm) USD ceiling (default: evenly split from --max-usd-total).",
    )
    parser.add_argument(
        "--budget-per-agent",
        type=int,
        default=None,
        help="Override per-agent call quota B for VPI arms (minimum 4).",
    )
    parser.add_argument(
        "--baseline-max-calls",
        type=int,
        default=None,
        help="Override max calls for baseline_budget_matched (default: 24).",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=15.0,
        help="Per-check SymPy sandbox timeout in seconds (default: 15.0).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory to write eval_results.json and eval_summary.md.",
    )
    parser.add_argument(
        "--write-artifacts",
        action="store_true",
        help="Write JSON/Markdown artifacts even during zero-dollar benchmark dry-runs.",
    )
    parser.add_argument(
        "--list-arms",
        action="store_true",
        help="List all available arms and exit.",
    )
    return parser.parse_args(argv)


def _split_csv(raw: str) -> list[str]:
    return list(dict.fromkeys(p.strip() for p in raw.split(",") if p.strip()))


def _is_finite_positive(val: float) -> bool:
    return math.isfinite(val) and val > 0.0


def render_value_add_table(report: EvalReport) -> str:
    """Render a decision table comparing multi-agent VPI arms against baseline_budget_matched."""
    by_name = {s.arm_name: s for s in report.arm_summaries}
    ref = by_name.get("baseline_budget_matched") or by_name.get("baseline_retry") or by_name.get("baseline_single")
    ref_name = ref.arm_name if ref is not None else "baseline"
    ref_rate = ref.ground_truth_pass_rate if ref is not None else 0.0
    aborted_by_arm: dict[str, int] = {}
    for run in report.runs:
        if run.status == "FAILED" and run.error.startswith("Aborted: cumulative sweep USD ceiling"):
            aborted_by_arm[run.arm_name] = aborted_by_arm.get(run.arm_name, 0) + 1

    lines = [
        f"## Multi-Agent Value-Add Verdict (vs. `{ref_name}`)",
        "",
        "| Arm | Mode | Oracle Pass Rate | Aborted | Δ vs. Budget-Matched | False-Pos Rate | Mean Calls | Total USD | USD / Pass |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in report.arm_summaries:
        delta_pct = (s.ground_truth_pass_rate - ref_rate) * 100.0
        delta_str = f"{delta_pct:+.1f} pp" if s.arm_name != ref_name else "baseline"
        usd_per_pass = (
            f"${s.total_cost_usd / s.ground_truth_pass_count:.4f}"
            if s.ground_truth_pass_count > 0 and s.total_cost_usd > 0
            else "n/a"
        )
        aborted_cnt = aborted_by_arm.get(s.arm_name, 0)
        lines.append(
            f"| `{s.arm_name}` | `{s.mode}` | {s.ground_truth_pass_rate * 100:.1f}% "
            f"({s.ground_truth_pass_count}/{s.cases_total}) | {aborted_cnt} | {delta_str} | "
            f"{s.false_positive_rate * 100:.1f}% | {s.mean_calls:.1f} | "
            f"${s.total_cost_usd:.4f} | {usd_per_pass} |"
        )
    lines.append("")
    if not report.is_live_run:
        lines.append(
            "> **Note:** Dry-run (`--provider benchmark`) replays deterministic smoke payloads "
            "(zero dollars spent). Run with `--provider <live> --confirm-paid-run --max-usd-total 5.0` "
            "for real multi-agent vs. single-model measurements."
        )
    return "\n".join(lines) + "\n"


async def run_budgeted_ablation(
    cases: list[EvalCase],
    arms: list[EvalArm],
    llm_config: LLMConfig,
    *,
    max_usd_total: float,
    max_usd_per_run: float | None = None,
    timeout_seconds: float = 15.0,
    progress: bool = True,
) -> tuple[EvalReport, bool]:
    """Execute (arm, case) pairs with a hard cumulative USD cap across the entire sweep."""
    if not _is_finite_positive(max_usd_total):
        raise ValueError("max_usd_total must be a finite positive number.")
    if max_usd_per_run is not None and not _is_finite_positive(max_usd_per_run):
        raise ValueError("max_usd_per_run must be a finite positive number when set.")
    if not _is_finite_positive(timeout_seconds):
        raise ValueError("timeout_seconds must be a finite positive number.")

    runs: list[EvalRunResult] = []
    runs_by_arm: dict[str, list[EvalRunResult]] = {arm.name: [] for arm in arms}
    total_pairs = max(1, len(arms) * len(cases))
    cumulative_usd = 0.0
    budget_halted = False
    is_live = llm_config.provider != "benchmark"
    physics_plugin = PhysicsDomainPlugin()

    pair_idx = 0
    for arm in arms:
        for case in cases:
            pairs_remaining = max(1, total_pairs - pair_idx)
            pair_idx += 1
            remaining_total = max_usd_total - cumulative_usd
            if is_live and remaining_total <= 0.0:
                budget_halted = True
                result = EvalRunResult(
                    case_id=case.case_id,
                    arm_name=arm.name,
                    mode=arm.mode,
                    search_mode=("single_model" if arm.mode == "baseline" else arm.search_mode),
                    decorrelation_preset=arm.decorrelation_preset,
                    provider=llm_config.provider,
                    model=llm_config.effective_model(),
                    is_live_run=True,
                    status="FAILED",
                    error=f"Aborted: cumulative sweep USD ceiling (${max_usd_total:.2f}) reached.",
                    symbolic_oracle_status="SKIPPED",
                )
                if progress:
                    print(
                        f"[{pair_idx}/{total_pairs}] ABORTED {arm.name} x {case.case_id} "
                        f"| cumulative=${cumulative_usd:.4f} >= cap=${max_usd_total:.2f}",
                        flush=True,
                    )
            else:
                if is_live:
                    dynamic_share = remaining_total / pairs_remaining
                    run_cap: float | None = (
                        min(max_usd_per_run, remaining_total)
                        if max_usd_per_run is not None
                        else dynamic_share
                    )
                else:
                    run_cap = None
                if progress:
                    cap_str = f" | run_cap=${run_cap:.4f}" if run_cap is not None else ""
                    print(
                        f"[{pair_idx}/{total_pairs}] START   {arm.name} x {case.case_id}{cap_str}",
                        flush=True,
                    )
                t0 = time.perf_counter()
                if arm.mode == "baseline":
                    result = await run_single_model_baseline(
                        case=case,
                        arm=arm,
                        llm_config=llm_config,
                        max_usd_budget=run_cap,
                        timeout_seconds=timeout_seconds,
                        verifier=run_verification_suite_async,
                        grader=grade_submission_async,
                        strength_checker=apply_verification_strength,
                    )
                else:
                    result = await run_vpi_arm(
                        case=case,
                        arm=arm,
                        llm_config=llm_config,
                        max_usd_budget=run_cap,
                        allow_arxiv=False,
                        timeout_seconds=timeout_seconds,
                        domain_plugin=physics_plugin,
                        grader=grade_submission_async,
                    )
                elapsed = time.perf_counter() - t0
                cumulative_usd += result.estimated_cost_usd
                if progress:
                    verdict = "PASS" if result.ground_truth_passed else "FAIL"
                    print(
                        f"[{pair_idx}/{total_pairs}] DONE    {arm.name} x {case.case_id} "
                        f"| {result.status} | {verdict} | oracle={result.symbolic_oracle_status} "
                        f"| calls={result.total_calls} | cost=${result.estimated_cost_usd:.4f} "
                        f"(cum=${cumulative_usd:.4f}/${max_usd_total:.2f}) | {elapsed:.1f}s",
                        flush=True,
                    )
            runs.append(result)
            runs_by_arm[arm.name].append(result)

    summaries = [summarize_arm(arm, runs_by_arm[arm.name]) for arm in arms]
    report = EvalReport(
        is_live_run=is_live,
        provider=llm_config.provider,
        model=llm_config.effective_model(),
        allow_arxiv=False,
        case_ids=[c.case_id for c in cases],
        arm_names=[a.name for a in arms],
        arm_summaries=summaries,
        runs=runs,
    )
    return report, budget_halted


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.list_arms:
        for arm in DEFAULT_ARMS.values():
            print(f"{arm.name:<28} [{arm.mode:<8}] {arm.description}")
        return 0

    is_live = args.provider != "benchmark"
    paid_confirmed = bool(args.confirm_paid_run) or (
        os.environ.get("VPI_ALLOW_PAID_BENCHMARK", "").strip() == "1"
    )
    if is_live and not paid_confirmed:
        print(
            "REFUSED: This is a DOLLAR-CONSUMING live LLM benchmark harness.\n"
            f"Provider '{args.provider}' will make paid API calls across multiple arms and cases.\n"
            "Re-run with --confirm-paid-run (or set VPI_ALLOW_PAID_BENCHMARK=1) and a "
            "--max-usd-total ceiling (e.g. --max-usd-total 5.0), or use --provider benchmark "
            "for a zero-dollar dry-run.",
            file=sys.stderr,
        )
        return 2

    if not _is_finite_positive(args.max_usd_total):
        print("Error: --max-usd-total must be a finite positive number.", file=sys.stderr)
        return 2
    if args.max_usd_per_run is not None and not _is_finite_positive(args.max_usd_per_run):
        print("Error: --max-usd-per-run must be a finite positive number.", file=sys.stderr)
        return 2
    if not _is_finite_positive(args.timeout_seconds):
        print("Error: --timeout-seconds must be a finite positive number.", file=sys.stderr)
        return 2

    try:
        cases = list_eval_cases(_split_csv(args.cases))
        arms = list_eval_arms(_split_csv(args.arms), arms=DEFAULT_ARMS)
    except KeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    for arm in arms:
        if args.budget_per_agent is not None and arm.mode == "vpi":
            arm.budget_per_agent = max(4, args.budget_per_agent)
        if args.baseline_max_calls is not None and arm.name == "baseline_budget_matched":
            arm.baseline_max_calls = max(4, args.baseline_max_calls)

    llm_config = LLMConfig(
        provider=cast(LLMProviderName, args.provider),
        model=args.model,
        base_url=args.base_url,
        reasoning_effort=cast(Literal["low", "medium", "high", ""], args.reasoning_effort),
    )

    if is_live:
        print(
            f"[PAID BENCHMARK] Starting live ablation: provider={llm_config.provider} "
            f"model={llm_config.effective_model()} cases={[c.case_id for c in cases]} "
            f"arms={[a.name for a in arms]} max_usd_total=${args.max_usd_total:.2f}",
            flush=True,
        )
    else:
        print(
            f"[DRY-RUN ($0.00)] Running zero-dollar ablation harness verification: "
            f"cases={[c.case_id for c in cases]} arms={[a.name for a in arms]}",
            flush=True,
        )

    report, budget_halted = asyncio.run(
        run_budgeted_ablation(
            cases=cases,
            arms=arms,
            llm_config=llm_config,
            max_usd_total=args.max_usd_total,
            max_usd_per_run=args.max_usd_per_run,
            timeout_seconds=args.timeout_seconds,
        )
    )

    verdict_md = render_value_add_table(report)
    full_md = render_markdown_report(report) + "\n" + verdict_md
    print(full_md)
    if budget_halted:
        print(
            f"WARNING: Sweep halted early because cumulative spend reached --max-usd-total=${args.max_usd_total:.2f}.",
            file=sys.stderr,
        )

    if is_live or args.write_artifacts or args.output_dir is not None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out_dir = args.output_dir or (
            _REPO_ROOT / "benchmarks" / "results" / f"{stamp}_{llm_config.provider}"
        )
        json_path, md_path = write_eval_artifacts(report, out_dir)
        md_path.write_text(full_md, encoding="utf-8")
        print(f"Wrote artifacts: {json_path} and {md_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
