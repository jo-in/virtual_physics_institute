"""Regression tests for P2-3, P2-7 (infra/container/NGINX/K8s hardening) and P2-9 (auth/metrics/logging/app)."""

from __future__ import annotations

import ast
import http.server
import logging
import os
import socketserver
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from backend import auth_sessions, logging_config, metrics
from backend.oidc import OIDCClient, OIDCConfig, OIDCError
from backend.persistence import PersistenceStore
from sandbox_service import server as sandbox_server

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# P2-3 & P2-7: Static container, Compose, NGINX, K8s, .dockerignore, .env.example
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_p2_3_and_p2_7_dockerfiles_pinned_aligned_and_hardened() -> None:
    assert not (ROOT / "Dockerfile.verifier").exists()

    df = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert "ghcr.io/astral-sh/uv:0.6.2@sha256:" in df
    assert "python:3.11-slim@sha256:" in df
    assert "pip install --no-cache-dir uv" not in df
    assert "--extra scale" in df

    df_sb = (ROOT / "docker" / "Dockerfile.sandbox").read_text(encoding="utf-8")
    assert "ghcr.io/astral-sh/uv:0.6.2@sha256:" in df_sb
    assert "ubi9/python-311@sha256:" in df_sb
    assert "ubi9/python-311-minimal:latest" not in df_sb
    assert "--chown=0:0" in df_sb
    assert "chown -R 0:0 /app" in df_sb
    assert "--chown=65532:65532" not in df_sb
    assert "VECLIB_MAXIMUM_THREADS=1" in df_sb
    assert "HEALTHCHECK" in df_sb and "--healthcheck" in df_sb


@pytest.mark.static
def test_p2_3_and_p2_7_compose_nginx_k8s_and_ignore_hardening() -> None:
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "postgres:16-alpine@sha256:" in compose
    assert "nginx:1.27-alpine@sha256:" in compose
    assert "/tmp:rw,noexec,nosuid,nodev,size=64m" in compose

    app_block = compose.split("\n  vpi-app:\n", 1)[1].split("\n\n  nginx:\n", 1)[0]
    assert "read_only: true" in app_block
    assert "no-new-privileges:true" in app_block
    assert "cap_drop:" in app_block and "- ALL" in app_block
    assert "mem_limit:" in app_block and "pids_limit:" in app_block

    pg_block = compose.split("\n  postgres:\n", 1)[1].split("\n\n  vpi-app:\n", 1)[0]
    assert "no-new-privileges:true" in pg_block
    assert "cap_drop:" in pg_block and "- ALL" in pg_block
    assert "mem_limit:" in pg_block and "pids_limit:" in pg_block

    nginx_conf = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    assert "map $http_host $vpi_host_allowed" in nginx_conf
    assert "return 421;" in nginx_conf
    assert "http2 on;" in nginx_conf
    assert "location ~ ^/api/sessions/[^/]+/events$" in nginx_conf
    # Global location / should not disable proxy buffering or use 3600s timeout
    after_sse = nginx_conf.split("location ~ ^/api/sessions/[^/]+/events$", 1)[1]
    sse_block, _, default_loc = after_sse.partition("location / {")
    assert "proxy_buffering off;" in sse_block
    assert "proxy_read_timeout 3600s;" in sse_block
    assert "proxy_buffering off;" not in default_loc
    assert "proxy_read_timeout 3600s;" not in default_loc

    k8s = (ROOT / "deploy" / "k8s" / "vpi-sandbox.yaml").read_text(encoding="utf-8")
    assert "terminationGracePeriodSeconds: 195" in k8s
    assert "ephemeral-storage:" in k8s
    assert "- --liveness" in k8s
    assert "- --readiness" in k8s
    assert "kind: PodDisruptionBudget" in k8s

    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "**/__pycache__" in dockerignore
    assert "**/*.pyc" in dockerignore

    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "VPI_VERIFIER_URL=https://vpi-sandbox:8091" in env_example


# ---------------------------------------------------------------------------
# P2-3 & P2-7: Sandbox /livez vs /readyz and stdlib-only lazy --healthcheck
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p2_7_sandbox_livez_stays_200_while_draining_and_readyz_flips_503() -> None:
    main_client = TestClient(sandbox_server.create_app())
    health_client = TestClient(sandbox_server.create_health_app())
    prev = sandbox_server._DRAINING
    try:
        sandbox_server._DRAINING = False
        assert main_client.get("/livez").status_code == 200
        assert main_client.get("/readyz").status_code == 200
        assert health_client.get("/livez").status_code == 200
        assert health_client.get("/readyz").status_code == 200

        sandbox_server._DRAINING = True
        assert main_client.get("/livez").status_code == 200
        assert health_client.get("/livez").status_code == 200
        assert main_client.get("/readyz").status_code == 503
        assert health_client.get("/readyz").status_code == 503
        assert health_client.get("/healthz").status_code == 503
    finally:
        sandbox_server._DRAINING = prev


@pytest.mark.unit
def test_p2_3_sandbox_main_healthcheck_does_not_import_starlette_or_pydantic() -> None:
    src = (ROOT / "sandbox_service" / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and "sandbox_service" in node.module:
            pytest.fail("sandbox_service/__main__.py must lazy-import sandbox_service.server")

    # Spin up a tiny stdlib HTTP server to answer /livez and /readyz on loopback.
    seen_paths: list[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen_paths.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

    with socketserver.TCPServer(("127.0.0.1", 0), _Handler) as httpd:
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            env = {
                **os.environ,
                "VPI_SANDBOX_HEALTH_PORT": str(port),
                "VPI_SANDBOX_PORT": str(port),
            }
            check_code = (
                "import sys; import sandbox_service.__main__ as m; "
                "rc = m._run_probe('/livez'); "
                "assert rc == 0, rc; "
                "assert 'starlette' not in sys.modules; "
                "assert 'pydantic' not in sys.modules; "
                "assert 'sandbox_service.server' not in sys.modules"
            )
            proc = subprocess.run(
                [sys.executable, "-c", check_code],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert proc.returncode == 0, proc.stderr
            assert "/livez" in seen_paths
        finally:
            httpd.shutdown()


# ---------------------------------------------------------------------------
# P2-9: OIDC, auth_sessions, metrics, logging, persistence & app edge cases
# ---------------------------------------------------------------------------


def _make_oidc_client() -> OIDCClient:
    return OIDCClient(
        OIDCConfig(
            issuer="https://idp.example.test",
            client_id="vpi-client",
            client_secret="secret",
            redirect_uri="https://vpi.example.test/api/auth/oidc/callback",
            scopes=("openid", "profile"),
        )
    )


@pytest.mark.unit
async def test_p2_9_oidc_rejects_non_dict_jwks_and_token_responses() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": "https://idp.example.test",
                    "authorization_endpoint": "https://idp.example.test/auth",
                    "token_endpoint": "https://idp.example.test/token",
                    "jwks_uri": "https://idp.example.test/jwks",
                },
            )
        if request.url.path.endswith("/jwks"):
            return httpx.Response(200, json=["not-a-dict"])
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json=["not-a-dict"])
        return httpx.Response(404)

    transport = httpx.MockTransport(_handler)
    client = _make_oidc_client()
    client._http = lambda: httpx.AsyncClient(transport=transport)  # type: ignore[method-assign]

    with pytest.raises(OIDCError, match="not a JSON object"):
        await client._load_jwks(force=True)
    with pytest.raises(OIDCError, match="not a JSON object"):
        await client.exchange_code("code-123", "verifier-123")


@pytest.mark.unit
async def test_p2_9_oidc_signing_key_filters_by_use_and_alg() -> None:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_jwk = jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key(), as_dict=True)
    sig_jwk = {**pub_jwk, "kid": "sig-1", "use": "sig", "alg": "RS256"}
    enc_jwk = {**pub_jwk, "kid": "enc-1", "use": "enc", "alg": "RSA-OAEP"}

    client = _make_oidc_client()
    client._jwks = [sig_jwk, enc_jwk]
    client._jwks_at = 1e18  # fresh cache

    # kid=None should succeed when exactly one matching sig key exists beside an enc key
    key = await client._signing_key(None, alg="RS256")
    assert key is not None

    # Mismatched alg must fail even when kid matches
    with pytest.raises(OIDCError, match="no matching signing key"):
        await client._signing_key("sig-1", alg="RS384")

    # Encryption key must never be selected for signing
    with pytest.raises(OIDCError, match="no matching signing key"):
        await client._signing_key("enc-1", alg="RS256")


@pytest.mark.unit
def test_p2_9_auth_sessions_float_env_rejects_inf_and_nan(monkeypatch: pytest.MonkeyPatch) -> None:
    for bad in ("inf", "-inf", "Infinity", "nan", "NaN", "0", "-5"):
        monkeypatch.setenv("VPI_AUTH_SESSION_MAX_HOURS", bad)
        assert auth_sessions._float_env("VPI_AUTH_SESSION_MAX_HOURS", 8.0) == 8.0
    monkeypatch.setenv("VPI_AUTH_SESSION_MAX_HOURS", "12.5")
    assert auth_sessions._float_env("VPI_AUTH_SESSION_MAX_HOURS", 8.0) == 12.5


@pytest.mark.unit
def test_p2_9_metrics_fallback_lock_and_prometheus_buckets() -> None:
    reg = metrics._FallbackRegistry()
    errors: list[Exception] = []

    def _worker(idx: int) -> None:
        try:
            reg.register_counter(f"c_{idx}", "help", ("a",))
            reg.register_histogram(f"h_{idx}", "help", ("a",))
            reg.inc_counter(f"c_{idx}", 1.0, ("v",))
            reg.observe_histogram(f"h_{idx}", 0.5, ("v",))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors

    if metrics._HAS_PROMETHEUS:
        # Both histograms must use _DEFAULT_BUCKETS rather than prometheus_client defaults.
        expected_upper_bounds = list(metrics._DEFAULT_BUCKETS) + [float("inf")]
        assert list(metrics._H_LLM_LATENCY._upper_bounds) == expected_upper_bounds
        assert list(metrics._H_PROVER_DURATION._upper_bounds) == expected_upper_bounds


@pytest.mark.unit
def test_p2_9_text_log_formatter_escapes_crlf() -> None:
    fmt = logging_config.TextLogFormatter()
    record = logging.LogRecord(
        name="vpi.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello\nFAKE INFO injected\rline",
        args=(),
        exc_info=None,
    )
    record.request_id = "req\n123"
    record.session_id = "sess\r456"
    record.user_note = "a\nb\rc"
    out = fmt.format(record)
    assert "\n" not in out
    assert "\r" not in out
    assert "\\nFAKE INFO injected\\rline" in out
    assert "req=req\\n123" in out
    assert "sess=sess\\r456" in out
    assert "user_note=a\\nb\\rc" in out


@pytest.mark.unit
def test_p2_9_count_sessions_not_capped_at_100(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{(tmp_path / 'count_test.db').as_posix()}")
    try:
        with store._connect() as conn:
            cur = conn.cursor()
            for i in range(105):
                cur.execute(
                    """
                    INSERT INTO vpi_sessions (
                        session_id, problem, scenario_key, phase, generation, max_generations,
                        budget_per_agent, search_mode, mcts_rollouts, exploration_c,
                        decorrelation_preset, config_json, state_json, created_at, updated_at,
                        owner_id, project_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"sess_{i:03d}",
                        "problem",
                        "sc",
                        "idle",
                        1,
                        2,
                        10,
                        "mcts",
                        1,
                        1.41,
                        "uniform",
                        "{}",
                        "{}",
                        "2026-01-01T00:00:00Z",
                        "2026-01-01T00:00:00Z",
                        "alice" if i < 102 else "bob",
                        "",
                    ),
                )
            conn.commit()
        assert store.count_sessions() == 105
        assert store.count_sessions(owner_id="alice") == 102
        assert store.count_sessions(owner_id="bob") == 3
    finally:
        store.close()


@pytest.mark.unit
async def test_p2_9_requires_live_llm_rejects_unknown_override_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import backend.app as app_mod
    from backend.schemas import CreateSessionRequest, LLMConfig, Project

    store = PersistenceStore(f"sqlite:///{(tmp_path / 'live_llm.db').as_posix()}")
    monkeypatch.setattr(app_mod, "STORE", store)
    proj = Project(
        project_id="live_proj",
        title="Live Benchmark",
        core_question="Test problem",
        requires_live_llm=True,
    )
    monkeypatch.setattr(store, "get_project", lambda _pid: proj)

    from fastapi import HTTPException

    from backend.security import Principal

    req = CreateSessionRequest(
        problem="Test problem",
        project_id="live_proj",
        llm_config=LLMConfig(provider="benchmark"),
        agent_llm_overrides={"nonexistent_ghost_agent": LLMConfig(provider="openai", model="gpt-4o")},
    )
    principal = Principal(user_id="alice", role="admin")
    with pytest.raises(HTTPException) as exc_info:
        await app_mod.create_session(req, principal)
    assert exc_info.value.status_code == 400
    store.close()


@pytest.mark.unit
async def test_p2_9_sse_generator_stops_when_request_disconnected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import asyncio

    import backend.app as app_mod
    from backend.schemas import PhaseId, WorldEvent
    from backend.security import Principal

    class _DummySession:
        session_id = "sse_disc_test"
        owner_id = "alice"
        phase = PhaseId.GROUNDING_BRAINSTORM
        failure_reason = None
        events: list[WorldEvent] = []

        def __init__(self) -> None:
            self.unsubscribed = False
            self._q: asyncio.Queue[WorldEvent | None] = asyncio.Queue()

        def subscribe(self) -> asyncio.Queue[WorldEvent | None]:
            return self._q

        def unsubscribe(self, _q: asyncio.Queue[WorldEvent | None]) -> None:
            self.unsubscribed = True

    dummy = _DummySession()
    monkeypatch.setattr(app_mod, "EVENT_PUBSUB", None)
    monkeypatch.setitem(app_mod.SESSIONS, dummy.session_id, dummy)

    # Make asyncio.wait_for raise TimeoutError immediately so keep-alive path runs without waiting 15s
    async def _fast_timeout(coro: Any, timeout: float = 0.0) -> Any:
        coro.close()
        raise TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", _fast_timeout)

    fake_request = type(
        "_Req",
        (),
        {
            "headers": {},
            "is_disconnected": AsyncMock(return_value=True),
        },
    )()
    principal = Principal(user_id="alice", role="admin")
    resp = await app_mod.stream_session_events(dummy.session_id, fake_request, principal, after_seq=0)  # type: ignore[arg-type]
    chunks: list[Any] = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk)
    assert chunks == []
    assert dummy.unsubscribed is True
    app_mod.SESSIONS.pop(dummy.session_id, None)


@pytest.mark.unit
def test_sandbox_allows_transitive_sympy_scipy_imports_while_blocking_user_access() -> None:
    import re

    from backend.provers import sandbox as sb

    for mod in (
        "sympy.printing.preview",
        "sympy.interactive",
        "sympy.utilities.runtests",
        "numpy.f2py",
        "scipy.io",
        "scipy.datasets",
    ):
        assert mod in sb.FORBIDDEN_SUBMODULES
        assert f'"{mod}"' in sb._SANDBOX_RUNNER

    m = re.search(r"_always_blocked_submodules\s*=\s*frozenset\(\{([^}]*)\}\)", sb._SANDBOX_RUNNER)
    assert m is not None
    always_block = m.group(1)
    assert '"sympy.printing.preview"' not in always_block
    assert '"sympy.interactive"' not in always_block
    assert '"numpy.f2py"' not in always_block
    assert '"scipy.io"' in always_block
    assert '"scipy.datasets"' in always_block
    assert '"sympy.utilities.runtests"' in always_block
    assert "def _blocked_sympy_helper" in sb._SANDBOX_RUNNER
