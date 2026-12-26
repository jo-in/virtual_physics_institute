"""Unit tests for Core contracts, SafetyPolicyGate primitives, PhysicsDomainPlugin, and registry."""

from __future__ import annotations

from collections.abc import Mapping
from importlib.metadata import EntryPoint
from typing import Any

import pytest
from pydantic import ValidationError

from backend.core import registry
from backend.core.contracts import (
    DomainManifest,
    DomainPlugin,
    RubricAxisSpec,
    SafetyDecision,
    SafetyPolicyGate,
    SafetyVerdict,
    SandboxProfile,
    ZoneSpec,
)
from backend.core.registry import (
    DOMAIN_ENTRY_POINT_GROUP,
    PluginNotFoundError,
    list_registered_domains,
    load_domain_plugin,
    register_domain_plugin,
    unregister_domain_plugin,
)
from backend.core.safety import NoOpSafetyPolicyGate, SafetyAuditRecord, SafetyGateBlockedError
from backend.domains.physics.plugin import PhysicsDomainPlugin


class _DummyPlugin:
    def __init__(self, domain_id: str = "dummy") -> None:
        self._manifest = DomainManifest(
            domain_id=domain_id,
            display_name="Dummy Science Institute",
            namespace_prefix="asc",
            zones=[ZoneSpec(zone_id="bench", label="Lab Bench")],
            rubric_axes=[RubricAxisSpec(axis_id="validity", label="Validity")],
        )
        self._safety_gate = NoOpSafetyPolicyGate()
        self._sandbox_profile = SandboxProfile(domain_id=domain_id)

    @property
    def manifest(self) -> DomainManifest:
        return self._manifest

    @property
    def safety_gate(self) -> SafetyPolicyGate:
        return self._safety_gate

    @property
    def sandbox_profile(self) -> SandboxProfile:
        return self._sandbox_profile

    def default_roster(self) -> list[Any]:
        return []

    def role_fallbacks(self) -> Mapping[str, tuple[str, ...]]:
        return {}

    def preset_scenarios(self) -> Mapping[str, Any]:
        return {}


@pytest.mark.unit
def test_domain_manifest_namespace_properties_and_validation() -> None:
    m_asc = DomainManifest(domain_id="vibe", display_name="VIBE")
    assert m_asc.namespace_prefix == "asc"
    assert m_asc.table_prefix == "asc_"
    assert m_asc.metrics_prefix == "asc_"
    assert m_asc.session_cookie_name == "asc_session"
    assert m_asc.oidc_binding_cookie_name == "asc_oidc_bind"
    assert m_asc.legacy_token_cookie_name == "asc_token"
    assert m_asc.pubsub_prefix == "asc_events_"
    assert m_asc.worker_key_prefix == "asc:"

    m_vpi = DomainManifest(domain_id="physics", display_name="VPI", namespace_prefix="vpi")
    assert m_vpi.table_prefix == "vpi_"
    assert m_vpi.session_cookie_name == "vpi_session"
    assert m_vpi.worker_key_prefix == "vpi:"

    with pytest.raises(ValidationError):
        DomainManifest(domain_id="bad", display_name="Bad", namespace_prefix="BAD-PREFIX!")


@pytest.mark.unit
def test_safety_primitives_noop_audit_and_blocked_error() -> None:
    gate = NoOpSafetyPolicyGate()
    assert isinstance(gate, SafetyPolicyGate)
    decision = gate.evaluate(session_id="sess-1", phase="phase_0", payload={"problem": "test"})
    assert decision.verdict == SafetyVerdict.ALLOW
    assert decision.rule_id == "noop"

    blocked = SafetyDecision(verdict=SafetyVerdict.BLOCK, rule_id="bio-001", reason="Dual-use hazard")
    err = SafetyGateBlockedError(blocked, session_id="sess-1", phase="phase_2")
    assert err.rule_id == "bio-001"
    assert err.reason == "Dual-use hazard"
    assert err.session_id == "sess-1"
    assert err.phase == "phase_2"
    assert "bio-001" in str(err)

    record = SafetyAuditRecord(
        session_id="sess-1",
        phase="phase_2",
        verdict=blocked.verdict,
        rule_id=blocked.rule_id,
        reason=blocked.reason,
    )
    assert record.verdict == SafetyVerdict.BLOCK
    assert record.created_at.tzinfo is not None


@pytest.mark.unit
def test_physics_domain_plugin_conforms_to_contract() -> None:
    plugin = PhysicsDomainPlugin()
    assert isinstance(plugin, DomainPlugin)
    assert plugin.manifest.domain_id == "physics"
    assert plugin.manifest.namespace_prefix == "vpi"
    assert [z.zone_id for z in plugin.manifest.zones] == [
        "library",
        "chalkboard",
        "scholars_commons",
        "compute_lab",
        "podium",
    ]
    assert [a.axis_id for a in plugin.manifest.rubric_axes] == [
        "mathematical_consistency",
        "limiting_case_recovery",
        "empirical_compatibility",
        "falsifiability",
    ]
    roster = plugin.default_roster()
    assert len(roster) == 6
    assert "formal_theorist" in plugin.role_fallbacks()
    assert len(plugin.preset_scenarios()) > 0
    assert "sympy" in plugin.sandbox_profile.allowed_modules
    assert "sympy-ast-subprocess" in plugin.sandbox_profile.allowed_engines


@pytest.mark.unit
def test_registry_default_and_explicit_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASC_DOMAIN", raising=False)
    monkeypatch.delenv("VPI_DOMAIN", raising=False)
    # With multiple workspace plugins installed (physics, vibe, chemistry), unset ASC_DOMAIN fails closed.
    with pytest.raises(PluginNotFoundError, match="Multiple domain plugins installed"):
        load_domain_plugin()

    monkeypatch.setenv("ASC_DOMAIN", "physics")
    physics_plugin = load_domain_plugin()
    assert physics_plugin.manifest.domain_id == "physics"

    register_domain_plugin("dummy", lambda: _DummyPlugin("dummy"))
    try:
        assert "dummy" in list_registered_domains()
        loaded = load_domain_plugin("dummy")
        assert loaded.manifest.domain_id == "dummy"

        monkeypatch.setenv("ASC_DOMAIN", "dummy")
        env_loaded = load_domain_plugin()
        assert env_loaded.manifest.domain_id == "dummy"
    finally:
        unregister_domain_plugin("dummy")


@pytest.mark.unit
def test_registry_entry_point_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ep = EntryPoint(
        name="toy_ep",
        value="tests.unit.test_core_plugins:_DummyPlugin",
        group=DOMAIN_ENTRY_POINT_GROUP,
    )
    monkeypatch.setattr(registry, "entry_points", lambda *, group: [fake_ep] if group == DOMAIN_ENTRY_POINT_GROUP else [])
    loaded = load_domain_plugin("toy_ep")
    assert isinstance(loaded, DomainPlugin)
    assert loaded.manifest.domain_id == "dummy"


@pytest.mark.unit
def test_registry_unknown_domain_raises_plugin_not_found() -> None:
    with pytest.raises(PluginNotFoundError, match="nonexistent_domain"):
        load_domain_plugin("nonexistent_domain")
