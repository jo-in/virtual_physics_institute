"""Unit and static tests for non-scaling P1 fixes (P1-6, P1-8 through P1-21)."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest

from backend import logging_config, metrics, security
from backend.budget import _lookup_pricing
from backend.llm_provider import _is_retryable_exception
from backend.mcts import MCTSDerivationTree
from backend.payloads import CompSignoffPayload, ProposalPayload, coerce_payload, coerce_steps
from backend.provers import cadabra_prover, lean4_prover, remote_client, sandbox
from backend.provers.sandbox import UnsafeVerificationCodeError
from backend.schemas import (
    DerivationStep,
    Proposal,
    VerificationArtifact,
    compress_blackboard,
)

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# P1-6: Trusted proxy CIDR allowlist, X-Forwarded-Proto & CSRF checks
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_6_trusted_proxies_cidr_and_csrf_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_TRUSTED_PROXIES", "172.28.0.0/24, 127.0.0.1/32")
    assert security.is_trusted_proxy_peer("172.28.0.10") is True
    assert security.is_trusted_proxy_peer("127.0.0.1") is True
    assert security.is_trusted_proxy_peer("198.51.100.5") is False

    class _Req:
        def __init__(self, headers: dict[str, str], scheme: str = "http", peer: str = "172.28.0.10") -> None:
            self.headers = headers
            self.url = type("U", (), {"scheme": scheme})()
            self.client = type("C", (), {"host": peer})()

    # Cross-site Sec-Fetch-Site rejected
    assert security._same_origin_or_absent(_Req({"sec-fetch-site": "cross-site", "host": "vpi.example.com"})) is False
    # Case-insensitive Host + X-Forwarded-Proto https matches https Origin
    assert (
        security._same_origin_or_absent(
            _Req(
                {
                    "origin": "https://VPI.EXAMPLE.COM",
                    "host": "vpi.example.com",
                    "x-forwarded-proto": "https",
                }
            )
        )
        is True
    )
    # Scheme mismatch rejected (http Origin against https X-Forwarded-Proto)
    assert (
        security._same_origin_or_absent(
            _Req(
                {
                    "origin": "http://vpi.example.com",
                    "host": "vpi.example.com",
                    "x-forwarded-proto": "https",
                }
            )
        )
        is False
    )
    # Cross-origin Referer rejected when Origin absent
    assert (
        security._same_origin_or_absent(
            _Req({"referer": "https://evil.example/page", "host": "vpi.example.com", "x-forwarded-proto": "https"})
        )
        is False
    )


# ---------------------------------------------------------------------------
# P1-11: MCTS progressive widening & intrinsic winner ranking
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_11_mcts_intrinsic_ranking_and_progressive_widening() -> None:
    tree = MCTSDerivationTree(session_id="sess1")
    tree.ensure_root("problem", {})

    def _prop(pid: str, score: float) -> Proposal:
        return Proposal(
            proposal_id=pid,
            title=f"Prop {pid}",
            author_id="theorist",
            author_name="Theory Chair",
            generation=1,
            physical_regime="test",
            assumptions=["a1"],
            core_ansatz_latex="x",
            steps=[DerivationStep(step_number=1, statement="s", latex="x")],
            limiting_cases=["lc1"],
            falsifiable_prediction="p",
            average_score=score,
            verification=VerificationArtifact(code="assert 1 == 1", status="VERIFIED"),
        )

    p_strong = _prop("P1", 9.5)
    p_weak = _prop("P2", 5.0)
    n1 = tree.add_child_checkpoint(
        node_id="N-P1",
        parent_node_id="root",
        branch_label="Strong",
        proposal=p_strong,
        author_id="theorist",
        author_name="Theory Chair",
        blackboard_snapshot={},
    )
    tree.backpropagate("N-P1", 0.95)
    n2 = tree.add_child_checkpoint(
        node_id="N-P2",
        parent_node_id="N-P1",
        branch_label="Weak Child",
        proposal=p_weak,
        author_id="theorist",
        author_name="Theory Chair",
        blackboard_snapshot={},
    )
    tree.backpropagate("N-P2", 0.2)
    tree.backpropagate("N-P2", 0.2)
    # Even though N-P1's mean_value was diluted by weak child N-P2, intrinsic_value keeps N-P1 on top
    assert n1.intrinsic_value is not None and n2.intrinsic_value is not None
    assert n1.intrinsic_value > n2.intrinsic_value
    best = tree.best_verified_node()
    assert best is not None and best.node_id == "N-P1"


# ---------------------------------------------------------------------------
# P1-13: Retryable transient network errors
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_13_retryable_exceptions_include_protocol_and_read_errors() -> None:
    assert _is_retryable_exception(httpx.RemoteProtocolError("reset")) is True
    assert _is_retryable_exception(httpx.ReadError("eof")) is True


# ---------------------------------------------------------------------------
# P1-15: Longest-prefix pricing, blackboard lowest-rank eviction & payload coercion
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_15_pricing_longest_prefix_and_payload_coercion(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_MODEL_PRICING_JSON", raising=False)
    assert _lookup_pricing("openai", "gpt-4o-mini-2025") == (0.15, 0.60)
    assert _lookup_pricing("openai", "o3-mini-high") == (1.10, 4.40)

    # Coerce payload deep-copies mutable fallbacks and strips whitespace-only strings
    fallback = {"title": "Fallback", "assumptions": ["a1"], "sympy_code": "assert 1 == 1"}
    out = coerce_payload({"title": "   ", "sympy_code": "   "}, ProposalPayload, fallback)
    assert out["title"] == "Fallback"
    assert out["sympy_code"] == "assert 1 == 1"
    out["assumptions"].append("mutated")
    assert fallback["assumptions"] == ["a1"]

    # coerce_steps handles latex: None without dropping the step
    steps = coerce_steps([{"step_number": 1, "statement": "Valid step", "latex": None}], [])
    assert len(steps) == 1 and steps[0]["latex"] == ""

    # CompSignoffPayload coerces Phase 5 signoff
    comp = coerce_payload(
        {"verified": True, "summary": "   "},
        CompSignoffPayload,
        {"verified": False, "summary": "Fallback summary"},
    )
    assert comp == {"verified": True, "summary": "Fallback summary"}


@pytest.mark.unit
def test_p1_15_compress_blackboard_evicts_lowest_ranked_proposal() -> None:
    p_low = Proposal(
        proposal_id="P1",
        title="Weak " + ("x" * 200),
        author_id="a",
        author_name="A",
        generation=1,
        physical_regime="r",
        assumptions=["a1"],
        core_ansatz_latex="y" * 200,
        steps=[DerivationStep(step_number=1, statement="s", latex="l")],
        limiting_cases=["lc1"],
        falsifiable_prediction="p",
        average_score=2.0,
        verification=VerificationArtifact(code="assert 1 == 1", status="FAILED"),
    )
    p_high = Proposal(
        proposal_id="P2",
        title="Strong " + ("z" * 200),
        author_id="b",
        author_name="B",
        generation=2,
        physical_regime="r",
        assumptions=["a1"],
        core_ansatz_latex="w" * 200,
        steps=[DerivationStep(step_number=1, statement="s", latex="l")],
        limiting_cases=["lc1"],
        falsifiable_prediction="p",
        average_score=9.5,
        verification=VerificationArtifact(code="assert 1 == 1", status="VERIFIED"),
    )
    # Tight budget forces eviction of 1 proposal; P1 (FAILED, score 2.0) must be dropped, keeping P2
    board = compress_blackboard("prob", 2, [], [], [p_low, p_high], [], char_budget=500)
    kept_ids = [p["proposal_id"] for p in board["active_proposals"]]
    assert kept_ids == ["P2"]


# ---------------------------------------------------------------------------
# P1-16 & P1-17: Remote client error taxonomy, engine allowlist & TLS/URL checks
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_16_and_p1_17_remote_client_and_sandbox_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "lean4-lake-physlean" in remote_client.ALLOWED_ENGINES
    assert "physlean-lake" not in remote_client.ALLOWED_ENGINES

    # Half-configured mTLS in remote client fails closed
    monkeypatch.setenv("VPI_VERIFIER_CLIENT_CERT", "/tmp/client.crt")
    monkeypatch.delenv("VPI_VERIFIER_CLIENT_KEY", raising=False)
    with pytest.raises(RuntimeError, match="must be set together"):
        remote_client._get_ssl_context()

    # Malformed VPI_VERIFIER_URL rejected via urlparse
    monkeypatch.setenv("VPI_VERIFIER_MODE", "remote")
    monkeypatch.setenv("VPI_VERIFIER_URL", "http://:8091")
    with pytest.raises(RuntimeError, match="hostname"):
        sandbox.validate_verifier_settings()


# ---------------------------------------------------------------------------
# P1-18: Lean 4 & Cadabra2 transpiler fixes
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_18_lean4_and_cadabra_transpiler_fixes() -> None:
    # Lean 4: Complex -> complex=True, Nat -> integer=True, nonnegative=True, primed theorem name safe
    lean_src = """
theorem foo' (z : Complex) (n : Nat) : z + n = n + z := by
  ring
"""
    py = lean4_prover._transpile_lean4_theorems_to_sympy_kernel(lean_src)
    assert "sp.Symbol('z', complex=True)" in py
    assert "sp.Symbol('n', integer=True, nonnegative=True)" in py
    assert repr("foo'") in py
    compile(py, "<lean-transpiled>", "exec")

    # Lean 4: char literal containing '--' does not truncate line
    stripped = lean4_prover._strip_lean_comments("def c := '-' -- real comment\n")
    assert "'-'" in stripped and "real comment" not in stripped

    # Cadabra2: reserved bridge name shadowing rejected
    with pytest.raises(UnsafeVerificationCodeError, match="shadows a reserved"):
        cadabra_prover._transpile_cadabra_to_python(
            "{a, b}::Indices.\nsp_{a b}::Symmetric.\nassert_zero(sp);\n"
        )

    # Cadabra2: canonicalise-only emits WARNING
    py_canon = cadabra_prover._transpile_cadabra_to_python(
        "{a, b}::Indices.\nT_{a b}::Symmetric.\nex := T_{a b};\ncanonicalise(ex);\n"
    )
    assert "WARNING:" in py_canon


# ---------------------------------------------------------------------------
# P1-19 & P1-20: Frontend reliability, event sync & escaping static checks
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_p1_19_and_p1_20_frontend_reliability_and_sync() -> None:
    api_js = (ROOT / "static" / "js" / "api.js").read_text(encoding="utf-8")
    sse_js = (ROOT / "static" / "js" / "sse.js").read_text(encoding="utf-8")
    report_js = (ROOT / "static" / "js" / "report.js").read_text(encoding="utf-8")
    state_js = (ROOT / "static" / "js" / "state.js").read_text(encoding="utf-8")
    index_html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")

    assert "export async function apiFetch" in api_js
    assert "export async function downloadAuthenticatedFile" in api_js
    assert "data-download-report" in report_js
    assert 'case "final_verification_signed_off":' in sse_js
    assert 'case "manuscript_signed_off":' in sse_js
    assert "if (state.eventSource !== es) return;" in sse_js
    assert "after_seq=" in sse_js
    assert 'autocomplete="new-password"' in index_html
    assert r"\u0000-\u001F" in state_js


# ---------------------------------------------------------------------------
# P1-21: Extended secret redaction & bounded fallback metric reasons
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_21_logging_redaction_and_bounded_fallback_reasons() -> None:
    sample = (
        "gemini=AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123 "
        "jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF1234567890 "
        "Authorization: Basic dXNlcjpwYXNzMTIz "
        "postgresql://vpi:supersecret@db.internal:5432/vpi "
        '{"api_key": "my-secret-value"}'
    )
    redacted = logging_config.redact_text(sample)
    assert "AIzaSyAbCdEf" not in redacted and "AIza[REDACTED]" in redacted
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted and "[REDACTED_JWT]" in redacted
    assert "dXNlcjpwYXNzMTIz" not in redacted
    assert "supersecret" not in redacted
    assert "my-secret-value" not in redacted

    # TextLogFormatter renders safe extras
    rec = logging.LogRecord("backend.test", logging.INFO, __file__, 1, "hello", (), None)
    rec.provider = "anthropic"
    formatted = logging_config.TextLogFormatter().format(rec)
    assert "provider=anthropic" in formatted

    # Fallback reasons normalize to bounded enum
    assert metrics._normalize_fallback_reason("HTTP 401 Unauthorized") == "auth_error"
    assert metrics._normalize_fallback_reason("HTTP 429 rate limit exceeded") == "rate_limited"
    assert metrics._normalize_fallback_reason("ReadTimeout after 120s") == "timeout"
    assert metrics._normalize_fallback_reason("Anthropic response truncated (stop_reason=max_tokens)") == "truncated"
    assert metrics._normalize_fallback_reason("something totally novel") == "other"
