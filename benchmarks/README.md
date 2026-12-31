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

# Gemini 3.8 Flash, $5.00 hard total cap
.venv/bin/python benchmarks/ablation_harness.py \
  --provider gemini --model gemini-3.8-flash \
  --confirm-paid-run --max-usd-total 5.0

# OpenAI o3-mini, comparing extra VPI ablations
.venv/bin/python benchmarks/ablation_harness.py \
  --provider openai --model o3-mini \
  --arms baseline_single,baseline_retry,baseline_budget_matched,vpi_standard,vpi_mcts,vpi_mcts_no_repl \
  --confirm-paid-run --max-usd-total 5.0
```

Live runs automatically save `eval_results.json` and `eval_summary.md` under `benchmarks/results/<timestamp>_<provider>/` (gitignored).

### Per-Arm Estimate (Live gemini-3.8-flash)
| Arm | Typical LLM Calls / Case | Time / Case | 2 Default Tier 2 Cases | 6 Selected Cases | All 15 Cases |
| --- | :---: | :---: | :---: | :---: | :---: |
| `baseline_single` | 1 | ~5–15 s | ~20 s | ~1–1.5 min | ~2–4 min |
| `baseline_retry` | 1–3 | ~15–35 s | ~1 min | ~2–3.5 min | ~4–9 min |
| `baseline_budget_matched` | 5–24 | ~45–90 s | ~2–3 min | ~5–9 min | ~12–22 min |
| `vpi_standard` | ~20–28 | ~1.5–3 min | ~3–6 min | ~10–18 min | ~25–45 min |
| `vpi_mcts` | ~30–45 (2 rollouts + REPL) | ~2.5–5 min | ~5–10 min | ~15–30 min | ~40–75 min |
| Default 5-arm total | — | — | ~12–20 min | ~35–60 min | ~1.5–2.5 hr |

---

## VIBE Bioengineering Ablation Harness (`benchmarks/vibe_ablation_harness.py`)

`benchmarks/vibe_ablation_harness.py` provides the matching paid-model & budget-gated ablation harness for **VIBE** (`vibe-bio`), comparing single-model bioengineering baselines (`baseline_single`, `baseline_retry`, `baseline_budget_matched`) against multi-agent VIBE arms (`vibe_standard`, `vibe_mcts`, `vibe_mcts_no_repl`, `vibe_phase0_compute_heavy`, `vibe_phase_b_full`, `vibe_mechanism_dag`, `vibe_phase_c_full`, etc.) using VIBE's 3-pillar verifier and independent numerical/SymPy oracles.

- **Default Tier 3 bioengineering cases:** `kras_g12c_3state_ode` and `ecoli_hill_feedback_pep_ode`.
- **Additional suites:** `--suite foundational|hard|calibration|all` (or `--list-cases` / `--list-arms`).
- **Spend-safety gates:** Defaults to `--provider benchmark`; live runs fail closed unless `--confirm-paid-run` (or `VIBE_ALLOW_PAID_BENCHMARK=1` / `ASC_ALLOW_PAID_BENCHMARK=1` / `VPI_ALLOW_PAID_BENCHMARK=1`) is set and `--max-usd-total` (default `$5.00`) caps cumulative sweep spend.

### VIBE Commands

```bash
# Zero-dollar dry-run (verifies wiring & oracle grading with $0 spend)
.venv/bin/python benchmarks/vibe_ablation_harness.py --provider benchmark

# Live paid ablation on Anthropic (Claude Sonnet 5.6), $5.00 hard total cap
.venv/bin/python benchmarks/vibe_ablation_harness.py \
  --provider anthropic --model claude-sonnet-5-6 \
  --confirm-paid-run --max-usd-total 5.0

# Live paid ablation across all hard cases + Phase B/C arms on Gemini 3.8 Flash
.venv/bin/python benchmarks/vibe_ablation_harness.py \
  --provider gemini --model gemini-3.8-flash \
  --suite hard \
  --arms baseline_single,baseline_budget_matched,vibe_standard,vibe_mcts,vibe_phase_b_full \
  --confirm-paid-run --max-usd-total 5.0
```

Live VIBE runs automatically save `eval_results.json` and `eval_summary.md` under `benchmarks/results/vibe_<timestamp>_<provider>/` (gitignored).

### Per-Arm Estimate (Live gemini-3.8-flash)
| Arm | Typical LLM Calls / Case | Time / Case | 2 Default Cases | 6 Hard Cases (`--suite hard`) |
| --- | :---: | :---: | :---: | :---: |
| `baseline_single` | 1 | ~5–15 s | ~20 s | ~1–1.5 min |
| `baseline_budget_matched` | 5–24 | ~45–90 s | ~2–3 min | ~5–9 min |
| `vibe_standard` | ~20–28 | ~1.5–3 min | ~3–6 min | ~10–18 min |
| `vibe_mcts` | ~30–45 (2 rollouts + REPL) | ~2.5–5 min | ~5–10 min | ~15–30 min |
| `vibe_phase_b_full` | ~35–55 (Phase 0 + Triangulation + MCTS) | ~3–6 min | ~6–12 min | ~18–35 min |
| Total (5 arms) | — | — | ~15–30 min | ~45–90 min |