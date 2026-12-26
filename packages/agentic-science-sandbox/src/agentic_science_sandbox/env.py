"""Stdlib-only environment variable lookup with canonical ``ASC_*`` and fallback ``VPI_*`` prefixes.

This module intentionally imports only the Python standard library so it can be
shared across ``agentic-science-sandbox``, ``agentic-science-core``, and domain plugins
without pulling in HTTP clients, FastAPI, or dotenv.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

CANONICAL_PREFIX: str = "ASC_"
LEGACY_PREFIX: str = "VPI_"
ENV_PREFIXES: tuple[str, ...] = (CANONICAL_PREFIX, LEGACY_PREFIX)


def env_names(name: str, *, legacy_prefix: str = LEGACY_PREFIX) -> tuple[str, ...]:
    """Return ordered environment variable names for a logical key (e.g. ``'ENV'`` -> ``('ASC_ENV', 'VPI_ENV')``)."""
    bare = name.strip()
    prefixes = (CANONICAL_PREFIX, legacy_prefix) if legacy_prefix else (CANONICAL_PREFIX,)
    for prefix in prefixes:
        if prefix and bare.startswith(prefix):
            bare = bare[len(prefix) :]
            break
    return tuple(f"{prefix}{bare}" for prefix in prefixes if prefix)


def get_env(
    name: str,
    default: str = "",
    *,
    legacy_prefix: str = LEGACY_PREFIX,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return the first non-empty ``ASC_<NAME>`` or ``VPI_<NAME>`` value, else explicit ``""`` if set, else ``default``."""
    source = os.environ if environ is None else environ
    saw_empty = False
    for key in env_names(name, legacy_prefix=legacy_prefix):
        val = source.get(key)
        if val is not None:
            if val != "":
                return val
            saw_empty = True
    return "" if saw_empty else default


def pop_env(
    name: str,
    default: str = "",
    *,
    legacy_prefix: str = LEGACY_PREFIX,
    environ: dict[str, str] | None = None,
) -> str:
    """Pop both ``ASC_<NAME>`` and ``VPI_<NAME>`` from ``environ``, returning the highest-priority non-empty value."""
    target = os.environ if environ is None else environ
    resolved: str | None = None
    saw_empty = False
    for key in env_names(name, legacy_prefix=legacy_prefix):
        val = target.pop(key, None)
        if val is not None:
            if resolved is None and val != "":
                resolved = val
            elif val == "":
                saw_empty = True
    if resolved is not None:
        return resolved
    return "" if saw_empty else default
