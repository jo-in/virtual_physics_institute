"""Pydantic schemas for the Virtual Physics Institute evaluation and ablation harness."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..schemas import (
    BudgetPolicy,
    DecorrelationPresetName,
    DerivationMode,
    LLMConfig,
    SearchMode,
)

SymbolicOracleStatus = Literal["PASSED", "FAILED", "MISSING_CONTRACT", "SKIPPED"]
ArmMode = Literal["baseline", "vpi"]
EvalDifficulty = Literal["foundational", "intermediate", "frontier"]
EvalTier = Literal["foundational", "tier1_quals", "tier2_arxiv", "tier3_numeric"]


class EvalCriterion(BaseModel):
    """A single independent physical or structural rubric check on a submission."""

    name: str
    description: str
    pattern: str
    forbidden: bool = False
    required: bool = False
    weight: float = Field(default=1.0, gt=0.0)


class EvalCase(BaseModel):
    """A theoretical physics benchmark case with independent ground-truth verification."""

    case_id: str
    title: str
    domain: str
    difficulty: EvalDifficulty
    tier: EvalTier = "foundational"
    problem: str
    target_quantity: str
    target_variable: str = "RESULT_EXPR"
    expected_symbols: list[str]
    oracle_sympy_code: str
    criteria: list[EvalCriterion] = Field(default_factory=list)
    smoke_payload: dict[str, Any] = Field(default_factory=dict)

    def full_problem_prompt(self) -> str:
        """Return the problem statement paired with the unambiguous target variable contract."""
        target_var = self.target_variable or "RESULT_EXPR"
        if self.expected_symbols:
            syms = ", ".join(self.expected_symbols)
            sym_clause = f"using SymPy symbol(s): {syms}"
        else:
            sym_clause = "as a numeric value (float, complex, or SymPy numeric expression)"
        return (
            f"{self.problem}\n\n"
            f"Evaluation Output Contract: In your `sympy_code`, assign the final result "
            f"for {self.target_quantity} to a top-level variable named `{target_var}` "
            f"{sym_clause}. Include at least one meaningful `assert` checking "
            f"a physical limit, symmetry, or numerical identity."
        )


class EvalSubmission(BaseModel):
    """Normalized final output extracted from either a single-model baseline or a VPI session."""

    title: str = ""
    core_ansatz_latex: str = ""
    sympy_code: str = ""
    steps_text: str = ""
    limiting_cases: list[str] = Field(default_factory=list)
    falsifiable_prediction: str = ""
    report_markdown: str = ""

    def combined_text(self) -> str:
        """Join all submission text fields for structural/physical criterion checks."""
        parts = [
            self.title,
            self.core_ansatz_latex,
            self.steps_text,
            "\n".join(self.limiting_cases),
            self.falsifiable_prediction,
            self.report_markdown,
            self.sympy_code,
        ]
        return "\n\n".join(p for p in parts if p)


class CriterionResult(BaseModel):
    """Outcome of a single EvalCriterion check."""

    name: str
    passed: bool
    required: bool
    weight: float
    detail: str = ""


class GradeOutcome(BaseModel):
    """Independent ground-truth grading outcome for one submission."""

    ground_truth_passed: bool
    symbolic_oracle_status: SymbolicOracleStatus
    symbolic_oracle_detail: str = ""
    criteria_score: float = Field(ge=0.0, le=1.0)
    criterion_results: list[CriterionResult] = Field(default_factory=list)


class EvalArm(BaseModel):
    """Configuration for one experimental arm in an ablation sweep."""

    name: str
    description: str
    mode: ArmMode
    search_mode: SearchMode = "standard"
    decorrelation_preset: DecorrelationPresetName = "uniform"
    mcts_rollouts: int = 2
    beam_width: int = 2
    max_generations: int = 1
    budget_per_agent: int = 12
    max_repair_retries: int = 2
    baseline_candidates: int = Field(default=1, ge=1, le=20)
    baseline_max_calls: int | None = Field(default=None, ge=1, le=200)
    max_scratchpad_turns: int = 3
    enable_phase0_spec: bool = False
    budget_policy: BudgetPolicy = "equal"
    enable_triangulation: bool = False
    derivation_mode: DerivationMode = "monolithic"
    skip_ste100: bool = False
    agent_llm_overrides: dict[str, LLMConfig] = Field(default_factory=dict)


class EvalRunResult(BaseModel):
    """Result of executing one (EvalCase, EvalArm) pair."""

    case_id: str
    arm_name: str
    mode: ArmMode
    search_mode: str
    decorrelation_preset: str
    provider: str
    model: str
    is_live_run: bool
    status: Literal["COMPLETED", "FAILED"]
    error: str = ""
    ground_truth_passed: bool = False
    symbolic_oracle_status: SymbolicOracleStatus = "SKIPPED"
    symbolic_oracle_detail: str = ""
    criteria_score: float = 0.0
    criterion_results: list[CriterionResult] = Field(default_factory=list)
    internal_verified: bool = False
    verification_trust_level: str = ""
    false_positive: bool = False
    winning_proposal_id: str = ""
    winning_rubric_score: float = 0.0
    fallback_count: int = 0
    total_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: float = 0.0
    duration_seconds: float = 0.0
    extracted_ansatz: str = ""


class ArmSummary(BaseModel):
    """Aggregated evaluation metrics for one arm across all evaluated cases."""

    arm_name: str
    mode: ArmMode
    search_mode: str
    decorrelation_preset: str
    cases_total: int
    cases_completed: int
    cases_failed: int
    ground_truth_pass_count: int
    ground_truth_pass_rate: float
    symbolic_oracle_pass_rate: float
    internal_verified_count: int
    internal_verified_rate: float
    false_positive_count: int
    false_positive_rate: float
    unverified_oracle_gap: float
    mean_criteria_score: float
    total_fallbacks: int
    mean_calls: float
    total_tokens: int
    total_cost_usd: float
    mean_cost_usd: float
    mean_duration_seconds: float
    passes_per_usd: float | None = None
    pass_rate_per_usd: float | None = None


class EvalReport(BaseModel):
    """Complete evaluation report across all cases and arms."""

    generated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    is_live_run: bool
    provider: str
    model: str
    allow_arxiv: bool
    case_ids: list[str]
    arm_names: list[str]
    arm_summaries: list[ArmSummary]
    runs: list[EvalRunResult]
