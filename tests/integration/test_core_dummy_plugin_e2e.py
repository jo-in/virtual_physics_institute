"""End-to-end Core domain-independence test using a minimal non-physics EchoDomainPlugin."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from agentic_science_core.contracts import (
    DomainManifest,
    RubricAxisSpec,
    SandboxProfile,
    ZoneSpec,
)
from agentic_science_core.orchestrator import DeliberationSession
from agentic_science_core.persistence import PersistenceStore
from agentic_science_core.safety import NoOpSafetyPolicyGate
from agentic_science_core.schemas import (
    AgentProfile,
    LiteratureReference,
    PhaseId,
    Proposal,
    ProverCheckResult,
    VerificationArtifact,
)


class _EchoDomainPlugin:
    """Minimal ~60-line non-physics DomainPlugin proving Core operates without Physics."""

    def __init__(self) -> None:
        self.verify_calls: int = 0
        self.literature_calls: int = 0
        self._manifest = DomainManifest(
            domain_id="echo",
            display_name="Echo Research Institute",
            short_name="ECHO",
            description="Minimal toy domain proving Agentic Science Core has zero physics coupling.",
            namespace_prefix="echo",
            zones=[
                ZoneSpec(zone_id="desk", label="Research Desk", slots=[{"x": 60, "y": 92}]),
                ZoneSpec(zone_id="bench", label="Test Bench", slots=[{"x": 200, "y": 200}]),
                ZoneSpec(zone_id="review_room", label="Review Room", slots=[{"x": 352, "y": 356}]),
            ],
            rubric_axes=[
                RubricAxisSpec(axis_id="clarity", label="Clarity", weight=1.0),
                RubricAxisSpec(axis_id="rigor", label="Rigor", weight=2.0),
            ],
            ai_disclaimer="Echo domain toy disclaimer.",
            report_section_headers={
                "spec": "Phase 0 Echo Constraint Spec",
                "part1": "Echo Plain-Language Summary",
                "part2": "Echo Technical Report",
            },
        )
        self._safety_gate = NoOpSafetyPolicyGate()
        self._sandbox_profile = SandboxProfile(domain_id="echo")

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
        return [
            AgentProfile(
                agent_id="echo_lead",
                name="Dr. Echo Lead",
                role_title="Lead Researcher",
                specialty="Hypothesis generation",
                home_zone="desk",
                role="formal_theorist",
                avatar_color="#60a5fa",
                initials="EL",
            ),
            AgentProfile(
                agent_id="echo_tester",
                name="Dr. Echo Tester",
                role_title="Verification Specialist",
                specialty="Automated verification",
                home_zone="bench",
                role="computational",
                avatar_color="#34d399",
                initials="ET",
            ),
            AgentProfile(
                agent_id="echo_reviewer",
                name="Dr. Echo Reviewer",
                role_title="Independent Reviewer",
                specialty="Adversarial review",
                home_zone="review_room",
                role="referee",
                avatar_color="#f87171",
                initials="ER",
            ),
        ]

    def role_fallbacks(self) -> Mapping[str, tuple[str, ...]]:
        return {
            "formal_theorist": ("computational",),
            "phenomenologist": ("formal_theorist",),
            "scholar": ("formal_theorist",),
            "repair_scholar": ("computational", "formal_theorist"),
            "computational": ("formal_theorist",),
            "referee": (),
        }

    def preset_scenarios(self) -> Mapping[str, Any]:
        return {"echo_toy": {"key": "echo_toy", "title": "Echo Toy Problem"}}

    def is_preset_scenario(self, scenario_key: str) -> bool:
        return scenario_key == "echo_toy"

    def get_blueprint(self, scenario_key: str, problem: str) -> dict[str, Any]:
        del scenario_key
        base_prop = {
            "proposal_id": "E1",
            "author_id": "echo_lead",
            "author_name": "Dr. Echo Lead",
            "is_wildcard_scholar": False,
            "title": f"Echo Derivation: {problem[:40]}",
            "physical_regime": "Echo synthetic regime",
            "assumptions": ["Bounded echo signal."],
            "core_ansatz_latex": "y(t) = a t + b",
            "steps": [{"step_number": 1, "statement": "Linear echo law.", "latex": "y(t) = a t + b"}],
            "limiting_cases": ["t -> 0 gives y = b"],
            "falsifiable_prediction": "Slope equals a within 1%.",
            "sympy_code": "echo_ok = True",
            "cadabra_code": "",
            "lean4_code": "",
        }
        return {
            "arxiv_query": "echo synthetic benchmark",
            "fallback_papers": [],
            "proposals_gen1": [
                base_prop,
                {
                    **base_prop,
                    "proposal_id": "E2",
                    "author_id": "echo_tester",
                    "author_name": "Dr. Echo Tester",
                    "title": f"Echo Alternative: {problem[:36]}",
                },
            ],
            "gen2_refined_proposal": {
                **base_prop,
                "proposal_id": "E3",
                "title": f"Echo Refined: {problem[:40]}",
            },
            "critiques": [],
            "rebuttal": {"response": "Verified.", "resolution_note": "Closed."},
            "audit_flags": [],
            "votes": [
                {
                    "target_proposal_id": "E1",
                    "clarity": 9.0,
                    "rigor": 9.5,
                    "rationale": "Clear and rigorous.",
                },
                {
                    "target_proposal_id": "E2",
                    "clarity": 8.0,
                    "rigor": 8.5,
                    "rationale": "Solid alternative.",
                },
            ],
            "report_title": f"Echo Report: {problem[:48]}",
            "ste100_report": "Echo plain-language summary of linear scaling.",
            "technical_paper": "Echo technical derivation of y(t) = a*t + b.",
        }

    def score_proposal_reward(self, proposal: Proposal) -> float:
        return 0.9 if proposal.verification.status == "VERIFIED" else 0.1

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
        del cadabra_code, lean4_code, timeout_seconds
        self.verify_calls += 1
        return VerificationArtifact(
            code=sympy_code,
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            stdout="echo_verifier: PASS",
            stderr="",
            repair_attempts=repair_attempts,
            patched_by=patched_by,
            prover_results=[
                ProverCheckResult(
                    prover="echo_checker",
                    status="VERIFIED",
                    engine_used="echo-inprocess",
                    code=sympy_code,
                    stdout="echo_verifier: PASS",
                )
            ],
        )

    async def fetch_literature(
        self,
        query: str,
        *,
        max_results: int = 5,
    ) -> list[LiteratureReference]:
        del query, max_results
        self.literature_calls += 1
        return [
            LiteratureReference(
                arxiv_id="echo:2026-001",
                title="Foundational Echo Benchmark Paper",
                authors=["A. Echo"],
                published="2026-01-01",
                primary_category="echo",
                summary="Toy reference fetched via EchoDomainPlugin.",
                url="https://example.org/echo/2026-001",
            )
        ]


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("search_mode", ["mcts", "beam_search"])
async def test_core_runs_full_deliberation_with_dummy_echo_plugin(
    tmp_path: Path,
    search_mode: str,
) -> None:
    plugin = _EchoDomainPlugin()
    store = PersistenceStore(
        f"sqlite:///{tmp_path / f'echo_{search_mode}.db'}",
        domain_plugin=plugin,
        seed_defaults=False,
    )
    try:
        assert store.table_prefix == "echo_"

        # Verify zero vpi_* tables were created in the Echo store.
        with store.connection() as conn:
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
        assert "echo_sessions" in tables
        assert not any(t.startswith("vpi_") for t in tables)

        session = DeliberationSession(
            problem="Establish linear echo scaling y(t) = a*t + b",
            scenario_key="echo_toy",
            budget_per_agent=10,
            max_generations=1,
            search_mode=search_mode,  # type: ignore[arg-type]
            mcts_rollouts=1,
            beam_width=1,
            store=store,
            pace_seconds=0.0,
            domain_plugin=plugin,
        )
        await session.run_all()

        assert session.phase == PhaseId.COMPLETED
        assert plugin.verify_calls >= 1
        assert plugin.literature_calls == 1
        assert session.report is not None
        assert session.report.ai_disclaimer == "Echo domain toy disclaimer."
        assert "Echo Technical Report" in session.report.to_combined_markdown()
        assert "Echo Plain-Language Summary" in session.report.to_combined_markdown()

        # Verify custom 2-axis rubric votes were recorded on the session.
        assert session.votes
        assert all(set(v.axes.keys()) == {"clarity", "rigor"} for v in session.votes)

        # Verify all emitted agent zones belong to Echo's custom zones (never physics zones).
        valid_echo_zones = {"desk", "bench", "review_room"}
        moved_zones = {
            ev.payload["zone"] for ev in session.events if ev.event_type == "agent_moved"
        }
        assert moved_zones
        assert moved_zones.issubset(valid_echo_zones)

        # Verify SSE event log replay and full restart hydration with EchoDomainPlugin.
        persisted_events = store.load_events(session.session_id)
        assert len(persisted_events) == len(session.events)
        assert persisted_events[-1].event_type == "session_completed"

        restored = DeliberationSession.restore_from_store(
            session.session_id,
            store,
            domain_plugin=plugin,
        )
        assert restored is not None
        assert restored.phase == PhaseId.COMPLETED
        assert restored.plugin.manifest.domain_id == "echo"
        assert restored.report is not None
        assert restored.report.title == session.report.title
    finally:
        store.close()
