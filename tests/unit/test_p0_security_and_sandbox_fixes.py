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
    monkeypatch.delenv("VPI_VERIFIER_MODE", raising=False)
    monkeypatch.setattr(srv, "_MAX_REQUESTS_THRESHOLD", srv._MAX_REQUESTS_THRESHOLD)
    monkeypatch.setattr(srv, "_TOTAL_REQUESTS", srv._TOTAL_REQUESTS)
    monkeypatch.setattr(srv, "_DRAINING", srv._DRAINING)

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
    src = (
        ROOT / "packages" / "agentic-science-sandbox" / "src" / "agentic_science_sandbox" / "sandbox.py"
    ).read_text(encoding="utf-8")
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
    assert is_native_verifier_request("cadabra2", "# fierz_chiral_check()\ncanonicalise(ex);\nassert 1 == 1\n") is True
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
    from backend.llm_provider import _PINNED_DIAL_TARGET, _PinnedIPNetworkBackend

    captured: dict[str, Any] = {}

    async def _fake_super(self: Any, request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["host_header"] = request.headers.get("host")
        captured["sni"] = request.extensions.get("sni_hostname")
        captured["pinned_target"] = _PINNED_DIAL_TARGET.get()
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fake_super)
    transport = _PinnedIPAsyncTransport()
    assert isinstance(getattr(transport._pool, "_network_backend", None), _PinnedIPNetworkBackend)
    req = httpx.Request(
        "POST",
        "https://api.example.com/v1/chat/completions",
        extensions={"vpi_pinned_ip": "93.184.216.34"},
    )
    resp = await transport.handle_async_request(req)
    assert resp.status_code == 200
    assert captured["url"] == "https://api.example.com/v1/chat/completions"
    assert captured["host_header"] == "api.example.com"
    assert captured["sni"] == "api.example.com"
    assert captured["pinned_target"] == ("api.example.com", "93.184.216.34")
    assert _PINNED_DIAL_TARGET.get() is None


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

    dockerfile = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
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


# ---------------------------------------------------------------------------
# P0-12: Delimited blocks omit JSON-only response format on all live providers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    ("provider", "model", "base_url", "forbidden_key"),
    [
        ("gemini", "gemini-3.8-flash", "", "responseMimeType"),
        ("openai", "gpt-4o", "", "response_format"),
        ("deepseek", "deepseek-chat", "", "response_format"),
        ("ollama", "llama3.1", "http://127.0.0.1:11434", "format"),
        ("openai_compatible", "gpt-4o", "https://proxy.example.com/v1", "response_format"),
    ],
)
async def test_p0_12_delimited_mode_omits_json_only_api_flags(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    model: str,
    base_url: str,
    forbidden_key: str,
) -> None:
    import json

    from backend.llm_provider import PROPOSAL_BLOCK_FIELDS

    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("VPI_ENV", raising=False)
    monkeypatch.setattr(
        "backend.llm_provider.assert_endpoint_resolves_safely",
        lambda _p, _u: _async_return(["93.184.216.34"]),
    )

    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        delimited_reply = (
            '{"title": "Test"}\n'
            "<<<BLOCK:core_ansatz_latex>>>\n\\alpha + \\beta\n<<<END_BLOCK:core_ansatz_latex>>>\n"
            "<<<BLOCK:sympy_code>>>\nassert 1 == 1\n<<<END_BLOCK:sympy_code>>>"
        )
        if provider == "gemini":
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": delimited_reply}]}}]})
        if provider == "ollama":
            return httpx.Response(200, json={"message": {"content": delimited_reply}})
        return httpx.Response(200, json={"choices": [{"message": {"content": delimited_reply}}]})

    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    llm = BudgetedLLMClient(
        config=LLMConfig(provider=provider, model=model, api_key="sk-test", base_url=base_url),  # type: ignore[arg-type]
        budget_guard=guard,
        agent_ids=AGENT_IDS,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as mock_client:
        monkeypatch.setattr(llm, "_client", lambda: mock_client)
        res = await llm.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="role",
            phase="p1",
            generation=1,
            purpose="delimited-test",
            user_prompt="derive",
            fallback_payload={},
            block_fields=PROPOSAL_BLOCK_FIELDS,
        )

    assert res.fallback_reason is None
    assert captured_bodies
    sent = captured_bodies[0]
    if provider == "gemini":
        assert forbidden_key not in sent.get("generationConfig", {})
    else:
        assert forbidden_key not in sent


async def _async_return(val: Any) -> Any:
    return val


# ---------------------------------------------------------------------------
# P0-13: Python sandbox MatchClass, scipy alias .io, numpy.testing, meta_path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_code",
    [
        "match (lambda: None):\n    case object(__globals__=g):\n        pass\nassert True\n",
        "import scipy as sc\nx = sc.io\nassert True\n",
        "import numpy as np\nx = np.testing\nassert True\n",
        "import sympy.printing.preview\nassert True\n",
        "import sympy.utilities.runtests\nassert True\n",
        "import sympy.interactive\nassert True\n",
    ],
)
@pytest.mark.unit
def test_p0_13_sandbox_blocks_match_class_scipy_alias_and_numpy_testing(bad_code: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        validate_verification_ast(bad_code, require_assertion=False)


@pytest.mark.static
def test_p0_13_sandbox_runner_hardens_audit_metapath_and_globals() -> None:
    src = sandbox._SANDBOX_RUNNER
    assert '"os.posix_spawn"' in src
    assert '"code.__new__"' in src
    assert "_SandboxMetaPathFinder" in src
    assert "_sys.meta_path.insert(0," in src
    assert 'if _g not in ("_code", "_ns", "_run_user_code"):' in src


# ---------------------------------------------------------------------------
# P0-14: Native Lean 4 include_str & Cadabra2 gi_frame + token output scrub
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cheat_snippet",
    [
        'theorem t : include_str "/etc/passwd" = "" := rfl',
        "theorem t : 1 = 1 := by_elab pure ()",
        "@[init foo]\ntheorem t : 1 = 1 := rfl",
        "open _root_.IO\ntheorem t : 1 = 1 := rfl",
        "theorem t : 1 = 1 := _root_.System.FilePath.mk \"a\"",
    ],
)
@pytest.mark.unit
def test_p0_14_lean4_blocks_include_str_init_and_root_io(cheat_snippet: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        lean4_prover.validate_lean4_code(cheat_snippet)


@pytest.mark.parametrize(
    "bad_cdb",
    [
        "g = (x for x in [1])\nb = g.gi_frame.f_builtins\nassert_zero(x)\n",
        's = "{0}".format(1)\nassert_zero(x)\n',
        's = "{a}".format_map({"a": 1})\nassert_zero(x)\n',
        "x = sympify('1')\nassert_zero(x)\n",
    ],
)
@pytest.mark.unit
def test_p0_14_cadabra_blocks_frame_and_format_escapes(bad_cdb: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        cadabra_prover.validate_cadabra_code(bad_cdb)


@pytest.mark.unit
def test_p0_14_sandbox_service_scrubs_auth_token_from_output() -> None:
    import sandbox_service.server as srv
    from backend.schemas import ProverCheckResult

    prev = srv._AUTH_TOKEN
    try:
        srv._AUTH_TOKEN = b"super-secret-sandbox-token"
        leaked = ProverCheckResult(
            prover="lean4",
            engine_used="lean4-native",
            code="theorem t : 1 = 1 := rfl",
            status="VERIFIED",
            stdout="leak: super-secret-sandbox-token",
            stderr="",
            duration_ms=1.0,
        )
        scrubbed = srv._scrub_auth_token_from_result(leaked)
        assert scrubbed.status == "FAILED"
        assert "super-secret-sandbox-token" not in scrubbed.stdout
        assert "super-secret-sandbox-token" not in scrubbed.stderr
    finally:
        srv._AUTH_TOKEN = prev


# ---------------------------------------------------------------------------
# P0-15: sandbox_service lone-surrogate UTF-8 does not leak concurrency slots
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_15_lone_surrogate_rejected_400_without_leaking_slots() -> None:
    from starlette.testclient import TestClient

    import sandbox_service.server as srv

    prev_token = srv._AUTH_TOKEN
    prev_active = srv._ACTIVE_REQUESTS
    prev_native = srv._ACTIVE_NATIVE_REQUESTS
    try:
        srv._AUTH_TOKEN = b"test-token"
        srv._ACTIVE_REQUESTS = 0
        srv._ACTIVE_NATIVE_REQUESTS = 0
        app = srv.create_app()
        client = TestClient(app)
        resp = client.post(
            "/v1/verify",
            headers={"X-Sandbox-Token": "test-token", "Content-Type": "application/json"},
            content=b'{"prover":"sympy","code":"\\ud800","timeout_seconds":5.0}',
        )
        assert resp.status_code == 400
        assert srv._ACTIVE_REQUESTS == 0
        assert srv._ACTIVE_NATIVE_REQUESTS == 0
    finally:
        srv._AUTH_TOKEN = prev_token
        srv._ACTIVE_REQUESTS = prev_active
        srv._ACTIVE_NATIVE_REQUESTS = prev_native


# ---------------------------------------------------------------------------
# P0-16: SlidingWindowRateLimiter.ensure_not_limited_async blocks without recording
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p0_16_ensure_not_limited_async_blocks_locked_out_key_without_recording() -> None:
    from fastapi import HTTPException

    limiter = security.SlidingWindowRateLimiter(max_events=2, namespace="test_p0_16")
    await limiter.ensure_not_limited_async("10.0.0.1")
    await limiter.ensure_not_limited_async("10.0.0.1")
    await limiter.ensure_not_limited_async("10.0.0.1")  # does not record
    await limiter.check_async("10.0.0.1")
    await limiter.check_async("10.0.0.1")
    with pytest.raises(HTTPException) as exc_info:
        await limiter.ensure_not_limited_async("10.0.0.1")
    assert exc_info.value.status_code == 429


# ---------------------------------------------------------------------------
# P0-17: effective_scope_scheme & Compose VPI_TRUSTED_PROXIES
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_17_effective_scope_scheme_honors_trusted_proxy_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_TRUSTED_PROXIES", "172.28.0.10/32")
    trusted_scope: dict[str, Any] = {
        "type": "http",
        "scheme": "http",
        "client": ("172.28.0.10", 54321),
        "headers": [(b"x-forwarded-proto", b"https")],
    }
    untrusted_scope: dict[str, Any] = {
        "type": "http",
        "scheme": "http",
        "client": ("172.28.0.99", 54321),
        "headers": [(b"x-forwarded-proto", b"https")],
    }
    assert security.effective_scope_scheme(trusted_scope) == "https"
    assert security.effective_scope_scheme(untrusted_scope) == "http"


@pytest.mark.static
def test_p0_17_app_wires_effective_request_scheme_and_compose_sets_trusted_proxies() -> None:
    app_src = (
        ROOT
        / "packages"
        / "agentic-science-core"
        / "src"
        / "agentic_science_core"
        / "app.py"
    ).read_text(encoding="utf-8")
    assert "cookie_secure_flag(effective_request_scheme(request))" in app_src
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "VPI_TRUSTED_PROXIES: ${VPI_TRUSTED_PROXIES:-${VPI_NGINX_IP:-172.28.0.10}}" in compose


# ---------------------------------------------------------------------------
# P0-18: Reference/LaTeX IP pinning, streaming caps & tar decompression bomb
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_18_tar_bomb_non_tex_and_excessive_members_rejected() -> None:
    import io
    import tarfile

    from backend.latex_extractor import MAX_TAR_MEMBERS, LatexExtractionError, extract_tex_from_archive_bytes

    # Non-.tex binary blob exceeding bounded stream cap (4 * max_decompressed_bytes)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        blob = b"\x00" * 200_000
        info = tarfile.TarInfo(name="bomb.bin")
        info.size = len(blob)
        tar.addfile(info, io.BytesIO(blob))
    with pytest.raises(LatexExtractionError, match="maximum decompressed"):
        extract_tex_from_archive_bytes(buf.getvalue(), max_archive_bytes=64_000, max_decompressed_bytes=8_192)

    # Excessive tar member count
    buf2 = io.BytesIO()
    with tarfile.open(fileobj=buf2, mode="w:gz") as tar:
        for i in range(MAX_TAR_MEMBERS + 5):
            info = tarfile.TarInfo(name=f"f{i}.txt")
            info.size = 0
            tar.addfile(info, io.BytesIO(b""))
    with pytest.raises(LatexExtractionError, match="maximum entry count"):
        extract_tex_from_archive_bytes(buf2.getvalue())


# ---------------------------------------------------------------------------
# P0-19: Client-supplied constraint_spec bounds & AST validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_19_validate_client_constraint_spec_enforces_bounds_and_ast() -> None:
    from backend.orchestrator.constraint_spec import MAX_SPEC_CHECKS, validate_client_constraint_spec

    too_many = {
        "title": "Bounded",
        "checks": [
            {"name": f"c{i}", "sympy_code": "import sympy as sp\nassert RESULT_EXPR == 1"}
            for i in range(MAX_SPEC_CHECKS + 1)
        ],
    }
    with pytest.raises(ValueError, match="exceeds maximum"):
        validate_client_constraint_spec(too_many)

    unsafe = {
        "title": "Unsafe",
        "checks": [{"name": "evil", "sympy_code": "import os\nassert RESULT_EXPR == 1"}],
    }
    with pytest.raises(UnsafeVerificationCodeError):
        validate_client_constraint_spec(unsafe)


# ---------------------------------------------------------------------------
# P0-20: Isolated eval grader srepr validation & randomized oracle token
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p0_20_eval_grader_srepr_validation_and_isolated_oracle_script() -> None:
    from backend.evals.grader import _validate_srepr_expr, build_isolated_oracle_script

    names = _validate_srepr_expr("Mul(Integer(-1), Rational(1, 720), Pow(pi, Integer(2)), Pow(Symbol('a', positive=True), Integer(-3)))")
    assert {"Mul", "Integer", "Rational", "Pow", "pi", "Symbol"} <= names

    with pytest.raises(UnsafeVerificationCodeError):
        _validate_srepr_expr("__import__('os').system('id')")

    script = build_isolated_oracle_script(
        "srepr",
        "Symbol('a', positive=True)",
        'assert RESULT_EXPR is not None\nprint("ORACLE_PASS")\n',
        "ORACLE_PASS_deadbeef",
    )
    assert "ORACLE_PASS_deadbeef" in script
    assert 'print("ORACLE_PASS")' not in script
    assert "from sympy import Symbol" in script


# ---------------------------------------------------------------------------
# P0-21: Dockerfile.sandbox no curl|sh & CI bandit scans sandbox_service
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_p0_21_dockerfile_sandbox_and_ci_bandit_hardening() -> None:
    df_sb = (ROOT / "docker" / "Dockerfile.sandbox").read_text(encoding="utf-8")
    assert "elan-init.sh | " not in df_sb
    assert "sha256sum -c -" in df_sb
    assert "command -v dnf || command -v microdnf" in df_sb
    assert '"${PKG_MGR}" install -y cadabra2 && "${PKG_MGR}" clean all;' in df_sb

    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "bandit -q -r packages backend sandbox_service -c pyproject.toml" in ci
