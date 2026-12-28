"""Bioengineering-domain VIBE evaluation and ablation arms (parity with VPI)."""

from __future__ import annotations

from agentic_science_core.evals.schemas import EvalArm

VIBE_EVAL_ARMS: dict[str, EvalArm] = {
    "baseline_single": EvalArm(
        name="baseline_single",
        description="Single-model 1-shot baseline (1 LLM call + bio_compute verification, no repair loop).",
        mode="baseline",
        search_mode="standard",
        decorrelation_preset="uniform",
        max_repair_retries=0,
    ),
    "baseline_retry": EvalArm(
        name="baseline_retry",
        description="Single-model verify-and-repair baseline (up to 2 bio_compute self-repair retries).",
        mode="baseline",
        search_mode="standard",
        decorrelation_preset="uniform",
        max_repair_retries=2,
    ),
    "baseline_budget_matched": EvalArm(
        name="baseline_budget_matched",
        description=(
            "Cost-/call-matched single-model baseline: best-of-5 independent formulations "
            "with bio_compute verify-and-repair retries (up to 24 total calls / same USD cap as VIBE)."
        ),
        mode="baseline",
        search_mode="standard",
        decorrelation_preset="uniform",
        max_repair_retries=3,
        baseline_candidates=5,
        baseline_max_calls=24,
    ),
    "vibe_standard": EvalArm(
        name="vibe_standard",
        description="Full 5-phase VIBE deliberation with linear multi-generation search (uniform backend).",
        mode="vpi",
        search_mode="standard",
        decorrelation_preset="uniform",
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
    "vibe_mcts": EvalArm(
        name="vibe_mcts",
        description="Full 5-phase VIBE deliberation with UCT MCTS search (2 rollouts, uniform backend, REPL enabled).",
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="uniform",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
        max_scratchpad_turns=3,
    ),
    "vibe_mcts_no_repl": EvalArm(
        name="vibe_mcts_no_repl",
        description="Full 5-phase VIBE + UCT MCTS without interactive In-Silico Lab scratchpad turns (REPL ablation).",
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="uniform",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
        max_scratchpad_turns=0,
    ),
    "vibe_beam": EvalArm(
        name="vibe_beam",
        description="Full 5-phase VIBE deliberation with Verifier-Guided Beam Search (width 2, uniform backend).",
        mode="vpi",
        search_mode="beam_search",
        decorrelation_preset="uniform",
        beam_width=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
    "vibe_halving": EvalArm(
        name="vibe_halving",
        description="Full 5-phase VIBE deliberation with Sequential Halving (uniform backend).",
        mode="vpi",
        search_mode="sequential_halving",
        decorrelation_preset="uniform",
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
    "vibe_mcts_decorrelated": EvalArm(
        name="vibe_mcts_decorrelated",
        description="Full 5-phase VIBE + UCT MCTS with frontier multi-lab decorrelation preset.",
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="frontier_decorrelated",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
    "vibe_mcts_ollama_ensemble": EvalArm(
        name="vibe_mcts_ollama_ensemble",
        description="Full 5-phase VIBE + UCT MCTS with local multi-family Ollama ensemble.",
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="local_ollama_ensemble",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
    "vibe_phase0_compute_heavy": EvalArm(
        name="vibe_phase0_compute_heavy",
        description=(
            "Phase A full stack: Phase 0 frozen biological constraint spec + In-Silico Lab REPL "
            "+ compute-heavy budget rebalancing + UCT MCTS (skip_ste100=True)."
        ),
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="uniform",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
        max_scratchpad_turns=3,
        enable_phase0_spec=True,
        budget_policy="compute_heavy",
        skip_ste100=True,
    ),
    "vibe_phase_b_full": EvalArm(
        name="vibe_phase_b_full",
        description=(
            "Phase B full stack: Phase 0 frozen bio spec + Cross-Method Bio Triangulation "
            "+ In-Silico Lab REPL + compute-heavy budget + UCT MCTS."
        ),
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="uniform",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
        max_scratchpad_turns=3,
        enable_phase0_spec=True,
        budget_policy="compute_heavy",
        enable_triangulation=True,
        skip_ste100=True,
    ),
    "vibe_mechanism_dag": EvalArm(
        name="vibe_mechanism_dag",
        description=(
            "Verified MechanismDAG decomposition + focused step-level MCTS repair "
            "+ In-Silico Lab REPL + compute-heavy budget."
        ),
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="uniform",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
        max_scratchpad_turns=3,
        budget_policy="compute_heavy",
        derivation_mode="lemma_dag",
        skip_ste100=True,
    ),
    "vibe_phase_c_full": EvalArm(
        name="vibe_phase_c_full",
        description=(
            "Phase C full stack: role-tiered frontier reasoning preset + Phase 0 frozen bio spec "
            "+ Cross-Method Bio Triangulation + In-Silico Lab REPL + compute-heavy budget + UCT MCTS."
        ),
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="reasoning_tiered",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
        max_scratchpad_turns=3,
        enable_phase0_spec=True,
        budget_policy="compute_heavy",
        enable_triangulation=True,
        skip_ste100=True,
    ),
}

VIBE_DEFAULT_SWEEP_ARMS: tuple[str, ...] = (
    "baseline_single",
    "vibe_standard",
    "vibe_mcts",
    "vibe_beam",
    "vibe_halving",
)
