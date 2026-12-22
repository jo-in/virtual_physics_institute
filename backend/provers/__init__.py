"""Modular multi-prover verification package (SymPy, Cadabra2, Lean 4 / PhysLean)."""

from __future__ import annotations

from .cadabra_prover import run_cadabra_verification, validate_cadabra_code
from .coupling import (
    VerificationStrength,
    analyze_verification_strength,
    apply_verification_strength,
    extract_code_symbols,
    extract_latex_symbols,
)
from .lean4_prover import run_lean4_verification, validate_lean4_code
from .sandbox import (
    RemoteModeLocalExecutionError,
    SandboxOutputLimitError,
    UnsafeVerificationCodeError,
    count_meaningful_assertions,
    get_lean_timeout_seconds,
    get_numeric_timeout_seconds,
    get_sympy_python,
    get_sympy_timeout_seconds,
    get_verifier_image,
    get_verifier_mode,
    validate_verification_ast,
)
from .scratchpad import (
    ScratchpadStepResult,
    format_scratchpad_transcript,
    is_compute_action,
    run_compute_step,
    run_compute_step_async,
)
from .suite import (
    DEFAULT_MAX_CONCURRENT_VERIFICATIONS,
    VERIFICATION_QUEUE_WARN_SECONDS,
    detect_prover_toolchains,
    get_max_concurrent_verifications,
    get_verification_semaphore,
    reset_verification_semaphore,
    run_verification_suite,
    run_verification_suite_async,
)
from .sympy_prover import run_sympy_check, run_sympy_verification

__all__ = [
    "DEFAULT_MAX_CONCURRENT_VERIFICATIONS",
    "RemoteModeLocalExecutionError",
    "SandboxOutputLimitError",
    "ScratchpadStepResult",
    "VERIFICATION_QUEUE_WARN_SECONDS",
    "UnsafeVerificationCodeError",
    "VerificationStrength",
    "analyze_verification_strength",
    "apply_verification_strength",
    "count_meaningful_assertions",
    "detect_prover_toolchains",
    "extract_code_symbols",
    "extract_latex_symbols",
    "format_scratchpad_transcript",
    "get_lean_timeout_seconds",
    "get_max_concurrent_verifications",
    "get_numeric_timeout_seconds",
    "get_sympy_python",
    "get_sympy_timeout_seconds",
    "get_verification_semaphore",
    "get_verifier_image",
    "get_verifier_mode",
    "is_compute_action",
    "reset_verification_semaphore",
    "run_cadabra_verification",
    "run_compute_step",
    "run_compute_step_async",
    "run_lean4_verification",
    "run_sympy_check",
    "run_sympy_verification",
    "run_verification_suite",
    "run_verification_suite_async",
    "validate_cadabra_code",
    "validate_lean4_code",
    "validate_verification_ast",
]
