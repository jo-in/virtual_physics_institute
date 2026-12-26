"""ChemistryDomainPlugin scaffold for Virtual Chemistry Institute."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentic_science_core.contracts import (
    DomainManifest,
    RubricAxisSpec,
    SandboxProfile,
    ZoneSpec,
)
from agentic_science_core.schemas import AgentProfile

from .safety import ChemSafetyPolicyGate

CHEMISTRY_ZONES: tuple[ZoneSpec, ...] = (
    ZoneSpec(zone_id="lit_bench", label="Literature & Spectra Vault", slots=[{"x": 60, "y": 92}]),
    ZoneSpec(zone_id="retrosynthesis", label="Retrosynthesis Studio", slots=[{"x": 352, "y": 92}]),
    ZoneSpec(zone_id="catalyst_commons", label="Catalysis Commons", slots=[{"x": 250, "y": 230}]),
    ZoneSpec(zone_id="comp_chem", label="Computational Chem Lab", slots=[{"x": 60, "y": 356}]),
    ZoneSpec(zone_id="safety_review", label="Hazmat & Safety Podium", slots=[{"x": 352, "y": 356}]),
)

CHEMISTRY_RUBRIC_AXES: tuple[RubricAxisSpec, ...] = (
    RubricAxisSpec(axis_id="synthetic_feasibility", label="Synthetic Feasibility", weight=1.0),
    RubricAxisSpec(axis_id="mechanistic_validity", label="Mechanistic Validity", weight=1.0),
    RubricAxisSpec(axis_id="green_safety_profile", label="Green & Safety Profile", weight=1.5),
    RubricAxisSpec(axis_id="experimental_testability", label="Experimental Testability", weight=1.0),
)


class ChemistryDomainPlugin:
    """Minimal installable DomainPlugin skeleton for VCI (Chemistry)."""

    def __init__(self) -> None:
        self._manifest = DomainManifest(
            domain_id="chemistry",
            display_name="Virtual Chemistry Institute",
            short_name="VCI",
            description="Multi-agent chemistry deliberation platform with fail-closed hazmat safety gates.",
            namespace_prefix="vci",
            zones=list(CHEMISTRY_ZONES),
            rubric_axes=list(CHEMISTRY_RUBRIC_AXES),
            ai_disclaimer=(
                "AI-generated synthetic routes and thermochemical estimates must be independently "
                "verified and reviewed for chemical safety (SDS/EHS) prior to laboratory work."
            ),
            report_section_headers={
                "spec": "Phase 0 Chemical Constraint Spec",
                "part1": "Part I — Plain-Language Chemistry Summary",
                "part2": "Part II — Technical Synthesis & Mechanism Report",
            },
        )
        self._safety_gate = ChemSafetyPolicyGate()
        self._sandbox_profile = SandboxProfile(
            domain_id="chemistry",
            allowed_modules=frozenset({"math", "statistics", "json", "numpy", "scipy", "rdkit"}),
            probe_modules=("numpy",),
            default_timeout_seconds=15.0,
        )

    @property
    def manifest(self) -> DomainManifest:
        return self._manifest

    @property
    def safety_gate(self) -> ChemSafetyPolicyGate:
        return self._safety_gate

    @property
    def sandbox_profile(self) -> SandboxProfile:
        return self._sandbox_profile

    def default_roster(self) -> list[AgentProfile]:
        return [
            AgentProfile(
                agent_id="organic_chemist",
                name="Dr. Synthetic Chemist",
                role_title="Retrosynthesis & Catalysis Lead",
                specialty="Organic synthesis, stereoselectivity, catalysis",
                home_zone="retrosynthesis",
                role="formal_theorist",
                avatar_color="#60a5fa",
                initials="SC",
            ),
            AgentProfile(
                agent_id="comp_chemist",
                name="Dr. Comp Chemist",
                role_title="Cheminformatics & Quantum Chem",
                specialty="RDKit validation, conformers, energetics",
                home_zone="comp_chem",
                role="computational",
                avatar_color="#34d399",
                initials="CC",
            ),
            AgentProfile(
                agent_id="ehs_referee",
                name="Dr. Safety Referee",
                role_title="Chemical Safety & Adversarial Reviewer",
                specialty="Hazmat screening, side reactions, yield bottlenecks",
                home_zone="safety_review",
                role="referee",
                avatar_color="#f87171",
                initials="SR",
            ),
        ]

    def role_fallbacks(self) -> Mapping[str, tuple[str, ...]]:
        return {
            "formal_theorist": ("computational",),
            "computational": ("formal_theorist",),
            "phenomenologist": ("formal_theorist",),
            "scholar": ("formal_theorist",),
            "repair_scholar": ("computational", "formal_theorist"),
            "referee": (),
        }

    def preset_scenarios(self) -> Mapping[str, Any]:
        return {}
