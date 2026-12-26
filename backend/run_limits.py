"""Server-side cost-abuse limits: concurrent auto-run caps and the USD budget ceiling.

All values come from environment variables so an operator can tune them without a code change.
Invalid or non-positive values are ignored (with a warning) in favour of the safe defaults, so a
typo never silently removes a limit.
"""

from __future__ import annotations

import logging
import math

from .core.env import get_env

logger = logging.getLogger(__name__)

DEFAULT_MAX_ACTIVE_RUNS_PER_USER = 5
DEFAULT_MAX_ACTIVE_RUNS_GLOBAL = 20
DEFAULT_USD_BUDGET = 10.0
DEFAULT_MAX_USD_BUDGET = 100.0


def _positive_int_env(name: str, default: int) -> int:
    raw = get_env(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        logger.warning("Invalid %s=%r; using default %d", name, raw, default)
        return default
    return value


def _positive_float_env(name: str, default: float) -> float:
    raw = get_env(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if not math.isfinite(value) or value <= 0:
        logger.warning("Invalid %s=%r; using default %s", name, raw, default)
        return default
    return value


def get_max_active_runs_per_user() -> int:
    """Concurrent auto-runs one principal may have (`VPI_MAX_ACTIVE_RUNS_PER_USER`)."""
    return _positive_int_env("VPI_MAX_ACTIVE_RUNS_PER_USER", DEFAULT_MAX_ACTIVE_RUNS_PER_USER)


def get_max_active_runs_global() -> int:
    """Concurrent auto-runs across all principals (`VPI_MAX_ACTIVE_RUNS_GLOBAL`).

    In external worker mode this caps the number of queued jobs instead.
    """
    return _positive_int_env("VPI_MAX_ACTIVE_RUNS_GLOBAL", DEFAULT_MAX_ACTIVE_RUNS_GLOBAL)


def get_default_usd_budget() -> float:
    """USD ceiling applied when the client sends none (`VPI_DEFAULT_MAX_USD_BUDGET`)."""
    return min(
        _positive_float_env("VPI_DEFAULT_MAX_USD_BUDGET", DEFAULT_USD_BUDGET),
        get_max_usd_budget(),
    )


def get_max_usd_budget() -> float:
    """Highest USD ceiling a client may request (`VPI_MAX_USD_BUDGET`)."""
    return _positive_float_env("VPI_MAX_USD_BUDGET", DEFAULT_MAX_USD_BUDGET)


def effective_usd_budget(requested: float | None) -> float:
    """Return the USD ceiling to apply: the server default when omitted, never above the maximum."""
    if requested is None:
        return get_default_usd_budget()
    return min(requested, get_max_usd_budget())
