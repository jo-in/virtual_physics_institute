"""Multi-generation 5-phase + UCT MCTS deliberation orchestrator package."""

from __future__ import annotations

import sys
import types
from typing import Any

import agentic_science_core.orchestrator as _core_orch

from ..arxiv_client import fetch_arxiv_papers as _default_fetch_arxiv_papers
from ..verifier import run_verification_suite as _default_run_verification_suite
from .session import (
    DEFAULT_MAX_SSE_PER_SESSION,
    DEFAULT_SSE_QUEUE_MAXSIZE,
    DeliberationSession,
    PhaseExecutionError,
    SandboxUnavailableError,
    TooManySubscribersError,
    get_max_sse_per_session,
)

fetch_arxiv_papers = _default_fetch_arxiv_papers
run_verification_suite = _default_run_verification_suite

__all__ = [
    "DEFAULT_MAX_SSE_PER_SESSION",
    "DEFAULT_SSE_QUEUE_MAXSIZE",
    "DeliberationSession",
    "PhaseExecutionError",
    "SandboxUnavailableError",
    "TooManySubscribersError",
    "fetch_arxiv_papers",
    "get_max_sse_per_session",
    "run_verification_suite",
]

_FORWARDED_HOOKS: dict[str, Any] = {
    "fetch_arxiv_papers": _default_fetch_arxiv_papers,
    "run_verification_suite": _default_run_verification_suite,
}


class _OrchestratorPackageProxy(types.ModuleType):
    """Forward legacy monkeypatches on ``backend.orchestrator`` to Core."""

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if name in _FORWARDED_HOOKS:
            default_fn = _FORWARDED_HOOKS[name]
            setattr(_core_orch, name, None if value is default_fn else value)

    def __delattr__(self, name: str) -> None:
        super().__delattr__(name)
        if name in _FORWARDED_HOOKS:
            setattr(_core_orch, name, None)


_this = sys.modules[__name__]
if not isinstance(_this, _OrchestratorPackageProxy):
    _proxy = _OrchestratorPackageProxy(__name__, __doc__)
    _proxy.__dict__.update(_this.__dict__)
    sys.modules[__name__] = _proxy
