"""Integration tests for Phase 4 create_app(domain_plugin), /api/domain/manifest, and namespace_prefix."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
import pytest

from backend import app as app_mod
from backend.core.contracts import (
    DomainManifest,
    RubricAxisSpec,
    SandboxProfile,
    ZoneSpec,
)
from backend.core.safety import NoOpSafetyPolicyGate
from backend.domains.physics.plugin import PhysicsDomainPlugin
from backend.metrics import get_metrics_prefix, render_metrics
from backend.pubsub import get_pubsub_prefix, postgres_channel, session_channel
from backend.security import get_session_cookie_name
from backend.worker import get_worker_prefix, session_advisory_lock_key


class _MockBioDomainPlugin:
    """Minimal non-physics DomainPlugin exercising app factory + namespace propagation."""

    def __init__(self) -> None:
        self._manifest = DomainManifest(
            domain_id="bio",
            display_name="VIBE Bio Engineering",
            short_name="VIBE",
            description="Multi-agent synthetic biology deliberation workbench.",
            namespace_prefix="vibe",
            zones=[
                ZoneSpec(zone_id="wet_lab", label="Wet Lab", slots=[{"x": 60, "y": 92}]),
                ZoneSpec(zone_id="bio_safety", label="Biosafety Review", slots=[{"x": 352, "y": 92}]),
            ],
            rubric_axes=[
                RubricAxisSpec(axis_id="viability", label="Biological Viability", weight=1.5),
                RubricAxisSpec(axis_id="biosafety", label="Biosafety Compliance", weight=2.0),
            ],
            frontend_module_url=None,
            ai_disclaimer="Bioengineering outputs require wet-lab and IBC review.",
        )
        self._safety_gate = NoOpSafetyPolicyGate()
        self._sandbox_profile = SandboxProfile(domain_id="bio")

    @property
    def manifest(self) -> DomainManifest:
        return self._manifest

    @property
    def safety_gate(self) -> NoOpSafetyPolicyGate:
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


@pytest.mark.asyncio
@pytest.mark.integration
async def test_default_app_serves_physics_domain_manifest() -> None:
    transport = httpx.ASGITransport(app=app_mod.app, client=("127.0.0.1", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        resp = await client.get("/api/domain/manifest")
        assert resp.status_code == 200
        body = resp.json()
        assert body["domain_id"] == "physics"
        assert body["display_name"] == "Virtual Physics Institute"
        assert body["namespace_prefix"] == "vpi"
        assert body["frontend_module_url"] == "/static/domain/domain_physics.js"
        assert len(body["zones"]) == 5
        assert len(body["rubric_axes"]) == 4


@pytest.mark.asyncio
@pytest.mark.integration
async def test_create_app_with_custom_domain_plugin_propagates_namespace() -> None:
    vpi_lock_key = session_advisory_lock_key("abcdef123456")
    bio_plugin = _MockBioDomainPlugin()
    try:
        bio_app = app_mod.create_app(bio_plugin)
        assert bio_app.title == "VIBE Bio Engineering"
        assert bio_app.state.domain_plugin is bio_plugin

        assert get_session_cookie_name() == "vibe_session"
        assert app_mod.OIDC_BINDING_COOKIE == "vibe_oidc_bind"
        assert app_mod.LEGACY_TOKEN_COOKIE == "vibe_token"
        assert get_metrics_prefix() == "vibe_"
        assert get_pubsub_prefix() == "vibe_events_"
        assert session_channel("abcdef123456") == "vibe:events:abcdef123456"
        assert postgres_channel("abcdef123456") == "vibe_events_abcdef123456"
        assert get_worker_prefix() == "vibe:"
        assert session_advisory_lock_key("abcdef123456") != vpi_lock_key

        metrics_bytes, _ = render_metrics()
        metrics_text = metrics_bytes.decode("utf-8")
        assert "vibe_active_sessions" in metrics_text
        assert "vpi_active_sessions" not in metrics_text

        transport = httpx.ASGITransport(app=bio_app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            resp = await client.get("/api/domain/manifest")
            assert resp.status_code == 200
            manifest = resp.json()
            assert manifest["domain_id"] == "bio"
            assert manifest["namespace_prefix"] == "vibe"
            assert [z["zone_id"] for z in manifest["zones"]] == ["wet_lab", "bio_safety"]
            assert [a["axis_id"] for a in manifest["rubric_axes"]] == ["viability", "biosafety"]
    finally:
        app_mod.create_app(PhysicsDomainPlugin())
        assert get_session_cookie_name() == "vpi_session"
        assert get_metrics_prefix() == "vpi_"
        assert get_pubsub_prefix() == "vpi_events_"
        assert get_worker_prefix() == "vpi:"
