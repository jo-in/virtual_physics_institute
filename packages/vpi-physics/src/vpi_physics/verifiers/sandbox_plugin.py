"""Sandbox verifier plugin registering SymPy, Cadabra2, and Lean 4 with SandboxVerifierRegistry."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import resolve_verifier_hook

from vpi_physics.verifiers.cadabra_prover import (
    _BRIDGE_ONLY_DIRECTIVES,
    _resolve_cadabra_binary,
    _strip_cadabra_comments_and_strings,
    run_cadabra_verification,
)
from vpi_physics.verifiers.lean4_prover import (
    _resolve_lean4_binary,
    run_lean4_verification,
)
from vpi_physics.verifiers.suite import detect_prover_toolchains
from vpi_physics.verifiers.sympy_prover import run_sympy_check

if TYPE_CHECKING:
    from agentic_science_sandbox.registry import SandboxVerifierRegistry


def _warmup_sympy() -> None:
    """Pre-import SymPy so the physics sandbox toolchain is verified before accepting traffic."""
    import sympy  # type: ignore[import-untyped] # noqa: F401


def _is_native_cadabra_request(code: str) -> bool:
    resolver = resolve_verifier_hook("_resolve_cadabra_binary", _resolve_cadabra_binary)
    cdb_bin = resolver()
    uncommented = _strip_cadabra_comments_and_strings(code)
    has_bridge = any(d in uncommented for d in _BRIDGE_ONLY_DIRECTIVES)
    return bool(cdb_bin and not has_bridge)


def _is_native_lean4_request(_code: str) -> bool:
    lean_resolver = resolve_verifier_hook("_resolve_lean4_binary", _resolve_lean4_binary)
    lean_bin, _ = lean_resolver()
    return bool(lean_bin)


def _probe_prover(name: str) -> dict[str, Any]:
    tcs = detect_prover_toolchains()
    entry = tcs.get(name)
    return dict(entry) if isinstance(entry, dict) else {"available": False}


def _run_cadabra_handler(
    code: str,
    *,
    timeout_seconds: float,
    require_assertion: bool = False,
) -> ProverCheckResult:
    del require_assertion
    return run_cadabra_verification(code, timeout_seconds=timeout_seconds)


def _run_lean4_handler(
    code: str,
    *,
    timeout_seconds: float,
    require_assertion: bool = False,
) -> ProverCheckResult:
    del require_assertion
    return run_lean4_verification(code, timeout_seconds=timeout_seconds)


def register_physics_verifiers(registry: SandboxVerifierRegistry) -> None:
    """Register physics verifiers (sympy, cadabra2, lean4) into a SandboxVerifierRegistry."""
    registry.register_verifier(
        "sympy",
        run_sympy_check,
        lambda: _probe_prover("sympy"),
        is_native=False,
        warmup=_warmup_sympy,
    )
    registry.register_verifier(
        "cadabra2",
        _run_cadabra_handler,
        lambda: _probe_prover("cadabra2"),
        is_native=True,
        native_request_detector=_is_native_cadabra_request,
    )
    registry.register_verifier(
        "lean4",
        _run_lean4_handler,
        lambda: _probe_prover("lean4"),
        is_native=True,
        native_request_detector=_is_native_lean4_request,
    )
