"""Dynamic SandboxVerifierRegistry and PEP 621 entry-point loader (`agentic_science.sandbox_verifiers`)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any, Protocol

from backend.core.env import get_env
from backend.provers.sandbox import register_native_request_detector
from backend.schemas import ProverCheckResult

logger = logging.getLogger("sandbox_service.registry")

SANDBOX_VERIFIER_ENTRY_POINT_GROUP = "agentic_science.sandbox_verifiers"

ToolchainProbe = Callable[[], dict[str, Any]]
WarmupHook = Callable[[], None]
NativeRequestDetector = Callable[[str], bool]


class VerifierHandler(Protocol):
    def __call__(
        self,
        code: str,
        *,
        timeout_seconds: float,
        require_assertion: bool = False,
    ) -> ProverCheckResult: ...


@dataclass(frozen=True)
class SandboxVerifierEntry:
    name: str
    handler: VerifierHandler
    toolchain_probe: ToolchainProbe
    is_native: bool = False
    native_request_detector: NativeRequestDetector | None = None
    warmup: WarmupHook | None = None


class SandboxVerifierRegistry:
    """Registry of domain verification handlers, toolchain probes, native detectors, and warmups."""

    def __init__(self) -> None:
        self._entries: dict[str, SandboxVerifierEntry] = {}

    def register_verifier(
        self,
        name: str,
        handler: VerifierHandler,
        toolchain_probe: ToolchainProbe,
        *,
        is_native: bool = False,
        native_request_detector: NativeRequestDetector | None = None,
        warmup: WarmupHook | None = None,
    ) -> None:
        key = name.strip().lower()
        if not key:
            raise ValueError("Verifier name must be a non-empty string")
        entry = SandboxVerifierEntry(
            name=key,
            handler=handler,
            toolchain_probe=toolchain_probe,
            is_native=is_native,
            native_request_detector=native_request_detector,
            warmup=warmup,
        )
        self._entries[key] = entry
        if native_request_detector is not None:
            register_native_request_detector(key, native_request_detector)
        elif is_native:
            register_native_request_detector(key, lambda _code: True)

    def registered_names(self) -> tuple[str, ...]:
        return tuple(self._entries.keys())

    def native_verifier_names(self) -> tuple[str, ...]:
        return tuple(name for name, entry in self._entries.items() if entry.is_native)

    def get_handler(self, name: str) -> VerifierHandler | None:
        entry = self._entries.get(name.strip().lower())
        return entry.handler if entry is not None else None

    def is_native_request(self, name: str, code: str) -> bool:
        entry = self._entries.get(name.strip().lower())
        if entry is None:
            return False
        if entry.native_request_detector is not None:
            return bool(entry.native_request_detector(code))
        return entry.is_native

    def detect_toolchains(self) -> dict[str, dict[str, Any]]:
        toolchains: dict[str, dict[str, Any]] = {}
        for name, entry in self._entries.items():
            toolchains[name] = dict(entry.toolchain_probe())
        return toolchains

    def warmup(self) -> None:
        for name, entry in self._entries.items():
            if entry.warmup is not None:
                logger.debug("Running sandbox warmup hook for verifier %s", name)
                entry.warmup()

    def load_plugin(self, plugin_name: str | None = None) -> None:
        """Load verifier registrations from PEP 621 entry points or the transitional physics plugin."""
        raw = plugin_name if plugin_name is not None else get_env("SANDBOX_PLUGIN", "")
        target = raw.strip().lower() or "physics"

        for ep in entry_points(group=SANDBOX_VERIFIER_ENTRY_POINT_GROUP):
            if ep.name.strip().lower() == target:
                registrar = ep.load()
                registrar(self)
                return

        if target == "physics":
            from backend.domains.physics.verifiers.sandbox_plugin import register_physics_verifiers

            register_physics_verifiers(self)
            return

        raise LookupError(
            f"No sandbox verifier plugin found for {target!r} "
            f"(entry-point group {SANDBOX_VERIFIER_ENTRY_POINT_GROUP!r})."
        )


_DEFAULT_REGISTRY: SandboxVerifierRegistry | None = None


def get_default_registry() -> SandboxVerifierRegistry:
    """Return the lazily initialized default SandboxVerifierRegistry."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        reg = SandboxVerifierRegistry()
        reg.load_plugin()
        _DEFAULT_REGISTRY = reg
    return _DEFAULT_REGISTRY


def reset_default_registry() -> None:
    """Reset the cached default registry (primarily for unit tests)."""
    global _DEFAULT_REGISTRY
    _DEFAULT_REGISTRY = None
