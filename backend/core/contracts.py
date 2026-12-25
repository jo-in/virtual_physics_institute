"""Domain-agnostic Core extension contracts and protocols for Agentic Science - Core.

This module defines minimal, composable v0 contracts (Pydantic v2 models and
``typing.Protocol`` interfaces) designed to accommodate Physics, VIBE (Bio Engineering),
and Chemistry without domain-specific fields. Subsequent phases extend ``DomainPlugin``
incrementally via focused sub-protocols.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field


class ZoneSpec(BaseModel):
    """Spatial room/zone definition displayed on the institute map."""

    zone_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=128)
    description: str = ""
    slots: list[dict[str, float]] = Field(default_factory=list)


class RubricAxisSpec(BaseModel):
    """Single evaluation rubric dimension for referee/panel voting."""

    axis_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=128)
    description: str = ""
    weight: float = Field(default=1.0, gt=0.0)
    min_score: float = 1.0
    max_score: float = 10.0


class DomainManifest(BaseModel):
    """Public domain descriptor returned by ``GET /api/domain/manifest``."""

    domain_id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    short_name: str = ""
    description: str = ""
    namespace_prefix: str = Field(default="asc", pattern=r"^[a-z][a-z0-9_]{0,15}$")
    zones: list[ZoneSpec] = Field(default_factory=list)
    rubric_axes: list[RubricAxisSpec] = Field(default_factory=list)
    frontend_module_url: str | None = None
    ai_disclaimer: str = ""
    report_section_headers: dict[str, str] = Field(default_factory=dict)

    @property
    def table_prefix(self) -> str:
        return f"{self.namespace_prefix}_"

    @property
    def metrics_prefix(self) -> str:
        return f"{self.namespace_prefix}_"

    @property
    def session_cookie_name(self) -> str:
        return f"{self.namespace_prefix}_session"

    @property
    def oidc_binding_cookie_name(self) -> str:
        return f"{self.namespace_prefix}_oidc_bind"

    @property
    def legacy_token_cookie_name(self) -> str:
        return f"{self.namespace_prefix}_token"

    @property
    def pubsub_prefix(self) -> str:
        return f"{self.namespace_prefix}_events_"

    @property
    def worker_key_prefix(self) -> str:
        return f"{self.namespace_prefix}:"


class SandboxProfile(BaseModel):
    """Domain-specific AST, module, engine, and timeout policy for sandbox execution."""

    domain_id: str = Field(min_length=1, max_length=64)
    allowed_modules: frozenset[str] = Field(default_factory=frozenset)
    forbidden_submodules: frozenset[str] = Field(default_factory=frozenset)
    forbidden_names: frozenset[str] = Field(default_factory=frozenset)
    allowed_engines: frozenset[str] = Field(default_factory=frozenset)
    probe_modules: tuple[str, ...] = ()
    default_timeout_seconds: float = Field(default=15.0, gt=0.0)


class SafetyVerdict(str, Enum):
    """Outcome emitted by a domain SafetyPolicyGate checkpoint."""

    ALLOW = "ALLOW"
    WARN = "WARN"
    BLOCK = "BLOCK"


class SafetyDecision(BaseModel):
    """Structured decision returned by ``SafetyPolicyGate.evaluate``."""

    verdict: SafetyVerdict = SafetyVerdict.ALLOW
    rule_id: str = ""
    reason: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class SafetyPolicyGate(Protocol):
    """Fail-closed domain safety checkpoint (e.g., Biosecurity in VIBE, Hazmat in Chemistry)."""

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        """Evaluate a session artifact or request at the given phase."""
        ...


@runtime_checkable
class VerificationPipeline(Protocol):
    """Domain-supplied verification pipeline executed during Phase 2 and repair loops."""

    async def verify(self, payload: Mapping[str, Any], **kwargs: Any) -> Any:
        """Run domain verifiers against a candidate proposal/artifact."""
        ...


@runtime_checkable
class EvidenceDAGProtocol(Protocol):
    """Domain-agnostic interface for structured claim/lemma dependency graphs."""

    def node_count(self) -> int:
        """Return total number of nodes in the evidence DAG."""
        ...

    def to_dict(self) -> dict[str, Any]:
        """Serialize the evidence DAG for persistence or SSE emission."""
        ...


@runtime_checkable
class DomainPlugin(Protocol):
    """Minimal composable base contract implemented by every Agentic Science domain plugin."""

    @property
    def manifest(self) -> DomainManifest:
        """Static domain manifest (branding, namespace, zones, rubric axes, UI hook)."""
        ...

    @property
    def safety_gate(self) -> SafetyPolicyGate:
        """Safety policy gate invoked at Phase 0, Phase 2, and Phase 5 checkpoints."""
        ...

    @property
    def sandbox_profile(self) -> SandboxProfile:
        """Sandbox AST/module/engine/timeout configuration for this domain."""
        ...

    def default_roster(self) -> list[Any]:
        """Return default researcher profiles for this domain."""
        ...

    def role_fallbacks(self) -> Mapping[str, tuple[str, ...]]:
        """Return ordered fallback role resolution map for this domain."""
        ...

    def preset_scenarios(self) -> Mapping[str, Any]:
        """Return domain preset scenarios keyed by scenario identifier."""
        ...
