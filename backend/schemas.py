"""Core Pydantic schemas, agent roster, spatial zones, and Blackboard State Compression."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ZoneId(str, Enum):
    LIBRARY = "library"
    CHALKBOARD = "chalkboard"
    COMPUTE_LAB = "compute_lab"
    PODIUM = "podium"
    SCHOLARS_COMMONS = "scholars_commons"


class PhaseId(str, Enum):
    IDLE = "idle"
    SPEC_FORMALIZATION = "spec_formalization"
    GROUNDING_BRAINSTORM = "grounding_and_brainstorm"
    FORMALIZE_VERIFY = "formalize_and_verify"
    ADVERSARIAL_DEBATE = "adversarial_debate"
    REFEREE_GATE_VOTE = "referee_gate_and_vote"
    SYNTHESIZE_PUBLISH = "synthesize_and_publish"
    COMPLETED = "completed"


VerificationStatus = Literal["PENDING", "VERIFIED", "WARNING", "FAILED", "UNAVAILABLE"]
VerificationTrustLevel = Literal[
    "UNVERIFIED",
    "SELF_VERIFIED_WEAK",
    "SELF_VERIFIED",
    "ADVERSARIALLY_VERIFIED",
    "TRIANGULATED_VERIFIED",
    "SPEC_VERIFIED",
]
ConvergenceStatus = Literal[
    "CONVERGED_SPEC_VERIFIED",
    "UNCONFIRMED_CONSENSUS",
    "NOT_CONVERGED",
]
MethodologyTrack = Literal[
    "analytical_perturbative",
    "orthogonal_formalism",
    "direct_numerical",
    "wildcard_synthesis",
]
DerivationMode = Literal["monolithic", "lemma_dag"]
BudgetPolicy = Literal["equal", "compute_heavy"]
SpecCheckCategory = Literal[
    "dimensional",
    "symmetry",
    "limit",
    "positivity_causality",
    "empirical_bound",
]
ProverKind = Literal["sympy", "cadabra2", "lean4"]
LLMProviderName = Literal[
    "benchmark",
    "gemini",
    "anthropic",
    "openai",
    "deepseek",
    "ollama",
    "openai_compatible",
]
DecorrelationPresetName = Literal[
    "uniform",
    "frontier_decorrelated",
    "reasoning_tiered",
    "local_ollama_ensemble",
    "custom_per_agent",
]
SearchMode = Literal["mcts", "beam_search", "sequential_halving", "standard"]
ResearcherRole = Literal[
    "proposer",
    "formal_theorist",
    "computational",
    "phenomenologist",
    "referee",
    "scholar",
    "repair_scholar",
]


class AgentProfile(BaseModel):
    agent_id: str
    name: str
    role_title: str
    specialty: str
    home_zone: ZoneId
    is_scholar: bool = False
    avatar_color: str
    initials: str
    is_default: bool = False
    is_active: bool = True
    role: ResearcherRole = "proposer"


class CreateResearcherRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=100)
    role_title: str = Field(min_length=1, max_length=100)
    specialty: str = Field(min_length=1, max_length=500)
    role: ResearcherRole = Field(default="proposer")
    home_zone: ZoneId = Field(default=ZoneId.CHALKBOARD)
    is_scholar: bool = Field(default=False)
    avatar_color: str = Field(default="#60a5fa", max_length=32, pattern=r"^#[0-9a-fA-F]{6}$")
    initials: str = Field(min_length=1, max_length=4)


PROJECT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class Project(BaseModel):
    """A hard research problem tackled by the institute's team; the top-level UI context."""

    project_id: str
    title: str
    core_question: str
    boundary_conditions: str = ""
    symmetries: str = ""
    known_constraints: str = ""
    search_mode: SearchMode = "mcts"
    is_default: bool = False
    requires_live_llm: bool = False
    created_at: str = ""
    updated_at: str = ""


class CreateProjectRequest(BaseModel):
    # Field limits keep the composed session problem (core question plus the three
    # sections and their labels) under CreateSessionRequest.problem's 4000 characters.
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    core_question: str = Field(min_length=1, max_length=1500)
    boundary_conditions: str = Field(default="", max_length=750)
    symmetries: str = Field(default="", max_length=750)
    known_constraints: str = Field(default="", max_length=750)
    search_mode: SearchMode = "mcts"


class UpdateProjectRequest(BaseModel):
    """Update mutable project configuration (currently default search strategy)."""

    search_mode: SearchMode


DEFAULT_ROSTER: list[AgentProfile] = [
    AgentProfile(
        agent_id="theorist",
        name="Dr. Emmy Noether",
        role_title="Formal Theorist",
        specialty="Symmetries, gauge/Lorentz invariance, unitarity, anomaly cancellation, asymptotic limits",
        home_zone=ZoneId.CHALKBOARD,
        is_scholar=False,
        avatar_color="#60a5fa",
        initials="EN",
        is_default=True,
        is_active=True,
        role="formal_theorist",
    ),
    AgentProfile(
        agent_id="computational",
        name="Dr. Lev Landau",
        role_title="Computational & Lattice Specialist",
        specialty="SymPy symbolic proofs, natural-unit dimensional checks, non-perturbative & lattice scaling",
        home_zone=ZoneId.COMPUTE_LAB,
        is_scholar=False,
        avatar_color="#34d399",
        initials="LL",
        is_default=True,
        is_active=True,
        role="computational",
    ),
    AgentProfile(
        agent_id="phenomenologist",
        name="Dr. Vera Rubin",
        role_title="Phenomenologist & Observationalist",
        specialty="arXiv literature grounding, PDG/collider/cosmological bounds, falsifiable observables",
        home_zone=ZoneId.LIBRARY,
        is_scholar=False,
        avatar_color="#f59e0b",
        initials="VR",
        is_default=True,
        is_active=True,
        role="phenomenologist",
    ),
    AgentProfile(
        agent_id="referee",
        name="Dr. Wolfgang Pauli",
        role_title="Adversarial Referee",
        specialty="Counterexamples, hidden assumptions, sign/prefactor errors, and no-go theorems",
        home_zone=ZoneId.PODIUM,
        is_scholar=False,
        avatar_color="#f87171",
        initials="WP",
        is_default=True,
        is_active=True,
        role="referee",
    ),
    AgentProfile(
        agent_id="scholar_1",
        name="Maya Lin",
        role_title="PhD Scholar (Quantum Info & Geometry)",
        specialty="Cross-stage wildcard: holographic/entanglement dualities, geometric shortcuts, lateral ansätze",
        home_zone=ZoneId.SCHOLARS_COMMONS,
        is_scholar=True,
        avatar_color="#c084fc",
        initials="ML",
        is_default=True,
        is_active=True,
        role="scholar",
    ),
    AgentProfile(
        agent_id="scholar_2",
        name="Leo Alvarez",
        role_title="PhD Scholar (Emergent & Non-Perturbative)",
        specialty="Cross-stage wildcard: effective toy models, SymPy rescue patches, bridging deadlocked derivations",
        home_zone=ZoneId.SCHOLARS_COMMONS,
        is_scholar=True,
        avatar_color="#2dd4bf",
        initials="LA",
        is_default=True,
        is_active=True,
        role="repair_scholar",
    ),
]


class AgentRuntimeState(BaseModel):
    profile: AgentProfile
    current_zone: ZoneId
    status_text: str = "Standing by"
    last_speech: str = ""
    calls_used: int = 0
    max_calls: int = 25
    assigned_provider: str = "benchmark"
    assigned_model: str = "benchmark-sim"
    model_family: str = "benchmark-sim"


class ArxivPaper(BaseModel):
    arxiv_id: str
    title: str
    authors: list[str]
    published: str
    primary_category: str
    summary: str
    # Curated entries carry a hand-written constraint; live arXiv results leave this empty.
    key_constraint: str = ""
    url: str
    reference_id: str = ""
    user_added: bool = False

    @property
    def constraint_text(self) -> str:
        """Text to pin on the blackboard: the curated constraint, else a truncated abstract."""
        return self.key_constraint or self.summary[:180]


class AddReferenceRequest(BaseModel):
    """Pin a research paper to a project (and optionally an active session) by URL."""

    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(min_length=8, max_length=2048)
    key_constraint: str = Field(default="", max_length=500)
    session_id: str | None = Field(default=None, max_length=32)


class DerivationStep(BaseModel):
    step_number: int
    statement: str
    latex: str


class ProverCheckResult(BaseModel):
    prover: ProverKind
    engine_used: str
    code: str
    status: VerificationStatus = "PENDING"
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0


class SpecCheckResult(BaseModel):
    """Outcome of a single frozen Phase 0 PhysicsConstraintSpec check."""

    name: str
    category: SpecCheckCategory = "limit"
    required: bool = True
    passed: bool
    status: VerificationStatus = "PENDING"
    detail: str = ""
    duration_ms: float = 0.0


class VerificationArtifact(BaseModel):
    code: str
    cadabra_code: str = ""
    lean4_code: str = ""
    status: VerificationStatus = "PENDING"
    trust_level: VerificationTrustLevel = "UNVERIFIED"
    script_tests_claim: bool | None = None
    script_relevance_rationale: str = ""
    verification_warnings: list[str] = Field(default_factory=list)
    adversarial_check: ProverCheckResult | None = None
    spec_pass_rate: float | None = None
    spec_checks_passed: int = 0
    spec_checks_total: int = 0
    spec_check_results: list[SpecCheckResult] = Field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0
    repair_attempts: int = 0
    patched_by: str | None = None
    checks: list[ProverCheckResult] = Field(default_factory=list)

    @property
    def display_status(self) -> str:
        """Human-facing verification status: reserve VERIFIED for user-approved Phase 0 specs."""
        if self.status == "VERIFIED":
            return "VERIFIED" if self.trust_level == "SPEC_VERIFIED" else "SCRIPT_PASSED"
        return self.status


class Proposal(BaseModel):
    proposal_id: str
    title: str
    author_id: str
    author_name: str
    is_wildcard_scholar: bool = False
    generation: int = 1
    methodology_track: str = ""
    physical_regime: str
    assumptions: list[str]
    core_ansatz_latex: str
    steps: list[DerivationStep]
    limiting_cases: list[str]
    falsifiable_prediction: str
    verification: VerificationArtifact
    pruned: bool = False
    referee_gate_penalty: float = 0.0
    average_score: float = 0.0


class TriangulationPairResult(BaseModel):
    """Cross-method agreement check outcome between two proposals from distinct methodologies."""

    proposal_a_id: str
    proposal_b_id: str
    track_a: str = ""
    track_b: str = ""
    method: Literal["symbolic", "numeric", "skipped"]
    agreed: bool
    max_rel_error: float | None = None
    detail: str = ""
    duration_ms: float = 0.0


class TriangulationSummary(BaseModel):
    """Aggregated cross-method triangulation results across surviving proposals."""

    triangulated_proposal_ids: list[str] = Field(default_factory=list)
    discrepancy_pairs: list[TriangulationPairResult] = Field(default_factory=list)
    pairs: list[TriangulationPairResult] = Field(default_factory=list)
    agreement_count: int = 0
    disagreement_count: int = 0


class StepCritique(BaseModel):
    critique_id: str
    generation: int
    round_number: int
    reviewer_id: str
    reviewer_name: str
    is_scholar_interjection: bool = False
    target_proposal_id: str
    target_step_number: int
    severity: Literal["FATAL", "MAJOR", "MINOR", "SYNTHESIS_IDEA"]
    objection: str
    suggested_fix_latex: str = ""
    rebuttal: str = ""
    resolved: bool = False


class RubricVote(BaseModel):
    voter_id: str
    voter_name: str
    target_proposal_id: str
    generation: int
    mathematical_consistency: float = Field(ge=1.0, le=10.0)
    limiting_case_recovery: float = Field(ge=1.0, le=10.0)
    empirical_compatibility: float = Field(ge=1.0, le=10.0)
    falsifiability: float = Field(ge=1.0, le=10.0)
    rationale: str

    @property
    def raw_total(self) -> float:
        return round(
            (
                self.mathematical_consistency
                + self.limiting_case_recovery
                + self.empirical_compatibility
                + self.falsifiability
            )
            / 4.0,
            2,
        )


DEFAULT_PROVIDER_MODELS: dict[str, str] = {
    "benchmark": "benchmark-sim",
    "gemini": "gemini-2.5-pro",
    "anthropic": "claude-sonnet-5-6",
    "openai": "gpt-4o",
    "deepseek": "deepseek-reasoner",
    "ollama": "llama3.1",
    "openai_compatible": "default",
}


def infer_model_family(provider: str, model: str) -> str:
    """Classify (provider, model) into a canonical reasoning family for blind-spot decorrelation."""
    m = (model or DEFAULT_PROVIDER_MODELS.get(provider, "")).lower().strip()
    p = provider.lower().strip()
    if p == "benchmark":
        return f"benchmark:{m}" if m and m != "benchmark-sim" else "benchmark-sim"
    if "claude" in m or p == "anthropic":
        return "anthropic-claude"
    if "gemini" in m or p == "gemini":
        return "google-gemini"
    if "deepseek" in m or p == "deepseek":
        return "deepseek-r1"
    if re.match(r"^o[134](?:[-_]|$)", m):
        return "openai-o-series"
    if "gpt" in m or p == "openai":
        return "openai-gpt"
    if "grok" in m:
        return "xai-grok"
    if "command" in m:
        return "cohere-command"
    if "sonar" in m:
        return "perplexity-sonar"
    if "qwen" in m or "qwq" in m:
        return "alibaba-qwen"
    if "mistral" in m or "mixtral" in m:
        return "mistral"
    if "llama" in m:
        return "meta-llama"
    return f"{p}:{m or 'default'}"


_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9._:/-]{0,128}$")


class LLMConfig(BaseModel):
    provider: LLMProviderName = "benchmark"
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    reasoning_effort: Literal["low", "medium", "high", ""] = ""

    @model_validator(mode="after")
    def _validate_endpoint(self) -> LLMConfig:
        cleaned_model = (self.model or "").strip()
        if ".." in cleaned_model or not _MODEL_NAME_RE.match(cleaned_model):
            raise ValueError(
                "model must match ^[A-Za-z0-9._:/-]{0,128}$ and must not contain '..'"
            )
        self.model = cleaned_model
        # SSRF guard only. Whether a server-held key may be sent to this host is decided at call time
        # (`security.server_key_allowed_for`): a custom base_url never receives the server's key.
        from .security import validate_llm_base_url

        self.base_url = validate_llm_base_url(self.provider, self.base_url)
        return self

    def effective_model(self) -> str:
        return (self.model or DEFAULT_PROVIDER_MODELS.get(self.provider, "default")).strip()

    def model_family(self) -> str:
        return infer_model_family(self.provider, self.effective_model())

    def redacted_summary(self) -> dict[str, str]:
        """Return safe metadata without ever exposing `api_key`."""
        return {
            "provider": self.provider,
            "model": self.effective_model(),
            "model_family": self.model_family(),
            "reasoning_effort": self.reasoning_effort,
            "base_url": self.base_url,
        }


class DecorrelationSummary(BaseModel):
    preset: str = "uniform"
    unique_families_count: int = 1
    unique_models_count: int = 1
    pairwise_diversity_index: float = 0.0
    referee_decorrelated: bool = False
    agent_assignments: dict[str, dict[str, str]] = Field(default_factory=dict)


DEFAULT_AI_DISCLAIMER = (
    "AI can make mistakes. Automated physics derivations, interpretations, citations, and "
    "self-authored verification scripts (even those marked Script Passed) may contain subtle "
    "errors, unstated assumptions, or hallucinations. Independently verify all equations, "
    "physical limits, and code before relying on or citing these results."
)

DEFAULT_SIMULATED_REPORT_NOTICE = (
    "Simulated benchmark results: this session ran with the keyless benchmark simulator "
    "replaying a pre-seeded demonstration scenario rather than live LLM reasoning. Although "
    "prover scripts execute in the sandbox, the proposals, critiques, and report prose are "
    "simulated."
)


class DualFormatReport(BaseModel):
    title: str
    winning_proposal_id: str
    contributors: list[str]
    generations_completed: int
    total_llm_calls_used: int
    ste100_plain_english_markdown: str
    technical_paper_markdown: str
    final_verification: VerificationArtifact
    # Which derivation the appendix actually verified, and a visible warning when it is NOT the winner's.
    final_verification_subject: str = ""
    final_verification_caveat: str = ""
    convergence_status: ConvergenceStatus = "NOT_CONVERGED"
    is_incomplete: bool = False
    incomplete_notice: str = ""
    is_simulated: bool = False
    simulated_notice: str = ""
    ai_disclaimer: str = DEFAULT_AI_DISCLAIMER
    decorrelation: DecorrelationSummary | None = None
    generated_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )

    def to_combined_markdown(self) -> str:
        if self.final_verification.status == "VERIFIED" and self.final_verification.trust_level == "SPEC_VERIFIED":
            appendix_heading = (
                "### Appendix: Spec-Verified Multi-Prover Verification "
                f"(`{self.final_verification.status}` · `{self.final_verification.trust_level}`)\n"
            )
        elif self.final_verification.status == "VERIFIED":
            appendix_heading = (
                "### Appendix: Automated Script Checks — Script Passed "
                f"(`{self.final_verification.status}` · `{self.final_verification.trust_level}`)\n"
            )
        else:
            appendix_heading = (
                "### Appendix: Final Automated Multi-Prover Verification "
                f"(`{self.final_verification.status}` · `{self.final_verification.trust_level}`)\n"
            )
        appendix_blocks = [appendix_heading]
        if (
            self.final_verification.status == "VERIFIED"
            and self.final_verification.trust_level != "SPEC_VERIFIED"
        ):
            appendix_blocks.append(
                "> **Verification Scope:** Automated self-authored scripts passed, but no "
                "user-written or user-approved Phase 0 Physics Constraint Spec verified this derivation.\n"
            )
        if self.final_verification_caveat:
            appendix_blocks.append(f"> **Caveat:** {self.final_verification_caveat}\n")
        if self.final_verification.verification_warnings:
            warn_list = "; ".join(self.final_verification.verification_warnings)
            appendix_blocks.append(f"> **Verification Warnings:** {warn_list}\n")
        if self.final_verification.script_tests_claim is not None:
            verdict_txt = (
                "Confirmed — script tests the claimed physics"
                if self.final_verification.script_tests_claim
                else "Flagged — script does NOT test the core physical claim"
            )
            rat = (
                f" ({self.final_verification.script_relevance_rationale})"
                if self.final_verification.script_relevance_rationale
                else ""
            )
            appendix_blocks.append(f"> **Referee Script Relevance:** {verdict_txt}{rat}\n")
        if self.final_verification.spec_checks_total > 0:
            rate = (
                self.final_verification.spec_pass_rate
                if self.final_verification.spec_pass_rate is not None
                else (
                    self.final_verification.spec_checks_passed
                    / self.final_verification.spec_checks_total
                )
            )
            appendix_blocks.append(
                f"> **Frozen Physics Constraint Spec:** "
                f"{self.final_verification.spec_checks_passed}/"
                f"{self.final_verification.spec_checks_total} ({rate * 100:.1f}%)\n"
            )
        if self.final_verification.checks:
            for chk in self.final_verification.checks:
                lang = "lean" if chk.prover == "lean4" else "python"
                label = {
                    "sympy": "SymPy Symbolic & Dimensional Check",
                    "cadabra2": "Cadabra2 Tensor & Bianchi/Fierz Contraction Check",
                    "lean4": (
                        "Lean 4 / PhysLean Equational Check (SymPy kernel, not a Lean proof)"
                        if chk.engine_used == "lean4-equational-kernel"
                        else "Lean 4 / PhysLean Formal Theorem Proof"
                    ),
                }.get(chk.prover, chk.prover)
                appendix_blocks.append(
                    f"#### {label} (`{chk.status}` via `{chk.engine_used}`, {chk.duration_ms:.1f} ms)\n\n"
                    f"```{lang}\n{chk.code.strip()}\n```\n\n"
                    f"```text\n{(chk.stdout or chk.stderr or '(no output)').strip()}\n```\n"
                )
        else:
            appendix_blocks.append(
                f"```python\n{self.final_verification.code.strip()}\n```\n\n"
                f"**Execution Output (`{self.final_verification.status}`, "
                f"{self.final_verification.duration_ms:.1f} ms):**\n\n"
                f"```text\n{self.final_verification.stdout.strip() or '(no stdout)'}\n```\n"
            )
        if self.final_verification.adversarial_check is not None:
            adv = self.final_verification.adversarial_check
            appendix_blocks.append(
                f"#### Adversarial Referee Independent Check (`{adv.status}` via `{adv.engine_used}`, "
                f"{adv.duration_ms:.1f} ms)\n\n"
                f"```python\n{adv.code.strip()}\n```\n\n"
                f"```text\n{(adv.stdout or adv.stderr or '(no output)').strip()}\n```\n"
            )

        decorr_line = ""
        if self.decorrelation is not None:
            decorr_line = (
                f"**Multi-Model Decorrelation:** `{self.decorrelation.preset}` · "
                f"`{self.decorrelation.unique_families_count}` model families · "
                f"Referee Family-Independent: `{self.decorrelation.referee_decorrelated}` · "
                f"Diversity Index: `{self.decorrelation.pairwise_diversity_index:.2f}`  \n"
            )

        notice_blocks: list[str] = []
        if self.is_incomplete:
            inc_text = (
                self.incomplete_notice
                or "This run aborted before completion; only partial completed work is included."
            ).strip()
            notice_blocks.append(f"> **INCOMPLETE REPORT:** {inc_text}\n\n")
        if self.convergence_status == "UNCONFIRMED_CONSENSUS":
            notice_blocks.append(
                "> **Convergence Status:** Unconfirmed — the winning derivation's scripts passed "
                "self-checks, but no user-written or user-approved Phase 0 Physics Constraint Spec "
                "confirmed convergence.\n\n"
            )
        if self.is_simulated or self.simulated_notice:
            sim_text = (self.simulated_notice or DEFAULT_SIMULATED_REPORT_NOTICE).strip()
            notice_blocks.append(f"> **Warning — Simulated Results:** {sim_text}\n\n")
        disclaimer_text = (self.ai_disclaimer or DEFAULT_AI_DISCLAIMER).strip()
        notice_blocks.append(f"> **Warning — AI Can Make Mistakes:** {disclaimer_text}\n\n")

        heading_title = (
            f"[INCOMPLETE] {self.title}"
            if self.is_incomplete and not self.title.startswith("[INCOMPLETE]")
            else self.title
        )
        return (
            f"# {heading_title}\n\n"
            f"**Contributors:** {', '.join(self.contributors)}  \n"
            f"{decorr_line}"
            f"**Evolutionary Generations:** {self.generations_completed} | "
            f"**Total Budgeted LLM Calls Used:** {self.total_llm_calls_used} | "
            f"**Final Verification Suite:** `{self.final_verification.display_status}`\n\n"
            + "".join(notice_blocks)
            + f"---\n\n"
            f"## Part I — Plain Simplified Technical English Report (ASD-STE100)\n\n"
            f"{self.ste100_plain_english_markdown.strip()}\n\n"
            f"---\n\n"
            f"## Part II — Technical Physics Paper (Mathematical Framework & Derivations)\n\n"
            f"{self.technical_paper_markdown.strip()}\n\n"
            + "\n".join(appendix_blocks)
        )


class MCTSNodeCheckpoint(BaseModel):
    node_id: str
    session_id: str
    parent_node_id: str | None = None
    children_ids: list[str] = Field(default_factory=list)
    branch_label: str
    proposal_id: str | None = None
    author_id: str | None = None
    author_name: str = ""
    depth: int = 0
    visits: int = 0
    total_value: float = 0.0
    mean_value: float = 0.0
    intrinsic_value: float | None = None
    prior_score: float = 0.5
    uct_score: float = 0.0
    verification_status: VerificationStatus = "PENDING"
    pruned: bool = False
    is_manual_fork: bool = False
    fork_directive: str = ""
    blackboard_snapshot: dict[str, Any] = Field(default_factory=dict)
    proposal_snapshot: dict[str, Any] | None = None
    created_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


class CreateSessionRequest(BaseModel):
    problem: str = Field(min_length=1, max_length=4000)
    scenario_key: str = Field(default="qcd_k_string", max_length=64)
    project_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    budget_per_agent: int = Field(default=25, ge=4, le=250)
    max_generations: int = Field(default=3, ge=1, le=10)
    search_mode: SearchMode = "mcts"
    mcts_rollouts: int = Field(default=4, ge=1, le=30)
    beam_width: int = Field(default=2, ge=1, le=6)
    max_scratchpad_turns: int = Field(default=3, ge=0, le=6)
    budget_policy: BudgetPolicy = "equal"
    enable_phase0_spec: bool = False
    constraint_spec: dict[str, Any] | None = None
    enable_triangulation: bool = False
    derivation_mode: DerivationMode = "monolithic"
    skip_ste100: bool = False
    exploration_c: float = Field(default=1.14, ge=0.1, le=5.0)
    auto_run: bool = True
    max_usd_budget: float | None = Field(default=None, gt=0.0, le=1000.0)
    llm_config: LLMConfig = Field(default_factory=LLMConfig)
    decorrelation_preset: DecorrelationPresetName = "uniform"
    agent_llm_overrides: dict[str, LLMConfig] = Field(default_factory=dict)


class ForkBranchRequest(BaseModel):
    parent_node_id: str = Field(max_length=64)
    branch_directive: str = Field(default="", max_length=1000)
    author_id: str | None = Field(default=None, max_length=32)


class MCTSRolloutRequest(BaseModel):
    rollouts: int = Field(default=1, ge=1, le=15)


class ChairDirectiveRequest(BaseModel):
    directive: str = Field(min_length=1, max_length=2000)


class TestLLMConnectionRequest(BaseModel):
    llm_config: LLMConfig = Field(default_factory=LLMConfig)
    decorrelation_preset: DecorrelationPresetName = "uniform"
    agent_llm_overrides: dict[str, LLMConfig] = Field(default_factory=dict)
    test_team: bool = False


class WorldEvent(BaseModel):
    seq: int
    event_type: str
    timestamp: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )
    phase: PhaseId
    generation: int
    payload: dict[str, Any]


# Hard caps that keep a blackboard prompt bounded no matter how many proposals/critiques accumulate
# (a session can make 150-1,500 LLM calls and MCTS rollouts keep adding proposals).
BLACKBOARD_MAX_PROPOSALS = 5
BLACKBOARD_MAX_STEPS = 6
BLACKBOARD_MAX_OBJECTIONS = 8
BLACKBOARD_MAX_DIRECTIVES = 5
BLACKBOARD_FIELD_CHARS = 240
BLACKBOARD_CHAR_BUDGET = 9000  # serialized JSON size; trimmed further when exceeded


def _clip(text: str, limit: int = BLACKBOARD_FIELD_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _proposal_rank(p: Proposal) -> tuple[int, float, int]:
    """Best-first ordering: verified before warned before pending/unavailable, then rubric score, then recency."""
    status_rank = {"VERIFIED": 3, "WARNING": 2, "PENDING": 1, "UNAVAILABLE": 1, "FAILED": 0}.get(p.verification.status, 0)
    return (status_rank, p.average_score, p.generation)


def _blackboard_size(board: dict[str, Any]) -> int:
    """Serialized size excluding the problem statement (which is never truncated)."""
    return len(json.dumps(board, ensure_ascii=False, default=str)) - len(str(board.get("problem", "")))


def compress_blackboard(
    problem: str,
    generation: int,
    directives: list[str],
    papers: list[ArxivPaper],
    proposals: list[Proposal],
    critiques: list[StepCritique],
    audit_flags: list[str] | None = None,
    char_budget: int = BLACKBOARD_CHAR_BUDGET,
) -> dict[str, Any]:
    """Compress active Derivation Graph state into a bounded prompt context.

    At most `BLACKBOARD_MAX_PROPOSALS` best-ranked non-pruned proposals (each with at most
    `BLACKBOARD_MAX_STEPS` steps), `BLACKBOARD_MAX_OBJECTIONS` open objections and
    `BLACKBOARD_MAX_DIRECTIVES` directives are kept, every free-text field is clipped, and the
    result is trimmed further until its JSON size (excluding the never-truncated problem statement)
    is within `char_budget`.
    """
    active_proposals = [p for p in proposals if not p.pruned]
    top_ids = {
        id(p)
        for p in sorted(active_proposals, key=_proposal_rank, reverse=True)[:BLACKBOARD_MAX_PROPOSALS]
    }
    kept_proposals = [p for p in active_proposals if id(p) in top_ids]  # keep original order
    unresolved_critiques = [c for c in critiques if not c.resolved]
    resolved_count = sum(1 for c in critiques if c.resolved)

    board: dict[str, Any] = {
        "problem": problem,
        "current_generation": generation,
        "chair_directives": [_clip(d, 400) for d in directives[-BLACKBOARD_MAX_DIRECTIVES:]],
        "pinned_arxiv_constraints": [
            {
                "arxiv_id": p.arxiv_id,
                "title": _clip(p.title),
                "constraint": _clip(p.constraint_text),
            }
            for p in sorted(papers, key=lambda item: not item.user_added)[:6]
        ],
        "active_proposals": [
            {
                "proposal_id": p.proposal_id,
                "title": _clip(p.title),
                "author": p.author_name,
                "generation": p.generation,
                "regime": _clip(p.physical_regime),
                "ansatz_latex": _clip(p.core_ansatz_latex),
                "steps": [
                    _clip(f"Step {s.step_number}: {s.statement} [{s.latex}]")
                    for s in p.steps[:BLACKBOARD_MAX_STEPS]
                ],
                "sympy_status": p.verification.status,
                "prover_checks": {
                    chk.prover: chk.status for chk in p.verification.checks
                },
                "sympy_diagnostic": (
                    p.verification.stderr[:220]
                    if p.verification.status in ("FAILED", "UNAVAILABLE")
                    else p.verification.stdout[:220]
                ),
                "prediction": _clip(p.falsifiable_prediction),
            }
            for p in kept_proposals
        ],
        "open_unresolved_objections": [
            {
                "target": f"{c.target_proposal_id}#Step{c.target_step_number}",
                "reviewer": c.reviewer_name,
                "severity": c.severity,
                "objection": _clip(c.objection),
            }
            for c in unresolved_critiques[-BLACKBOARD_MAX_OBJECTIONS:]
        ],
        "referee_audit_flags": [_clip(f) for f in (audit_flags or [])[-6:]],
        "historical_resolved_objections_count": resolved_count,
        "omitted_active_proposals": len(active_proposals) - len(kept_proposals),
    }

    rank_by_pid = {p.proposal_id: _proposal_rank(p) for p in kept_proposals}
    # Progressive trimming until within budget: steps, then lowest-ranked proposals, objections, directives, papers.
    for max_steps in (3, 1, 0):
        if _blackboard_size(board) <= char_budget:
            return board
        for entry in board["active_proposals"]:
            entry["steps"] = entry["steps"][:max_steps]
    while _blackboard_size(board) > char_budget and len(board["active_proposals"]) > 1:
        worst_idx = min(
            range(len(board["active_proposals"])),
            key=lambda i: rank_by_pid.get(board["active_proposals"][i]["proposal_id"], (0, 0.0, 0)),
        )
        board["active_proposals"].pop(worst_idx)
        board["omitted_active_proposals"] += 1
    while _blackboard_size(board) > char_budget and board["open_unresolved_objections"]:
        board["open_unresolved_objections"].pop(0)
    while _blackboard_size(board) > char_budget and board["referee_audit_flags"]:
        board["referee_audit_flags"].pop(0)
    while _blackboard_size(board) > char_budget and len(board["chair_directives"]) > 1:
        board["chair_directives"].pop(0)
    while _blackboard_size(board) > char_budget and board["pinned_arxiv_constraints"]:
        board["pinned_arxiv_constraints"].pop()
    return board
