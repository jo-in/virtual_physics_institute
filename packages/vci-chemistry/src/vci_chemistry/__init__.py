"""Virtual Chemistry Institute (VCI) domain plugin scaffold."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .plugin import ChemistryDomainPlugin
    from .safety import ChemSafetyPolicyGate

__all__ = ["ChemSafetyPolicyGate", "ChemistryDomainPlugin"]


def __getattr__(name: str) -> Any:
    if name == "ChemistryDomainPlugin":
        from .plugin import ChemistryDomainPlugin

        return ChemistryDomainPlugin
    if name == "ChemSafetyPolicyGate":
        from .safety import ChemSafetyPolicyGate

        return ChemSafetyPolicyGate
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
