"""Transitional PhysicsDomainPlugin wrapping existing VPI roster, scenarios, zones, and verifiers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from backend import verifier as _verifier_mod
from backend.arxiv_client import fetch_arxiv_papers
from backend.core.contracts import (
    DomainManifest,
    RubricAxisSpec,
    SandboxProfile,
    ZoneSpec,
)
from backend.core.safety import NoOpSafetyPolicyGate
from backend.domains.physics.payloads import PHYSICS_BLOCK_FIELDS, PHYSICS_JSON_SCHEMAS
from backend.domains.physics.report_fallback import (
    build_physics_paper_fallback,
    build_physics_ste100_fallback,
)
from backend.domains.physics.roster import DEFAULT_PHYSICS_ROSTER
from backend.domains.physics.router import build_physics_router
from backend.domains.physics.scoring import compute_physics_proposal_reward
from backend.domains.physics.seeds import seed_physics_defaults
from backend.orchestrator.roles import ROLE_FALLBACKS
from backend.provers.coupling import apply_verification_strength as _apply_physics_strength
from backend.provers.remote_client import ALLOWED_ENGINES
from backend.provers.sandbox import (
    ALLOWED_MODULES,
    DEFAULT_SYMPY_TIMEOUT_SECONDS,
    FORBIDDEN_NAMES,
    FORBIDDEN_SUBMODULES,
)
from backend.scenarios import (
    PRESET_SCENARIOS,
    get_benchmark_blueprint,
    get_custom_problem_scaffold,
    is_preset_scenario,
)
from backend.schemas import (
    DEFAULT_AI_DISCLAIMER,
    AgentProfile,
    LiteratureReference,
    Proposal,
    VerificationArtifact,
)
from backend.verifier import run_verification_suite_async

PHYSICS_ZONES: tuple[ZoneSpec, ...] = (
    ZoneSpec(
        zone_id="library",
        label="arXiv Library",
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
    """Transitional DomainPlugin implementation wrapping existing Virtual Physics Institute modules."""

    # Optional test-session memoization hook installed by tests/conftest.py when VPI_TEST_REAL_VERIFY != 1.
    _verification_runner_override: Callable[..., VerificationArtifact] | None = None

    def __init__(self) -> None:
        self._manifest = DomainManifest(
            domain_id="physics",
            display_name="Virtual Physics Institute",
            short_name="VPI",
            description="Multi-agent theoretical and observational physics deliberation platform.",
            namespace_prefix="vpi",
            zones=list(PHYSICS_ZONES),
            rubric_axes=list(PHYSICS_RUBRIC_AXES),
            frontend_module_url="/static/js/domain_physics.js",
            ai_disclaimer=DEFAULT_AI_DISCLAIMER,
            report_section_headers={
                "spec": "Phase 0 Physics Constraint Spec",
                "ste100": "ASD-STE100 Plain-Language Summary",
                "technical": "Technical Derivation Paper",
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
        return {str(role): tuple(str(candidate) for candidate in fallbacks) for role, fallbacks in ROLE_FALLBACKS.items()}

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

    def extra_migrations(self) -> list[tuple[str, str]]:
        return []

    def seed_defaults(self, store: Any) -> bool:
        return seed_physics_defaults(store)

    def static_dir(self) -> Path | None:
        return None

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
        import backend.orchestrator as orch_pkg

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
        """Transitional wrapper delegating to the existing arXiv client."""
        return await fetch_arxiv_papers(query, max_results=max_results)
