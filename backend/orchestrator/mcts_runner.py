"""Compatibility shim for ``agentic_science_core.orchestrator.mcts_runner``."""

from __future__ import annotations

import sys
import types
from typing import Any

from agentic_science_core.orchestrator import mcts_runner as _impl
from agentic_science_core.orchestrator.mcts_runner import *  # noqa: F401, F403
from vpi_physics import plugin as _physics_plugin

_PLUGIN_REDIRECTS = frozenset({"verify_lemma_node_async"})
_DEFAULT_PLUGIN_ATTRS: dict[str, Any] = {
    name: getattr(_physics_plugin, name) for name in _PLUGIN_REDIRECTS
}
_OWN_ATTRS = frozenset(
    {"__name__", "__doc__", "__package__", "__loader__", "__spec__", "__cached__"}
)


class _MctsRunnerCompatProxy(types.ModuleType):
    """Delegate attribute access/patching to Core ``mcts_runner`` and VPI plugin hooks."""

    def __getattr__(self, name: str) -> Any:
        if name in _PLUGIN_REDIRECTS:
            return getattr(_physics_plugin, name)
        return getattr(_impl, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _OWN_ATTRS:
            super().__setattr__(name, value)
        elif name in _PLUGIN_REDIRECTS:
            super().__setattr__(name, value)
            setattr(_physics_plugin, name, value)
        else:
            setattr(_impl, name, value)

    def __delattr__(self, name: str) -> None:
        if name in _OWN_ATTRS:
            super().__delattr__(name)
        elif name in _PLUGIN_REDIRECTS:
            default_val = _DEFAULT_PLUGIN_ATTRS[name]
            super().__setattr__(name, default_val)
            setattr(_physics_plugin, name, default_val)
        else:
            delattr(_impl, name)

    def __dir__(self) -> list[str]:
        return sorted(set(dir(_impl)) | _PLUGIN_REDIRECTS)


_this = sys.modules[__name__]
if not isinstance(_this, _MctsRunnerCompatProxy):
    _proxy = _MctsRunnerCompatProxy(__name__, __doc__)
    for _attr in _OWN_ATTRS:
        if hasattr(_this, _attr):
            setattr(_proxy, _attr, getattr(_this, _attr))
    for _name, _val in _DEFAULT_PLUGIN_ATTRS.items():
        types.ModuleType.__setattr__(_proxy, _name, _val)
    sys.modules[__name__] = _proxy
