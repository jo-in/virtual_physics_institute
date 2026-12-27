"""Shared workspace-wide pytest configuration for both `tests/` and `packages/*/tests/`.

Enforces:
- `VPI_DISABLE_DOTENV=1` so developer `.env` files never leak into tests
- Per-xdist-worker isolated SQLite databases to prevent lock contention
- Strict category marker (`unit`, `static`, `integration`, `e2e`) and folder pairing
- In-memory rate-limiter cleanup between tests
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile

import pytest

# A developer's local .env must never influence test runs (set before any package is imported).
os.environ["ASC_DISABLE_DOTENV"] = "1"
os.environ["VPI_DISABLE_DOTENV"] = "1"
os.environ.setdefault("ASC_DOMAIN", "physics")
os.environ.setdefault("ASC_SANDBOX_PLUGIN", "physics")

# Under pytest-xdist, give each worker its own isolated default SQLite database before app
# modules instantiate their module-level `PersistenceStore()`, preventing SQLite lock contention.
_xdist_worker = os.environ.get("PYTEST_XDIST_WORKER")
if (
    _xdist_worker
    and not os.environ.get("ASC_DATABASE_URL")
    and not os.environ.get("VPI_DATABASE_URL")
    and not os.environ.get("DATABASE_URL")
):
    _worker_dir = tempfile.mkdtemp(prefix=f"vpi_pytest_{_xdist_worker}_")
    atexit.register(shutil.rmtree, _worker_dir, ignore_errors=True)
    os.environ["VPI_DATABASE_URL"] = f"sqlite:///{_worker_dir}/vpi_sessions.db"

CATEGORIES = ("unit", "static", "integration", "e2e")
# Directory layout: unit/ holds unit + static tests; integration/ holds integration + e2e tests.
CATEGORY_DIR = {"unit": "unit", "static": "unit", "integration": "integration", "e2e": "integration"}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    del config
    offenders = []
    for item in items:
        if item.path.name == "conftest.py":
            continue
        found = [c for c in CATEGORIES if item.get_closest_marker(c) is not None]
        if len(found) != 1:
            offenders.append(f"{item.nodeid}: {found or 'no category marker'}")
        elif item.path.parent.name != CATEGORY_DIR[found[0]]:
            offenders.append(
                f"{item.nodeid}: marked '{found[0]}' but lives in {item.path.parent.name}/ "
                f"(belongs in {CATEGORY_DIR[found[0]]}/)"
            )
    if offenders:
        raise pytest.UsageError(
            "Every test needs exactly one category marker (" + ", ".join(CATEGORIES) + ") and must live in "
            "the matching folder (unit/ or integration/):\n  " + "\n  ".join(offenders)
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
