"""CLI entrypoint for running VIBE bioengineering eval & ablation sweeps (`python -m vibe_bio.evals`)."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from agentic_science_core.evals.report import render_markdown_report
from agentic_science_core.evals.runner import list_eval_arms, run_evaluation
from agentic_science_core.schemas import LLMConfig

from vibe_bio.plugin import VibeDomainPlugin

from .arms import VIBE_DEFAULT_SWEEP_ARMS, VIBE_EVAL_ARMS
from .cases import list_vibe_eval_cases
from .cases_hard import list_vibe_hard_cases
from .grader import grade_bio_submission_async


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run VIBE bioengineering evaluation and ablation sweeps.")
    parser.add_argument("--list-cases", action="store_true", help="List available VIBE eval cases and exit.")
    parser.add_argument("--list-arms", action="store_true", help="List available VIBE eval arms and exit.")
    parser.add_argument("--provider", default="benchmark", help="LLM provider (default: benchmark).")
    parser.add_argument("--model", default="", help="Model override for live providers.")
    parser.add_argument(
        "--arms",
        nargs="+",
        default=list(VIBE_DEFAULT_SWEEP_ARMS),
        help="Arm names from VIBE_EVAL_ARMS.",
    )
    parser.add_argument("--cases", nargs="+", default=None, help="Specific case IDs to execute.")
    parser.add_argument("--hard", action="store_true", help="Include Tier-2/3 hard & adversarial bio cases.")
    parser.add_argument("--max-usd-budget", type=float, default=None, help="Optional USD cap per run.")
    parser.add_argument("--timeout-seconds", type=float, default=15.0, help="Sandbox timeout per check.")
    parser.add_argument("--output-json", type=Path, default=None, help="Optional path to save JSON report.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.list_cases or args.list_arms:
        if args.list_cases:
            listed_cases = list_vibe_hard_cases() if args.hard else [*list_vibe_eval_cases(), *list_vibe_hard_cases()]
            for c in listed_cases:
                print(f"{c.case_id}\t{c.title}")
        if args.list_arms:
            for name, arm in VIBE_EVAL_ARMS.items():
                print(f"{name}\t[{arm.mode}]\t{arm.description}")
        return 0

    plugin = VibeDomainPlugin()
    all_cases = list_vibe_hard_cases() if args.hard else list_vibe_eval_cases()
    if args.cases:
        by_id = {c.case_id: c for c in [*list_vibe_eval_cases(), *list_vibe_hard_cases()]}
        selected_cases = [by_id[cid] for cid in args.cases if cid in by_id]
    else:
        selected_cases = all_cases
    selected_arms = list_eval_arms(args.arms, arms=VIBE_EVAL_ARMS)
    llm_cfg = LLMConfig(provider=args.provider, model=args.model or "")

    report = asyncio.run(
        run_evaluation(
            cases=selected_cases,
            arms=selected_arms,
            llm_config=llm_cfg,
            max_usd_budget=args.max_usd_budget,
            timeout_seconds=args.timeout_seconds,
            domain_plugin=plugin,
            grader=grade_bio_submission_async,
            verifier=plugin.verify_proposal,
        )
    )
    print(render_markdown_report(report))
    if args.output_json is not None:
        args.output_json.write_text(json.dumps(report.model_dump(mode="json"), indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
