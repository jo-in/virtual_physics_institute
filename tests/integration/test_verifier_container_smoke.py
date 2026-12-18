"""Optional integration smoke test for container-isolated verification when runtime + image exist."""

from __future__ import annotations

import subprocess

import pytest

from backend import verifier


@pytest.mark.integration
def test_container_verifier_smoke_when_runtime_and_image_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = verifier._resolve_container_runtime()
    if not runtime:
        pytest.skip("No docker/podman runtime installed")

    image = verifier.get_verifier_image()
    probe = subprocess.run(  # nosec B603
        [runtime, "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip(f"Verifier container image '{image}' not built locally")

    monkeypatch.setenv("VPI_VERIFIER_MODE", "container")
    ok = verifier.run_sympy_check("import sympy as sp\nassert sp.simplify('x - x') == 0")
    assert ok.status == "VERIFIED", ok.stderr

    # Network & arbitrary writes are forbidden even if AST validation were bypassed.
    monkeypatch.setattr(verifier, "validate_verification_ast", lambda *_a, **_kw: None)
    blocked = verifier.run_sympy_check("import urllib.request\nurllib.request.urlopen('http://example.com')")
    assert blocked.status == "FAILED"
