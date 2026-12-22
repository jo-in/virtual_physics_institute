"""Bounded interactive compute scratchpad (REPL) running exploratory SymPy/SciPy/mpmath code in the sandbox."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel

from ..schemas import ProverCheckResult, VerificationStatus
from .sandbox import get_numeric_timeout_seconds
from .suite import get_verification_semaphore
from .sympy_prover import run_sympy_check

_MAX_TRANSCRIPT_CODE_CHARS = 1000
_MAX_TRANSCRIPT_IO_CHARS = 1200


class ScratchpadStepResult(BaseModel):
    """Outcome of a single exploratory compute turn inside the locked-down sandbox."""

    turn: int
    note: str = ""
    code: str
    status: VerificationStatus
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0


def run_compute_step(
    code: str,
    *,
    timeout_seconds: float | None = None,
) -> ProverCheckResult:
    """Execute an exploratory SymPy/NumPy/SciPy/mpmath script in the sandbox without requiring an `assert`."""
    effective_timeout = (
        get_numeric_timeout_seconds() if timeout_seconds is None else float(timeout_seconds)
    )
    return run_sympy_check(
        code,
        timeout_seconds=effective_timeout,
        require_assertion=False,
    )


async def run_compute_step_async(
    code: str,
    *,
    timeout_seconds: float | None = None,
) -> ProverCheckResult:
    """Run `run_compute_step` off the event loop, bounded by the global verification semaphore."""
    sem = get_verification_semaphore()
    async with sem:
        return await asyncio.to_thread(
            run_compute_step,
            code,
            timeout_seconds=timeout_seconds,
        )


def is_compute_action(data: Any) -> bool:
    """Return True when an LLM JSON response requests an exploratory sandbox computation."""
    if not isinstance(data, dict):
        return False
    action = str(data.get("action", "")).strip().lower()
    code = data.get("code")
    return action == "compute" and isinstance(code, str) and bool(code.strip())


def _clip(text: str, limit: int) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def format_scratchpad_transcript(steps: list[ScratchpadStepResult]) -> str:
    """Format prior exploratory compute turns into a compact transcript for the agent's next prompt."""
    if not steps:
        return ""
    blocks: list[str] = ["--- Compute Lab Scratchpad Transcript ---"]
    for step in steps:
        header = f"[Turn {step.turn} | status={step.status} | {step.duration_ms:.1f} ms]"
        if step.note:
            header += f" Note: {step.note}"
        blocks.append(header)
        blocks.append(f"Code:\n{_clip(step.code, _MAX_TRANSCRIPT_CODE_CHARS)}")
        if step.stdout:
            blocks.append(f"Stdout:\n{_clip(step.stdout, _MAX_TRANSCRIPT_IO_CHARS)}")
        if step.stderr:
            blocks.append(f"Stderr:\n{_clip(step.stderr, _MAX_TRANSCRIPT_IO_CHARS)}")
    blocks.append("--- End Scratchpad Transcript ---")
    return "\n".join(blocks)
