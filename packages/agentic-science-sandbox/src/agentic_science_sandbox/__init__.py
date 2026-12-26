"""Minimal zero-egress verification sandbox runtime for Agentic Science.

Keeps package import stdlib-only via PEP 562 lazy exports so ``agentic_science_sandbox.env``
and ``agentic_science_sandbox.cli`` healthcheck probes never import ``pydantic`` or ``starlette``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .env import CANONICAL_PREFIX, LEGACY_PREFIX, env_names, get_env, pop_env

if TYPE_CHECKING:
    from .models import (
        ProverCheckResult,
        ProverKind,
        SandboxProfile,
        SpecCheckCategory,
        SpecCheckResult,
        VerificationArtifact,
        VerificationStatus,
        VerificationTrustLevel,
    )

_MODEL_EXPORTS = frozenset(
    {
        "ProverCheckResult",
        "ProverKind",
        "SandboxProfile",
        "SpecCheckCategory",
        "SpecCheckResult",
        "VerificationArtifact",
        "VerificationStatus",
        "VerificationTrustLevel",
    }
)


def __getattr__(name: str) -> Any:
    if name in _MODEL_EXPORTS:
        from . import models

        return getattr(models, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CANONICAL_PREFIX",
    "LEGACY_PREFIX",
    "ProverCheckResult",
    "ProverKind",
    "SandboxProfile",
    "SpecCheckCategory",
    "SpecCheckResult",
    "VerificationArtifact",
    "VerificationStatus",
    "VerificationTrustLevel",
    "env_names",
    "get_env",
    "pop_env",
]
