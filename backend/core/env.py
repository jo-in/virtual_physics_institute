"""Stdlib-only ASC_* / VPI_* environment variable compatibility shim.

This module MUST remain 100% Python standard-library only (no Pydantic, Starlette,
or side-effectful imports) so lightweight sandbox probes and early bootstrap code
can import it safely.
"""

from __future__ import annotations

import os

CANONICAL_PREFIX = "ASC_"
LEGACY_PREFIX = "VPI_"


def _normalize_key(
    key: str,
    *,
    canonical_prefix: str = CANONICAL_PREFIX,
    legacy_prefix: str = LEGACY_PREFIX,
) -> str:
    if key.startswith(canonical_prefix):
        return key[len(canonical_prefix) :]
    if legacy_prefix and key.startswith(legacy_prefix):
        return key[len(legacy_prefix) :]
    return key


def env_names(key: str, *, legacy_prefix: str = LEGACY_PREFIX) -> tuple[str, ...]:
    """Return ``(ASC_<key>, <legacy_prefix><key>)`` (or ``(ASC_<key>,)`` if legacy_prefix is empty)."""
    norm = _normalize_key(key, legacy_prefix=legacy_prefix)
    canonical = f"{CANONICAL_PREFIX}{norm}"
    if legacy_prefix:
        return (canonical, f"{legacy_prefix}{norm}")
    return (canonical,)


def get_env(key: str, default: str = "", *, legacy_prefix: str = LEGACY_PREFIX) -> str:
    """Read ``ASC_<key>`` from ``os.environ``, falling back to ``<legacy_prefix><key>``.

    Precedence:
    1. Non-empty ``ASC_<key>``
    2. Non-empty ``<legacy_prefix><key>``
    3. Explicitly set empty ``ASC_<key>``
    4. Explicitly set empty ``<legacy_prefix><key>``
    5. ``default``
    """
    names = env_names(key, legacy_prefix=legacy_prefix)
    canonical_name = names[0]
    legacy_name = names[1] if len(names) > 1 else ""

    canonical_val = os.environ.get(canonical_name)
    if canonical_val is not None and canonical_val != "":
        return canonical_val
    if legacy_name:
        legacy_val = os.environ.get(legacy_name)
        if legacy_val is not None and legacy_val != "":
            return legacy_val
    if canonical_val is not None:
        return canonical_val
    if legacy_name and legacy_name in os.environ:
        return os.environ[legacy_name]
    return default


def pop_env(key: str, default: str = "", *, legacy_prefix: str = LEGACY_PREFIX) -> str:
    """Pop BOTH ``ASC_<key>`` and ``<legacy_prefix><key>`` from ``os.environ`` (for secret scrubbing)."""
    names = env_names(key, legacy_prefix=legacy_prefix)
    canonical_name = names[0]
    legacy_name = names[1] if len(names) > 1 else ""

    canonical_val = os.environ.pop(canonical_name, None)
    legacy_val = os.environ.pop(legacy_name, None) if legacy_name else None

    if canonical_val is not None and canonical_val != "":
        return canonical_val
    if legacy_val is not None and legacy_val != "":
        return legacy_val
    if canonical_val is not None:
        return canonical_val
    if legacy_val is not None:
        return legacy_val
    return default
