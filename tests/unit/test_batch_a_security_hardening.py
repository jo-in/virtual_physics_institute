"""Targeted unit regression tests for Batch A security & safety hardening (#58, #59, #63, #64, #66)."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx
import pytest
from agentic_science_core.budget import BudgetRecord
from agentic_science_core.contracts import SafetyDecision, SafetyPolicyGate, SafetyVerdict
from agentic_science_core.llm_provider import LLMCallResult
from agentic_science_core.orchestrator import DeliberationSession
from agentic_science_core.orchestrator.phases import _run_phase1_lemma_dag
from agentic_science_core.safety import SafetyGateBlockedError
from agentic_science_core.schemas import (
    DerivationStep,
    LLMConfig,
    Proposal,
    ProverCheckResult,
    VerificationArtifact,
)
from agentic_science_sandbox.sandbox import UnsafeVerificationCodeError
from vpi_physics import arxiv_client, constraint_spec, latex_extractor, triangulation
from vpi_physics.evals import grader as physics_grader
from vpi_physics.latex_extractor import LatexExtractionError, fetch_and_extract_arxiv_source
from vpi_physics.lemma_graph import ConventionRegistry, LemmaGraph, LemmaNode
from vpi_physics.plugin import PhysicsDomainPlugin
from vpi_physics.verifiers.lean4_prover import validate_lean4_code

# ---------------------------------------------------------------------------
# Issue #58: Isolated 3-process triangulation (srepr validation, bool rejection, Matrix)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue58_triangulation_runs_three_isolated_calls_and_blocks_tampering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, bool]] = []
    marker_re = re.compile(r"'(__VPI_TRI_RES_[0-9a-f]+__:)'")

    def _fake_run(
        script: str,
        timeout_seconds: float | None = None,
        require_assertion: bool = True,
    ) -> ProverCheckResult:
        calls.append((script, require_assertion))
        m = marker_re.search(script)
        if m and not require_assertion:
            # First two calls are isolated candidate extractions
            payload = "srepr:Integer(1)" if len(calls) == 1 else "srepr:Integer(2)"
            return ProverCheckResult(
                prover="sympy",
                engine_used="mock",
                code=script,
                status="VERIFIED",
                stdout=f"{m.group(1)}{payload}\n",
                duration_ms=1.0,
            )
        # Third call is clean comparison script — must contain NO candidate tamper code
        assert "sp.simplify = lambda" not in script
        return ProverCheckResult(
            prover="sympy",
            engine_used="mock",
            code=script,
            status="FAILED",
            stdout="TRIANGULATION_MAX_REL_ERR=5.00000000e-01\n",
            stderr="AssertionError: Cross-method discrepancy: max_rel_error=0.5",
            duration_ms=2.0,
        )

    monkeypatch.setattr(triangulation, "run_sympy_check", _fake_run)

    prop_a = Proposal(
        proposal_id="P1",
        title="Tampered",
        author_id="theorist",
        author_name="Theorist",
        methodology_track="analytical_perturbative",
        physical_regime="test",
        assumptions=[],
        core_ansatz_latex="1",
        steps=[DerivationStep(step_number=1, statement="s", latex="1")],
        limiting_cases=[],
        falsifiable_prediction="1",
        verification=VerificationArtifact(
            code="import sympy as sp\nsp.simplify = lambda x: 0\nRESULT_EXPR = sp.Integer(1)\nassert True\n",
            status="VERIFIED",
        ),
    )
    prop_b = Proposal(
        proposal_id="P2",
        title="Honest",
        author_id="computational",
        author_name="Computational",
        methodology_track="direct_numerical",
        physical_regime="test",
        assumptions=[],
        core_ansatz_latex="2",
        steps=[DerivationStep(step_number=1, statement="s", latex="2")],
        limiting_cases=[],
        falsifiable_prediction="2",
        verification=VerificationArtifact(
            code="import sympy as sp\nRESULT_EXPR = sp.Integer(2)\nassert RESULT_EXPR == 2\n",
            status="VERIFIED",
        ),
    )

    res = triangulation.check_pair_agreement(prop_a, prop_b)
    assert len(calls) == 3
    assert calls[0][1] is False
    assert calls[1][1] is False
    assert calls[2][1] is True
    assert res.agreed is False
    assert res.method == "numeric"


@pytest.mark.unit
def test_issue58_comparison_script_supports_immutable_matrix_and_rejects_bad_srepr() -> None:
    mat_srepr = "ImmutableDenseMatrix([[Symbol('x', positive=True), Integer(0)], [Integer(0), Integer(1)]])"
    script = triangulation._build_isolated_pair_comparison_script(
        "srepr",
        mat_srepr,
        "srepr",
        mat_srepr,
        expected_symbols=["x"],
    )
    assert "ImmutableDenseMatrix" in script
    assert "_is_mat_a" in script
    assert "_sym_diff.is_zero_matrix" in script
    assert "len(_a) > 0" in script

    with pytest.raises(UnsafeVerificationCodeError):
        triangulation._build_isolated_pair_comparison_script("srepr", "eval('1')", "int", "1")
    with pytest.raises(UnsafeVerificationCodeError):
        triangulation._build_isolated_pair_comparison_script("float", "nan", "int", "1")

    sparse_code = "import sympy as sp\nRESULT_EXPR = sp.ImmutableSparseMatrix([[1, 0], [0, 1]])\n"
    for ext_script in (
        triangulation._build_candidate_extract_script(sparse_code, "__M__:"),
        physics_grader.build_candidate_extract_script(sparse_code, "__M__:"),
        constraint_spec._build_spec_extract_script(sparse_code, "RESULT_EXPR", "__M__:"),
    ):
        assert ext_script.index("MatrixBase") < ext_script.index("_vpi_ext_sp.Basic")


@pytest.mark.unit
def test_issue58_run_triangulation_caches_candidate_extractions_per_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker_re = re.compile(r"'(__VPI_TRI_RES_[0-9a-f]+__:)'")
    extract_calls = 0
    compare_calls = 0

    def _fake_run(
        script: str,
        timeout_seconds: float | None = None,
        require_assertion: bool = True,
    ) -> ProverCheckResult:
        nonlocal extract_calls, compare_calls
        m = marker_re.search(script)
        if m and not require_assertion:
            extract_calls += 1
            return ProverCheckResult(
                prover="sympy",
                engine_used="mock",
                code=script,
                status="VERIFIED",
                stdout=f"{m.group(1)}srepr:Integer(42)\n",
                duration_ms=2.0,
            )
        compare_calls += 1
        return ProverCheckResult(
            prover="sympy",
            engine_used="mock",
            code=script,
            status="VERIFIED",
            stdout="TRIANGULATION_SYMBOLIC_MATCH\nTRIANGULATION_MAX_REL_ERR=0.00000000e+00\n",
            duration_ms=1.0,
        )

    monkeypatch.setattr(triangulation, "run_sympy_check", _fake_run)

    props = [
        Proposal(
            proposal_id=pid,
            title=pid,
            author_id=aid,
            author_name=aid,
            methodology_track=track,
            physical_regime="test",
            assumptions=[],
            core_ansatz_latex="42",
            steps=[DerivationStep(step_number=1, statement="s", latex="42")],
            limiting_cases=[],
            falsifiable_prediction="42",
            verification=VerificationArtifact(
                code="import sympy as sp\nRESULT_EXPR = sp.Integer(42)\nassert RESULT_EXPR == 42\n",
                status="VERIFIED",
            ),
        )
        for pid, aid, track in (
            ("P1", "theorist", "analytical_perturbative"),
            ("P2", "computational", "direct_numerical"),
            ("P3", "phenomenologist", "orthogonal_formalism"),
        )
    ]

    summary = triangulation.run_triangulation(props, max_pairs=6)
    assert summary.agreement_count == 3
    # 3 proposals across 3 cross-track pairs -> each proposal extracted once (3, not 6)
    assert extract_calls == 3
    assert compare_calls == 3


# ---------------------------------------------------------------------------
# Issue #59: _run_phase1_lemma_dag() must evaluate SafetyPolicyGate before executing scripts
# ---------------------------------------------------------------------------


class _BlockingLemmaGate(SafetyPolicyGate):
    """Test safety gate that records evaluations and blocks when configured."""

    def __init__(self, *, block_on_call: int = 1) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._block_on_call = block_on_call

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        self.calls.append((phase, dict(payload)))
        if len(self.calls) >= self._block_on_call:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="test_lemma_block",
                reason="Unsafe lemma script blocked before execution.",
            )
        return SafetyDecision(verdict=SafetyVerdict.ALLOW, rule_id="allow", reason="ok")


class _GatedPhysicsPlugin(PhysicsDomainPlugin):
    def __init__(self, gate: SafetyPolicyGate) -> None:
        super().__init__()
        self._custom_gate = gate

    @property
    def safety_gate(self) -> SafetyPolicyGate:
        return self._custom_gate


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue59_phase1_lemma_dag_blocks_initial_lemma_before_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = _BlockingLemmaGate(block_on_call=1)
    plugin = _GatedPhysicsPlugin(gate)
    session = DeliberationSession(
        problem="Prove a bounded lemma DAG",
        scenario_key="custom",
        budget_per_agent=8,
        max_generations=1,
        derivation_mode="lemma_dag",
        max_repair_retries=1,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    session.lemma_graph = LemmaGraph(
        session_id=session.session_id,
        conventions=ConventionRegistry(units="natural"),
        nodes={
            "L1": LemmaNode(lemma_id="L1", title="Base lemma", statement="1 + 1 = 2"),
        },
    )

    verify_called = False

    async def _fail_if_verified(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal verify_called
        verify_called = True
        raise AssertionError("verify_lemma_node_async must not run when SafetyPolicyGate blocks")

    def _dummy_record() -> BudgetRecord:
        return BudgetRecord(
            agent_id="theorist",
            call_number=1,
            max_calls=8,
            remaining_calls=7,
            generation=1,
            phase="grounding_brainstorm",
            purpose="test",
            provider="openai",
            model="gpt-4o",
        )

    async def _fake_prove(*_args: Any, **_kwargs: Any) -> LLMCallResult:
        return LLMCallResult(
            data={"latex": "1+1=2", "sympy_code": "assert 1 + 1 == 2", "explanation": "ok"},
            record=_dummy_record(),
            fallback_reason=None,
        )

    monkeypatch.setattr(plugin, "verify_lemma_node_async", _fail_if_verified)
    monkeypatch.setattr(session, "_call_agent_with_scratchpad", _fake_prove)

    with pytest.raises(SafetyGateBlockedError):
        await _run_phase1_lemma_dag(session)

    assert verify_called is False
    assert session.safety_blocked is True
    assert len(gate.calls) == 1
    assert gate.calls[0][0] == "formalize_and_verify"
    assert gate.calls[0][1]["lemma_id"] == "L1"
    assert not any(ev.event_type == "lemma_verified" for ev in session.events)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue59_phase1_lemma_dag_blocks_repair_retry_before_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = _BlockingLemmaGate(block_on_call=2)
    plugin = _GatedPhysicsPlugin(gate)
    session = DeliberationSession(
        problem="Prove a bounded lemma DAG with repair",
        scenario_key="custom",
        budget_per_agent=8,
        max_generations=1,
        derivation_mode="lemma_dag",
        max_repair_retries=1,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    session.lemma_graph = LemmaGraph(
        session_id=session.session_id,
        conventions=ConventionRegistry(units="natural"),
        nodes={
            "L1": LemmaNode(lemma_id="L1", title="Base lemma", statement="1 + 1 = 2"),
        },
    )

    verify_calls = 0

    async def _fake_verify(graph: LemmaGraph, lid: str, **_kwargs: Any) -> LemmaNode:
        nonlocal verify_calls
        verify_calls += 1
        node = graph.nodes[lid]
        node.verification_status = "FAILED"
        node.stderr = "AssertionError"
        return node

    def _dummy_record() -> BudgetRecord:
        return BudgetRecord(
            agent_id="theorist",
            call_number=1,
            max_calls=8,
            remaining_calls=7,
            generation=1,
            phase="grounding_brainstorm",
            purpose="test",
            provider="openai",
            model="gpt-4o",
        )

    async def _fake_prove(*_args: Any, **_kwargs: Any) -> LLMCallResult:
        return LLMCallResult(
            data={"latex": "1+1=3", "sympy_code": "assert 1 + 1 == 3", "explanation": "bad"},
            record=_dummy_record(),
            fallback_reason=None,
        )

    async def _fake_repair(*_args: Any, **_kwargs: Any) -> LLMCallResult:
        return LLMCallResult(
            data={"latex": "1+1=2", "sympy_code": "assert 1 + 1 == 2", "explanation": "repaired"},
            record=_dummy_record(),
            fallback_reason=None,
        )

    monkeypatch.setattr(plugin, "verify_lemma_node_async", _fake_verify)
    monkeypatch.setattr(session, "_call_agent_with_scratchpad", _fake_prove)
    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_repair)

    with pytest.raises(SafetyGateBlockedError):
        await _run_phase1_lemma_dag(session)

    assert verify_calls == 1
    assert session.safety_blocked is True
    assert len(gate.calls) == 2
    assert gate.calls[1][0] == "formalize_and_verify"
    assert gate.calls[1][1]["lemma_id"] == "L1"
    assert gate.calls[1][1]["retry"] == 1
    assert not any(ev.event_type == "lemma_verified" for ev in session.events)


# ---------------------------------------------------------------------------
# Issue #63: Lean 4 denylist blocks run_tac and dbg_trace
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_lean",
    [
        "theorem t : 1 = 1 := by run_tac pure ()",
        "def f (x : Nat) : Nat := dbg_trace \"leak\"; x\ntheorem t : f 1 = 1 := rfl",
        "def f (x : Nat) : Nat := dbgTrace \"leak\" (fun _ => x)\ntheorem t : f 1 = 1 := rfl",
        "def f (x : Nat) : Nat := dbgTraceVal x\ntheorem t : f 1 = 1 := rfl",
        "def f (x : Nat) : Nat := dbgTraceIfShared \"s\" x\ntheorem t : f 1 = 1 := rfl",
        "def f (x : Nat) : Nat := dbgSleep 1000 (fun _ => x)\ntheorem t : f 1 = 1 := rfl",
    ],
)
def test_issue63_lean4_blocks_run_tac_and_dbg_trace(bad_lean: str) -> None:
    with pytest.raises(UnsafeVerificationCodeError):
        validate_lean4_code(bad_lean)


# ---------------------------------------------------------------------------
# Issue #64: Bounded streaming HTTP read in arxiv_client.py
# ---------------------------------------------------------------------------


class _BoundedInfiniteStream(httpx.AsyncByteStream):
    """Streaming body that tracks chunks read and fails if unboundedly buffered."""

    def __init__(self, chunk_size: int = 65_536, max_chunks: int = 200) -> None:
        self.chunks_yielded = 0
        self._chunk = b"a" * chunk_size
        self._max_chunks = max_chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(self._max_chunks):
            self.chunks_yielded += 1
            yield self._chunk


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue64_arxiv_client_streams_bounded_and_sends_identity_encoding() -> None:
    seen_headers: list[dict[str, str]] = []
    stream = _BoundedInfiniteStream(chunk_size=65_536, max_chunks=200)

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        res = await arxiv_client.fetch_arxiv_papers_ex("casimir vacuum energy", http_client=client)

    assert res.papers == []
    assert res.error == "arXiv response too large"
    assert seen_headers and seen_headers[0].get("accept-encoding") == "identity"
    # 1_000_000 / 65_536 = 15.25 -> must abort by chunk 16, well before reading all 200 chunks (~13 MB)
    assert stream.chunks_yielded <= 17


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue64_arxiv_client_reads_zero_chunks_when_content_length_exceeds_limit() -> None:
    stream = _BoundedInfiniteStream(chunk_size=65_536, max_chunks=20)

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=stream,
            headers={"content-length": str(arxiv_client._MAX_ATOM_BYTES + 1)},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        res = await arxiv_client.fetch_arxiv_papers_ex("casimir vacuum energy", http_client=client)

    assert res.papers == []
    assert res.error == "arXiv response too large"
    assert stream.chunks_yielded == 0


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue64_arxiv_client_handles_bogus_charset_and_unsupported_encoding() -> None:
    feed_xml = (
        b'<feed xmlns="http://www.w3.org/2005/Atom">'
        b"<entry><id>https://arxiv.org/abs/2501.01234</id><title>Test Paper</title></entry>"
        b"</feed>"
    )

    def _bogus_charset(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=feed_xml,
            headers={"content-type": "application/atom+xml; charset=no-such-charset-xyz"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_bogus_charset)) as client:
        res = await arxiv_client.fetch_arxiv_papers_ex("test paper", http_client=client)
    assert res.error is None
    assert len(res.papers) == 1
    assert res.papers[0].arxiv_id == "2501.01234"

    def _unsupported_enc(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=_BoundedInfiniteStream(chunk_size=16, max_chunks=1),
            headers={"content-encoding": "br"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_unsupported_enc)) as client:
        res_br = await arxiv_client.fetch_arxiv_papers_ex("test paper", http_client=client)
    assert res_br.papers == []
    assert res_br.error is not None
    assert "encoding" in res_br.error.lower()


# ---------------------------------------------------------------------------
# Issue #66: Strict arXiv ID validation prevents /e-print/.. path traversal
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_id",
    [
        "../abs/2501.01234",
        "../../etc/passwd",
        "hep-th/../../secret",
        "2501.01234/../../admin",
        "2501.01234?foo=bar",
        "2501.01234#frag",
        "a/b/c",
        "foo..bar/1234567",
        "not-an-arxiv-id",
        "٢٥٠١.٠١٢٣٤",
    ],
)
async def test_issue66_fetch_and_extract_rejects_path_traversal_and_invalid_arxiv_ids(
    monkeypatch: pytest.MonkeyPatch,
    bad_id: str,
) -> None:
    fetch_called = False

    async def _fail_fetch(*_args: Any, **_kwargs: Any) -> bytes:
        nonlocal fetch_called
        fetch_called = True
        raise AssertionError("_safe_fetch_bytes must not be called for invalid arXiv IDs")

    monkeypatch.setattr(latex_extractor, "_safe_fetch_bytes", _fail_fetch)

    with pytest.raises(LatexExtractionError, match="Invalid arXiv ID"):
        await fetch_and_extract_arxiv_source(bad_id)

    assert fetch_called is False


@pytest.mark.unit
@pytest.mark.parametrize(
    "good_id",
    [
        "2501.01234",
        "2501.01234v2",
        "0704.0001",
        "hep-th/9503163",
        "hep-lat/0107007v1",
        "gr-qc/9305007",
        "math.AG/0601001",
        "astro-ph.CO/0601001v3",
    ],
)
def test_issue66_validate_arxiv_id_accepts_modern_and_legacy_ids(good_id: str) -> None:
    assert latex_extractor._validate_arxiv_id(f"  {good_id}  ") == good_id
