"""Unit and static regression tests for P0-1 through P0-11 security & sandbox fixes."""

from __future__ import annotations

import logging
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend import security, verifier
from backend.budget import BudgetGuard
from backend.llm_provider import BudgetedLLMClient, _PinnedIPAsyncTransport
from backend.provers import cadabra_prover, lean4_prover, sandbox
from backend.provers.sandbox import (
    SandboxOutputLimitError,
    UnsafeVerificationCodeError,
    _run_bounded_subprocess,
    is_native_verifier_request,
    mark_sandbox_server_process,
    validate_verification_ast,
)
from backend.schemas import DEFAULT_ROSTER, LLMConfig
from backend.security import UnsafeEndpointError, validate_llm_base_url

ROOT = Path(__file__).resolve().parents[2]
AGENT_IDS = [a.agent_id for a in DEFAULT_ROSTER]


# ---------------------------------------------------------------------------
# P0-1: Production vpi-sandbox mode-guard decoupling
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_1_sandbox_service_works_with_vpi_env_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.testclient import TestClient

    import sandbox_service.server as srv

    monkeypatch.setenv("VPI_ENV", "production")
    monkeypatch.setenv("VPI_ALLOW_INSECURE_VERIFIER_URL", "1")
    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", "prod-sandbox-secret")
    monkeypatch.delenv("VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER", raising=False)

    prev_token = srv._AUTH_TOKEN
    try:
        srv._init_security_and_auth()
        app = srv.create_app()
        client = TestClient(app)
        headers = {"X-Sandbox-Token": "prod-sandbox-secret"}

        tc_resp = client.get("/toolchains", headers=headers)
        assert tc_resp.status_code == 200
        assert "sympy" in tc_resp.json()["toolchains"]

        v_resp = client.post(
            "/v1/verify",
            headers=headers,
            json={
                "prover": "sympy",
                "code": "import sympy as sp\nx = sp.Symbol('x')\nassert sp.simplify((x + 1)**2 - (x**2 + 2*x + 1)) == 0\n",
                "timeout_seconds": 10.0,
            },
        )
        assert v_resp.status_code == 200
        assert v_resp.json()["status"] == "VERIFIED"
    finally:
        srv._AUTH_TOKEN = prev_token
        mark_sandbox_server_process(False)


# ---------------------------------------------------------------------------
# P0-2: Correct Linux PR_SET_DUMPABLE constant (4) & 5-arg signature
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_2_prctl_uses_constant_4_and_checks_return_code(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import sandbox_service.server as srv

    calls: list[tuple[Any, ...]] = []

    class _FakePrctl:
        argtypes: list[Any] | None = None
        restype: Any = None

        def __call__(self, *args: Any) -> int:
            calls.append(args)
            return -1

    fake_prctl = _FakePrctl()
    fake_libc = types.SimpleNamespace(prctl=fake_prctl)

    monkeypatch.setattr(srv.sys, "platform", "linux")
    monkeypatch.setattr("ctypes.CDLL", lambda _name: fake_libc)

    with caplog.at_level(logging.WARNING, logger="sandbox_service"):
        srv._apply_prctl_dumpable()

    assert calls == [(4, 0, 0, 0, 0)]
    assert fake_prctl.argtypes is not None and len(fake_prctl.argtypes) == 5
    assert any("non-zero" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# P0-3: Python sandbox NFKC & importtools bypasses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_code",
    [
        "import ｓｙｍｐｙ\nassert True\n",
        "from sympy.external.importtools import import_module\nassert True\n",
        "import sympy.external.importtools as it\nassert True\n",
        "from sympy.parsing.sympy_parser import eval_expr\nassert True\n",
        "from sympy import var\nvar('x')\nassert x == x\n",
        "import numpy.ctypeslib\nassert True\n",
    ],
)
@pytest.mark.unit
def test_p0_3_python_sandbox_blocks_nfkc_and_importtools(bad_code: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        validate_verification_ast(bad_code, require_assertion=False)


@pytest.mark.static
def test_p0_3_sandbox_runner_removes_raw_sympy_substring_check() -> None:
    src = (ROOT / "backend" / "provers" / "sandbox.py").read_text(encoding="utf-8")
    assert 'if "sympy" in _code:' not in src
    assert '"sympy.external.importtools"' in src


# ---------------------------------------------------------------------------
# P0-4: Binary chunked reads prevent unbounded readline() memory DoS
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_4_bounded_subprocess_kills_newline_free_output_flood() -> None:
    with pytest.raises(SandboxOutputLimitError):
        _run_bounded_subprocess(
            [sys.executable, "-c", "import sys; sys.stdout.write('A' * 200_000); sys.stdout.flush()"],
            timeout_seconds=5.0,
            max_output_bytes=8192,
        )


# ---------------------------------------------------------------------------
# P0-5: Native Cadabra2 & Lean 4 containment/soundness fixes
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_5_cadabra_strips_comments_and_skips_native_for_bridge_directives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A commented-out assert_zero must NOT pass validation
    with pytest.raises(UnsafeVerificationCodeError):
        cadabra_prover.validate_cadabra_code("# assert_zero(R)\nx := 1;\n")

    # A commented-out bridge directive must NOT trick is_native_verifier_request into returning False
    monkeypatch.setattr(verifier, "_resolve_cadabra_binary", lambda: "/usr/bin/cadabra2")
    monkeypatch.setattr(cadabra_prover, "_resolve_cadabra_binary", lambda: "/usr/bin/cadabra2")
    assert is_native_verifier_request("cadabra2", "# fierz_chiral_check()\nassert_zero(x)\n") is True
    assert is_native_verifier_request("cadabra2", "fierz_chiral_check()\n") is False


@pytest.mark.parametrize(
    "cheat_snippet",
    [
        "theorem t : 1 = 1 := sorryAx _ false",
        "theorem t : 1 = 1 := by exact ofReduceNat",
        "set_option linter.unusedVariables false\ntheorem t : 1 = 1 := rfl",
        "macro \"bad\" : term => `(1)\ntheorem t : 1 = 1 := rfl",
        "notation \"bad\" => 1\ntheorem t : 1 = 1 := rfl",
        "theorem «sorry» : 1 = 1 := rfl",
        "theorem t : 1 = 1 := trustCompiler",
    ],
)
@pytest.mark.unit
def test_p0_5_lean4_blocks_extended_cheat_tokens_and_guillemets(cheat_snippet: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        lean4_prover.validate_lean4_code(cheat_snippet)


@pytest.mark.unit
def test_p0_5_lean4_rejects_disallowed_axioms_and_does_not_fallback_on_native_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(verifier, "_resolve_lean4_binary", lambda: ("/usr/bin/lean", None))
    monkeypatch.setattr(lean4_prover, "_resolve_lean4_binary", lambda: ("/usr/bin/lean", None))

    # 1. Native Lean exits 0 but #print axioms reports sorryAx -> MUST FAIL
    def _fake_axiom_fail(*_a: Any, **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["lean"],
            returncode=0,
            stdout="'t1' depends on axioms: [propext, sorryAx]\n",
            stderr="",
        )

    monkeypatch.setattr(lean4_prover, "_run_native_contained", _fake_axiom_fail)
    res = lean4_prover.run_lean4_verification("theorem t1 : 1 = 1 := by rfl\n")
    assert res.status == "FAILED"
    assert "sorryAx" in res.stderr

    # 2. Native Lean exits 1 with unknown identifier 'Real' -> MUST FAIL, NOT silently fall back to SymPy
    def _fake_real_err(*_a: Any, **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["lean"],
            returncode=1,
            stdout="unknown identifier 'Real'\n",
            stderr="",
        )

    monkeypatch.setattr(lean4_prover, "_run_native_contained", _fake_real_err)
    res2 = lean4_prover.run_lean4_verification("theorem t2 (x : Real) : x = x := by rfl\n")
    assert res2.status == "FAILED"
    assert res2.engine_used == "lean4-native"


@pytest.mark.static
def test_p0_5_native_launcher_sets_rlimit_nproc() -> None:
    assert "RLIMIT_NPROC" in sandbox._NATIVE_LAUNCHER


# ---------------------------------------------------------------------------
# P0-6: Ollama loopback SSRF restriction, multicast/empty DNS, redirects, TOCTOU
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_6_ollama_loopback_port_and_auth_gating(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_ALLOWED_LLM_HOSTS", raising=False)
    monkeypatch.delenv("VPI_OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("VPI_ENV", raising=False)

    # Local dev mode: only port 11434 allowed, arbitrary loopback ports rejected
    assert validate_llm_base_url("ollama", "http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    with pytest.raises(UnsafeEndpointError):
        validate_llm_base_url("ollama", "http://127.0.0.1:6379")
    with pytest.raises(UnsafeEndpointError):
        validate_llm_base_url("ollama", "http://localhost:8090")

    # Authenticated / production mode: loopback Ollama requires explicit VPI_OLLAMA_BASE_URL or allowlist
    monkeypatch.setenv("VPI_API_TOKEN", "secret")
    with pytest.raises(UnsafeEndpointError):
        validate_llm_base_url("ollama", "http://127.0.0.1:11434")

    monkeypatch.setenv("VPI_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    assert validate_llm_base_url("ollama", "http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    with pytest.raises(UnsafeEndpointError):
        validate_llm_base_url("ollama", "http://127.0.0.1:8091")

    # Multicast IPs are rejected
    with pytest.raises(UnsafeEndpointError):
        validate_llm_base_url("openai", "https://224.0.0.1/v1")


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p0_6_empty_dns_rejected_and_unsafe_endpoint_reraised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _empty_getaddrinfo(self: Any, host: str, port: Any, **kw: Any) -> list[Any]:
        return []

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", _empty_getaddrinfo)
    with pytest.raises(UnsafeEndpointError, match="no DNS records"):
        await security.assert_endpoint_resolves_safely("openai", "https://nodns.example.com/v1")

    # UnsafeEndpointError must propagate out of call_agent_json_ex (never swallowed into fallback)
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test", base_url="https://nodns.example.com/v1"),
        budget_guard=guard,
        agent_ids=AGENT_IDS,
    )
    with pytest.raises(UnsafeEndpointError):
        await client.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="role",
            phase="p",
            generation=1,
            purpose="ssrf-test",
            user_prompt="u",
            fallback_payload={"ok": True},
        )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p0_6_pinned_ip_transport_rewrites_host_and_sets_sni(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def _fake_super(self: Any, request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["host_header"] = request.headers.get("host")
        captured["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fake_super)
    transport = _PinnedIPAsyncTransport()
    req = httpx.Request(
        "POST",
        "https://api.example.com/v1/chat/completions",
        extensions={"vpi_pinned_ip": "93.184.216.34"},
    )
    resp = await transport.handle_async_request(req)
    assert resp.status_code == 200
    assert captured["url"] == "https://93.184.216.34/v1/chat/completions"
    assert captured["host_header"] == "api.example.com"
    assert captured["sni"] == "api.example.com"


# ---------------------------------------------------------------------------
# P0-8 & P0-9: Frontend markdown XSS/$$ fix & auth/report UI fixes
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_p0_8_and_p0_9_frontend_security_and_status_invariants() -> None:
    state_js = (ROOT / "static" / "js" / "state.js").read_text(encoding="utf-8")
    api_js = (ROOT / "static" / "js" / "api.js").read_text(encoding="utf-8")
    report_js = (ROOT / "static" / "js" / "report.js").read_text(encoding="utf-8")

    # P0-8: no prefix-only @@MATHBLOCK_ check and callback replacer used for $$ preservation
    assert 'line.startsWith("@@MATHBLOCK_")' not in state_js
    assert "tokenExactRe.test(line)" in state_js
    assert "() => block" in state_js

    # P0-9: no undefined --text variable in api.js; no hardcoded green --verified on report status
    assert "var(--text," not in api_js
    assert "auth-card" in api_js
    assert 'style="color:var(--verified)"' not in report_js
    assert "r.final_verification.stderr" in report_js


# ---------------------------------------------------------------------------
# P0-10 & P0-11: Deployment secret hygiene & K8s TLS-by-default manifests
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_p0_10_and_p0_11_deployment_and_k8s_hardening() -> None:
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "secrets/" in gitignore
    assert "secrets/" in dockerignore

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "65532" in dockerfile and "USER vpi" in dockerfile

    deploy_doc = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "secrets/sandbox_token" in deploy_doc
    assert "vpi-verifier" not in deploy_doc

    k8s_sandbox = (ROOT / "deploy" / "k8s" / "vpi-sandbox.yaml").read_text(encoding="utf-8")
    assert "namespace: vpi" in k8s_sandbox
    assert "VPI_SANDBOX_TLS_CERT_FILE" in k8s_sandbox
    assert "VPI_SANDBOX_TLS_KEY_FILE" in k8s_sandbox
    assert "vpi-sandbox-tls" in k8s_sandbox
    assert 'name: VPI_ALLOW_INSECURE_VERIFIER_URL' not in k8s_sandbox
    assert "OpenShift" in k8s_sandbox

    k8s_doc = (ROOT / "docs" / "KUBERNETES.md").read_text(encoding="utf-8")
    assert 'VPI_VERIFIER_MODE: "remote"' in k8s_doc
    assert 'VPI_VERIFIER_URL: "https://vpi-sandbox.vpi.svc.cluster.local:8091"' in k8s_doc
    assert "vpi-sandbox-token" in k8s_doc
    assert "vpi-sandbox-tls" in k8s_doc
    assert "port: 8091" in k8s_doc
