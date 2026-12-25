"""Domain plugin registry and PEP 621 entry-point loader (`agentic_science.domains`)."""

from __future__ import annotations

from collections.abc import Callable
from importlib.metadata import entry_points

from .contracts import DomainPlugin
from .env import get_env

DOMAIN_ENTRY_POINT_GROUP = "agentic_science.domains"

_EXPLICIT_REGISTRY: dict[str, Callable[[], DomainPlugin]] = {}


class PluginNotFoundError(LookupError):
    """Raised when no registered or installed DomainPlugin matches the requested domain_id."""


def register_domain_plugin(domain_id: str, factory: Callable[[], DomainPlugin]) -> None:
    """Register an explicit domain plugin factory (primarily for tests and in-process embedding)."""
    normalized = domain_id.strip().lower()
    if not normalized:
        raise ValueError("domain_id must be a non-empty string")
    _EXPLICIT_REGISTRY[normalized] = factory


def unregister_domain_plugin(domain_id: str) -> None:
    """Remove an explicitly registered domain plugin if present."""
    _EXPLICIT_REGISTRY.pop(domain_id.strip().lower(), None)


def list_registered_domains() -> list[str]:
    """Return sorted domain IDs available via explicit registration or PEP 621 entry points."""
    names: set[str] = set(_EXPLICIT_REGISTRY.keys())
    for ep in entry_points(group=DOMAIN_ENTRY_POINT_GROUP):
        names.add(ep.name.strip().lower())
    # Transitional Phases 1-5 in-repo physics plugin (removed from Core in Phase 6 T6-1).
    names.add("physics")
    return sorted(names)


def _instantiate(loaded: object, target: str) -> DomainPlugin:
    plugin: object = loaded() if callable(loaded) else loaded
    if not isinstance(plugin, DomainPlugin):
        raise TypeError(
            f"Loaded plugin for domain {target!r} ({type(plugin).__name__}) does not implement DomainPlugin."
        )
    return plugin


def load_domain_plugin(domain_id: str | None = None) -> DomainPlugin:
    """Load and instantiate the active DomainPlugin.

    Resolution order:
    1. Explicit in-process registration (``register_domain_plugin``)
    2. Installed PEP 621 entry points under ``agentic_science.domains``
    3. Transitional Phases 1-5 in-repo ``physics`` fallback (Phase 6 T6-1 replaces empty-target
       defaulting with single-entry-point auto-discovery / explicit ``ASC_DOMAIN``).
    """
    raw_target = domain_id if domain_id is not None else get_env("DOMAIN", "")
    target = raw_target.strip().lower() or "physics"

    if target in _EXPLICIT_REGISTRY:
        return _instantiate(_EXPLICIT_REGISTRY[target], target)

    for ep in entry_points(group=DOMAIN_ENTRY_POINT_GROUP):
        if ep.name.strip().lower() == target:
            return _instantiate(ep.load(), target)

    if target == "physics":
        from backend.domains.physics.plugin import PhysicsDomainPlugin

        return PhysicsDomainPlugin()

    available = ", ".join(list_registered_domains())
    raise PluginNotFoundError(
        f"No domain plugin found for {target!r} (entry-point group {DOMAIN_ENTRY_POINT_GROUP!r}). "
        f"Available domains: {available or 'none'}."
    )
