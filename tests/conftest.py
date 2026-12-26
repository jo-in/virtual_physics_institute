"""Shared pytest configuration: test categories and a verification-result cache for end-to-end runs.

Categories (exactly one per test, enforced at collection time):
  unit         one function/class in isolation: no subprocess, database or HTTP, no full deliberation run
  static       assertions on source/asset file contents (no code under test is executed)
  integration  several components, or a real external resource (sandbox subprocess, SQLite, ASGI app)
  e2e          a complete deliberation (all 5 phases) or a complete HTTP flow

Typical commands:
  pytest -m "not e2e"          fast feedback (seconds)
  pytest -m e2e                full deliberation runs only
  VPI_TEST_REAL_VERIFY=1 pytest   disable the verification cache (every check hits the real sandbox)
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from typing import Any

import pytest

# A developer's local .env must never influence test runs (set before `backend` is imported).
os.environ["VPI_DISABLE_DOTENV"] = "1"
os.environ.setdefault("ASC_DOMAIN", "physics")
os.environ.setdefault("ASC_SANDBOX_PLUGIN", "physics")

# Under pytest-xdist, give each worker its own isolated default SQLite database before `backend.app`
# instantiates its module-level `PersistenceStore()`, preventing concurrent SQLite lock contention.
_xdist_worker = os.environ.get("PYTEST_XDIST_WORKER")
if _xdist_worker and not os.environ.get("VPI_DATABASE_URL") and not os.environ.get("DATABASE_URL"):
    _worker_dir = tempfile.mkdtemp(prefix=f"vpi_pytest_{_xdist_worker}_")
    atexit.register(shutil.rmtree, _worker_dir, ignore_errors=True)
    os.environ["VPI_DATABASE_URL"] = f"sqlite:///{_worker_dir}/vpi_sessions.db"

from backend import verifier  # noqa: E402
from backend.domains.physics.plugin import PhysicsDomainPlugin  # noqa: E402
from backend.schemas import VerificationArtifact  # noqa: E402

CATEGORIES = ("unit", "static", "integration", "e2e")
# Directory layout: tests/unit holds unit + static tests, tests/integration holds integration + e2e tests.
CATEGORY_DIR = {"unit": "unit", "static": "unit", "integration": "integration", "e2e": "integration"}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    offenders = []
    for item in items:
        if item.path.name == "conftest.py":
            continue
        found = [c for c in CATEGORIES if item.get_closest_marker(c) is not None]
        if len(found) != 1:
            offenders.append(f"{item.nodeid}: {found or 'no category marker'}")
        elif item.path.parent.name != CATEGORY_DIR[found[0]]:
            offenders.append(
                f"{item.nodeid}: marked '{found[0]}' but lives in tests/{item.path.parent.name}/ "
                f"(belongs in tests/{CATEGORY_DIR[found[0]]}/)"
            )
    if offenders:
        raise pytest.UsageError(
            "Every test needs exactly one category marker (" + ", ".join(CATEGORIES) + ") and must live in "
            "the matching folder (tests/unit or tests/integration):\n  " + "\n  ".join(offenders)
        )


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


@pytest.fixture(autouse=True)
def _reset_in_memory_rate_limiters() -> None:
    """Prevent in-memory per-IP rate-limiter buckets from leaking across tests in a worker."""
    for mod_name in ("backend.security", "agentic_science_core.security"):
        sec = sys.modules.get(mod_name)
        if sec is not None:
            for attr in ("SESSION_CREATION_LIMITER", "BEARER_AUTH_FAILURE_LIMITER"):
                limiter = getattr(sec, attr, None)
                if limiter is not None:
                    limiter._events.clear()
    for mod_name in ("backend.app", "agentic_science_core.app"):
        app_mod = sys.modules.get(mod_name)
        if app_mod is not None:
            for attr in ("_LOGIN_LIMITER", "_OIDC_LIMITER", "_LLM_TEST_LIMITER"):
                limiter = getattr(app_mod, attr, None)
                if limiter is not None:
                    limiter._events.clear()
