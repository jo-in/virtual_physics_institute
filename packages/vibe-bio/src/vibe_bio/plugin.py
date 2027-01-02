"""VibeDomainPlugin for Virtual Institute of Bio Engineering (VIBE)."""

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
from agentic_science_core.evals.schemas import GradeOutcome
from agentic_science_core.schemas import AgentProfile, VerificationArtifact
from agentic_science_sandbox.sandbox import get_verifier_mode
from pydantic import ValidationError

from .constraint_spec import (
    VibeConstraintSpec,
    build_bio_phase0_spec_prompt,
    build_bio_phase0_spec_system_prompt,
    evaluate_bio_proposal_against_spec_async,
    parse_bio_constraint_spec_payload,
    validate_bio_constraint_spec,
)
from .evals import grade_bio_submission_async
from .literature import (
    BioLiteratureFetchResult,
    BioPaperExtraction,
    extract_bio_reference_source,
    fetch_bio_literature,
    fetch_bio_literature_ex,
    format_bio_literature_grounding,
    register_bio_url_resolvers,
)
from .mechanism_dag import (
    MechanismDAG,
    build_bio_lemma_plan_prompt,
    build_bio_lemma_prove_prompt,
    build_round2_continuation_plan,
    deserialize_mechanism_dag,
    parse_bio_lemma_plan_payload,
    verify_bio_lemma_node_async,
)
from .payloads import VIBE_BLOCK_FIELDS, VIBE_JSON_SCHEMAS
from .report_fallback import build_vibe_paper_fallback, build_vibe_ste100_fallback
from .router import build_vibe_router
from .safety import BiosafetyPolicyGate, build_default_biosafety_gate
from .sandbox_plugin import _probe_bio_compute, run_bio_compute
from .sandbox_profile import build_vibe_sandbox_profile
from .scenarios import (
    get_benchmark_blueprint,
    get_custom_problem_scaffold,
    get_preset_scenarios,
    is_preset_scenario,
)
from .schemas import CanonicalBioEntity, ExperimentalValidationPlan
from .scoring import apply_bio_verification_strength, compute_bio_proposal_reward
from .seeds import seed_vibe_defaults
from .triangulation import (
    assign_bio_methodology_tracks,
    bio_methodology_track_instruction,
    run_bio_triangulation_async,
)
from .verifiers.bio_kb_verifier import extract_canonical_entities_from_text
from .verifiers.suite import run_bio_verification_suite_async

_STATIC_EXIT_STACK = ExitStack()

VIBE_ZONES: tuple[ZoneSpec, ...] = (
    ZoneSpec(
        zone_id="library",
        label="Bio Literature Library",
        description="Literature grounding, citation checks, and contradiction mapping.",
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
        label="Pathway & Mechanism Board",
        description="Causal MechanismDAG synthesis, latency/species typing, and sequence alignment.",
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
        label="Postdocs' Commons",
        description="Cross-stage evolutionary analogies, wildcard hypotheses, and script rescue.",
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
        label="In-Silico Lab",
        description="Zero-egress kinetic/ODE sensitivity, Biopython, and RDKit verification.",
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
        label="Referee & IBC Podium",
        description="Confounder critique, abort-threshold review, rubric voting, and safety sign-off.",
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
        description="Verified UniProt/HGNC/PDB/AlphaFold/ChEMBL identifiers, latency/species typing, and citations.",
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
        register_bio_url_resolvers()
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
        self._safety_gate = build_default_biosafety_gate()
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
                home_zone="chalkboard",
                role="formal_theorist",
                avatar_color="#34d399",
                initials="SB",
            ),
            AgentProfile(
                agent_id="biochemist_modeler",
                name="Dr. Quant Bio",
                role_title="Biochemist & Quantitative Modeler",
                specialty="Kinetics, ODE sensitivity, thermodynamics, Biopython, cheminformatics (RDKit)",
                home_zone="compute_lab",
                role="computational",
                avatar_color="#60a5fa",
                initials="QB",
            ),
            AgentProfile(
                agent_id="systems_immunologist",
                name="Dr. Systems Immuno",
                role_title="Cellular, Immunology & Virology Mechanist",
                specialty="Signaling cascades, tumor microenvironment, single-cell vs. bulk omics caveats",
                home_zone="library",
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
        if get_verifier_mode() == "remote":
            from agentic_science_core.remote_client import fetch_remote_toolchains

            return fetch_remote_toolchains(fallback_provers=("bio_compute",))
        return {"bio_compute": _probe_bio_compute()}

    def compute_step_runner(self) -> Callable[..., Any]:
        return run_bio_compute

    def proposal_prompt_instructions(self) -> str:
        return (
            "BIOENGINEERING PROPOSAL REQUIREMENTS:\n"
            "- Write a quantitative Python verification script in `sympy_code` (using numpy/scipy/sympy/mpmath/Bio/rdkit "
            "or `import vibe_sandbox_helpers` for offline FBA stoichiometry, dimensional, thermodynamic, primer, ORF/mutation, "
            "and SMILES/PAINS/warhead checks) assigning the primary quantitative observable to `RESULT_METRIC` with non-trivial assertions.\n"
            "- Populate `canonical_entities` with verified registry entries (UniProt, HGNC, NCBI_Tax, PDB, AlphaFold, PubChem, ChEMBL).\n"
            "- Populate `citations` with real PMID/DOI strings (e.g. 'PMID:...').\n"
            "- Populate `validation_plan` with assay_type, model_system, perturbation, positive_control, "
            "negative_control, dominant_confounder, distinct disambiguating_control, quantitative_readout, "
            "falsification_criterion, numeric abort_threshold, target_step_id (when a MechanismDAG is active), "
            "planned_sample_size, target_effect_size, and executable power_analysis_code."
        )

    def block_fields(self) -> Mapping[str, tuple[str, ...]]:
        return VIBE_BLOCK_FIELDS

    def json_schemas(self) -> Mapping[str, dict[str, Any]]:
        return VIBE_JSON_SCHEMAS

    def validate_constraint_spec(self, raw: dict[str, Any]) -> VibeConstraintSpec:
        return validate_bio_constraint_spec(raw)

    def deserialize_constraint_spec(self, raw: dict[str, Any]) -> VibeConstraintSpec:
        return VibeConstraintSpec.model_validate(raw)

    def apply_verification_strength(
        self,
        artifact: VerificationArtifact,
        latex: str = "",
    ) -> VerificationArtifact:
        return apply_bio_verification_strength(artifact, latex)

    def score_proposal_reward(self, proposal: Any) -> float:
        return compute_bio_proposal_reward(proposal)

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

    def apply_dbtl_outcome(self, dag: MechanismDAG, outcome: Any, spec: Any = None) -> Any:
        """Apply a DBTL ExperimentOutcome to a MechanismDAG and return a Round2ContinuationPlan."""
        return build_round2_continuation_plan(dag, outcome, spec=spec)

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

    def format_literature_grounding(self, extractions: list[Any], problem: str) -> str:
        return format_bio_literature_grounding(extractions, problem)

    async def extract_reference_source(self, paper: Any) -> BioPaperExtraction | None:
        return await extract_bio_reference_source(paper)

    def deserialize_reference_extraction(self, data: dict[str, Any]) -> BioPaperExtraction:
        return BioPaperExtraction.model_validate(data)

    async def grade_eval_submission_async(self, *args: Any, **kwargs: Any) -> GradeOutcome:
        return await grade_bio_submission_async(*args, **kwargs)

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

    def extra_migrations(self) -> list[tuple[str, str]]:
        return []

    def extra_routers(
        self,
        *,
        get_store: Any,
        require_admin: Any,
        require_api_access: Any,
    ) -> list[Any]:
        return [
            build_vibe_router(
                get_store=get_store,
                require_admin=require_admin,
                require_api_access=require_api_access,
                safety_gate=self._safety_gate,
            )
        ]

    def static_dir(self) -> Path | None:
        try:
            traversable = resources.files("vibe_bio").joinpath("static")
            if traversable.is_dir():
                return Path(_STATIC_EXIT_STACK.enter_context(resources.as_file(traversable)))
        except (ModuleNotFoundError, FileNotFoundError):
            pass
        fallback = Path(__file__).resolve().parent / "static"
        return fallback if fallback.is_dir() else None

    @staticmethod
    def _coerce_entities(raw: Any) -> list[CanonicalBioEntity]:
        if not isinstance(raw, (list, tuple)):
            return []
        parsed: list[CanonicalBioEntity] = []
        for item in raw:
            if isinstance(item, CanonicalBioEntity):
                parsed.append(item)
            elif isinstance(item, Mapping):
                try:
                    parsed.append(CanonicalBioEntity.model_validate(item))
                except ValidationError:
                    continue
        return parsed

    @staticmethod
    def _coerce_validation_plan(raw: Any) -> ExperimentalValidationPlan | None:
        if raw is None:
            return None
        if isinstance(raw, ExperimentalValidationPlan):
            return raw
        if isinstance(raw, Mapping):
            try:
                return ExperimentalValidationPlan.model_validate(raw)
            except ValidationError:
                return None
        return None

    @staticmethod
    def _infer_expected_taxid(
        kwargs: Mapping[str, Any],
        dp: Mapping[str, Any],
        entities: list[CanonicalBioEntity],
    ) -> int | None:
        """Infer expected host NCBI TaxID from explicit kwargs, domain payload, spec, or entities."""
        import re as _re

        def _pos_int(val: Any) -> int | None:
            if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                return val
            if isinstance(val, str):
                s = val.strip()
                if s.isdigit():
                    parsed = int(s)
                    return parsed if parsed > 0 else None
                m = _re.fullmatch(r"NCBI_Tax[:\s]+(\d+)", s, _re.IGNORECASE)
                if m:
                    parsed = int(m.group(1))
                    return parsed if parsed > 0 else None
            return None

        def _is_viral_label(text: str) -> bool:
            low = text.lower()
            if "virus" in low or "viral" in low or "phage" in low:
                return True
            return bool(_re.search(r"\b(?:ebv|hsv|cmv|hiv|hpv|hbv|hcv|sars|mers|kshv)\b", low))

        if "expected_taxid" in kwargs:
            explicit = kwargs["expected_taxid"]
            if explicit is None:
                return None
            parsed = _pos_int(explicit)
            if parsed is not None:
                return parsed

        dp_tid = _pos_int(dp.get("expected_taxid"))
        if dp_tid is not None:
            return dp_tid

        spec = kwargs.get("constraint_spec")
        if spec is not None:
            spec_tid = _pos_int(getattr(spec, "ncbi_taxid", None))
            if spec_tid is not None:
                return spec_tid
            conventions = getattr(spec, "conventions", None)
            if isinstance(conventions, Mapping):
                for key, val in conventions.items():
                    key_l = str(key).lower()
                    val_s = str(val)
                    if _is_viral_label(f"{key_l} {val_s}"):
                        continue
                    m = _re.search(r"NCBI_Tax[:\s]+(\d+)", val_s, _re.IGNORECASE)
                    if m:
                        conv_tid = _pos_int(m.group(1))
                        if conv_tid is not None:
                            return conv_tid
                    if "taxid" in key_l or "ncbi_tax" in key_l:
                        conv_tid = _pos_int(val_s)
                        if conv_tid is not None:
                            return conv_tid
            spec_entities = getattr(spec, "canonical_entities", None)
            if isinstance(spec_entities, (list, tuple)):
                spec_host_tids: list[int] = []
                for se in spec_entities:
                    reg = str(getattr(se, "registry", "")).lower()
                    etype = str(getattr(se, "entity_type", "")).lower()
                    sname = str(getattr(se, "symbol_or_name", "")).lower()
                    if reg == "ncbi_tax" and etype != "virus_strain" and not _is_viral_label(sname):
                        tid = _pos_int(getattr(se, "accession", None))
                        if tid is not None and tid not in spec_host_tids:
                            spec_host_tids.append(tid)
                if len(spec_host_tids) == 1:
                    return spec_host_tids[0]

        prop_host_tids: list[int] = []
        for ent in entities:
            sname = ent.symbol_or_name.lower()
            if (
                ent.registry.lower() == "ncbi_tax"
                and ent.entity_type != "virus_strain"
                and not _is_viral_label(sname)
            ):
                tid = _pos_int(ent.accession)
                if tid is not None and tid not in prop_host_tids:
                    prop_host_tids.append(tid)
        if len(prop_host_tids) == 1:
            return prop_host_tids[0]
        return None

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
        proposal = kwargs.get("proposal")
        domain_payload = getattr(proposal, "domain_payload", None)
        dp: Mapping[str, Any] = domain_payload if isinstance(domain_payload, Mapping) else {}

        raw_entities = kwargs.get("entities")
        if raw_entities is None:
            raw_entities = dp.get("canonical_entities") or dp.get("entities")
        entities = self._coerce_entities(raw_entities)
        if not entities:
            payload = kwargs.get("payload")
            payload_text = str(payload) if payload else ""
            prop_text = str(getattr(proposal, "title", "") or "") + " " + str(
                getattr(proposal, "falsifiable_prediction", "") or ""
            )
            entities = extract_canonical_entities_from_text(sympy_code, payload_text, prop_text)

        raw_citations = kwargs.get("citations")
        if raw_citations is None:
            raw_citations = dp.get("citations", ())
        citations = [str(c).strip() for c in (raw_citations or ()) if str(c).strip()]

        has_explicit_plan = "validation_plan" in kwargs
        raw_plan = kwargs.get("validation_plan") if has_explicit_plan else dp.get("validation_plan")
        validation_plan = self._coerce_validation_plan(raw_plan)
        require_plan = bool(
            kwargs.get(
                "require_validation_plan",
                proposal is not None or has_explicit_plan or raw_plan is not None,
            )
        )

        effective_payload = kwargs.get("payload")
        if effective_payload is None:
            if proposal is not None and hasattr(proposal, "model_dump"):
                effective_payload = proposal.model_dump()
            else:
                effective_payload = {"compute_code": sympy_code}

        effective_taxid = self._infer_expected_taxid(kwargs, dp, entities)

        raw = await run_bio_verification_suite_async(
            sympy_code,
            entities=entities,
            citations=citations,
            validation_plan=validation_plan,
            require_validation_plan=require_plan,
            papers=kwargs.get("papers", ()),
            mechanism_dag=kwargs.get("mechanism_dag"),
            enforce_quantitative_completeness=bool(kwargs.get("enforce_quantitative_completeness", False)),
            run_sensitivity_sweep=bool(kwargs.get("run_sensitivity_sweep", True)),
            payload=effective_payload,
            session_id=str(kwargs.get("session_id", "vibe-session")),
            phase=str(kwargs.get("phase", "phase2_verify")),
            expected_taxid=effective_taxid,
            gateway=kwargs.get("gateway"),
            safety_gate=self._safety_gate,
            timeout_seconds=timeout_seconds or self._sandbox_profile.default_timeout_seconds,
            repair_attempts=repair_attempts,
            patched_by=patched_by,
        )
        return VerificationArtifact.model_validate(raw.model_dump())
