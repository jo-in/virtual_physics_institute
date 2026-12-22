"""CLI entrypoint for running VPI ground-truth evaluations and ablation sweeps."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Literal, cast

from ..schemas import LLMConfig, LLMProviderName
from .cases import VALID_TIER_FILTERS, list_eval_cases
from .report import render_markdown_report, write_eval_artifacts
from .runner import DEFAULT_ARMS, DEFAULT_SWEEP_ARMS, list_eval_arms, run_evaluation

_VALID_PROVIDERS: tuple[str, ...] = (
    "benchmark",
    "gemini",
    "anthropic",
    "openai",
    "deepseek",
    "ollama",
    "openai_compatible",
)
_VALID_EFFORTS: tuple[str, ...] = ("", "low", "medium", "high")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for `python -m backend.evals`."""
    parser = argparse.ArgumentParser(
        prog="python -m backend.evals",
        description=(
            "Run ground-truth physics evaluations and ablation sweeps comparing "
            "single-model baselines against VPI search modes and decorrelation presets."
        ),
    )
    parser.add_argument(
        "--list-cases",
        action="store_true",
        help="List all built-in benchmark physics cases and exit.",
    )
    parser.add_argument(
        "--list-arms",
        action="store_true",
        help="List all built-in evaluation/ablation arms and exit.",
    )
    parser.add_argument(
        "--cases",
        default="all",
        help="Comma-separated case IDs to run, or 'all' (default: all).",
    )
    parser.add_argument(
        "--tier",
        default="all",
        choices=VALID_TIER_FILTERS,
        help="Filter benchmark cases by difficulty tier (default: all).",
    )
    parser.add_argument(
        "--arms",
        default="default",
        help=(
            "Comma-separated arm names to run, or 'default' "
            f"({','.join(DEFAULT_SWEEP_ARMS)})."
        ),
    )
    parser.add_argument(
        "--provider",
        default="benchmark",
        choices=_VALID_PROVIDERS,
        help="LLM provider backend (default: benchmark dry-run).",
    )
    parser.add_argument(
        "--model",
        default="",
        help="Model name override for the selected provider.",
    )
    parser.add_argument(
        "--base-url",
        default="",
        help="Optional custom base URL (e.g., for ollama or openai_compatible proxy).",
    )
    parser.add_argument(
        "--reasoning-effort",
        default="",
        choices=_VALID_EFFORTS,
        help="Optional reasoning effort hint (low, medium, high).",
    )
    parser.add_argument(
        "--budget-per-agent",
        type=int,
        default=None,
        help="Override per-agent LLM call quota B for VPI arms (minimum 4).",
    )
    parser.add_argument(
        "--max-generations",
        type=int,
        default=None,
        help="Override max generations for VPI arms.",
    )
    parser.add_argument(
        "--max-usd-per-run",
        type=float,
        default=None,
        help="Hard USD budget ceiling per (case, arm) run.",
    )
    parser.add_argument(
        "--allow-arxiv",
        action="store_true",
        help="Allow Phase 1 arXiv fetching instead of isolating runs from external/curated hints.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory to write eval_results.json and eval_summary.md.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress printing the Markdown summary table to stdout.",
    )
    return parser.parse_args(argv)


def _split_csv(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def main(argv: list[str] | None = None) -> int:
    """CLI main function returning process exit code."""
    args = parse_args(argv)

    if args.list_cases:
        for case in list_eval_cases(tier=args.tier):
            print(
                f"{case.case_id:<40} [{case.tier:<13} | {case.difficulty:<12}] "
                f"{case.title} ({case.domain})"
            )
        return 0

    if args.list_arms:
        for arm in DEFAULT_ARMS.values():
            print(f"{arm.name:<28} [{arm.mode:<8}] {arm.description}")
        return 0

    try:
        case_ids = None if args.cases.strip().lower() == "all" else _split_csv(args.cases)
        cases = list_eval_cases(case_ids, tier=args.tier)
        arm_names = None if args.arms.strip().lower() == "default" else _split_csv(args.arms)
        arms = list_eval_arms(arm_names)
    except KeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    for arm in arms:
        if args.budget_per_agent is not None:
            arm.budget_per_agent = max(4, args.budget_per_agent)
        if args.max_generations is not None:
            arm.max_generations = max(1, args.max_generations)

    llm_config = LLMConfig(
        provider=cast(LLMProviderName, args.provider),
        model=args.model,
        base_url=args.base_url,
        reasoning_effort=cast(Literal["low", "medium", "high", ""], args.reasoning_effort),
    )

    report = asyncio.run(
        run_evaluation(
            cases=cases,
            arms=arms,
            llm_config=llm_config,
            max_usd_budget=args.max_usd_per_run,
            allow_arxiv=args.allow_arxiv,
        )
    )

    if args.output_dir is not None:
        json_path, md_path = write_eval_artifacts(report, args.output_dir)
        if not args.quiet:
            print(f"Wrote {json_path} and {md_path}\n")

    if not args.quiet:
        print(render_markdown_report(report))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
