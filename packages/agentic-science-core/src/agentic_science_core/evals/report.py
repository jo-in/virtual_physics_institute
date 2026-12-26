"""Markdown and JSON report generators for evaluation and ablation runs."""

from __future__ import annotations

from pathlib import Path

from .schemas import ArmSummary, EvalReport, EvalRunResult


def _fmt_pct(rate: float) -> str:
    return f"{rate * 100:.1f}%"


def _fmt_usd(cost: float) -> str:
    return f"${cost:.4f}"


def _fmt_ratio(val: float | None) -> str:
    return "n/a" if val is None else f"{val:.2f}"


def _cell_badge(run: EvalRunResult | None) -> str:
    if run is None:
        return "—"
    if run.status == "FAILED":
        return "ERR"
    if run.ground_truth_passed:
        return "PASS"
    if run.false_positive:
        return "FP"
    return "FAIL"


def render_markdown_report(report: EvalReport) -> str:
    """Render an EvalReport into a human-readable Markdown summary with tables & diagnostics."""
    lines: list[str] = [
        "# Virtual Physics Institute — Evaluation & Ablation Report",
        "",
        f"- **Generated:** `{report.generated_at}`",
        f"- **Backend:** `{report.provider}:{report.model}`",
        f"- **Mode:** `{'LIVE' if report.is_live_run else 'DRY-RUN / SYNTHETIC BENCHMARK'}`",
        f"- **arXiv Grounding:** `{'enabled' if report.allow_arxiv else 'isolated (disabled)'}`",
        f"- **Cases ({len(report.case_ids)}):** {', '.join(f'`{c}`' for c in report.case_ids)}",
        "",
    ]

    if not report.is_live_run:
        lines.extend(
            [
                "> **Warning (Synthetic Dry-Run):** These results are **simulated** — this report was executed "
                "with `provider=benchmark` (non-live synthetic mode). It verifies harness plumbing and oracle "
                "checks, **not** empirical live-LLM accuracy. Re-run with `--provider openai|anthropic|gemini|"
                "deepseek|ollama|openai_compatible` for real evaluation measurements.",
                "",
            ]
        )

    lines.extend(
        [
            "> **Warning — AI Can Make Mistakes:** AI-generated physics derivations, critiques, and "
            "evaluation outputs can contain errors or hallucinations. Inspect per-case transcripts and "
            "oracle checks before drawing conclusions.",
            "",
        ]
    )

    lines.extend(
        [
            "## Arm Comparison",
            "",
            "| Arm | Pass Rate | Oracle Pass | Internal `VERIFIED` | False Positives | Mean Score | Fallbacks | Mean Calls | Total USD | Passes / $ | Mean Latency |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )

    for s in report.arm_summaries:
        lines.append(
            f"| `{s.arm_name}` | {s.ground_truth_pass_count}/{s.cases_total} ({_fmt_pct(s.ground_truth_pass_rate)}) "
            f"| {_fmt_pct(s.symbolic_oracle_pass_rate)} "
            f"| {s.internal_verified_count}/{s.cases_total} ({_fmt_pct(s.internal_verified_rate)}) "
            f"| {s.false_positive_count} ({_fmt_pct(s.false_positive_rate)}) "
            f"| {s.mean_criteria_score:.3f} "
            f"| {s.total_fallbacks} "
            f"| {s.mean_calls:.1f} "
            f"| {_fmt_usd(s.total_cost_usd)} "
            f"| {_fmt_ratio(s.passes_per_usd)} "
            f"| {s.mean_duration_seconds:.2f}s |"
        )

    summary_by_arm: dict[str, ArmSummary] = {s.arm_name: s for s in report.arm_summaries}
    baseline = summary_by_arm.get("baseline_single")
    if baseline is not None and len(report.arm_summaries) > 1:
        lines.extend(
            [
                "",
                "## Delta vs `baseline_single`",
                "",
                "| Arm | Pass-Rate Δ | False-Positive Δ | Call Multiplier | Cost Multiplier |",
                "| :--- | :---: | :---: | :---: | :---: |",
            ]
        )
        for s in report.arm_summaries:
            if s.arm_name == "baseline_single":
                continue
            pass_delta = (s.ground_truth_pass_rate - baseline.ground_truth_pass_rate) * 100.0
            fp_delta = (s.false_positive_rate - baseline.false_positive_rate) * 100.0
            call_mult = (
                f"{s.mean_calls / baseline.mean_calls:.2f}x"
                if baseline.mean_calls > 0
                else "n/a"
            )
            cost_mult = (
                f"{s.total_cost_usd / baseline.total_cost_usd:.2f}x"
                if baseline.total_cost_usd > 0
                else "n/a"
            )
            lines.append(
                f"| `{s.arm_name}` | {pass_delta:+.1f} pp | {fp_delta:+.1f} pp | {call_mult} | {cost_mult} |"
            )

    run_lookup: dict[tuple[str, str], EvalRunResult] = {
        (r.case_id, r.arm_name): r for r in report.runs
    }
    lines.extend(
        [
            "",
            "## Per-Case Matrix (`PASS` / `FP` = false positive / `FAIL` / `ERR`)",
            "",
            "| Case | " + " | ".join(f"`{a}`" for a in report.arm_names) + " |",
            "| :--- | " + " | ".join(":---:" for _ in report.arm_names) + " |",
        ]
    )
    for cid in report.case_ids:
        cells = [_cell_badge(run_lookup.get((cid, arm_name))) for arm_name in report.arm_names]
        lines.append(f"| `{cid}` | " + " | ".join(cells) + " |")

    diagnostics = [r for r in report.runs if not r.ground_truth_passed]
    if diagnostics:
        lines.extend(["", "## Non-Passing & False-Positive Diagnostics", ""])
        for r in diagnostics:
            tag = "FALSE POSITIVE" if r.false_positive else r.status
            detail = r.error or r.symbolic_oracle_detail or "Failed required criteria."
            lines.append(
                f"- **`{r.case_id}` × `{r.arm_name}`** (`{tag}`, oracle=`{r.symbolic_oracle_status}`, "
                f"internal_verified=`{r.internal_verified}`): {detail}"
            )

    lines.append("")
    return "\n".join(lines)


def write_eval_artifacts(report: EvalReport, output_dir: Path) -> tuple[Path, Path]:
    """Write `eval_results.json` and `eval_summary.md` into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "eval_results.json"
    md_path = output_dir / "eval_summary.md"
    json_path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path
