"""Multi-agent deliberation orchestrator package (domain-agnostic Core)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .session import (
    DEFAULT_MAX_SSE_PER_SESSION,
    DEFAULT_SSE_QUEUE_MAXSIZE,
    DeliberationSession,
    PhaseExecutionError,
    SandboxUnavailableError,
    TooManySubscribersError,
    get_max_sse_per_session,
)

# Optional monkeypatch hooks preserved for test suites that patch `orchestrator.fetch_arxiv_papers`
# or `orchestrator.run_verification_suite` directly.
fetch_arxiv_papers: Callable[..., Any] | None = None
run_verification_suite: Callable[..., Any] | None = None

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
