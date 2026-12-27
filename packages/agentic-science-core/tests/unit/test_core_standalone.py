"""Standalone Core unit tests runnable in an isolated Core+Sandbox virtualenv without domain plugins."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx
import pytest
from agentic_science_core.app import create_app
from agentic_science_core.contracts import (
    DomainManifest,
    RubricAxisSpec,
    SafetyDecision,
    SafetyVerdict,
    SandboxProfile,
    ZoneSpec,
)
from agentic_science_core.persistence import PersistenceStore
from agentic_science_core.resources import load_bundled_migrations, resolve_bundled_static_dir
from agentic_science_core.safety import (
    NoOpSafetyPolicyGate,
    SafetyAuditRecord,
    SafetyGateBlockedError,
)
from agentic_science_core.schemas import AgentProfile, ZoneId


class _ToyStandalonePlugin:
    """Minimal DomainPlugin using only agentic_science_core & agentic_science_sandbox."""

    def __init__(self) -> None:
        self._manifest = DomainManifest(
            domain_id="toy",
            display_name="Toy Standalone Institute",
            short_name="TOY",
            description="Minimal standalone plugin for isolated Core wheel verification.",
            namespace_prefix="toy",
            zones=[
                ZoneSpec(zone_id="desk", label="Desk", slots=[{"x": 60, "y": 92}]),
                ZoneSpec(zone_id="bench", label="Bench", slots=[{"x": 200, "y": 200}]),
            ],
            rubric_axes=[
                RubricAxisSpec(axis_id="clarity", label="Clarity", weight=1.0),
                RubricAxisSpec(axis_id="rigor", label="Rigor", weight=1.0),
            ],
        )
        self._safety_gate = NoOpSafetyPolicyGate()
        self._sandbox_profile = SandboxProfile(domain_id="toy")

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
                agent_id="toy_lead",
                name="Dr. Toy Lead",
                role_title="Lead",
                specialty="General",
                home_zone=ZoneId.CHALKBOARD,
                avatar_color="#3b82f6",
                initials="TL",
                role="formal_theorist",
            )
        ]

    def role_fallbacks(self) -> Mapping[str, tuple[str, ...]]:
        return {}

    def preset_scenarios(self) -> Mapping[str, Any]:
        return {}


@pytest.mark.unit
def test_bundled_resources_resolve_from_wheel() -> None:
    migrations = load_bundled_migrations()
    names = [name for name, _sql in migrations]
    assert "001_initial_schema" in names
    assert "017_domain_id_and_safety_audit" in names
    assert all(isinstance(sql, str) for _, sql in migrations)

    with ExitStack() as stack:
        static_dir = resolve_bundled_static_dir(stack)
        assert (static_dir / "index.html").is_file()
        assert (static_dir / "vendor" / "katex" / "katex.min.js").is_file()


@pytest.mark.unit
def test_standalone_persistence_and_safety_audit(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'standalone.db'}", table_prefix="toy_")
    try:
        store.save_safety_audit(
            SafetyAuditRecord(
                session_id="sess-toy-1",
                phase="phase_0_intake",
                verdict=SafetyVerdict.BLOCK,
                rule_id="TOY-001",
                reason="Blocked by standalone test",
            )
        )
        rows = store.list_safety_audits("sess-toy-1")
        assert len(rows) == 1
        assert rows[0].rule_id == "TOY-001"
        assert rows[0].verdict == SafetyVerdict.BLOCK
    finally:
        store.close()


@pytest.mark.unit
def test_noop_safety_gate_and_blocked_error() -> None:
    gate = NoOpSafetyPolicyGate()
    decision = gate.evaluate(session_id="s1", phase="phase_0", payload={"text": "hello"})
    assert decision.verdict == SafetyVerdict.ALLOW

    blocked = SafetyDecision(verdict=SafetyVerdict.BLOCK, rule_id="R1", reason="denied")
    err = SafetyGateBlockedError(blocked, session_id="s1", phase="phase_0")
    assert err.decision.rule_id == "R1"
    assert "denied" in str(err)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_standalone_create_app_serves_manifest_and_static(
    tmp_path: Path,
) -> None:
    import agentic_science_core.app as core_app

    prev_plugin = core_app.ACTIVE_DOMAIN_PLUGIN
    prev_store = core_app.STORE
    plugin = _ToyStandalonePlugin()
    assert len(plugin.default_roster()) == 1
    toy_store = PersistenceStore(
        f"sqlite:///{(tmp_path / 'toy_app.db').as_posix()}",
        domain_plugin=plugin,
    )
    try:
        app = create_app(plugin, store=toy_store)
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            resp = await client.get("/api/domain/manifest")
            assert resp.status_code == 200
            body = resp.json()
            assert body["domain_id"] == "toy"
            assert body["namespace_prefix"] == "toy"
            assert len(body["zones"]) == 2
    finally:
        core_app.set_persistence_store(prev_store)
        core_app.ACTIVE_DOMAIN_PLUGIN = prev_plugin
        if prev_plugin is not None:
            core_app._apply_domain_namespace(prev_plugin)
        toy_store.close()
