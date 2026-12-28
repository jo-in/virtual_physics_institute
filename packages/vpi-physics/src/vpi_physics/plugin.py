"""PhysicsDomainPlugin for Virtual Physics Institute (vpi-physics)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import ExitStack
from importlib import resources
from pathlib import Path
from typing import Any

from agentic_science_core.contracts import (
    DomainManifest,
    RubricAxisSpec,
    SandboxProfile,
    ZoneSpec,
)
from agentic_science_core.orchestrator.roles import ROLE_FALLBACKS
from agentic_science_core.remote_client import ALLOWED_ENGINES
from agentic_science_core.safety import NoOpSafetyPolicyGate
from agentic_science_core.schemas import (
    DEFAULT_AI_DISCLAIMER,
    AgentProfile,
    LiteratureReference,
    Proposal,
    VerificationArtifact,
)
from agentic_science_sandbox.sandbox import (
    ALLOWED_MODULES,
    DEFAULT_SYMPY_TIMEOUT_SECONDS,
    FORBIDDEN_NAMES,
    FORBIDDEN_SUBMODULES,
)

from vpi_physics.arxiv_client import (
    ArxivFetchResult,
    fetch_arxiv_papers,
    fetch_arxiv_papers_ex,
)
from vpi_physics.arxiv_resolver import extract_arxiv_id, register_arxiv_resolver
from vpi_physics.constraint_spec import (
    PhysicsConstraintSpec,
    build_phase0_spec_prompt,
    evaluate_proposal_against_spec_async,
    parse_constraint_spec_payload,
    validate_client_constraint_spec,
)
from vpi_physics.evals.grader import grade_submission_async
from vpi_physics.latex_extractor import (
    PaperExtraction,
    fetch_and_extract_arxiv_source,
    format_literature_grounding_block,
)
from vpi_physics.lemma_graph import (
    ConventionRegistry,
    LemmaGraph,
    LemmaNode,
    build_lemma_plan_prompt,
    build_lemma_prove_prompt,
    parse_lemma_plan_payload,
    verify_lemma_node_async,
)
from vpi_physics.payloads import PHYSICS_BLOCK_FIELDS, PHYSICS_JSON_SCHEMAS
from vpi_physics.report_fallback import (
    build_physics_paper_fallback,
    build_physics_ste100_fallback,
)
from vpi_physics.roster import DEFAULT_PHYSICS_ROSTER
from vpi_physics.router import build_physics_router
from vpi_physics.scenarios import (
    PRESET_SCENARIOS,
    get_benchmark_blueprint,
    get_custom_problem_scaffold,
    is_preset_scenario,
)
from vpi_physics.scoring import compute_physics_proposal_reward
from vpi_physics.seeds import seed_physics_defaults
from vpi_physics.triangulation import (
    assign_methodology_tracks,
    methodology_track_instruction,
    run_triangulation_async,
)
from vpi_physics.verifiers import suite as _verifier_mod
from vpi_physics.verifiers.coupling import apply_verification_strength as _apply_physics_strength
from vpi_physics.verifiers.suite import detect_prover_toolchains, run_verification_suite_async

_STATIC_EXIT_STACK = ExitStack()

PHYSICS_ZONES: tuple[ZoneSpec, ...] = (
    ZoneSpec(
        zone_id="library",
        label="Library",
        description="Literature grounding, reference ingestion, and prior-art indexing.",
        slots=[
            {"x": 60, "y": 92},
            {"x": 104, "y": 92},
            {"x": 148, "y": 92},
            {"x": 60, "y": 118},
            {"x": 104, "y": 118},
            {"x": 148, "y": 118},
        ],
    ),
    ZoneSpec(
        zone_id="chalkboard",
        label="Chalkboard Studio",
        description="Symbolic derivation, ansatz formulation, and mathematical synthesis.",
        slots=[
            {"x": 352, "y": 92},
            {"x": 396, "y": 92},
            {"x": 440, "y": 92},
            {"x": 352, "y": 118},
            {"x": 396, "y": 118},
            {"x": 440, "y": 118},
        ],
    ),
    ZoneSpec(
        zone_id="scholars_commons",
        label="Scholars' Commons",
        description="Cross-stage wildcard insights, dualities, and repair patches.",
        slots=[
            {"x": 215, "y": 230},
            {"x": 285, "y": 230},
            {"x": 250, "y": 230},
            {"x": 195, "y": 230},
            {"x": 305, "y": 230},
            {"x": 250, "y": 216},
        ],
    ),
    ZoneSpec(
        zone_id="compute_lab",
        label="Compute Lab",
        description="Sandboxed SymPy, Cadabra2, Lean 4, and numerical verification.",
        slots=[
            {"x": 60, "y": 356},
            {"x": 104, "y": 356},
            {"x": 148, "y": 356},
            {"x": 60, "y": 382},
            {"x": 104, "y": 382},
            {"x": 148, "y": 382},
        ],
    ),
    ZoneSpec(
        zone_id="podium",
        label="Debate Podium",
        description="Adversarial referee critique, rubric voting, and publication sign-off.",
        slots=[
            {"x": 352, "y": 356},
            {"x": 396, "y": 356},
            {"x": 440, "y": 356},
            {"x": 352, "y": 382},
            {"x": 396, "y": 382},
            {"x": 440, "y": 382},
        ],
    ),
)

PHYSICS_RUBRIC_AXES: tuple[RubricAxisSpec, ...] = (
    RubricAxisSpec(
        axis_id="mathematical_consistency",
        label="Mathematical Consistency",
        description="Algebraic correctness, dimensional consistency, and verified symbolic steps.",
        weight=1.0,
    ),
    RubricAxisSpec(
        axis_id="limiting_case_recovery",
        label="Limiting-Case Recovery",
        description="Recovery of established asymptotic, perturbative, and boundary limits.",
        weight=1.0,
    ),
    RubricAxisSpec(
        axis_id="empirical_compatibility",
        label="Empirical Compatibility",
        description="Consistency with lattice, collider, astrophysical, or experimental bounds.",
        weight=1.0,
    ),
    RubricAxisSpec(
        axis_id="falsifiability",
        label="Falsifiability",
        description="Concrete, testable quantitative predictions and clear failure criteria.",
        weight=1.0,
    ),
)


class PhysicsDomainPlugin:
    """Virtual Physics Institute DomainPlugin implementation."""

    # Optional test-session memoization hook installed by tests/conftest.py when VPI_TEST_REAL_VERIFY != 1.
    _verification_runner_override: Callable[..., VerificationArtifact] | None = None

    def __init__(self) -> None:
        register_arxiv_resolver()
        self._manifest = DomainManifest(
            domain_id="physics",
            display_name="Virtual Physics Institute",
            short_name="VPI",
            description="Multi-agent theoretical and observational physics deliberation platform.",
            namespace_prefix="vpi",
            zones=list(PHYSICS_ZONES),
            rubric_axes=list(PHYSICS_RUBRIC_AXES),
            frontend_module_url="/static/domain/domain_physics.js",
            ai_disclaimer=DEFAULT_AI_DISCLAIMER,
            report_section_headers={
                "spec": "Phase 0 Physics Constraint Spec",
                "part1": "Part I — Plain Simplified Technical English Report (ASD-STE100)",
                "part2": "Part II — Technical Physics Paper (Mathematical Framework & Derivations)",
            },
        )
        self._safety_gate = NoOpSafetyPolicyGate()
        self._sandbox_profile = SandboxProfile(
            domain_id="physics",
            allowed_modules=frozenset(ALLOWED_MODULES),
            forbidden_submodules=frozenset(FORBIDDEN_SUBMODULES),
            forbidden_names=frozenset(FORBIDDEN_NAMES),
            allowed_engines=frozenset(ALLOWED_ENGINES),
            probe_modules=("sympy",),
            default_timeout_seconds=DEFAULT_SYMPY_TIMEOUT_SECONDS,
        )

    @property
    def manifest(self) -> DomainManifest:
        return self._manifest

    @property
    def safety_gate(self) -> NoOpSafetyPolicyGate:
        return self._safety_gate

    @property
    def sandbox_profile(self) -> SandboxProfile:
        return self._sandbox_profile

    def default_roster(self) -> list[AgentProfile]:
        return [profile.model_copy(deep=True) for profile in DEFAULT_PHYSICS_ROSTER]

    def block_fields(self) -> Mapping[str, tuple[str, ...]]:
        return PHYSICS_BLOCK_FIELDS

    def json_schemas(self) -> Mapping[str, dict[str, Any]]:
        return PHYSICS_JSON_SCHEMAS

    def score_proposal_reward(self, proposal: Proposal) -> float:
        return compute_physics_proposal_reward(proposal)

    def role_fallbacks(self) -> Mapping[str, tuple[str, ...]]:
        return {
            str(role): tuple(str(candidate) for candidate in fallbacks)
            for role, fallbacks in ROLE_FALLBACKS.items()
        }

    def preset_scenarios(self) -> Mapping[str, Any]:
        return {scenario["key"]: dict(scenario) for scenario in PRESET_SCENARIOS}

    def is_preset_scenario(self, scenario_key: str) -> bool:
        return is_preset_scenario(scenario_key)

    def get_blueprint(self, scenario_key: str, problem: str) -> dict[str, Any]:
        return get_benchmark_blueprint(scenario_key, problem)

    def get_custom_scaffold(self, problem: str) -> dict[str, Any]:
        return get_custom_problem_scaffold(problem)

    def build_ste100_fallback(
        self,
        session: Any,
        winner: Proposal,
        final_verif: VerificationArtifact,
    ) -> str:
        return build_physics_ste100_fallback(session, winner, final_verif)

    def build_paper_fallback(
        self,
        session: Any,
        winner: Proposal,
        final_verif: VerificationArtifact,
    ) -> str:
        return build_physics_paper_fallback(session, winner, final_verif)

    def apply_verification_strength(
        self,
        artifact: VerificationArtifact,
        latex: str = "",
    ) -> VerificationArtifact:
        return _apply_physics_strength(artifact, latex)

    def detect_toolchains(self) -> dict[str, Any]:
        return detect_prover_toolchains()

    def compute_step_runner(self) -> Callable[..., Any]:
        from vpi_physics.verifiers.sympy_prover import run_sympy_check

        return run_sympy_check

    def extra_migrations(self) -> list[tuple[str, str]]:
        return []

    def seed_defaults(self, store: Any) -> bool:
        return seed_physics_defaults(store)

    def static_dir(self) -> Path | None:
        try:
            traversable = resources.files("vpi_physics").joinpath("static")
            if traversable.is_dir():
                return Path(_STATIC_EXIT_STACK.enter_context(resources.as_file(traversable)))
        except (ModuleNotFoundError, FileNotFoundError):
            pass
        fallback = Path(__file__).resolve().parent / "static"
        return fallback if fallback.is_dir() else None

    def extra_routers(
        self,
        *,
        get_store: Any,
        require_admin: Any,
        require_api_access: Any,
    ) -> list[Any]:
        return [
            build_physics_router(
                get_store=get_store,
                require_admin=require_admin,
                require_api_access=require_api_access,
            )
        ]

    # --- Optional domain hooks for Phase 0 spec, triangulation, lemma DAG, LaTeX & evals ---

    def validate_constraint_spec(self, raw: dict[str, Any]) -> PhysicsConstraintSpec:
        return validate_client_constraint_spec(raw)

    def deserialize_constraint_spec(self, raw: dict[str, Any]) -> PhysicsConstraintSpec:
        return PhysicsConstraintSpec.model_validate(raw)

    def build_phase0_spec_system_prompt(self, author_name: str, role_title: str) -> str:
        return (
            f"You are {author_name}, {role_title}. "
            "Formalize an independent, executable Physics Constraint Spec."
        )

    def build_phase0_spec_prompt(self, *args: Any, **kwargs: Any) -> str:
        return build_phase0_spec_prompt(*args, **kwargs)

    def parse_constraint_spec(self, *args: Any, **kwargs: Any) -> PhysicsConstraintSpec | None:
        return parse_constraint_spec_payload(*args, **kwargs)

    async def evaluate_constraint_spec_async(self, *args: Any, **kwargs: Any) -> Any:
        return await evaluate_proposal_against_spec_async(*args, **kwargs)

    def assign_methodology_tracks(self, role_map: dict[str, str]) -> dict[str, Any]:
        return assign_methodology_tracks(role_map)

    def methodology_track_instruction(self, track: Any) -> str:
        return methodology_track_instruction(track)

    async def run_triangulation_async(self, *args: Any, **kwargs: Any) -> Any:
        return await run_triangulation_async(*args, **kwargs)

    def format_literature_grounding(self, extractions: list[Any], problem: str) -> str:
        return format_literature_grounding_block(extractions, problem)

    async def extract_reference_source(self, paper: LiteratureReference) -> PaperExtraction | None:
        arxiv_id = extract_arxiv_id(paper.url)
        if not arxiv_id:
            return None
        return await fetch_and_extract_arxiv_source(
            paper.arxiv_id or arxiv_id,
            reference_id=paper.reference_id,
        )

    def deserialize_reference_extraction(self, data: dict[str, Any]) -> PaperExtraction:
        return PaperExtraction.model_validate(data)

    def deserialize_evidence_dag(self, raw: dict[str, Any]) -> LemmaGraph:
        conventions = ConventionRegistry.model_validate(raw.get("conventions", {}))
        nodes = {
            lemma_id: LemmaNode.model_validate(node_dict)
            for lemma_id, node_dict in raw.get("nodes", {}).items()
        }
        return LemmaGraph(
            session_id=str(raw.get("session_id", "")),
            conventions=conventions,
            nodes=nodes,
        )

    def build_lemma_plan_prompt(self, *args: Any, **kwargs: Any) -> str:
        return build_lemma_plan_prompt(*args, **kwargs)

    def parse_lemma_plan_payload(self, *args: Any, **kwargs: Any) -> LemmaGraph | None:
        return parse_lemma_plan_payload(*args, **kwargs)

    def build_lemma_prove_prompt(self, *args: Any, **kwargs: Any) -> str:
        return build_lemma_prove_prompt(*args, **kwargs)

    async def verify_lemma_node_async(self, *args: Any, **kwargs: Any) -> Any:
        return await verify_lemma_node_async(*args, **kwargs)

    async def verify_proposal(
        self,
        sympy_code: str,
        *,
        cadabra_code: str = "",
        lean4_code: str = "",
        timeout_seconds: float | None = None,
        repair_attempts: int = 0,
        patched_by: str | None = None,
    ) -> VerificationArtifact:
        """Delegate to the VPI verification suite, honoring test monkeypatches and conftest cache."""
        import agentic_science_core.orchestrator as orch_pkg

        orch_runner = getattr(orch_pkg, "run_verification_suite", None)
        if orch_runner is not None and orch_runner is not _verifier_mod.run_verification_suite:
            runner = orch_runner
        elif self._verification_runner_override is not None:
            runner = self._verification_runner_override
        else:
            runner = _verifier_mod.run_verification_suite

        return await run_verification_suite_async(
            sympy_code,
            cadabra_code=cadabra_code,
            lean4_code=lean4_code,
            timeout_seconds=timeout_seconds,
            repair_attempts=repair_attempts,
            patched_by=patched_by,
            runner=runner,
        )

    async def fetch_literature(
        self,
        query: str,
        *,
        max_results: int = 5,
    ) -> list[LiteratureReference]:
        return await fetch_arxiv_papers(query, max_results=max_results)

    async def fetch_literature_ex(
        self,
        query: str,
        *,
        max_results: int = 5,
    ) -> ArxivFetchResult:
        return await fetch_arxiv_papers_ex(query, max_results=max_results)

    async def grade_eval_submission_async(self, *args: Any, **kwargs: Any) -> Any:
        return await grade_submission_async(*args, **kwargs)
