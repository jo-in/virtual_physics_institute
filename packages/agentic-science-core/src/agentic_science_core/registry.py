"""Domain plugin registry and PEP 621 entry-point loader (``agentic_science.domains``)."""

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
    """Register an explicit domain plugin factory (for tests or in-process embedding)."""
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
    1. Explicit ``domain_id`` argument or ``ASC_DOMAIN`` / ``VPI_DOMAIN`` env var.
    2. When unset, auto-select if exactly one plugin is registered/installed.
    3. Otherwise raise ``PluginNotFoundError`` listing available domains.
    """
    raw_target = domain_id if domain_id is not None else get_env("DOMAIN", "")
    target = raw_target.strip().lower()

    if not target:
        if len(_EXPLICIT_REGISTRY) == 1:
            only_key = next(iter(_EXPLICIT_REGISTRY))
            return _instantiate(_EXPLICIT_REGISTRY[only_key], only_key)
        discovered = list(entry_points(group=DOMAIN_ENTRY_POINT_GROUP))
        unique_names = sorted({ep.name.strip().lower() for ep in discovered})
        if len(unique_names) == 1:
            only_ep = discovered[0]
            return _instantiate(only_ep.load(), unique_names[0])
        if not unique_names:
            raise PluginNotFoundError(
                f"No domain plugins installed under entry-point group {DOMAIN_ENTRY_POINT_GROUP!r}. "
                "Install a domain plugin (e.g. `pip install vpi-physics`) or pass `domain_plugin=` explicitly."
            )
        raise PluginNotFoundError(
            f"Multiple domain plugins installed ({', '.join(unique_names)}); "
            "set ASC_DOMAIN=<domain_id> or pass `domain_id=` explicitly."
        )

    if target in _EXPLICIT_REGISTRY:
        return _instantiate(_EXPLICIT_REGISTRY[target], target)

    for ep in entry_points(group=DOMAIN_ENTRY_POINT_GROUP):
        if ep.name.strip().lower() == target:
            return _instantiate(ep.load(), target)

    available = ", ".join(list_registered_domains())
    raise PluginNotFoundError(
        f"No domain plugin found for {target!r} (entry-point group {DOMAIN_ENTRY_POINT_GROUP!r}). "
        f"Available domains: {available or 'none'}."
    )
