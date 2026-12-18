"""SymPy AST sandbox verification entrypoints."""

from __future__ import annotations

from ..schemas import ProverCheckResult, VerificationArtifact
from .sandbox import (
    UnsafeVerificationCodeError,
    _execute_python_sandbox,
    get_verifier_mode,
    resolve_verifier_hook,
    validate_verification_ast,
)


def run_sympy_check(code: str, timeout_seconds: float = 5.0) -> ProverCheckResult:
    """Execute a SymPy verification script inside the AST-validated Python sandbox."""
    validator = resolve_verifier_hook("validate_verification_ast", validate_verification_ast)
    try:
        validator(code, require_assertion=True)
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
        from .remote_client import run_remote_verification

        return run_remote_verification(
            "sympy",
            code,
            timeout_seconds=timeout_seconds,
            require_assertion=True,
        )

    return _execute_python_sandbox(
        code=code,
        prover="sympy",
        engine_used="sympy-ast-subprocess",
        display_code=code,
        timeout_seconds=timeout_seconds,
        require_assertion=True,
    )


def run_sympy_verification(
    code: str,
    timeout_seconds: float = 5.0,
    repair_attempts: int = 0,
    patched_by: str | None = None,
) -> VerificationArtifact:
    """Backward-compatible single-prover SymPy wrapper."""
    chk = run_sympy_check(code, timeout_seconds=timeout_seconds)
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
