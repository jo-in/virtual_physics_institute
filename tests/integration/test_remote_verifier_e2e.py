"""End-to-end integration test for remote sandbox service with app."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

import httpx
import pytest
from starlette.testclient import TestClient

from backend.app import app
from backend.provers.remote_client import close_remote_sandbox_client
from backend.provers.sympy_prover import run_sympy_check


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.integration
def test_remote_verifier_e2e_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify app in remote mode against a live sandbox service instance."""
    port = _get_free_port()
    health_port = _get_free_port()
    token = "e2e-sandbox-token-secret"

    # Start sandbox_service process with its own environment
    srv_env = os.environ.copy()
    srv_env["VPI_VERIFIER_MODE"] = "subprocess"
    srv_env["VPI_SANDBOX_HOST"] = "127.0.0.1"
    srv_env["VPI_SANDBOX_PORT"] = str(port)
    srv_env["VPI_SANDBOX_HEALTH_PORT"] = str(health_port)
    srv_env["VPI_SANDBOX_AUTH_TOKEN"] = token
    srv_env["VPI_ALLOW_INSECURE_VERIFIER_URL"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-m", "sandbox_service"],
        env=srv_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    # Wait for sandbox server to be ready
    ready = False
    for _ in range(50):
        try:
            with httpx.Client() as client:
                r = client.get(f"http://127.0.0.1:{port}/healthz", timeout=0.5)
                if r.status_code == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.05)

    assert ready, "sandbox_service failed to start up in time"

    # Configure app in remote mode
    monkeypatch.setenv("VPI_VERIFIER_MODE", "remote")
    monkeypatch.setenv("VPI_VERIFIER_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", token)
    monkeypatch.setenv("VPI_ALLOW_INSECURE_VERIFIER_URL", "1")
    monkeypatch.setenv("VPI_API_TOKENS", "boss:tok-admin-789:admin")

    close_remote_sandbox_client()

    try:
        # 1. SymPy verification passes through remote sandbox
        res = run_sympy_check("assert 1 + 1 == 2")
        assert res.status == "VERIFIED"
        assert res.prover == "sympy"
        assert res.engine_used == "sympy-ast-subprocess"

        # 2. Check admin readiness reports sandbox_ok = True
        app_client = TestClient(app)
        readiness_resp = app_client.get("/api/admin/readiness", headers={"Authorization": "Bearer tok-admin-789"})
        assert readiness_resp.status_code == 200
        data = readiness_resp.json()
        assert data.get("verifier_mode") == "remote"
        assert data.get("sandbox_ok") is True

    finally:
        # Terminate sandbox service process
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        close_remote_sandbox_client()

    # 3. With sandbox service stopped, check returns UNAVAILABLE
    res_down = run_sympy_check("assert 1 + 1 == 2")
    assert res_down.status == "UNAVAILABLE"
    assert "SANDBOX_UNAVAILABLE" in res_down.stderr

    # 4. /readyz is still 200 (database is up)
    app_client = TestClient(app)
    readyz_resp = app_client.get("/readyz")
    assert readyz_resp.status_code == 200

    # 5. /api/admin/readiness reports sandbox_ok = False
    admin_resp = app_client.get("/api/admin/readiness", headers={"Authorization": "Bearer tok-admin-789"})
    assert admin_resp.status_code == 200
    data = admin_resp.json()
    assert data.get("sandbox_ok") is False
