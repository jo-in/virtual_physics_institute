"""Verification-result cache for `tests/` integration and e2e runs.

Workspace-wide isolation, xdist SQLite sharding, marker enforcement, and rate-limiter resets live
in the repo-root `conftest.py` so they also apply to `packages/*/tests/`.

Typical commands:
  pytest -m "not e2e"             fast feedback (seconds)
  pytest -m e2e                   full deliberation runs only
  VPI_TEST_REAL_VERIFY=1 pytest   disable the verification cache (every check hits the real sandbox)
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import pytest

from backend import verifier
from backend.domains.physics.plugin import PhysicsDomainPlugin
from backend.schemas import VerificationArtifact

# ---------------------------------------------------------------------------
# Verification cache
# ---------------------------------------------------------------------------
# Every deliberation run verifies the same canned benchmark derivations again and again, and each
# verification spawns fresh sandbox interpreters (~0.5 s each). `run_verification_suite` is a pure
# function of its arguments, so the *orchestrator's* calls are memoised for the whole test session.
# Tests that call the verifier directly (sandbox / prover tests) are not affected and still run
# the real sandbox. Set VPI_TEST_REAL_VERIFY=1 to bypass the cache entirely.

_SUITE_CACHE: dict[tuple[Any, ...], VerificationArtifact] = {}


def _cached(real: Callable[..., VerificationArtifact]) -> Callable[..., VerificationArtifact]:
    def wrapper(*args: Any, **kwargs: Any) -> VerificationArtifact:
        key = (args, tuple(sorted(kwargs.items())))
        hit = _SUITE_CACHE.get(key)
        if hit is None:
            hit = _SUITE_CACHE[key] = real(*args, **kwargs)
        return hit.model_copy(deep=True)  # callers mutate artifacts (status, patched_by, ...)

    return wrapper


@pytest.fixture(autouse=True)
def _cache_orchestrator_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.environ.get("VPI_TEST_REAL_VERIFY") == "1":
        return
    monkeypatch.setattr(
        PhysicsDomainPlugin,
        "_verification_runner_override",
        staticmethod(_cached(verifier.run_verification_suite)),
    )
