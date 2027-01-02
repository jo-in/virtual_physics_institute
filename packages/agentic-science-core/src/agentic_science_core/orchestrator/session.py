"""DeliberationSession state machine, persistence batching, and SSE subscription hub."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import threading
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from agentic_science_sandbox.scratchpad import (
    ScratchpadStepResult,
    format_scratchpad_transcript,
    is_compute_action,
    run_compute_step_async,
)

from ..budget import BudgetGuard, BudgetRecord, compute_budget_allocation
from ..contracts import DomainPlugin, SafetyDecision, SafetyVerdict
from ..env import get_env
from ..llm_provider import (
    LEMMA_PROOF_BLOCK_FIELDS,
    PROPOSAL_BLOCK_FIELDS,
    BudgetedLLMClient,
    LLMCallResult,
)
from ..logging_config import bind_session_id
from ..mcts import MCTSDerivationTree, compute_proposal_reward
from ..payloads import (
    PROPOSAL_JSON_SCHEMA,
    PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA,
    ProposalPayload,
    coerce_payload,
    coerce_steps,
)
from ..persistence import PersistenceStore, Row
from ..registry import load_domain_plugin
from ..safety import SafetyAuditRecord, SafetyGateBlockedError
from ..schemas import (
    DEFAULT_AI_DISCLAIMER,
    DEFAULT_ROSTER,
    DEFAULT_SIMULATED_REPORT_NOTICE,
    AgentProfile,
    AgentRuntimeState,
    ArxivPaper,
    BudgetPolicy,
    ConvergenceStatus,
    DecorrelationPresetName,
    DerivationMode,
    DerivationStep,
    DualFormatReport,
    LLMConfig,
    MCTSNodeCheckpoint,
    PhaseId,
    Proposal,
    ResearcherRole,
    RubricVote,
    SearchMode,
    StepCritique,
    TriangulationSummary,
    VerificationArtifact,
    WorldEvent,
    ZoneId,
    compress_blackboard,
)
from ..security import server_key_allowed_for
from .mcts_runner import (
    checkpoint_fallback_template,
    execute_single_mcts_rollout,
    fork_from_checkpoint,
    run_automated_mcts_search_batch,
)
from .phases import (
    plan_debate_pairs,
    run_next_generation_evolution,
    run_phase0_spec_formalization,
    run_phase1_grounding_and_brainstorm,
    run_phase2_formalize_and_verify,
    run_phase3_adversarial_debate,
    run_phase4_referee_gate_and_vote,
    run_phase5_synthesize_and_publish,
)
from .report_fallback import build_custom_paper_fallback, build_custom_ste100_fallback
from .roles import role_candidates
from .search_runners import run_beam_search_batch, run_sequential_halving_batch

logger = logging.getLogger("agentic_science_core.orchestrator")


async def _default_run_verification_suite_async(*_args: Any, **_kwargs: Any) -> VerificationArtifact:
    raise RuntimeError("No default verification runner configured.")


run_verification_suite_async: Callable[..., Awaitable[VerificationArtifact]] | None = (
    _default_run_verification_suite_async
)
_DEFAULT_RUN_VERIFICATION_SUITE_ASYNC = run_verification_suite_async


class SandboxUnavailableError(RuntimeError):
    """Raised when the verification sandbox is unavailable for consecutive checks."""


class PhaseExecutionError(RuntimeError):
    """Raised when a deliberation phase fails cleanly and can be surfaced to the user."""

DEFAULT_SSE_QUEUE_MAXSIZE = 256
DEFAULT_MAX_SSE_PER_SESSION = 20


class TooManySubscribersError(RuntimeError):
    """Raised when a session exceeds VPI_MAX_SSE_PER_SESSION concurrent SSE subscribers."""


def get_max_sse_per_session() -> int:
    """Return configured max SSE subscribers per session."""
    raw = get_env("MAX_SSE_PER_SESSION", "")
    if not raw.strip():
        return DEFAULT_MAX_SSE_PER_SESSION
    try:
        return max(1, int(raw.strip()))
    except ValueError:
        return DEFAULT_MAX_SSE_PER_SESSION


class DeliberationSession:
    """Manages state, spatial events, equal budgets, MCTS checkpoints, and persistence for one physics problem."""

    def __init__(
        self,
        problem: str,
        scenario_key: str = "qcd_k_string",
        budget_per_agent: int = 25,
        max_generations: int = 2,
        search_mode: SearchMode = "mcts",
        mcts_rollouts: int = 4,
        beam_width: int = 2,
        exploration_c: float = 1.14,
        llm_config: LLMConfig | None = None,
        decorrelation_preset: DecorrelationPresetName = "uniform",
        agent_llm_overrides: dict[str, LLMConfig] | None = None,
        pace_seconds: float = 0.18,
        max_repair_retries: int = 2,
        max_scratchpad_turns: int = 3,
        budget_policy: BudgetPolicy = "equal",
        enable_phase0_spec: bool = False,
        constraint_spec: Any | None = None,
        enable_triangulation: bool = False,
        derivation_mode: DerivationMode = "monolithic",
        skip_ste100: bool = False,
        store: PersistenceStore | None = None,
        session_id: str | None = None,
        persist_initial: bool = True,
        max_usd_budget: float | None = None,
        owner_id: str = "local",
        project_id: str = "",
        requires_client_api_key: bool | None = None,
        roster: list[AgentProfile] | None = None,
        event_publisher: Callable[[str, WorldEvent], None] | None = None,
        arxiv_fetcher: Callable[[str, int], Awaitable[list[ArxivPaper]]] | None = None,
        paper_extractions: list[Any] | None = None,
        verification_timeout_seconds: float | None = None,
        domain_plugin: DomainPlugin | None = None,
    ) -> None:
        self.plugin: DomainPlugin = domain_plugin or load_domain_plugin()
        self.session_id = session_id or uuid.uuid4().hex[:10]
        self.verification_timeout_seconds: float | None = verification_timeout_seconds
        self.owner_id = owner_id
        self.project_id = project_id
        self.problem = problem
        self.scenario_key = scenario_key
        self.max_generations = max_generations
        self.search_mode: SearchMode = search_mode
        self.mcts_rollouts = mcts_rollouts
        self.mcts_rollouts_completed = 0
        self.beam_width = max(1, min(6, beam_width))
        self._search_batch_completed: bool = False
        self.exploration_c = exploration_c
        self.pace_seconds = pace_seconds
        self.max_repair_retries = max(0, max_repair_retries)
        self.max_scratchpad_turns = max(0, min(6, max_scratchpad_turns))
        self.budget_policy: BudgetPolicy = budget_policy
        self.enable_phase0_spec = enable_phase0_spec
        self.constraint_spec: Any | None = (
            constraint_spec.model_copy(deep=True) if constraint_spec is not None else None
        )
        if self.constraint_spec is not None:
            self.constraint_spec.frozen = True
        self.enable_triangulation = enable_triangulation
        self.derivation_mode: DerivationMode = derivation_mode
        self.triangulation_summary: TriangulationSummary | None = None
        self.lemma_graph: Any | None = None
        self.skip_ste100 = skip_ste100
        self.llm_config = llm_config or LLMConfig()
        self.decorrelation_preset: DecorrelationPresetName = decorrelation_preset
        client_supplied_key = bool(self.llm_config.api_key) or any(
            bool(c.api_key) for c in (agent_llm_overrides or {}).values()
        )
        self._requires_client_api_key = (
            client_supplied_key if requires_client_api_key is None else requires_client_api_key
        )
        self.store = store
        self._event_publisher = event_publisher
        self._arxiv_fetcher = arxiv_fetcher
        self._suppress_persistence = False
        self._created_at: str | None = None

        self.phase: PhaseId = PhaseId.IDLE
        self.generation: int = 1
        self.converged: bool = False
        self.convergence_status: ConvergenceStatus = "NOT_CONVERGED"

        active_roster = roster or (
            self.store.list_researchers(include_inactive=False)
            if self.store
            else self.plugin.default_roster()
        )
        if not active_roster:
            active_roster = self.plugin.default_roster() or DEFAULT_ROSTER

        role_map = {prof.agent_id: prof.role for prof in active_roster}
        per_agent_caps = compute_budget_allocation(
            role_map,
            budget_per_agent,
            policy=self.budget_policy,
        )

        self.agents: dict[str, AgentRuntimeState] = {
            prof.agent_id: AgentRuntimeState(
                profile=prof,
                current_zone=prof.home_zone,
                max_calls=per_agent_caps.get(prof.agent_id, budget_per_agent),
            )
            for prof in active_roster
        }

        self.events: list[WorldEvent] = []
        self._subscribers: list[asyncio.Queue[WorldEvent | None]] = []
        self._lock = asyncio.Lock()
        self._persist_lock = asyncio.Lock()
        self._sync_persist_lock = threading.Lock()
        self._db_write_lock = threading.Lock()
        self._persist_epoch: int = 0
        self._committed_persist_epoch: int = 0
        self._committed_node_epochs: dict[str, int] = {}
        self._committed_ledger_epochs: dict[int, int] = {}
        self._pending_event_rows: list[Row] = []
        self._pending_ledger_rows: list[Any] = []
        self._pending_node_rows: list[Any] = []

        self.budget = BudgetGuard(
            agent_ids=list(self.agents.keys()),
            max_calls_per_agent=budget_per_agent,
            closing_reserve=1,
            on_consume=self._on_budget_consumed,
            max_usd_budget=max_usd_budget,
            per_agent_max_calls=per_agent_caps,
        )
        self.llm = BudgetedLLMClient(
            config=self.llm_config,
            budget_guard=self.budget,
            decorrelation_preset=decorrelation_preset,
            agent_overrides=agent_llm_overrides,
            agent_ids=list(self.agents.keys()),
            agent_roles={aid: ag.profile.role for aid, ag in self.agents.items()},
        )
        self.llm.on_fallback = self._on_llm_fallback
        self.llm.on_success = self._on_llm_success
        self.llm.on_usage_updated = self._on_budget_usage_updated
        for aid, ag_state in self.agents.items():
            acfg = self.llm.config_for_agent(aid)
            ag_state.assigned_provider = acfg.provider
            ag_state.assigned_model = acfg.effective_model()
            ag_state.model_family = acfg.model_family()

        reward_scorer = getattr(self.plugin, "score_proposal_reward", compute_proposal_reward)
        self.mcts = MCTSDerivationTree(
            session_id=self.session_id,
            exploration_c=exploration_c,
            reward_scorer=reward_scorer,
        )

        self.directives: list[str] = []
        self.papers: list[ArxivPaper] = []
        self.arxiv_fetch_error: str | None = None
        self._literature_grounded: bool = False
        self.paper_extractions: list[Any] = list(paper_extractions or [])
        self.proposals: list[Proposal] = []
        self.critiques: list[StepCritique] = []
        self.audit_flags: list[str] = []
        self.votes: list[RubricVote] = []
        self.winning_proposal_id: str | None = None
        self.failure_reason: str | None = None
        self.safety_blocked: bool = False
        self.safety_block_rule_id: str = ""
        self.safety_block_reason: str = ""
        self._intake_safety_checked: bool = False
        self.safety_audit_log: list[SafetyAuditRecord] = []
        self._last_failed_phase: PhaseId | None = None
        self.active_node_id: str = "root"
        self.report: DualFormatReport | None = None
        self._backpropagated_proposals: set[str] = set()
        self._consecutive_sandbox_unavailable_count: int = 0
        self.live_llm_failures: list[dict[str, Any]] = []
        self._consecutive_live_llm_failures: int = 0
        self._consecutive_fatal_live_failures: int = 0

        all_live = all(self.llm.is_live_for_agent(aid) for aid in self.agents)
        is_preset_fn = getattr(self.plugin, "is_preset_scenario", None)
        self.is_preset_scenario: bool = (not all_live) and (
            bool(is_preset_fn(self.scenario_key))
            if callable(is_preset_fn)
            else self.scenario_key in self.plugin.preset_scenarios()
        )
        self.benchmark_only_notice: str = ""
        get_scaffold_fn = getattr(self.plugin, "get_custom_scaffold", None)
        get_blueprint_fn = getattr(self.plugin, "get_blueprint", None)
        if all_live:
            self._blueprint = (
                get_scaffold_fn(self.problem)
                if callable(get_scaffold_fn)
                else self._generic_problem_scaffold()
            )
        elif self.is_preset_scenario and callable(get_blueprint_fn):
            self._blueprint = get_blueprint_fn(self.scenario_key, self.problem)
        elif callable(get_blueprint_fn):
            self._blueprint = get_blueprint_fn(self.scenario_key, self.problem)
            if not self.llm.is_live_provider:
                self.benchmark_only_notice = (
                    f"Benchmark-only demonstration: scenario_key '{self.scenario_key}' is a custom problem "
                    "with no live LLM configured, so this run replays a reference preset blueprint rather "
                    "than solving the custom prompt."
                )
        else:
            self._blueprint = self._generic_problem_scaffold()

        if persist_initial:
            self.mcts.ensure_root(self.problem, self._blackboard_dict())
            self._flush_persistence_sync()

    def _generic_problem_scaffold(self) -> dict[str, Any]:
        """Minimal domain-agnostic scaffold used when a DomainPlugin omits physics blueprints."""
        author_ids = [aid for aid, ag in self.agents.items() if ag.profile.role != "referee"]
        if not author_ids:
            author_ids = list(self.agents.keys()) or ["proposer_1"]
        first_aid = author_ids[0]
        first_name = self.agents[first_aid].profile.name if first_aid in self.agents else "Lead Researcher"
        title = self.problem.strip()[:120] or "Domain Research Problem"
        base_prop = {
            "proposal_id": "P1",
            "author_id": first_aid,
            "author_name": first_name,
            "is_wildcard_scholar": False,
            "title": f"Candidate Solution: {title[:64]}",
            "physical_regime": self.plugin.manifest.display_name,
            "assumptions": ["Standard domain conventions apply."],
            "core_ansatz_latex": "f(x) = x",
            "steps": [{"step_number": 1, "statement": f"Analyze {title}", "latex": "f(x) = x"}],
            "limiting_cases": ["Baseline limit satisfied."],
            "falsifiable_prediction": "Directly testable against domain benchmark.",
            "sympy_code": "RESULT_EXPR = 1\nassert RESULT_EXPR == 1\n",
            "cadabra_code": "",
            "lean4_code": "",
        }
        return {
            "arxiv_query": title[:80],
            "fallback_papers": [],
            "proposals_gen1": [base_prop],
            "gen2_refined_proposal": {**base_prop, "proposal_id": "P2", "title": f"Refined Solution: {title[:60]}"},
            "critiques": [],
            "rebuttal": {"response": "Addressed reviewer points.", "resolution_note": "Resolved."},
            "audit_flags": [],
            "votes": [],
            "report_title": f"Technical Report: {title[:80]}",
            "ste100_report": "",
            "technical_paper": "",
        }

    @classmethod
    def restore_from_store(
        cls,
        session_id: str,
        store: PersistenceStore,
        pace_seconds: float = 0.12,
        event_publisher: Callable[[str, WorldEvent], None] | None = None,
        domain_plugin: DomainPlugin | None = None,
    ) -> DeliberationSession | None:
        """Rehydrate a complete session, event log, equal budget ledger, and MCTS tree across server restarts."""
        rec = store.load_session_record(session_id)
        if rec is None:
            return None

        cfg_blob = rec["config"]
        default_llm = LLMConfig(**cfg_blob.get("default_llm", {}))
        overrides = {
            aid: LLMConfig(**ocfg)
            for aid, ocfg in cfg_blob.get("agent_overrides", {}).items()
        }

        st = rec["state"]
        resolved_plugin = domain_plugin or load_domain_plugin()
        plugin_default_roster = list(resolved_plugin.default_roster()) or DEFAULT_ROSTER
        saved_agents = st.get("agents", [])
        restored_roster: list[AgentProfile] = []
        for saved_ag in saved_agents:
            prof_data = dict(saved_ag["profile"])
            aid = prof_data["agent_id"]
            if "role" not in prof_data:
                # Sessions persisted before roles existed: inherit the default role.
                prof_data["role"] = next(
                    (p.role for p in plugin_default_roster if p.agent_id == aid), "proposer"
                )
            restored_roster.append(AgentProfile(**prof_data))

        deser_spec = getattr(resolved_plugin, "deserialize_constraint_spec", None)
        restored_spec = (
            deser_spec(st["constraint_spec"])
            if st.get("constraint_spec") and callable(deser_spec)
            else None
        )
        session = cls(
            problem=rec["problem"],
            scenario_key=rec["scenario_key"],
            budget_per_agent=rec["budget_per_agent"],
            max_generations=rec["max_generations"],
            search_mode=rec["search_mode"],
            mcts_rollouts=rec["mcts_rollouts"],
            beam_width=int(cfg_blob.get("beam_width", 2)),
            exploration_c=rec["exploration_c"],
            llm_config=default_llm,
            decorrelation_preset=rec["decorrelation_preset"],
            agent_llm_overrides=overrides,
            roster=restored_roster or None,
            pace_seconds=pace_seconds,
            max_repair_retries=int(cfg_blob.get("max_repair_retries", 2)),
            max_scratchpad_turns=int(cfg_blob.get("max_scratchpad_turns", 3)),
            budget_policy=cfg_blob.get("budget_policy", "equal"),
            enable_phase0_spec=bool(cfg_blob.get("enable_phase0_spec", False)),
            constraint_spec=restored_spec,
            enable_triangulation=bool(cfg_blob.get("enable_triangulation", False)),
            derivation_mode=cfg_blob.get("derivation_mode", "monolithic"),
            skip_ste100=bool(cfg_blob.get("skip_ste100", False)),
            store=store,
            session_id=rec["session_id"],
            persist_initial=False,
            max_usd_budget=cfg_blob.get("max_usd_budget"),
            owner_id=str(rec.get("owner_id") or "local"),
            project_id=str(rec.get("project_id") or ""),
            requires_client_api_key=bool(cfg_blob.get("requires_client_api_key", False)),
            event_publisher=event_publisher,
            domain_plugin=resolved_plugin,
        )
        session._suppress_persistence = True
        session._created_at = rec["created_at"]
        session.phase = PhaseId(rec["phase"])
        session.generation = rec["generation"]
        session.converged = bool(st.get("converged", False))
        raw_conv_status = st.get("convergence_status")
        if raw_conv_status in ("CONVERGED_SPEC_VERIFIED", "UNCONFIRMED_CONSENSUS", "NOT_CONVERGED"):
            session.convergence_status = raw_conv_status
        else:
            session.convergence_status = (
                "CONVERGED_SPEC_VERIFIED" if session.converged else "NOT_CONVERGED"
            )
        session.mcts_rollouts_completed = int(st.get("mcts_rollouts_completed", 0))
        session._search_batch_completed = bool(st.get("search_batch_completed", False))
        session.directives = list(st.get("directives", []))
        session.papers = [ArxivPaper(**p) for p in st.get("papers", [])]
        session.arxiv_fetch_error = st.get("arxiv_fetch_error")
        session._literature_grounded = bool(session.papers or session.arxiv_fetch_error)
        if session.project_id:
            session.paper_extractions = store.list_project_reference_extractions(session.project_id)
        session.proposals = [Proposal(**p) for p in st.get("proposals", [])]
        session.critiques = [StepCritique(**c) for c in st.get("critiques", [])]
        session.audit_flags = list(st.get("audit_flags", []))
        if st.get("triangulation_summary"):
            session.triangulation_summary = TriangulationSummary.model_validate(
                st["triangulation_summary"]
            )
        persisted_graph = store.load_lemma_graph(session_id)
        if persisted_graph is not None:
            session.lemma_graph = persisted_graph
        elif st.get("lemma_graph"):
            deser_dag = getattr(session.plugin, "deserialize_evidence_dag", None)
            session.lemma_graph = (
                deser_dag(st["lemma_graph"]) if callable(deser_dag) else st["lemma_graph"]
            )
        session.votes = [RubricVote(**v) for v in st.get("votes", [])]
        session.winning_proposal_id = st.get("winning_proposal_id")
        session.failure_reason = st.get("failure_reason")
        session.safety_blocked = bool(st.get("safety_blocked", False))
        session.safety_block_rule_id = str(st.get("safety_block_rule_id", ""))
        session.safety_block_reason = str(st.get("safety_block_reason", ""))
        session._intake_safety_checked = bool(st.get("intake_safety_checked", False))
        session.live_llm_failures = list(st.get("live_llm_failures", []))
        session.active_node_id = str(st.get("active_node_id", "root"))
        session._backpropagated_proposals = set(st.get("backpropagated_proposals", []))
        if st.get("report"):
            session.report = DualFormatReport(**st["report"])
            if not session.llm.is_live_provider:
                session.report.is_simulated = True
                if not session.report.simulated_notice:
                    session.report.simulated_notice = session.simulated_notice()

        for saved_ag in st.get("agents", []):
            aid = saved_ag["profile"]["agent_id"]
            if "role" not in saved_ag["profile"]:
                # Sessions persisted before roles existed: inherit the current/default role.
                known = session.agents.get(aid)
                saved_ag["profile"]["role"] = (
                    known.profile.role
                    if known is not None
                    else next((p.role for p in plugin_default_roster if p.agent_id == aid), "proposer")
                )
            session.agents[aid] = AgentRuntimeState(**saved_ag)

        ledger_records = store.load_budget_ledger(session_id)
        session.budget.restore_from_ledger(ledger_records)
        for aid, ag in session.agents.items():
            ag.calls_used = session.budget.used(aid)
            ag.max_calls = session.budget.max_calls_for(aid)

        session.events = store.load_events(session_id)
        saved_nodes = store.load_mcts_nodes(session_id)
        if saved_nodes:
            session.mcts.restore_nodes(saved_nodes)
            session.mcts.drain_dirty()
        else:
            session.mcts.ensure_root(session.problem, session._blackboard_dict())

        session._suppress_persistence = False
        return session

    def subscribe(self, *, maxsize: int = DEFAULT_SSE_QUEUE_MAXSIZE) -> asyncio.Queue[WorldEvent | None]:
        if len(self._subscribers) >= get_max_sse_per_session():
            raise TooManySubscribersError(
                "Too many active SSE subscribers for this session; close another tab and retry."
            )
        q: asyncio.Queue[WorldEvent | None] = asyncio.Queue(maxsize=maxsize)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[WorldEvent | None]) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    def has_subscribers(self) -> bool:
        return bool(self._subscribers)

    def add_directive(self, directive: str, *, flush: bool = True) -> None:
        cleaned = directive.strip()
        if not cleaned:
            return
        self.directives.append(cleaned)
        self._emit(
            "chair_directive_added",
            {"directive": cleaned, "directives_count": len(self.directives)},
        )
        if flush:
            self._flush_persistence_sync()

    def add_reference_paper(self, paper: ArxivPaper, *, flush: bool = True) -> None:
        """Pin or update a user-supplied reference paper on the active session."""
        filtered = [
            p
            for p in self.papers
            if p.url != paper.url and (not paper.arxiv_id or p.arxiv_id != paper.arxiv_id)
        ]
        self.papers = [paper, *filtered]
        self._emit("arxiv_loaded", {"papers": [p.model_dump() for p in self.papers]})
        if flush:
            self._flush_persistence_sync()

    def remove_paper(
        self,
        *,
        reference_id: str = "",
        arxiv_id: str = "",
        url: str = "",
        flush: bool = True,
    ) -> bool:
        """Remove a paper matching `reference_id`, `url`, or `arxiv_id` from the session."""
        before = len(self.papers)
        self.papers = [
            p
            for p in self.papers
            if not (
                (reference_id and p.reference_id == reference_id)
                or (url and p.url == url)
                or (arxiv_id and p.arxiv_id == arxiv_id)
            )
        ]
        if len(self.papers) == before:
            return False
        self._emit("arxiv_loaded", {"papers": [p.model_dump() for p in self.papers]})
        if flush:
            self._flush_persistence_sync()
        return True

    def remove_reference_paper(self, reference_id: str, *, flush: bool = True) -> bool:
        """Remove a user-pinned reference paper from the active session."""
        return self.remove_paper(reference_id=reference_id, flush=flush)

    def _blackboard_dict(self) -> dict[str, Any]:
        return compress_blackboard(
            self.problem,
            self.generation,
            self.directives,
            self.papers,
            self.proposals,
            self.critiques,
            audit_flags=self.audit_flags,
        )

    def simulated_notice(self) -> str:
        if not self.llm.is_live_provider:
            if self.benchmark_only_notice:
                return f"Simulated benchmark results: {self.benchmark_only_notice}"
            return DEFAULT_SIMULATED_REPORT_NOTICE
        return ""

    def snapshot(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "domain_id": self.plugin.manifest.domain_id,
            "owner_id": self.owner_id,
            "project_id": self.project_id,
            "problem": self.problem,
            "scenario_key": self.scenario_key,
            "is_preset_scenario": self.is_preset_scenario,
            "is_simulated": not self.llm.is_live_provider,
            "simulated_notice": self.simulated_notice(),
            "benchmark_only_notice": self.benchmark_only_notice,
            "phase": self.phase.value,
            "is_running": bool(
                self._lock.locked()
                and self.phase != PhaseId.COMPLETED
                and not self.failure_reason
                and not self.safety_blocked
            ),
            "generation": self.generation,
            "max_generations": self.max_generations,
            "search_mode": self.search_mode,
            "mcts_rollouts": self.mcts_rollouts,
            "mcts_rollouts_completed": self.mcts_rollouts_completed,
            "beam_width": self.beam_width,
            "max_scratchpad_turns": self.max_scratchpad_turns,
            "budget_policy": self.budget_policy,
            "enable_phase0_spec": self.enable_phase0_spec,
            "constraint_spec": (
                self.constraint_spec.model_dump() if self.constraint_spec is not None else None
            ),
            "enable_triangulation": self.enable_triangulation,
            "derivation_mode": self.derivation_mode,
            "triangulation_summary": (
                self.triangulation_summary.model_dump()
                if self.triangulation_summary is not None
                else None
            ),
            "lemma_graph": (
                self.lemma_graph.model_dump() if self.lemma_graph is not None else None
            ),
            "skip_ste100": self.skip_ste100,
            "active_node_id": self.active_node_id,
            "converged": self.converged,
            "convergence_status": self.convergence_status,
            "budget_per_agent": self.budget.max_calls_per_agent,
            "total_calls_used": self.budget.total_calls_used,
            "total_session_capacity": self.budget.total_session_capacity,
            "budgets": self.budget.snapshot(),
            "cost_summary": self.budget.cost_summary(),
            "decorrelation": self.llm.decorrelation_summary.model_dump(),
            "storage": self.store.describe() if self.store else {"backend": "memory"},
            "agents": [a.model_dump() for a in self.agents.values()],
            "directives": self.directives,
            "papers": [p.model_dump() for p in self.papers],
            "arxiv_fetch_error": self.arxiv_fetch_error,
            "paper_extractions_count": len(self.paper_extractions),
            "proposals": [p.model_dump() for p in self.proposals],
            "critiques": [c.model_dump() for c in self.critiques],
            "audit_flags": self.audit_flags,
            "votes": [v.model_dump() for v in self.votes],
            "winning_proposal_id": self.winning_proposal_id,
            "failure_reason": self.failure_reason,
            "safety_blocked": self.safety_blocked,
            "safety_block_rule_id": self.safety_block_rule_id,
            "safety_block_reason": self.safety_block_reason,
            "live_llm_failures_count": len(self.live_llm_failures),
            "last_event_seq": self.events[-1].seq if self.events else 0,
            "compressed_blackboard": self._blackboard_dict(),
            "mcts_tree": self.mcts.summary_dict(),
            "report": self.report.model_dump() if self.report else None,
        }

    def evaluate_convergence(
        self,
        top_prop: Proposal | None,
        *,
        allow_converge: bool = True,
    ) -> tuple[bool, ConvergenceStatus]:
        """Compute honest convergence status: only SPEC_VERIFIED derivations earn `converged=True`."""
        if not allow_converge or top_prop is None:
            return False, "NOT_CONVERGED"
        v = top_prop.verification
        if v.status != "VERIFIED" or top_prop.average_score < 8.5:
            return False, "NOT_CONVERGED"
        if v.trust_level == "SPEC_VERIFIED":
            return True, "CONVERGED_SPEC_VERIFIED"
        if v.script_tests_claim is False or v.trust_level == "SELF_VERIFIED_WEAK":
            return False, "NOT_CONVERGED"
        return False, "UNCONFIRMED_CONSENSUS"

    def compile_incomplete_report(
        self,
        *,
        reason: str = "",
        failed_phase: str | None = None,
        flush: bool = True,
    ) -> DualFormatReport:
        """Assemble a zero-LLM-cost partial report from preserved work without completing the session."""
        if self.safety_blocked:
            raise SafetyGateBlockedError(
                SafetyDecision(
                    verdict=SafetyVerdict.BLOCK,
                    rule_id=self.safety_block_rule_id or "safety_blocked",
                    reason=self.safety_block_reason or "Session blocked by safety policy gate.",
                ),
                session_id=self.session_id,
                phase=failed_phase or self.phase.value,
            )
        if not self.proposals:
            raise ValueError("No proposals available to compile an incomplete report.")
        winner = self._select_winner()
        final_verif = winner.verification.model_copy(deep=True)
        abort_detail = (reason or self.failure_reason or "deliberation did not complete").strip()
        phase_label = (
            failed_phase
            or (self._last_failed_phase.value if self._last_failed_phase is not None else self.phase.value)
        )
        incomplete_notice = (
            f"Run stopped during phase '{phase_label}' (Generation {self.generation}): "
            f"{abort_detail}. This incomplete report preserves completed proposals, verification "
            "outputs, critiques, and partial ballots. Resume the session to finish deliberation."
        )
        ste_md = self._build_custom_ste100_fallback(winner, final_verif)
        paper_md = self._build_custom_paper_fallback(winner, final_verif)
        if self.votes:
            vote_summary_lines = [
                f"- **{p.proposal_id}** ({p.title}): score `{p.average_score}`, status `{p.verification.display_status}`"
                for p in self.proposals
            ]
            paper_md = (
                f"{paper_md}\n### 6. Preserved Partial Session Summary\n"
                f"Stopped in phase `{phase_label}` (Generation {self.generation}; "
                f"{len(self.proposals)} proposal(s), {len(self.critiques)} critique(s), "
                f"{len(self.votes)} ballot(s) preserved).\n\n"
                + "\n".join(vote_summary_lines)
                + "\n"
            )
        report = DualFormatReport(
            title=winner.title,
            winning_proposal_id=winner.proposal_id,
            contributors=[a.profile.name for a in self.agents.values()],
            generations_completed=self.generation,
            total_llm_calls_used=self.budget.total_calls_used,
            ste100_plain_english_markdown=ste_md,
            technical_paper_markdown=paper_md,
            final_verification=final_verif,
            final_verification_subject=f"proposal:{winner.proposal_id}",
            final_verification_caveat=incomplete_notice,
            convergence_status="NOT_CONVERGED",
            is_incomplete=True,
            incomplete_notice=incomplete_notice,
            is_simulated=not self.llm.is_live_provider,
            simulated_notice=self.simulated_notice(),
            ai_disclaimer=self.plugin.manifest.ai_disclaimer or DEFAULT_AI_DISCLAIMER,
            report_section_headers=dict(self.plugin.manifest.report_section_headers),
            decorrelation=self.llm.decorrelation_summary,
        )
        self.report = report
        self._emit("partial_report_ready", {"report": report.model_dump()})
        if flush:
            self._flush_persistence_sync()
        return report

    def mark_safety_blocked(
        self,
        decision: SafetyDecision,
        *,
        phase: str,
        flush: bool = False,
    ) -> None:
        """Record a fail-closed SafetyPolicyGate block without compiling or exposing partial reports."""
        self.safety_blocked = True
        self.safety_block_rule_id = decision.rule_id
        self.safety_block_reason = decision.reason or "Blocked by domain safety policy gate."
        self.failure_reason = (
            f"Safety policy gate blocked session in phase '{phase}' "
            f"(rule={self.safety_block_rule_id or 'policy'}): {self.safety_block_reason}"
        )
        self.report = None
        self._emit(
            "safety_gate_blocked",
            {
                "phase": phase,
                "verdict": SafetyVerdict.BLOCK.value,
                "rule_id": self.safety_block_rule_id,
                "reason": self.safety_block_reason,
            },
        )
        if flush:
            self._flush_persistence_sync()

    def evaluate_safety_gate(
        self,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        """Evaluate ``self.plugin.safety_gate`` fail-closed and persist every verdict to audit log."""
        try:
            decision = self.plugin.safety_gate.evaluate(
                session_id=self.session_id,
                phase=phase,
                payload=payload,
            )
            if not isinstance(decision, SafetyDecision):
                raise TypeError(
                    f"SafetyPolicyGate returned {type(decision).__name__} instead of SafetyDecision"
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "SafetyPolicyGate raised %s in phase %s; failing closed",
                type(exc).__name__,
                phase,
                extra={"session_id": self.session_id},
                exc_info=True,
            )
            decision = SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="gate_error",
                reason=f"Safety policy gate unavailable ({type(exc).__name__}); failed closed.",
            )

        record = SafetyAuditRecord(
            session_id=self.session_id,
            phase=phase,
            verdict=decision.verdict,
            rule_id=decision.rule_id,
            reason=decision.reason,
        )
        self.safety_audit_log.append(record)
        if self.store is not None and not self._suppress_persistence:
            try:
                self.store.save_safety_audit(record)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "Failed to persist safety audit record",
                    extra={"session_id": self.session_id},
                    exc_info=True,
                )

        if decision.verdict == SafetyVerdict.WARN:
            self._emit(
                "safety_gate_warning",
                {
                    "phase": phase,
                    "verdict": decision.verdict.value,
                    "rule_id": decision.rule_id,
                    "reason": decision.reason,
                },
            )
        elif decision.verdict == SafetyVerdict.BLOCK:
            self.mark_safety_blocked(decision, phase=phase, flush=False)
            raise SafetyGateBlockedError(decision, session_id=self.session_id, phase=phase)
        return decision

    def mark_failed(self, reason: str, *, flush: bool = True) -> None:
        """Record that continuous execution aborted; preserves partial work unless safety-blocked."""
        self.failure_reason = reason
        reported_phase = (self._last_failed_phase or self.phase).value
        if self.safety_blocked:
            self.report = None
        elif self.proposals and (self.report is None or self.report.is_incomplete):
            try:
                self.compile_incomplete_report(
                    reason=reason, failed_phase=reported_phase, flush=False
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not auto-compile incomplete report on failure: %s", exc)
        self._emit("session_failed", {"reason": reason, "failed_in_phase": reported_phase})
        if flush:
            self._flush_persistence_sync()

    def mark_cancelled(
        self, reason: str = "Cancelled by Seminar Chair", *, flush: bool = True
    ) -> None:
        """Record an explicit Seminar Chair cancellation and notify SSE subscribers."""
        self.failure_reason = reason
        self._emit(
            "session_cancelled",
            {"reason": reason, "cancelled_in_phase": self.phase.value},
        )
        if flush:
            self._flush_persistence_sync()

    async def run_all(self) -> None:
        """Continuously advance phases & MCTS rollouts until COMPLETED."""
        self.failure_reason = None
        while self.phase != PhaseId.COMPLETED:
            await self.advance_one_phase()
            if self.pace_seconds > 0:
                await asyncio.sleep(self.pace_seconds)

    async def advance_one_phase(self) -> PhaseId:
        """Deterministically execute the next state-machine transition."""
        with bind_session_id(self.session_id):
            async with self._lock:
                if self.safety_blocked:
                    raise SafetyGateBlockedError(
                        SafetyDecision(
                            verdict=SafetyVerdict.BLOCK,
                            rule_id=self.safety_block_rule_id or "safety_blocked",
                            reason=self.safety_block_reason
                            or "Session blocked by safety policy gate.",
                        ),
                        session_id=self.session_id,
                        phase=self.phase.value,
                    )
                if self.phase == PhaseId.COMPLETED:
                    return self.phase

                pre_phase = self.phase
                pre_gen = self.generation
                try:
                    if self.phase == PhaseId.IDLE:
                        if self._should_run_phase0_spec():
                            await self._run_phase0_spec_formalization()
                        else:
                            await self._run_phase1_grounding_and_brainstorm()
                    elif self.phase == PhaseId.SPEC_FORMALIZATION:
                        await self._run_phase1_grounding_and_brainstorm()
                    elif self.phase == PhaseId.GROUNDING_BRAINSTORM:
                        await self._run_phase2_formalize_and_verify()
                    elif self.phase == PhaseId.FORMALIZE_VERIFY:
                        await self._run_phase3_adversarial_debate()
                    elif self.phase == PhaseId.ADVERSARIAL_DEBATE:
                        await self._run_phase4_referee_gate_and_vote()
                    elif self.phase == PhaseId.REFEREE_GATE_VOTE:
                        if self.search_mode == "mcts" and self._needs_mcts_search_batch():
                            await self._run_automated_mcts_search_batch()
                        elif self.search_mode == "beam_search" and self._can_run_beam_search():
                            await run_beam_search_batch(self)
                        elif (
                            self.search_mode == "sequential_halving"
                            and self._can_run_sequential_halving()
                        ):
                            await run_sequential_halving_batch(self)
                        elif self._should_continue_to_next_generation():
                            self.generation += 1
                            await self._run_next_generation_evolution()
                        else:
                            await self._run_phase5_synthesize_and_publish()
                    elif self.phase == PhaseId.SYNTHESIZE_PUBLISH:
                        if self.report is None or self.report.is_incomplete:
                            await self._run_phase5_synthesize_and_publish()
                        else:
                            self._set_phase(PhaseId.COMPLETED)
                            self._emit(
                                "session_completed",
                                {
                                    "winning_proposal_id": self.winning_proposal_id,
                                    "generations_completed": self.generation,
                                    "total_calls_used": self.budget.total_calls_used,
                                },
                            )
                    self._last_failed_phase = None
                    self.failure_reason = None
                    return self.phase
                except BaseException:
                    failed_phase = self.phase
                    self._last_failed_phase = failed_phase
                    self.phase = pre_phase
                    self.generation = pre_gen
                    if failed_phase != pre_phase:
                        self._emit(
                            "phase_changed",
                            {
                                "phase": self.phase.value,
                                "generation": self.generation,
                                "rolled_back_from": failed_phase.value,
                            },
                        )
                    raise
                finally:
                    await self._flush_persistence()

    # -------------------------------------------------------------------------
    # Delegated MCTS & Phase Entrypoints
    # -------------------------------------------------------------------------

    def role_agent(
        self,
        role: ResearcherRole,
        *,
        spendable: bool = False,
        allow_reserve: bool = False,
    ) -> str | None:
        """Resolve the active researcher filling `role` (with domain fallbacks), or None if nobody can."""
        for aid in role_candidates(
            (a.profile for a in self.agents.values()),
            role,
            fallbacks=self.plugin.role_fallbacks(),
        ):
            if not spendable or self.budget.can_spend(aid, allow_reserve=allow_reserve):
                return aid
        return None

    def expander_ids(self) -> list[str]:
        """Researchers eligible to author MCTS branches (everyone except referees)."""
        ids = [aid for aid, ag in self.agents.items() if ag.profile.role != "referee"]
        return ids or list(self.agents.keys())

    def _can_run_more_mcts_rollouts(self) -> bool:
        if self.converged or self.mcts_rollouts_completed >= self.mcts_rollouts:
            return False
        return any(self.budget.can_spend(aid, allow_reserve=False) for aid in self.expander_ids())

    def _needs_mcts_search_batch(self) -> bool:
        if self.converged or self._search_batch_completed:
            return False
        return self._can_run_more_mcts_rollouts() or self.mcts_rollouts_completed > 0

    def _can_run_beam_search(self) -> bool:
        return not self.converged and not self._search_batch_completed

    def _can_run_sequential_halving(self) -> bool:
        return not self.converged and not self._search_batch_completed

    async def run_extra_mcts_rollouts(self, count: int = 1) -> list[MCTSNodeCheckpoint]:
        """Execute `count` UCT MCTS rollouts on demand (respecting global per-agent quota B)."""
        created_nodes: list[MCTSNodeCheckpoint] = []
        with bind_session_id(self.session_id):
            async with self._lock:
                if self.safety_blocked:
                    raise SafetyGateBlockedError(
                        SafetyDecision(
                            verdict=SafetyVerdict.BLOCK,
                            rule_id=self.safety_block_rule_id or "safety_blocked",
                            reason=self.safety_block_reason
                            or "Session already blocked by safety policy gate.",
                        ),
                        session_id=self.session_id,
                        phase=self.phase.value,
                    )
                try:
                    self.evaluate_safety_gate(
                        "mcts_rollout_intake",
                        {
                            "problem": self.problem,
                            "directives": list(self.directives),
                            "domain_id": self.plugin.manifest.domain_id,
                        },
                    )
                    self.mcts.ensure_root(self.problem, self._blackboard_dict())
                    for _ in range(count):
                        node = await self._execute_single_mcts_rollout()
                        if node is None:
                            break
                        created_nodes.append(node)
                finally:
                    await self._flush_persistence()
        return created_nodes

    def _checkpoint_fallback_template(
        self, node: MCTSNodeCheckpoint | None, default_title: str
    ) -> dict[str, Any]:
        return checkpoint_fallback_template(self, node, default_title)

    async def _run_automated_mcts_search_batch(self) -> None:
        await run_automated_mcts_search_batch(self)

    async def _execute_single_mcts_rollout(self) -> MCTSNodeCheckpoint | None:
        return await execute_single_mcts_rollout(self)

    async def fork_from_checkpoint(
        self,
        parent_node_id: str,
        branch_directive: str = "",
        author_id: str | None = None,
    ) -> MCTSNodeCheckpoint:
        """Manually fork a new derivation branch from any persisted checkpoint (sharing quota B)."""
        return await fork_from_checkpoint(
            self, parent_node_id, branch_directive=branch_directive, author_id=author_id
        )

    def _should_run_phase0_spec(self) -> bool:
        return self.enable_phase0_spec or self.constraint_spec is not None

    async def _run_phase0_spec_formalization(self) -> None:
        await run_phase0_spec_formalization(self)

    async def _run_phase1_grounding_and_brainstorm(self) -> None:
        await run_phase1_grounding_and_brainstorm(self)

    async def _run_phase2_formalize_and_verify(self) -> None:
        await run_phase2_formalize_and_verify(self)

    def _plan_debate_pairs(
        self, round_number: int
    ) -> list[tuple[str, Proposal, dict[str, Any]]]:
        return plan_debate_pairs(self, round_number)

    async def _run_phase3_adversarial_debate(self) -> None:
        await run_phase3_adversarial_debate(self)

    async def _run_phase4_referee_gate_and_vote(self) -> None:
        await run_phase4_referee_gate_and_vote(self)

    def _should_continue_to_next_generation(self) -> bool:
        if (
            self.search_mode != "standard"
            or self.converged
            or self._search_batch_completed
            or self.generation >= self.max_generations
        ):
            return False
        theorist_id = self.role_agent("formal_theorist")
        if theorist_id is None:
            return False
        needed_agents = {
            aid
            for aid in (theorist_id, self.role_agent("scholar"), self.role_agent("referee"))
            if aid is not None
        }
        return all(self.budget.remaining(aid) >= 3 for aid in needed_agents)

    async def _run_next_generation_evolution(self) -> None:
        await run_next_generation_evolution(self)

    def _build_custom_ste100_fallback(
        self, winner: Proposal, final_verif: VerificationArtifact
    ) -> str:
        return build_custom_ste100_fallback(self, winner, final_verif)

    def _build_custom_paper_fallback(
        self, winner: Proposal, final_verif: VerificationArtifact
    ) -> str:
        return build_custom_paper_fallback(self, winner, final_verif)

    async def _run_phase5_synthesize_and_publish(self) -> None:
        await run_phase5_synthesize_and_publish(self)

    # -------------------------------------------------------------------------
    # Helpers & Persistence Hooks
    # -------------------------------------------------------------------------

    def _build_proposal_from_data(
        self,
        *,
        proposal_id: str,
        author_id: str,
        author_name: str,
        is_scholar: bool,
        data: dict[str, Any],
        tpl: dict[str, Any],
    ) -> Proposal:
        effective_tpl = (
            {
                **tpl,
                "steps": [],
                "sympy_code": "",
                "cadabra_code": "",
                "lean4_code": "",
            }
            if self.llm.is_live_for_agent(author_id)
            else tpl
        )
        fields = coerce_payload(data, ProposalPayload, effective_tpl, context=f"proposal:{proposal_id}")
        steps = [
            DerivationStep(
                step_number=int(s.get("step_number", idx + 1)),
                statement=str(s.get("statement", "")),
                latex=str(s.get("latex", "")),
            )
            for idx, s in enumerate(coerce_steps(data.get("steps"), effective_tpl["steps"]))
        ]
        domain_payload: dict[str, Any] = {}
        if isinstance(effective_tpl.get("domain_payload"), dict):
            domain_payload.update(effective_tpl["domain_payload"])
        if isinstance(data, dict) and isinstance(data.get("domain_payload"), dict):
            domain_payload.update(data["domain_payload"])
        for extra_key in (
            "canonical_entities",
            "entities",
            "citations",
            "validation_plan",
            "decision_card",
            "expected_taxid",
        ):
            if isinstance(data, dict) and extra_key in data and data[extra_key] not in (None, "", [], {}):
                domain_payload[extra_key] = data[extra_key]
            elif extra_key in effective_tpl and effective_tpl[extra_key] not in (None, "", [], {}):
                domain_payload.setdefault(extra_key, effective_tpl[extra_key])
        return Proposal(
            proposal_id=proposal_id,
            title=fields["title"],
            author_id=author_id,
            author_name=author_name,
            is_wildcard_scholar=is_scholar,
            generation=self.generation,
            physical_regime=fields["physical_regime"],
            assumptions=fields["assumptions"],
            core_ansatz_latex=fields["core_ansatz_latex"],
            steps=steps,
            limiting_cases=fields["limiting_cases"],
            falsifiable_prediction=fields["falsifiable_prediction"],
            domain_payload=domain_payload,
            verification=VerificationArtifact(
                code=fields["sympy_code"],
                cadabra_code=fields.get("cadabra_code", ""),
                lean4_code=fields.get("lean4_code", ""),
            ),
        )

    def _select_winner(self) -> Proposal:
        """Pick the proposal to publish: declared winner if valid, else best valid, else fallback."""
        if not self.proposals:
            raise RuntimeError("Cannot publish a report: the session produced no proposals.")

        def valid(p: Proposal) -> bool:
            return not p.pruned and p.verification.status != "FAILED"

        declared = next(
            (p for p in self.proposals if p.proposal_id == self.winning_proposal_id), None
        )
        if declared is not None and valid(declared):
            return declared
        pool = [p for p in self.proposals if valid(p)] or self.proposals
        return max(pool, key=lambda p: (p.average_score, p.generation))

    def _default_rubric_scores(self, prop: Proposal) -> dict[str, Any]:
        manifest_axes = self.plugin.manifest.rubric_axes
        default_physics_axis_ids = {
            "mathematical_consistency",
            "limiting_case_recovery",
            "empirical_compatibility",
            "falsifiability",
        }
        custom_axes_enabled = bool(manifest_axes) and (
            {ax.axis_id for ax in manifest_axes} != default_physics_axis_ids
        )
        if custom_axes_enabled:
            if prop.verification.status == "FAILED":
                base_score = 3.5
                rationale = "Fails automated verification check."
            elif prop.verification.status == "UNAVAILABLE":
                base_score = 6.0
                rationale = "Verification sandbox unavailable; evaluation based on analytical structure."
            elif prop.generation >= 2 or prop.proposal_id.startswith(("P-MCTS-", "P-FORK-")):
                base_score = 9.2
                rationale = "Refined synthesis passes domain verification checks."
            else:
                base_score = 8.0
                rationale = "Evaluated against domain rubric axes."
            return {
                "target_proposal_id": prop.proposal_id,
                **{ax.axis_id: base_score for ax in manifest_axes},
                "rationale": rationale,
            }
        if prop.verification.status == "FAILED":
            return {
                "target_proposal_id": prop.proposal_id,
                "mathematical_consistency": 3.0,
                "limiting_case_recovery": 3.5,
                "empirical_compatibility": 5.0,
                "falsifiability": 5.5,
                "rationale": "Fails automated multi-prover verification check.",
            }
        if prop.verification.status == "UNAVAILABLE":
            return {
                "target_proposal_id": prop.proposal_id,
                "mathematical_consistency": 6.0,
                "limiting_case_recovery": 6.0,
                "empirical_compatibility": 6.0,
                "falsifiability": 6.0,
                "rationale": "Verification sandbox unavailable; evaluation based on analytical structure.",
            }
        if prop.generation >= 2 or prop.proposal_id.startswith(("P-MCTS-", "P-FORK-")):
            return {
                "target_proposal_id": prop.proposal_id,
                "mathematical_consistency": 9.6,
                "limiting_case_recovery": 9.5,
                "empirical_compatibility": 9.3,
                "falsifiability": 9.2,
                "rationale": "Unified synthesis passes SymPy, Cadabra2, and Lean 4 proofs.",
            }
        if prop.proposal_id == "P1":
            return {
                "target_proposal_id": prop.proposal_id,
                "mathematical_consistency": 9.2,
                "limiting_case_recovery": 9.0,
                "empirical_compatibility": 8.7,
                "falsifiability": 8.8,
                "rationale": "Exact symmetries and limits verified; needs scale-dependent crossover R.",
            }
        if prop.is_wildcard_scholar:
            return {
                "target_proposal_id": prop.proposal_id,
                "mathematical_consistency": 9.0,
                "limiting_case_recovery": 8.7,
                "empirical_compatibility": 8.6,
                "falsifiability": 8.9,
                "rationale": "Strong cross-disciplinary wildcard verified across provers.",
            }
        return {
            "target_proposal_id": prop.proposal_id,
            "mathematical_consistency": 8.3,
            "limiting_case_recovery": 8.2,
            "empirical_compatibility": 8.1,
            "falsifiability": 8.4,
            "rationale": "Verified after PhD Scholar rescue patch in Compute Lab.",
        }

    @staticmethod
    def _clamp_score(val: Any) -> float:
        try:
            num = float(val)
        except (TypeError, ValueError):
            num = 7.5
        return round(min(10.0, max(1.0, num)), 2)

    def _plugin_json_schema(self, key: str, default: dict[str, Any]) -> dict[str, Any]:
        """Resolve a domain-overridable JSON schema from the active DomainPlugin."""
        hook = getattr(self.plugin, "json_schemas", None)
        if callable(hook):
            schemas = hook()
            if isinstance(schemas, Mapping) and isinstance(schemas.get(key), dict):
                return schemas[key]
        return default

    def _block_fields(self, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
        """Resolve delimited-block field names from the active DomainPlugin with a safe fallback."""
        getter = getattr(self.plugin, "block_fields", None)
        plugin_map = getter() if callable(getter) else {}
        fields = plugin_map.get(key) if isinstance(plugin_map, Mapping) else None
        if fields:
            return tuple(fields)
        return default

    async def _call_agent_with_scratchpad(
        self,
        *,
        agent_id: str,
        agent_role_prompt: str,
        phase: str,
        generation: int,
        purpose: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
        allow_reserve: bool = False,
        json_schema: dict[str, Any] | None = PROPOSAL_JSON_SCHEMA,
        scratchpad_json_schema: dict[str, Any] | None = PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA,
        schema_name: str = "vpi_proposal",
        block_fields: Sequence[str] | None = None,
        include_step_latex_blocks: bool | None = None,
    ) -> LLMCallResult:
        """Invoke an agent with optional multi-turn Compute Lab scratchpad (REPL) execution."""
        if json_schema is PROPOSAL_JSON_SCHEMA:
            json_schema = self._plugin_json_schema("proposal", PROPOSAL_JSON_SCHEMA)
        if scratchpad_json_schema is PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA:
            scratchpad_json_schema = self._plugin_json_schema(
                "proposal_with_scratchpad", PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA
            )
        if block_fields is None:
            if schema_name == "vpi_lemma_proof":
                effective_blocks: Sequence[str] | None = self._block_fields(
                    "lemma_proof", LEMMA_PROOF_BLOCK_FIELDS
                )
                effective_step_blocks = False
            elif schema_name == "vpi_proposal" or json_schema in (
                PROPOSAL_JSON_SCHEMA,
                PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA,
            ):
                effective_blocks = (*self._block_fields("proposal", PROPOSAL_BLOCK_FIELDS), "code")
                effective_step_blocks = True
            else:
                effective_blocks = None
                effective_step_blocks = False
        else:
            effective_blocks = block_fields
            effective_step_blocks = (
                include_step_latex_blocks
                if include_step_latex_blocks is not None
                else ("core_ansatz_latex" in block_fields)
            )
        if self.max_scratchpad_turns <= 0 or not self.llm.is_live_for_agent(agent_id):
            return await self.llm.call_agent_json_ex(
                agent_id=agent_id,
                agent_Role_prompt=agent_role_prompt,
                phase=phase,
                generation=generation,
                purpose=purpose,
                user_prompt=user_prompt,
                fallback_payload=fallback_payload,
                allow_reserve=allow_reserve,
                json_schema=json_schema,
                schema_name=schema_name,
                block_fields=effective_blocks,
                include_step_latex_blocks=effective_step_blocks,
            )

        steps: list[ScratchpadStepResult] = []
        agent = self.agents[agent_id]
        last_res: LLMCallResult | None = None

        for turn in range(self.max_scratchpad_turns + 1):
            is_final_turn = turn >= self.max_scratchpad_turns
            if turn == 0:
                turn_prompt = user_prompt
                turn_purpose = purpose
            else:
                transcript = format_scratchpad_transcript(steps)
                remaining_turns = self.max_scratchpad_turns - turn
                if remaining_turns <= 0:
                    tail = (
                        "\nScratchpad turn limit reached. Return your final proposal JSON now "
                        '(do not return {"action": "compute"}).'
                    )
                else:
                    tail = (
                        f"\nYou have {remaining_turns} scratchpad compute turn(s) remaining, "
                        "or you may return your final proposal JSON now."
                    )
                turn_prompt = f"{user_prompt}\n\n{transcript}{tail}"
                turn_purpose = f"{purpose} (after scratchpad turn {turn})"

            turn_schema = json_schema if is_final_turn else scratchpad_json_schema
            res = await self.llm.call_agent_json_ex(
                agent_id=agent_id,
                agent_Role_prompt=agent_role_prompt,
                phase=phase,
                generation=generation,
                purpose=turn_purpose,
                user_prompt=turn_prompt,
                fallback_payload=fallback_payload,
                allow_reserve=allow_reserve,
                json_schema=turn_schema,
                schema_name=schema_name if is_final_turn else f"{schema_name}_scratchpad",
                block_fields=effective_blocks,
                include_step_latex_blocks=effective_step_blocks,
            )
            last_res = res

            if res.fallback_reason is not None or not is_compute_action(res.data):
                return res
            if turn >= self.max_scratchpad_turns or not self.budget.can_spend(
                agent_id, allow_reserve=allow_reserve
            ):
                return LLMCallResult(
                    data={},
                    record=res.record,
                    fallback_reason="scratchpad_ended_without_final_payload",
                )

            code = str(res.data["code"])
            note = str(res.data.get("note", "")).strip()[:200]
            self._move_agent(
                agent_id,
                ZoneId.COMPUTE_LAB,
                f"Compute scratchpad turn {turn + 1}/{self.max_scratchpad_turns}",
                note or f"Running exploratory SymPy/SciPy/mpmath computation (turn {turn + 1}).",
            )
            compute_runner_hook = getattr(self.plugin, "compute_step_runner", None)
            compute_runner = compute_runner_hook() if callable(compute_runner_hook) else None
            chk = await run_compute_step_async(code, runner=compute_runner)
            step = ScratchpadStepResult(
                turn=turn + 1,
                note=note,
                code=code,
                status=chk.status,
                stdout=chk.stdout,
                stderr=chk.stderr,
                duration_ms=chk.duration_ms,
            )
            steps.append(step)
            self._emit(
                "scratchpad_executed",
                {
                    "agent_id": agent_id,
                    "agent_name": agent.profile.name,
                    "turn": step.turn,
                    "max_turns": self.max_scratchpad_turns,
                    "note": step.note,
                    "code": step.code,
                    "status": step.status,
                    "stdout": step.stdout,
                    "stderr": step.stderr,
                    "duration_ms": step.duration_ms,
                },
            )
            await self._pause()

        if last_res is None:
            raise RuntimeError("Scratchpad loop exited without an LLM call result.")
        return last_res

    async def _apply_constraint_spec_check(self, prop: Proposal) -> None:
        """Evaluate `prop` mechanically against the frozen Phase 0 PhysicsConstraintSpec, if any."""
        if (
            self.constraint_spec is None
            or not self.constraint_spec.checks
            or prop.verification.status == "UNAVAILABLE"
        ):
            return

        eval_spec_fn = getattr(self.plugin, "evaluate_constraint_spec_async", None)
        if not callable(eval_spec_fn):
            return
        outcome = await eval_spec_fn(
            self.constraint_spec,
            prop.verification.code,
            timeout_seconds=self.verification_timeout_seconds,
        )
        prop.verification.spec_pass_rate = outcome.spec_pass_rate
        prop.verification.spec_checks_passed = outcome.checks_passed
        prop.verification.spec_checks_total = outcome.checks_total
        prop.verification.spec_check_results = list(outcome.results)

        if any(r.status == "UNAVAILABLE" for r in outcome.results):
            prop.verification.status = "UNAVAILABLE"
            prop.verification.trust_level = "UNVERIFIED"
            unavail_note = (
                f"[FROZEN CONSTRAINT SPEC UNAVAILABLE] Verifier sandbox unavailable while "
                f"evaluating constraint spec for {prop.proposal_id}."
            )
            prop.verification.stderr = (
                f"{prop.verification.stderr}\n{unavail_note}".strip()
                if prop.verification.stderr
                else unavail_note
            )
            nid = f"N-{prop.proposal_id}"
            if nid in self.mcts.nodes:
                self.mcts.update_node_from_proposal(nid, prop, self._blackboard_dict())
            self._emit(
                "verification_unavailable",
                {"proposal_id": prop.proposal_id, "reason": unavail_note},
            )
            self._emit(
                "constraint_spec_evaluated",
                {
                    "proposal_id": prop.proposal_id,
                    "spec_pass_rate": outcome.spec_pass_rate,
                    "checks_passed": outcome.checks_passed,
                    "checks_total": outcome.checks_total,
                    "required_all_passed": False,
                    "proposal_status": prop.verification.status,
                    "trust_level": prop.verification.trust_level,
                    "results": [r.model_dump() for r in outcome.results],
                },
            )
            return

        if not outcome.required_all_passed and prop.verification.status in ("VERIFIED", "WARNING"):
            failed_names = [r.name for r in outcome.results if r.required and not r.passed]
            prop.verification.status = "FAILED"
            prop.verification.trust_level = "UNVERIFIED"
            note = (
                f"[FROZEN CONSTRAINT SPEC FAILED] {prop.proposal_id} failed required check(s): "
                f"{', '.join(failed_names)} ({outcome.checks_passed}/{outcome.checks_total})"
            )
            prop.verification.stderr = (
                f"{prop.verification.stderr}\n{note}".strip()
                if prop.verification.stderr
                else note
            )
            if note not in self.audit_flags:
                self.audit_flags.append(note)
        elif outcome.checks_passed < outcome.checks_total and prop.verification.status == "VERIFIED":
            prop.verification.status = "WARNING"
            prop.verification.trust_level = "SELF_VERIFIED_WEAK"
            warn_msg = (
                f"Passed {outcome.checks_passed}/{outcome.checks_total} frozen constraint spec checks."
            )
            if warn_msg not in prop.verification.verification_warnings:
                prop.verification.verification_warnings.append(warn_msg)
        elif (
            prop.verification.status == "VERIFIED"
            and outcome.checks_total > 0
            and outcome.checks_passed == outcome.checks_total
            and self.constraint_spec.approved_by_user
        ):
            prop.verification.trust_level = "SPEC_VERIFIED"

        nid = f"N-{prop.proposal_id}"
        if nid in self.mcts.nodes:
            self.mcts.update_node_from_proposal(nid, prop, self._blackboard_dict())

        self._emit(
            "constraint_spec_evaluated",
            {
                "proposal_id": prop.proposal_id,
                "spec_pass_rate": outcome.spec_pass_rate,
                "checks_passed": outcome.checks_passed,
                "checks_total": outcome.checks_total,
                "required_all_passed": outcome.required_all_passed,
                "proposal_status": prop.verification.status,
                "trust_level": prop.verification.trust_level,
                "results": [r.model_dump() for r in outcome.results],
            },
        )

    def approve_constraint_spec(self) -> Any:
        """Mark the Phase 0 constraint spec as user-approved and upgrade passing proposals to SPEC_VERIFIED."""
        if self.constraint_spec is None:
            raise ValueError("Session has no Phase 0 constraint spec to approve.")
        self.constraint_spec.approved_by_user = True
        upgraded_ids: list[str] = []
        for prop in self.proposals:
            if (
                prop.verification.status == "VERIFIED"
                and prop.verification.spec_checks_total > 0
                and prop.verification.spec_checks_passed == prop.verification.spec_checks_total
            ):
                prop.verification.trust_level = "SPEC_VERIFIED"
                upgraded_ids.append(prop.proposal_id)
                nid = f"N-{prop.proposal_id}"
                if nid in self.mcts.nodes:
                    self.mcts.update_node_from_proposal(nid, prop, self._blackboard_dict())
        if (
            self.report is not None
            and self.report.final_verification.status == "VERIFIED"
            and self.report.final_verification.spec_checks_total > 0
            and self.report.final_verification.spec_checks_passed
            == self.report.final_verification.spec_checks_total
        ):
            self.report.final_verification.trust_level = "SPEC_VERIFIED"

        top_prop = (
            next((p for p in self.proposals if p.proposal_id == self.winning_proposal_id), None)
            if self.winning_proposal_id
            else (self._select_winner() if self.proposals else None)
        )
        if top_prop is not None:
            allow_conv = (
                self.generation >= 2
                or self._search_batch_completed
                or self.phase == PhaseId.COMPLETED
            )
            if self.report is not None and not self.report.is_incomplete:
                if self.report.final_verification_subject == top_prop.proposal_id:
                    eval_prop = top_prop.model_copy(
                        update={"verification": self.report.final_verification}
                    )
                    self.converged, self.convergence_status = self.evaluate_convergence(
                        eval_prop, allow_converge=allow_conv
                    )
                else:
                    self.converged = False
                    self.convergence_status = "NOT_CONVERGED"
                self.report.convergence_status = self.convergence_status
            else:
                self.converged, self.convergence_status = self.evaluate_convergence(
                    top_prop, allow_converge=allow_conv
                )

        self._emit(
            "constraint_spec_approved",
            {
                "constraint_spec": self.constraint_spec.model_dump(),
                "upgraded_proposal_ids": upgraded_ids,
                "converged": self.converged,
                "convergence_status": self.convergence_status,
            },
        )
        return self.constraint_spec

    def apply_verification_strength(
        self,
        artifact: VerificationArtifact,
        latex: str = "",
    ) -> VerificationArtifact:
        """Apply domain-specific verification strength/provenance analysis if provided by the plugin."""
        hook = getattr(self.plugin, "apply_verification_strength", None)
        if callable(hook):
            return hook(artifact, latex)
        return artifact

    async def _run_verification(
        self,
        sympy_code: str,
        cadabra_code: str = "",
        lean4_code: str = "",
        timeout_seconds: float | None = None,
        repair_attempts: int = 0,
        patched_by: str | None = None,
        *,
        proposal: Proposal | None = None,
    ) -> VerificationArtifact:
        """Dispatch verification through the active DomainPlugin, preserving circuit-breaker semantics."""
        eff_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self.verification_timeout_seconds
        )
        verify_fn = getattr(self.plugin, "verify_proposal", None)
        if (
            run_verification_suite_async is not _DEFAULT_RUN_VERIFICATION_SUITE_ASYNC
            and callable(run_verification_suite_async)
        ):
            import agentic_science_core.orchestrator as orch_pkg

            artifact = await run_verification_suite_async(
                sympy_code,
                cadabra_code,
                lean4_code,
                eff_timeout,
                repair_attempts,
                patched_by,
                runner=orch_pkg.run_verification_suite,
            )
        elif callable(verify_fn):
            extra_kwargs: dict[str, Any] = {}
            try:
                sig = inspect.signature(verify_fn)
                accepts_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
                if accepts_var_kw or "proposal" in sig.parameters:
                    extra_kwargs["proposal"] = proposal
                if accepts_var_kw or "session_id" in sig.parameters:
                    extra_kwargs["session_id"] = self.session_id
                if accepts_var_kw or "phase" in sig.parameters:
                    extra_kwargs["phase"] = self.phase.value
                if (accepts_var_kw or "mechanism_dag" in sig.parameters) and self.lemma_graph is not None:
                    extra_kwargs["mechanism_dag"] = self.lemma_graph
                if (accepts_var_kw or "constraint_spec" in sig.parameters) and self.constraint_spec is not None:
                    extra_kwargs["constraint_spec"] = self.constraint_spec
                if (accepts_var_kw or "papers" in sig.parameters) and self.papers:
                    extra_kwargs["papers"] = list(self.papers)
                if accepts_var_kw or "enforce_quantitative_completeness" in sig.parameters:
                    extra_kwargs["enforce_quantitative_completeness"] = (
                        self.lemma_graph is not None
                        and self.phase
                        in (
                            PhaseId.FORMALIZE_VERIFY,
                            PhaseId.REFEREE_GATE_VOTE,
                            PhaseId.SYNTHESIZE_PUBLISH,
                        )
                    )
            except (TypeError, ValueError):
                pass
            artifact = await verify_fn(
                sympy_code,
                cadabra_code=cadabra_code,
                lean4_code=lean4_code,
                timeout_seconds=eff_timeout,
                repair_attempts=repair_attempts,
                patched_by=patched_by,
                **extra_kwargs,
            )
        else:
            artifact = VerificationArtifact(
                code=sympy_code,
                status="UNAVAILABLE",
                stderr="No domain verification pipeline configured.",
                repair_attempts=repair_attempts,
                patched_by=patched_by,
            )
        if artifact.status == "UNAVAILABLE":
            self._consecutive_sandbox_unavailable_count += 1
            threshold = int(get_env("SANDBOX_BREAKER_THRESHOLD", "3"))
            if self._consecutive_sandbox_unavailable_count >= threshold:
                self._emit(
                    "verification_unavailable",
                    {"reason": "Circuit breaker tripped after sustained sandbox outages."},
                )
                raise SandboxUnavailableError(
                    f"Verification sandbox unavailable ({self._consecutive_sandbox_unavailable_count} consecutive outages)."
                )
        else:
            self._consecutive_sandbox_unavailable_count = 0
        return artifact

    def _build_session_row(self) -> Row:
        redacted_cfg = {
            "default_llm": self.llm_config.redacted_summary(),
            "agent_overrides": {
                aid: cfg.redacted_summary()
                for aid, cfg in self.llm.agent_configs.items()
            },
            "max_repair_retries": self.max_repair_retries,
            "max_scratchpad_turns": self.max_scratchpad_turns,
            "budget_policy": self.budget_policy,
            "enable_phase0_spec": self.enable_phase0_spec,
            "enable_triangulation": self.enable_triangulation,
            "derivation_mode": self.derivation_mode,
            "skip_ste100": self.skip_ste100,
            "beam_width": self.beam_width,
            "max_usd_budget": self.budget.max_usd_budget,
            "requires_client_api_key": self._requires_client_api_key,
        }
        runtime_state = {
            "converged": self.converged,
            "convergence_status": self.convergence_status,
            "mcts_rollouts_completed": self.mcts_rollouts_completed,
            "search_batch_completed": self._search_batch_completed,
            "active_node_id": self.active_node_id,
            "directives": self.directives,
            "papers": [p.model_dump() for p in self.papers],
            "arxiv_fetch_error": self.arxiv_fetch_error,
            "paper_extractions_count": len(self.paper_extractions),
            "proposals": [p.model_dump() for p in self.proposals],
            "critiques": [c.model_dump() for c in self.critiques],
            "audit_flags": self.audit_flags,
            "constraint_spec": (
                self.constraint_spec.model_dump() if self.constraint_spec is not None else None
            ),
            "triangulation_summary": (
                self.triangulation_summary.model_dump()
                if self.triangulation_summary is not None
                else None
            ),
            "lemma_graph": (
                self.lemma_graph.model_dump() if self.lemma_graph is not None else None
            ),
            "votes": [v.model_dump() for v in self.votes],
            "winning_proposal_id": self.winning_proposal_id,
            "failure_reason": self.failure_reason,
            "safety_blocked": self.safety_blocked,
            "safety_block_rule_id": self.safety_block_rule_id,
            "safety_block_reason": self.safety_block_reason,
            "intake_safety_checked": self._intake_safety_checked,
            "live_llm_failures": list(self.live_llm_failures[-50:]),
            "backpropagated_proposals": sorted(self._backpropagated_proposals),
            "agents": [a.model_dump() for a in self.agents.values()],
            "report": self.report.model_dump() if self.report else None,
        }
        return PersistenceStore.session_row(
            session_id=self.session_id,
            problem=self.problem,
            scenario_key=self.scenario_key,
            phase=self.phase.value,
            generation=self.generation,
            max_generations=self.max_generations,
            budget_per_agent=self.budget.max_calls_per_agent,
            search_mode=self.search_mode,
            mcts_rollouts=self.mcts_rollouts,
            exploration_c=self.exploration_c,
            decorrelation_preset=self.decorrelation_preset,
            redacted_config=redacted_cfg,
            runtime_state=runtime_state,
            created_at=self._created_at,
            owner_id=self.owner_id,
            project_id=self.project_id,
            domain_id=self.plugin.manifest.domain_id,
        )

    def missing_live_credentials(self) -> list[str]:
        """Return missing server-side provider API key env vars needed to resume live agents."""
        env_map = {
            "gemini": "GEMINI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "openai": "OPENAI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
            "openai_compatible": "OPENAI_COMPATIBLE_API_KEY",
        }
        missing: set[str] = set()
        for cfg in self.llm.agent_configs.values():
            env_var = env_map.get(cfg.provider)
            if env_var and not cfg.api_key and not (
                os.environ.get(env_var) and server_key_allowed_for(cfg.base_url)
            ):
                missing.add(env_var)
        return sorted(missing)

    @staticmethod
    def _unpack_epoched_row(item: Any, default_epoch: int) -> tuple[int, Row]:
        if len(item) == 2 and isinstance(item[0], int) and isinstance(item[1], tuple):
            r_epoch, row = item
            return (r_epoch if r_epoch > 0 else default_epoch, row)
        return (default_epoch, item)

    def _take_persistence_batch(
        self,
    ) -> tuple[Row, list[Row], list[tuple[int, Row]], list[tuple[int, Row]]]:
        """Snapshot pending DB rows and current session row in memory (safe on event-loop thread)."""
        epoch = self._persist_epoch
        session_row = self._build_session_row()
        event_rows = self._pending_event_rows
        self._pending_event_rows = []
        ledger_rows = [self._unpack_epoched_row(item, epoch) for item in self._pending_ledger_rows]
        self._pending_ledger_rows = []
        node_rows = [
            self._unpack_epoched_row(item, epoch) for item in self._pending_node_rows
        ] + [(epoch, PersistenceStore.node_row(node)) for node in self.mcts.drain_dirty()]
        self._pending_node_rows = []
        return session_row, event_rows, ledger_rows, node_rows

    def _requeue_persistence_batch(
        self,
        event_rows: list[Row],
        ledger_rows: list[tuple[int, Row]],
        node_rows: list[tuple[int, Row]],
    ) -> None:
        if event_rows:
            self._pending_event_rows = event_rows + self._pending_event_rows
        if ledger_rows:
            self._pending_ledger_rows = ledger_rows + self._pending_ledger_rows
        if node_rows:
            self._pending_node_rows = node_rows + self._pending_node_rows

    def _flush_persistence_sync(self) -> None:
        if self.store is None or self._suppress_persistence:
            return
        with self._sync_persist_lock:
            self._persist_epoch += 1
            epoch = self._persist_epoch
            session_row, event_rows, ledger_rows, node_rows = self._take_persistence_batch()
            lemma_graph_snapshot = (
                self.lemma_graph.model_copy(deep=True)
                if self.lemma_graph is not None
                else None
            )
        try:
            with self._db_write_lock:
                is_newest = epoch > self._committed_persist_epoch
                filtered_ledger = [
                    (r_epoch, r)
                    for r_epoch, r in ledger_rows
                    if r_epoch > self._committed_ledger_epochs.get(int(r[1]), 0)
                ]
                filtered_nodes = [
                    (r_epoch, r)
                    for r_epoch, r in node_rows
                    if r_epoch > self._committed_node_epochs.get(str(r[0]), 0)
                ]
                self.store.write_rows(
                    session_row=session_row if is_newest else None,
                    event_rows=event_rows,
                    ledger_rows=[r for _, r in filtered_ledger],
                    node_rows=[r for _, r in filtered_nodes],
                )
                for r_epoch, r in filtered_ledger:
                    self._committed_ledger_epochs[int(r[1])] = r_epoch
                for r_epoch, r in filtered_nodes:
                    self._committed_node_epochs[str(r[0])] = r_epoch
                if is_newest:
                    if lemma_graph_snapshot is not None:
                        self.store.save_lemma_graph(lemma_graph_snapshot)
                    self._committed_persist_epoch = epoch
        except Exception:
            with self._sync_persist_lock:
                self._requeue_persistence_batch(event_rows, ledger_rows, node_rows)
            raise

    async def _flush_persistence(self) -> None:
        if self.store is None or self._suppress_persistence:
            return
        async with self._persist_lock:
            if self.store is None or self._suppress_persistence:
                return
            store = self.store
            # Snapshot mutable state on the event-loop thread before offloading DB I/O.
            with self._sync_persist_lock:
                self._persist_epoch += 1
                epoch = self._persist_epoch
                session_row, event_rows, ledger_rows, node_rows = self._take_persistence_batch()
                lemma_graph_snapshot = (
                    self.lemma_graph.model_copy(deep=True)
                    if self.lemma_graph is not None
                    else None
                )

            def _write_batch() -> None:
                with self._db_write_lock:
                    is_newest = epoch > self._committed_persist_epoch
                    filtered_ledger = [
                        (r_epoch, r)
                        for r_epoch, r in ledger_rows
                        if r_epoch > self._committed_ledger_epochs.get(int(r[1]), 0)
                    ]
                    filtered_nodes = [
                        (r_epoch, r)
                        for r_epoch, r in node_rows
                        if r_epoch > self._committed_node_epochs.get(str(r[0]), 0)
                    ]
                    store.write_rows(
                        session_row=session_row if is_newest else None,
                        event_rows=event_rows,
                        ledger_rows=[r for _, r in filtered_ledger],
                        node_rows=[r for _, r in filtered_nodes],
                    )
                    for r_epoch, r in filtered_ledger:
                        self._committed_ledger_epochs[int(r[1])] = r_epoch
                    for r_epoch, r in filtered_nodes:
                        self._committed_node_epochs[str(r[0])] = r_epoch
                    if is_newest:
                        if lemma_graph_snapshot is not None:
                            store.save_lemma_graph(lemma_graph_snapshot)
                        self._committed_persist_epoch = epoch

            try:
                await asyncio.to_thread(_write_batch)
            except Exception:
                with self._sync_persist_lock:
                    self._requeue_persistence_batch(event_rows, ledger_rows, node_rows)
                raise

    def _on_llm_success(self, _info: dict[str, Any]) -> None:
        """Reset consecutive live LLM failure counters after any successful live call."""
        self._consecutive_live_llm_failures = 0
        self._consecutive_fatal_live_failures = 0

    def _on_llm_fallback(self, info: dict[str, Any]) -> None:
        """Record a live LLM call failure (no canned data substituted) and emit a visible event."""
        agent = self.agents.get(info["agent_id"])
        self._consecutive_live_llm_failures += 1
        if info.get("is_fatal"):
            self._consecutive_fatal_live_failures += 1
        self.live_llm_failures.append(
            {
                "agent_id": info.get("agent_id", ""),
                "provider": info.get("provider", ""),
                "model": info.get("model", ""),
                "purpose": info.get("purpose", ""),
                "reason": info.get("reason", ""),
                "is_fatal": bool(info.get("is_fatal", False)),
                "phase": self.phase.value,
                "generation": self.generation,
            }
        )
        self._emit(
            "llm_fallback",
            {**info, "agent_name": agent.profile.name if agent else info["agent_id"]},
        )

    def _check_live_llm_breaker(self, context: str = "") -> None:
        """Abort the phase with `PhaseExecutionError` after repeated or fatal live LLM failures."""
        if not self.llm.is_live_provider:
            return
        try:
            max_consecutive = max(1, int(get_env("LIVE_LLM_BREAKER_THRESHOLD", "3")))
        except ValueError:
            max_consecutive = 3
        try:
            max_fatal = max(1, int(get_env("LIVE_LLM_FATAL_THRESHOLD", "2")))
        except ValueError:
            max_fatal = 2
        if (
            self._consecutive_fatal_live_failures >= max_fatal
            or self._consecutive_live_llm_failures >= max_consecutive
        ):
            last_reason = (
                self.live_llm_failures[-1].get("reason", "provider error")
                if self.live_llm_failures
                else "provider error"
            )
            where = f" in {context}" if context else ""
            raise PhaseExecutionError(
                f"Aborted{where}: repeated live LLM failures ({last_reason}). "
                "Check provider credentials, model ID, and connectivity."
            )

    def _on_budget_usage_updated(self, record: BudgetRecord) -> None:
        """Persist measured token/USD usage onto the matching budget ledger entry."""
        if self.store is None or self._suppress_persistence:
            return
        ledger = self.budget.ledger
        ledger_seq = None
        for idx in range(len(ledger) - 1, -1, -1):
            cur = ledger[idx]
            if cur.agent_id == record.agent_id and cur.call_number == record.call_number:
                ledger_seq = idx + 1
                break
        if ledger_seq is None:
            return
        new_row = PersistenceStore.ledger_row(self.session_id, ledger_seq, record)
        for i, item in enumerate(self._pending_ledger_rows):
            _, existing = self._unpack_epoched_row(item, 0)
            if existing[0] == self.session_id and existing[1] == ledger_seq:
                self._pending_ledger_rows[i] = (0, new_row)
                return
        self._pending_ledger_rows.append((0, new_row))

    def _on_budget_consumed(self, record: BudgetRecord) -> None:
        agent = self.agents[record.agent_id]
        agent.calls_used = record.call_number
        if self.store is not None and not self._suppress_persistence:
            self._pending_ledger_rows.append(
                (0, PersistenceStore.ledger_row(self.session_id, len(self.budget.ledger), record))
            )
        self._emit(
            "budget_updated",
            {
                "agent_id": record.agent_id,
                "agent_name": agent.profile.name,
                "calls_used": record.call_number,
                "max_calls": record.max_calls,
                "remaining_calls": record.remaining_calls,
                "purpose": record.purpose,
                "provider": record.provider,
                "model": record.model,
                "total_calls_used": self.budget.total_calls_used,
                "total_session_capacity": self.budget.total_session_capacity,
            },
        )

    def _set_phase(self, new_phase: PhaseId) -> None:
        self.phase = new_phase
        self._emit(
            "phase_changed",
            {"phase": new_phase.value, "generation": self.generation},
        )

    def _move_agent(
        self,
        agent_id: str,
        zone: str,
        status_text: str,
        speech: str = "",
    ) -> None:
        agent = self.agents[agent_id]
        zone_str = zone.value if isinstance(zone, ZoneId) else zone
        manifest_zones = {z.zone_id for z in self.plugin.manifest.zones}
        if manifest_zones and zone_str not in manifest_zones:
            zone_str = agent.profile.home_zone
        agent.current_zone = zone_str
        agent.status_text = status_text
        if speech:
            agent.last_speech = speech
        self._emit(
            "agent_moved",
            {
                "agent_id": agent_id,
                "agent_name": agent.profile.name,
                "is_scholar": agent.profile.is_scholar,
                "zone": zone_str,
                "status_text": status_text,
                "speech": speech,
            },
        )

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        ev = WorldEvent(
            seq=len(self.events) + 1,
            event_type=event_type,
            phase=self.phase,
            generation=self.generation,
            payload=payload,
        )
        self.events.append(ev)
        if self.store is not None and not self._suppress_persistence:
            self._pending_event_rows.append(PersistenceStore.event_row(self.session_id, ev))
        for q in list(self._subscribers):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    q.put_nowait(None)
                except asyncio.QueueFull:
                    pass
                self.unsubscribe(q)
                logger.warning(
                    "Dropped slow SSE subscriber after queue overflow",
                    extra={"session_id": self.session_id, "event_seq": ev.seq},
                )
        if self._event_publisher is not None:
            try:
                self._event_publisher(self.session_id, ev)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "External event publisher failed",
                    extra={"session_id": self.session_id, "event_seq": ev.seq},
                    exc_info=True,
                )

    async def _pause(self) -> None:
        if self.pace_seconds > 0:
            await asyncio.sleep(self.pace_seconds)
