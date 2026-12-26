"""Minimal Pydantic models shared between the sandbox runtime, Core, and domain plugins."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

VerificationStatus = Literal["PENDING", "VERIFIED", "WARNING", "FAILED", "UNAVAILABLE"]
VerificationTrustLevel = Literal[
    "UNVERIFIED",
    "SELF_VERIFIED_WEAK",
    "SELF_VERIFIED",
    "ADVERSARIALLY_VERIFIED",
    "TRIANGULATED_VERIFIED",
    "SPEC_VERIFIED",
]
SpecCheckCategory = str
ProverKind = str


class SandboxProfile(BaseModel):
    """Domain-specific AST, module, engine, and timeout policy for sandbox execution."""

    domain_id: str = Field(min_length=1, max_length=64)
    allowed_modules: frozenset[str] = Field(default_factory=frozenset)
    forbidden_submodules: frozenset[str] = Field(default_factory=frozenset)
    forbidden_names: frozenset[str] = Field(default_factory=frozenset)
    allowed_engines: frozenset[str] = Field(default_factory=frozenset)
    probe_modules: tuple[str, ...] = ()
    default_timeout_seconds: float = Field(default=15.0, gt=0.0)


class ProverCheckResult(BaseModel):
    prover: ProverKind
    engine_used: str
    code: str
    status: VerificationStatus = "PENDING"
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0


class SpecCheckResult(BaseModel):
    """Outcome of a single frozen Phase 0 constraint spec check."""

    name: str
    category: SpecCheckCategory = "limit"
    required: bool = True
    passed: bool
    status: VerificationStatus = "PENDING"
    detail: str = ""
    duration_ms: float = 0.0


class VerificationArtifact(BaseModel):
    code: str
    code_artifacts: dict[str, str] = Field(default_factory=dict)
    status: VerificationStatus = "PENDING"
    trust_level: VerificationTrustLevel = "UNVERIFIED"
    script_tests_claim: bool | None = None
    script_relevance_rationale: str = ""
    verification_warnings: list[str] = Field(default_factory=list)
    adversarial_check: ProverCheckResult | None = None
    spec_pass_rate: float | None = None
    spec_checks_passed: int = 0
    spec_checks_total: int = 0
    spec_check_results: list[SpecCheckResult] = Field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0
    repair_attempts: int = 0
    patched_by: str | None = None
    checks: list[ProverCheckResult] = Field(default_factory=list)

    @property
    def display_status(self) -> str:
        """Human-facing verification status: reserve VERIFIED for user-approved Phase 0 specs."""
        if self.status == "VERIFIED":
            return "VERIFIED" if self.trust_level == "SPEC_VERIFIED" else "SCRIPT_PASSED"
        return self.status
