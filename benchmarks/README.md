# Standalone Paid LLM Ablation Harness (`benchmarks/`)

> **DOLLAR-CONSUMING BENCHMARK HARNESS — OPT-IN ONLY**
>
> Running `benchmarks/ablation_harness.py` with a live LLM provider (`anthropic`, `openai`, `gemini`, `deepseek`, `ollama`, or `openai_compatible`) makes **real API calls** across multiple single-model baselines and multi-agent VPI arms (`--provider ollama` is also gated by `--confirm-paid-run` / `VPI_ALLOW_PAID_BENCHMARK=1` since `provider != "benchmark"`).
>
> This directory lives **outside `tests/`** (`pyproject.toml` sets `testpaths = ["tests", "packages/agentic-science-core/tests", "packages/vpi-physics/tests"]`), so `pytest` will **never** execute it during unit, integration, or e2e test runs.

## Purpose

Measures whether the multi-agent VPI architecture (Phase 0–5, debate, MCTS, triangulation) improves ground-truth SymPy oracle pass rate over a **cost-/call-matched single-model baseline** (`baseline_budget_matched`: best-of-5 independent derivations with SymPy verify-and-repair retries, up to 24 calls / same USD cap as VPI).

Use the resulting `Multi-Agent Value-Add Verdict` table to decide which phases/features in `packages/agentic-science-core/src/agentic_science_core/orchestrator/phases.py` (accessible via `backend/orchestrator/phases.py`) earn their token budget and which to cut or simplify.

## Default Tier 2 Physics Problems (Exact SymPy Oracles)

1. **`qcd_beta_2loop_caswell`** — *2-Loop $SU(N_c)$ Yang-Mills Beta-Function Coefficient (Caswell-Jones)*: exact symbolic check against $\beta_1(N_c, N_f)$, pure $SU(3)$ ($102$), and Banks-Zaks ($N_c=3, N_f=16 \implies -302/3$).
2. **`holographic_rt_interval_cft2`** — *Finite-Temperature 2D CFT Ryu-Takayanagi / Calabrese-Cardy Entanglement Entropy*: exact symbolic check against $S(\ell, \beta, c, \epsilon) = \frac{c}{3}\ln\!\left(\frac{\beta}{\pi\epsilon}\sinh\frac{\pi\ell}{\beta}\right)$ plus vacuum ($\beta\to\infty$) and thermal ($\ell\to\infty$) limits.

## Spend-Safety Guards

- Defaults to `--provider benchmark` (zero-dollar dry-run).
- Any live provider run **refuses to start** (exit code `2`) unless:
  1. `--confirm-paid-run` is passed (or `VPI_ALLOW_PAID_BENCHMARK=1` is exported), **and**
  2. `--max-usd-total` (default `$5.00`) is positive; cumulative spend is tracked across every `(arm, case)` run and aborts remaining runs if the ceiling is reached.

## Commands

### Zero-Dollar Dry-Run (No API Spend)
```bash
.venv/bin/python benchmarks/ablation_harness.py --provider benchmark
```

### Live Paid Ablation Examples
```bash
# Anthropic (Claude Sonnet 5.6), $5.00 hard total cap
.venv/bin/python benchmarks/ablation_harness.py \
  --provider anthropic --model claude-sonnet-5-6 \
  --confirm-paid-run --max-usd-total 5.0

# Gemini 2.5 Pro, $5.00 hard total cap
.venv/bin/python benchmarks/ablation_harness.py \
  --provider gemini --model gemini-2.5-pro \
  --confirm-paid-run --max-usd-total 5.0

# OpenAI o3-mini, comparing extra VPI ablations
.venv/bin/python benchmarks/ablation_harness.py \
  --provider openai --model o3-mini \
  --arms baseline_single,baseline_retry,baseline_budget_matched,vpi_standard,vpi_mcts,vpi_mcts_no_repl \
  --confirm-paid-run --max-usd-total 5.0
```

Live runs automatically save `eval_results.json` and `eval_summary.md` under `benchmarks/results/<timestamp>_<provider>/` (gitignored).
