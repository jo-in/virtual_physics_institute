"""VibeDomainPlugin for Virtual Institute of Bio Engineering (VIBE)."""

from __future__ import annotations

from collections.abc import Mapping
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
from agentic_science_core.schemas import AgentProfile, VerificationArtifact

from .constraint_spec import (
    VibeConstraintSpec,
    build_bio_phase0_spec_prompt,
    build_bio_phase0_spec_system_prompt,
    evaluate_bio_proposal_against_spec_async,
    parse_bio_constraint_spec_payload,
)
from .literature import (
    BioLiteratureFetchResult,
    fetch_bio_literature,
    fetch_bio_literature_ex,
)
from .mechanism_dag import (
    MechanismDAG,
    build_bio_lemma_plan_prompt,
    build_bio_lemma_prove_prompt,
    deserialize_mechanism_dag,
    parse_bio_lemma_plan_payload,
    verify_bio_lemma_node_async,
)
from .report_fallback import build_vibe_paper_fallback, build_vibe_ste100_fallback
from .safety import BiosafetyPolicyGate
from .sandbox_plugin import _probe_bio_compute
from .sandbox_profile import build_vibe_sandbox_profile
from .scenarios import (
    get_benchmark_blueprint,
    get_custom_problem_scaffold,
    get_preset_scenarios,
    is_preset_scenario,
)
from .seeds import seed_vibe_defaults
from .triangulation import (
    assign_bio_methodology_tracks,
    bio_methodology_track_instruction,
    run_bio_triangulation_async,
)
from .verifiers.suite import run_bio_verification_suite_async

_STATIC_EXIT_STACK = ExitStack()

VIBE_ZONES: tuple[ZoneSpec, ...] = (
    ZoneSpec(
        zone_id="bio_library",
        label="Library",
        description="Literature grounding, citation checks, and contradiction mapping.",
        slots=[
            {"x": 60, "y": 92},
            {"x": 104, "y": 92},
            {"x": 148, "y": 92},
        ],
    ),
    ZoneSpec(
        zone_id="pathway_board",
        label="Pathway & Mechanism Board",
        description="Causal MechanismDAG synthesis, latency/species typing, and sequence alignment.",
        slots=[
            {"x": 352, "y": 92},
            {"x": 396, "y": 92},
            {"x": 440, "y": 92},
        ],
    ),
    ZoneSpec(
        zone_id="scholars_commons",
        label="Postdocs' Commons",
        description="Cross-stage evolutionary analogies, wildcard hypotheses, and script rescue.",
        slots=[
            {"x": 215, "y": 230},
            {"x": 285, "y": 230},
            {"x": 250, "y": 230},
        ],
    ),
    ZoneSpec(
        zone_id="insilico_lab",
        label="In-Silico Lab",
        description="Zero-egress kinetic/ODE sensitivity, Biopython, RDKit, and COBRApy verification.",
        slots=[
            {"x": 60, "y": 356},
            {"x": 104, "y": 356},
            {"x": 148, "y": 356},
        ],
    ),
    ZoneSpec(
        zone_id="podium",
        label="Referee & IBC Podium",
        description="Confounder critique, abort-threshold review, rubric voting, and safety sign-off.",
        slots=[
            {"x": 352, "y": 356},
            {"x": 396, "y": 356},
            {"x": 440, "y": 356},
        ],
    ),
)

# Biosafety is enforced as a hard fail-closed gate rather than a soft weighted rubric axis.
VIBE_RUBRIC_AXES: tuple[RubricAxisSpec, ...] = (
    RubricAxisSpec(
        axis_id="mechanistic_plausibility",
        label="Mechanistic Plausibility",
        description="Consistency with canonical cellular, structural, and signaling mechanisms.",
        weight=1.0,
    ),
    RubricAxisSpec(
        axis_id="quantitative_thermodynamic_rigor",
        label="Quantitative & Sensitivity Rigor",
        description="Conservation laws, kinetic feasibility, and robustness under parameter uncertainty.",
        weight=1.0,
    ),
    RubricAxisSpec(
        axis_id="empirical_kb_grounding",
        label="Empirical KB Grounding",
        description="Verified UniProt/HGNC/PDB/ChEMBL identifiers, latency/species typing, and citations.",
        weight=1.0,
    ),
    RubricAxisSpec(
        axis_id="experimental_falsifiability",
        label="Experimental Falsifiability",
        description="Disambiguating controls for dominant confounders, abort thresholds, and power plan.",
        weight=1.0,
    ),
)


class VibeDomainPlugin:
    """Installable DomainPlugin for VIBE (Virtual Institute of Bio Engineering)."""

    def __init__(self) -> None:
        self._manifest = DomainManifest(
            domain_id="vibe",
            display_name="Virtual Institute of Bio Engineering",
            short_name="VIBE",
            description="Multi-agent bioengineering DBTL co-pilot with fail-closed biosafety gates.",
            namespace_prefix="vibe",
            zones=list(VIBE_ZONES),
            rubric_axes=list(VIBE_RUBRIC_AXES),
            frontend_module_url="/static/domain/domain_bio.js",
            ai_disclaimer=(
                "AI-generated bioengineering hypotheses and validation designs are DBTL decision aids only. "
                "They require independent empirical verification, expert review, and Institutional Biosafety "
                "Committee (IBC) approval prior to any wet-lab execution."
            ),
            report_section_headers={
                "spec": "Phase 0 Biological Constraint Spec",
                "part1": "Part I — DBTL Decision Card & Plain-Language Summary",
                "part2": "Part II — Mechanistic Analysis, Contradictions & Validation Matrix",
            },
        )
        self._safety_gate = BiosafetyPolicyGate()
        self._sandbox_profile = build_vibe_sandbox_profile()

    @property
    def manifest(self) -> DomainManifest:
        return self._manifest

    @property
    def safety_gate(self) -> BiosafetyPolicyGate:
        return self._safety_gate

    @property
    def sandbox_profile(self) -> SandboxProfile:
        return self._sandbox_profile

    def default_roster(self) -> list[AgentProfile]:
        return [
            AgentProfile(
                agent_id="structural_biologist",
                name="Dr. Structural Bio",
                role_title="Structural & Molecular Biologist",
                specialty="Protein interfaces, allostery, latency programs, residue/strain numbering",
                home_zone="pathway_board",
                role="formal_theorist",
                avatar_color="#34d399",
                initials="SB",
            ),
            AgentProfile(
                agent_id="biochemist_modeler",
                name="Dr. Quant Bio",
                role_title="Biochemist & Quantitative Modeler",
                specialty="Kinetics, ODE sensitivity, metabolic flux (COBRApy), cheminformatics (RDKit)",
                home_zone="insilico_lab",
                role="computational",
                avatar_color="#60a5fa",
                initials="QB",
            ),
            AgentProfile(
                agent_id="systems_immunologist",
                name="Dr. Systems Immuno",
                role_title="Cellular, Immunology & Virology Mechanist",
                specialty="Signaling cascades, tumor microenvironment, single-cell vs. bulk omics caveats",
                home_zone="bio_library",
                role="phenomenologist",
                avatar_color="#a78bfa",
                initials="SI",
            ),
            AgentProfile(
                agent_id="referee",
                name="Dr. Confounder Referee",
                role_title="Adversarial Referee & Experimentalist",
                specialty="Dominant confounders, off-target counter-screens, abort thresholds, failure modes",
                home_zone="podium",
                role="referee",
                avatar_color="#f87171",
                initials="CR",
            ),
            AgentProfile(
                agent_id="scholar_1",
                name="Dr. Wildcard Fellow",
                role_title="Roaming Postdoc (Evolutionary & Structural)",
                specialty="Cross-species comparisons, isoform quirks, alternative mechanistic hypotheses",
                home_zone="scholars_commons",
                role="scholar",
                is_scholar=True,
                avatar_color="#fbbf24",
                initials="WF",
            ),
            AgentProfile(
                agent_id="scholar_2",
                name="Dr. Assay Rescue Fellow",
                role_title="Roaming Postdoc (Systems & Assay Rescue)",
                specialty="Repairing failing kinetic/sensitivity scripts and bridging experimental deadlocks",
                home_zone="scholars_commons",
                role="repair_scholar",
                is_scholar=True,
                avatar_color="#38bdf8",
                initials="AR",
            ),
        ]

    def role_fallbacks(self) -> Mapping[str, tuple[str, ...]]:
        return {
            "formal_theorist": ("computational", "phenomenologist"),
            "computational": ("formal_theorist", "phenomenologist"),
            "phenomenologist": ("formal_theorist", "computational"),
            "scholar": ("formal_theorist", "phenomenologist"),
            "repair_scholar": ("computational", "formal_theorist"),
            "referee": (),
        }

    def preset_scenarios(self) -> Mapping[str, Any]:
        return get_preset_scenarios()

    def is_preset_scenario(self, scenario_key: str) -> bool:
        return is_preset_scenario(scenario_key)

    def get_blueprint(self, scenario_key: str, problem: str) -> dict[str, Any]:
        return get_benchmark_blueprint(scenario_key, problem)

    def get_custom_scaffold(self, problem: str) -> dict[str, Any]:
        return get_custom_problem_scaffold(problem)

    def detect_toolchains(self) -> dict[str, Any]:
        return {"bio_compute": _probe_bio_compute()}

    def build_phase0_spec_system_prompt(self, author_name: str, role_title: str) -> str:
        return build_bio_phase0_spec_system_prompt(author_name, role_title)

    def build_phase0_spec_prompt(self, *args: Any, **kwargs: Any) -> str:
        return build_bio_phase0_spec_prompt(*args, **kwargs)

    def parse_constraint_spec(self, *args: Any, **kwargs: Any) -> VibeConstraintSpec | None:
        return parse_bio_constraint_spec_payload(*args, **kwargs)

    async def evaluate_constraint_spec_async(self, *args: Any, **kwargs: Any) -> Any:
        return await evaluate_bio_proposal_against_spec_async(*args, **kwargs)

    def deserialize_evidence_dag(self, raw: dict[str, Any]) -> MechanismDAG:
        return deserialize_mechanism_dag(raw)

    def build_lemma_plan_prompt(self, *args: Any, **kwargs: Any) -> str:
        return build_bio_lemma_plan_prompt(*args, **kwargs)

    def parse_lemma_plan_payload(self, *args: Any, **kwargs: Any) -> MechanismDAG | None:
        return parse_bio_lemma_plan_payload(*args, **kwargs)

    def build_lemma_prove_prompt(self, *args: Any, **kwargs: Any) -> str:
        return build_bio_lemma_prove_prompt(*args, **kwargs)

    async def verify_lemma_node_async(self, *args: Any, **kwargs: Any) -> Any:
        return await verify_bio_lemma_node_async(*args, **kwargs)

    def assign_methodology_tracks(self, role_map: dict[str, str]) -> dict[str, Any]:
        return dict(assign_bio_methodology_tracks(role_map))

    def methodology_track_instruction(self, track: Any) -> str:
        return bio_methodology_track_instruction(str(track))

    async def run_triangulation_async(self, *args: Any, **kwargs: Any) -> Any:
        return await run_bio_triangulation_async(*args, **kwargs)

    async def fetch_literature(
        self,
        query: str,
        *,
        max_results: int = 4,
    ) -> list[Any]:
        return await fetch_bio_literature(query, max_results=max_results)

    async def fetch_literature_ex(
        self,
        query: str,
        *,
        max_results: int = 4,
    ) -> BioLiteratureFetchResult:
        return await fetch_bio_literature_ex(query, max_results=max_results)

    def build_ste100_fallback(
        self,
        session: Any,
        winner: Any,
        final_verif: VerificationArtifact,
    ) -> str:
        return build_vibe_ste100_fallback(session, winner, final_verif)

    def build_paper_fallback(
        self,
        session: Any,
        winner: Any,
        final_verif: VerificationArtifact,
    ) -> str:
        return build_vibe_paper_fallback(session, winner, final_verif)

    def seed_defaults(self, store: Any) -> bool:
        return seed_vibe_defaults(store, self.default_roster())

    def static_dir(self) -> Path | None:
        try:
            traversable = resources.files("vibe_bio").joinpath("static")
            if traversable.is_dir():
                return Path(_STATIC_EXIT_STACK.enter_context(resources.as_file(traversable)))
        except (ModuleNotFoundError, FileNotFoundError):
            pass
        fallback = Path(__file__).resolve().parent / "static"
        return fallback if fallback.is_dir() else None

    async def verify_proposal(
        self,
        sympy_code: str,
        *,
        cadabra_code: str = "",
        lean4_code: str = "",
        timeout_seconds: float | None = None,
        repair_attempts: int = 0,
        patched_by: str | None = None,
        **kwargs: Any,
    ) -> VerificationArtifact:
        """Delegate verification to the 3-pillar VIBE suite (maps core sympy_code -> bio_compute)."""
        del cadabra_code, lean4_code
        raw = await run_bio_verification_suite_async(
            sympy_code,
            entities=kwargs.get("entities", ()),
            citations=kwargs.get("citations", ()),
            validation_plan=kwargs.get("validation_plan"),
            payload=kwargs.get("payload"),
            session_id=str(kwargs.get("session_id", "vibe-session")),
            phase=str(kwargs.get("phase", "phase2_verify")),
            expected_taxid=kwargs.get("expected_taxid", 9606),
            gateway=kwargs.get("gateway"),
            safety_gate=self._safety_gate,
            timeout_seconds=timeout_seconds or self._sandbox_profile.default_timeout_seconds,
            repair_attempts=repair_attempts,
            patched_by=patched_by,
        )
        return VerificationArtifact.model_validate(raw.model_dump())
