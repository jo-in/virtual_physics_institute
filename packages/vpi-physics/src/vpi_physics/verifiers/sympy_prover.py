"""SymPy AST sandbox verification entrypoints."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import (
    UnsafeVerificationCodeError,
    _execute_python_sandbox,
    get_sympy_timeout_seconds,
    get_verifier_mode,
    resolve_verifier_hook,
    validate_verification_ast,
)

if TYPE_CHECKING:
    from agentic_science_core.schemas import VerificationArtifact
else:
    try:
        from agentic_science_core.schemas import VerificationArtifact
    except ImportError:
        from agentic_science_sandbox.models import VerificationArtifact


def run_sympy_check(
    code: str,
    timeout_seconds: float | None = None,
    *,
    require_assertion: bool = True,
) -> ProverCheckResult:
    """Execute a SymPy/NumPy/SciPy/mpmath script inside the AST-validated Python sandbox."""
    effective_timeout = (
        get_sympy_timeout_seconds() if timeout_seconds is None else float(timeout_seconds)
    )
    validator = resolve_verifier_hook("validate_verification_ast", validate_verification_ast)
    try:
        validator(code, require_assertion=require_assertion)
    except UnsafeVerificationCodeError as exc:
        return ProverCheckResult(
            prover="sympy",
            engine_used="sympy-ast-subprocess",
            code=code,
            status="FAILED",
            stdout="",
            stderr=f"AST Sandbox Rejection: {exc}",
            duration_ms=0.0,
        )

    try:
        mode = get_verifier_mode()
    except RuntimeError as exc:
        return ProverCheckResult(
            prover="sympy",
            engine_used="sympy-ast-subprocess",
            code=code,
            status="FAILED",
            stdout="",
            stderr=f"Container Sandbox Error: {exc}",
            duration_ms=0.0,
        )

    if mode == "remote":
        from agentic_science_core.remote_client import run_remote_verification

        return run_remote_verification(
            "sympy",
            code,
            timeout_seconds=effective_timeout,
            require_assertion=require_assertion,
        )

    return _execute_python_sandbox(
        code=code,
        prover="sympy",
        engine_used="sympy-ast-subprocess",
        display_code=code,
        timeout_seconds=effective_timeout,
        require_assertion=require_assertion,
    )


def run_sympy_verification(
    code: str,
    timeout_seconds: float | None = None,
    repair_attempts: int = 0,
    patched_by: str | None = None,
) -> VerificationArtifact:
    """Backward-compatible single-prover SymPy wrapper."""
    chk = run_sympy_check(code, timeout_seconds=timeout_seconds, require_assertion=True)
    return VerificationArtifact(
        code=code,
        status=chk.status,
        stdout=chk.stdout,
        stderr=chk.stderr,
        duration_ms=chk.duration_ms,
        repair_attempts=repair_attempts,
        patched_by=patched_by,
        checks=[chk],
    )
