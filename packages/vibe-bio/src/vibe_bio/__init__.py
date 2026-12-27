"""Virtual Institute of Bio Engineering (VIBE) domain plugin scaffold."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .plugin import VibeDomainPlugin
    from .safety import BiosafetyPolicyGate

__all__ = ["BiosafetyPolicyGate", "VibeDomainPlugin"]


def __getattr__(name: str) -> Any:
    if name == "VibeDomainPlugin":
        from .plugin import VibeDomainPlugin

        return VibeDomainPlugin
    if name == "BiosafetyPolicyGate":
        from .safety import BiosafetyPolicyGate

        return BiosafetyPolicyGate
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
