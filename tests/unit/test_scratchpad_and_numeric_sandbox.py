"""Unit tests for WS-1 numerical sandbox rules, configurable timeouts, and compute scratchpad helpers."""

from __future__ import annotations

import pytest

from backend.provers.coupling import analyze_verification_strength
from backend.provers.sandbox import (
    UnsafeVerificationCodeError,
    get_lean_timeout_seconds,
    get_numeric_timeout_seconds,
    get_sympy_timeout_seconds,
    validate_verification_ast,
)
from backend.provers.scratchpad import (
    ScratchpadStepResult,
    format_scratchpad_transcript,
    is_compute_action,
)


@pytest.mark.parametrize(
    "code",
    [
        "import scipy.integrate as spi\nprint(spi.quad)\n",
        "from scipy.optimize import brentq\nprint(brentq)\n",
        "from scipy.linalg import eigvalsh\nprint(eigvalsh)\n",
        "import scipy.special as sps\nprint(sps.jv(0, 1.0))\n",
        "import mpmath as mp\nprint(mp.findroot)\n",
    ],
)
@pytest.mark.unit
def test_ast_allows_safe_scipy_and_mpmath_submodules(code: str) -> None:
    validate_verification_ast(code, require_assertion=False)


@pytest.mark.parametrize(
    "code",
    [
        "import scipy.io\nprint(scipy.io)\n",
        "import scipy.io.wavfile\nprint(1)\n",
        "from scipy.io import loadmat\nprint(loadmat)\n",
        "from scipy import io\nprint(io)\n",
        "import scipy.datasets\nprint(1)\n",
        "from scipy import datasets\nprint(datasets)\n",
        "import scipy\nprint(scipy.io.savemat)\n",
        "import numpy.f2py\nprint(1)\n",
        "from numpy import ctypeslib\nprint(ctypeslib)\n",
    ],
)
@pytest.mark.unit
def test_ast_rejects_scipy_io_datasets_and_unsafe_numpy_submodules(code: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        validate_verification_ast(code, require_assertion=False)


@pytest.mark.unit
def test_configurable_timeout_getters_clamp_and_handle_invalid_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_SYMPY_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("VPI_NUMERIC_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("VPI_LEAN_TIMEOUT_SECONDS", raising=False)
    assert get_sympy_timeout_seconds() == 15.0
    assert get_numeric_timeout_seconds() == 30.0
    assert get_lean_timeout_seconds() == 45.0

    monkeypatch.setenv("VPI_SYMPY_TIMEOUT_SECONDS", "25")
    monkeypatch.setenv("VPI_NUMERIC_TIMEOUT_SECONDS", "999")
    monkeypatch.setenv("VPI_LEAN_TIMEOUT_SECONDS", "0.1")
    assert get_sympy_timeout_seconds() == 25.0
    assert get_numeric_timeout_seconds() == 120.0
    assert get_lean_timeout_seconds() == 1.0

    monkeypatch.setenv("VPI_SYMPY_TIMEOUT_SECONDS", "not-a-number")
    assert get_sympy_timeout_seconds() == 15.0


@pytest.mark.unit
def test_scratchpad_action_detection_and_transcript_formatting() -> None:
    assert is_compute_action({"action": "compute", "code": "print(1 + 1)"}) is True
    assert is_compute_action({"action": "COMPUTE", "code": "x = 2\nprint(x)"}) is True
    assert is_compute_action({"action": "compute", "code": "   "}) is False
    assert is_compute_action({"title": "Final Proposal", "sympy_code": "assert 1 == 2"}) is False
    assert is_compute_action(None) is False

    assert format_scratchpad_transcript([]) == ""
    transcript = format_scratchpad_transcript(
        [
            ScratchpadStepResult(
                turn=1,
                note="Check harmonic oscillator ground state",
                code="print(0.5)",
                status="VERIFIED",
                stdout="0.5",
                duration_ms=14.2,
            ),
            ScratchpadStepResult(
                turn=2,
                note="Retry with typo",
                code="print(x)",
                status="FAILED",
                stderr="NameError: name 'x' is not defined",
                duration_ms=8.1,
            ),
        ]
    )
    assert "Turn 1 | status=VERIFIED" in transcript
    assert "Stdout:\n0.5" in transcript
    assert "Turn 2 | status=FAILED" in transcript
    assert "NameError" in transcript


@pytest.mark.unit
def test_coupling_analyzer_recognizes_scipy_and_mpmath_as_mathematical_checks() -> None:
    scipy_code = (
        "import numpy as np\n"
        "import scipy.integrate as spi\n"
        "E_num, _ = spi.quad(lambda a: a**2, 0.0, 1.0)\n"
        "assert abs(E_num - 1.0/3.0) < 1e-8\n"
    )
    strength = analyze_verification_strength(scipy_code, r"E(a) = \int_0^1 a^2 da")
    assert strength.uses_symbolic_math is True
    assert strength.weak_self_check is False

    mpmath_code = (
        "import mpmath as mp\n"
        "r = mp.findroot(lambda x: mp.cos(x) - x, 0.5)\n"
        "assert abs(float(r) - 0.7390851332) < 1e-8\n"
    )
    mp_strength = analyze_verification_strength(mpmath_code, r"\cos(x) = x")
    assert mp_strength.uses_symbolic_math is True
    assert mp_strength.weak_self_check is False
