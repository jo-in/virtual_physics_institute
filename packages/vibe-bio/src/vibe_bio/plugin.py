"""VibeDomainPlugin scaffold for Virtual Institute of Bio Engineering."""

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

from .safety import BiosafetyPolicyGate

VIBE_ZONES: tuple[ZoneSpec, ...] = (
    ZoneSpec(zone_id="lit_vault", label="PubMed & BioRxiv Vault", slots=[{"x": 60, "y": 92}]),
    ZoneSpec(zone_id="seq_design", label="Sequence Design Bench", slots=[{"x": 352, "y": 92}]),
    ZoneSpec(zone_id="bio_commons", label="Fellows' Commons", slots=[{"x": 250, "y": 230}]),
    ZoneSpec(zone_id="sim_bench", label="In-Silico Simulation Lab", slots=[{"x": 60, "y": 356}]),
    ZoneSpec(zone_id="ibc_review", label="IBC Biosafety Podium", slots=[{"x": 352, "y": 356}]),
)

VIBE_RUBRIC_AXES: tuple[RubricAxisSpec, ...] = (
    RubricAxisSpec(axis_id="biological_viability", label="Biological Viability", weight=1.0),
    RubricAxisSpec(axis_id="experimental_feasibility", label="Experimental Feasibility", weight=1.0),
    RubricAxisSpec(axis_id="biosafety_compliance", label="Biosafety Compliance", weight=1.5),
    RubricAxisSpec(axis_id="novelty", label="Scientific Novelty", weight=1.0),
)


class VibeDomainPlugin:
    """Minimal installable DomainPlugin skeleton for VIBE (Bio Engineering)."""

    def __init__(self) -> None:
        self._manifest = DomainManifest(
            domain_id="vibe",
            display_name="Virtual Institute of Bio Engineering",
            short_name="VIBE",
            description="Multi-agent bioengineering deliberation platform with fail-closed biosafety gates.",
            namespace_prefix="vibe",
            zones=list(VIBE_ZONES),
            rubric_axes=list(VIBE_RUBRIC_AXES),
            ai_disclaimer=(
                "AI-generated bioengineering designs require independent computational validation "
                "and Institutional Biosafety Committee (IBC) approval prior to any wet-lab execution."
            ),
            report_section_headers={
                "spec": "Phase 0 Biological Constraint Spec",
                "part1": "Part I — Plain-Language Bioengineering Summary",
                "part2": "Part II — Technical Bioengineering Design Report",
            },
        )
        self._safety_gate = BiosafetyPolicyGate()
        self._sandbox_profile = SandboxProfile(
            domain_id="vibe",
            allowed_modules=frozenset({"math", "statistics", "json", "numpy", "scipy", "Bio", "cobra"}),
            probe_modules=("numpy",),
            default_timeout_seconds=15.0,
        )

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
                agent_id="protein_engineer",
                name="Dr. Frances Arnold (Sim)",
                role_title="Protein & Pathway Engineer",
                specialty="Enzyme design, directed evolution, metabolic flux",
                home_zone="seq_design",
                role="formal_theorist",
                avatar_color="#34d399",
                initials="PE",
            ),
            AgentProfile(
                agent_id="comp_biologist",
                name="Dr. Comp Bio",
                role_title="Computational Biologist",
                specialty="FBA, structural modeling, sequence verification",
                home_zone="sim_bench",
                role="computational",
                avatar_color="#60a5fa",
                initials="CB",
            ),
            AgentProfile(
                agent_id="biosafety_officer",
                name="Dr. IBC Reviewer",
                role_title="Biosafety & Adversarial Reviewer",
                specialty="Dual-use screening, containment, failure modes",
                home_zone="ibc_review",
                role="referee",
                avatar_color="#f87171",
                initials="IB",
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
