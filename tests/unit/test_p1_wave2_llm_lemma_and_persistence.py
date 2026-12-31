"""Unit tests for Wave 2 P1 fixes (P1-28, P1-29, P1-30, P1-31, P1-32)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.budget import BudgetGuard
from backend.lemma_graph import ConventionRegistry, LemmaGraph, LemmaNode
from backend.llm_provider import (
    BudgetedLLMClient,
    LLMOutputParseError,
    LLMResponseTruncatedError,
    _extract_json_object,
    _get_call_options,
    _max_output_tokens_ceiling,
    parse_delimited_response,
)
from backend.orchestrator import DeliberationSession
from backend.orchestrator.constraint_spec import (
    ConstraintCheckSpec,
    PhysicsConstraintSpec,
    evaluate_proposal_against_spec,
)
from backend.orchestrator.triangulation import _build_pair_agreement_script
from backend.persistence import (
    _FALLBACK_MCTS_INTRINSIC_VALUE_DDL,
    MIGRATIONS_DIR,
    PersistenceStore,
    _split_sql_statements,
)
from backend.schemas import (
    ArxivPaper,
    LLMConfig,
    MCTSNodeCheckpoint,
    Proposal,
    ProverCheckResult,
    VerificationArtifact,
)

# ---------------------------------------------------------------------------
# P1-31: LLM truncation ceilings, Ollama num_predict, unclosed blocks, JSON extraction
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_31_max_output_tokens_ceiling_per_provider_model() -> None:
    assert _max_output_tokens_ceiling("openai", "gpt-4o") == 16384
    assert _max_output_tokens_ceiling("openai", "gpt-4o-mini") == 16384
    assert _max_output_tokens_ceiling("openai", "o3-mini") == 32768
    assert _max_output_tokens_ceiling("deepseek", "deepseek-chat") == 8192
    assert _max_output_tokens_ceiling("deepseek", "deepseek-reasoner") == 32768
    assert _max_output_tokens_ceiling("anthropic", "claude-3-5-sonnet-20241022") == 8192
    assert _max_output_tokens_ceiling("anthropic", "claude-sonnet-5-6") == 32768
    assert _max_output_tokens_ceiling("gemini", "gemini-3.8-flash") == 32768
    assert _max_output_tokens_ceiling("gemini", "gemini-2.0-flash") == 8192


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_31_truncation_retry_respects_model_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_overrides: list[int | None] = []
    guard = BudgetGuard(agent_ids=["theorist"], max_calls_per_agent=5)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="deepseek", model="deepseek-chat", api_key="sk-test"),
        budget_guard=guard,
        agent_ids=["theorist"],
    )

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        seen_overrides.append(_get_call_options().max_tokens_override)
        if len(seen_overrides) == 1:
            raise LLMResponseTruncatedError("truncated")
        return json.dumps({"ok": True})

    monkeypatch.setattr(client, "_dispatch_with_retry", _fake_dispatch)
    res = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="phase1",
        generation=1,
        purpose="test",
        user_prompt="prompt",
        fallback_payload={},
    )
    assert res.fallback_reason is None
    assert seen_overrides == [None, 8192]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_31_ollama_forwards_num_predict(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_bodies: list[dict[str, Any]] = []

    class _FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            if len(captured_bodies) == 1:
                return {"done_reason": "length", "message": {"content": '{"partial":'}}
            return {"done_reason": "stop", "message": {"content": '{"ok": true}'}}

    class _FakeHttpClient:
        async def post(self, url: str, **kwargs: Any) -> _FakeResp:
            captured_bodies.append(kwargs["json"])
            return _FakeResp()

    async def _fake_resolve(_provider: str, _base_url: str | None) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setenv("VPI_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setattr("backend.llm_provider.assert_endpoint_resolves_safely", _fake_resolve)

    guard = BudgetGuard(agent_ids=["theorist"], max_calls_per_agent=5)
    client = BudgetedLLMClient(
        config=LLMConfig(
            provider="ollama", model="qwen2.5:14b", base_url="http://127.0.0.1:11434"
        ),
        budget_guard=guard,
        agent_ids=["theorist"],
        http_client=_FakeHttpClient(),  # type: ignore[arg-type]
    )
    res = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="phase1",
        generation=1,
        purpose="test",
        user_prompt="prompt",
        fallback_payload={},
    )
    assert res.fallback_reason is None
    assert len(captured_bodies) == 2
    assert "options" not in captured_bodies[0]
    assert captured_bodies[1]["options"] == {"num_predict": 16384}


@pytest.mark.unit
def test_p1_31_unclosed_delimited_block_raises_parse_error() -> None:
    raw = '{"title": "Test"}\n<<<BLOCK:sympy_code>>>\nimport sympy as sp\nassert 1 == 1'
    with pytest.raises(LLMOutputParseError, match="unclosed or mismatched"):
        parse_delimited_response(raw, ("sympy_code",))


@pytest.mark.unit
def test_p1_31_extract_json_object_rejects_nested_child_on_broken_outer() -> None:
    broken_outer = (
        '{"title": "Broken", "steps": [{"step_number": 1, "statement": "nested"}], '
        '"sympy_code": "unterminated'
    )
    with pytest.raises((json.JSONDecodeError, LLMOutputParseError)):
        _extract_json_object(broken_outer)

    # Valid JSON after prose containing LaTeX braces must still parse cleanly.
    prose_prefix = 'Here is $\\mathcal{L}$ for {x}:\n{"title": "Valid", "score": 9}'
    assert _extract_json_object(prose_prefix) == {"title": "Valid", "score": 9}


# ---------------------------------------------------------------------------
# P1-28: Incomplete lemma_dag compose_final_proposal_code
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_28_compose_final_proposal_code_requires_all_verified() -> None:
    graph = LemmaGraph(session_id="sess-dag", conventions=ConventionRegistry())
    graph.add_lemma(
        LemmaNode(
            lemma_id="L1",
            title="Base",
            statement="Define x",
            sympy_code="import sympy as sp\nx = sp.Symbol('x')\nassert x == x",
            verification_status="VERIFIED",
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L2",
            title="Derived",
            statement="Unfinished",
            depends_on=["L1"],
            sympy_code="assert False",
            verification_status="FAILED",
        )
    )
    assert graph.compose_final_proposal_code() == ""
    assert graph.compose_final_proposal_code(require_all_verified=False) != ""

    graph.nodes["L2"].verification_status = "VERIFIED"
    graph.nodes["L2"].sympy_code = "assert x + 1 == 1 + x"
    composed = graph.compose_final_proposal_code()
    assert "assert x + 1 == 1 + x" in composed


# ---------------------------------------------------------------------------
# P1-29: MCTS intrinsic_value migration, stale lemma deletion, reference RETURNING
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_29_migration_016_and_db_invariants(tmp_path: Path) -> None:
    sql_text = (MIGRATIONS_DIR / "016_mcts_intrinsic_value.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_MCTS_INTRINSIC_VALUE_DDL) == _split_sql_statements(
        sql_text
    )

    store = PersistenceStore(f"sqlite:///{tmp_path / 'wave2.db'}")
    try:
        # Persist and reload MCTSNodeCheckpoint.intrinsic_value
        node = MCTSNodeCheckpoint(
            node_id="N-P1",
            session_id="sess-mcts",
            parent_node_id="root",
            branch_label="P1",
            proposal_id="P1",
            author_id="theorist",
            author_name="Theory Chair",
            depth=1,
            visits=2,
            total_value=1.5,
            mean_value=0.75,
            intrinsic_value=0.9125,
            prior_score=0.85,
            uct_score=1.1,
            verification_status="VERIFIED",
        )
        store.upsert_mcts_node(node)
        loaded_nodes = store.load_mcts_nodes("sess-mcts")
        assert len(loaded_nodes) == 1
        assert loaded_nodes[0].intrinsic_value == pytest.approx(0.9125)

        # save_lemma_graph deletes stale nodes when replanned
        g1 = LemmaGraph(session_id="sess-lemma", conventions=ConventionRegistry())
        g1.add_lemma(LemmaNode(lemma_id="L1", title="Old 1", statement="S1"))
        g1.add_lemma(LemmaNode(lemma_id="L2", title="Old 2", statement="S2", depends_on=["L1"]))
        store.save_lemma_graph(g1)

        g2 = LemmaGraph(session_id="sess-lemma", conventions=ConventionRegistry())
        g2.add_lemma(LemmaNode(lemma_id="N1", title="New 1", statement="S1"))
        store.save_lemma_graph(g2)
        reloaded_graph = store.load_lemma_graph("sess-lemma")
        assert reloaded_graph is not None
        assert list(reloaded_graph.nodes.keys()) == ["N1"]

        # upsert_project_reference returns authoritative reference_id on conflict
        paper1 = ArxivPaper(
            arxiv_id="2501.00001",
            title="Initial Title",
            authors=["A. Author"],
            published="2025-01-01",
            primary_category="hep-th",
            summary="Summary 1",
            key_constraint="Constraint 1",
            url="https://arxiv.org/abs/2501.00001",
        )
        saved1 = store.upsert_project_reference("proj-1", paper1)
        paper2 = paper1.model_copy(update={"reference_id": "different-id", "title": "Updated Title"})
        saved2 = store.upsert_project_reference("proj-1", paper2)
        assert saved2.reference_id == saved1.reference_id
        listed = store.list_project_references("proj-1")
        assert len(listed) == 1
        assert listed[0].reference_id == saved1.reference_id
        assert listed[0].title == "Updated Title"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# P1-32 & P1-30: Triangulation star imports, spec UNAVAILABLE, SPEC_VERIFIED convergence
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_p1_32_triangulation_hoists_star_imports() -> None:
    code_a = "from sympy import *\nx = Symbol('x', positive=True)\nRESULT_EXPR = x**2\nassert RESULT_EXPR.subs(x, 2) == 4"
    code_b = "from sympy import *\nx = Symbol('x', positive=True)\nRESULT_EXPR = x * x\nassert RESULT_EXPR.subs(x, 2) == 4"
    script = _build_pair_agreement_script(code_a, code_b)
    # Must parse without SyntaxError ("import * only allowed at module level")
    tree = ast.parse(script, mode="exec")
    assert any(isinstance(stmt, ast.ImportFrom) for stmt in tree.body)


@pytest.mark.unit
def test_p1_32_evaluate_spec_preserves_unavailable_and_short_circuits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = PhysicsConstraintSpec(
        target_variable="RESULT_EXPR",
        expected_symbols=["x"],
        checks=[
            ConstraintCheckSpec(name="chk1", description="c1", sympy_code="assert RESULT_EXPR == x", required=True),
            ConstraintCheckSpec(name="chk2", description="c2", sympy_code="assert RESULT_EXPR > 0", required=True),
        ],
    )
    calls = 0

    def _fake_sympy(*_args: Any, **_kwargs: Any) -> ProverCheckResult:
        nonlocal calls
        calls += 1
        return ProverCheckResult(
            prover="sympy",
            engine_used="remote-sandbox",
            code="",
            status="UNAVAILABLE",
            stdout="",
            stderr="sandbox offline",
            duration_ms=1.0,
        )

    monkeypatch.setattr("backend.orchestrator.constraint_spec.run_sympy_check", _fake_sympy)
    outcome = evaluate_proposal_against_spec(spec, "import sympy as sp\nx = sp.Symbol('x')\nRESULT_EXPR = x")
    assert calls == 1
    assert len(outcome.results) == 2
    assert all(r.status == "UNAVAILABLE" for r in outcome.results)


@pytest.mark.unit
def test_p1_30_evaluate_convergence_exempts_spec_verified_from_script_tests_claim_veto() -> None:
    session = DeliberationSession(
        problem="Test convergence exemption",
        budget_per_agent=6,
        pace_seconds=0.0,
    )
    prop = Proposal(
        proposal_id="P1",
        title="Spec Verified",
        author_id="theorist",
        author_name="Theory Chair",
        generation=2,
        physical_regime="Relativistic",
        assumptions=["Lorentz"],
        core_ansatz_latex=r"\omega^2 = k^2 + m^2",
        steps=[],
        limiting_cases=["m -> 0"],
        falsifiable_prediction="v_g < c",
        average_score=9.0,
        verification=VerificationArtifact(
            code="assert True",
            status="VERIFIED",
            trust_level="SPEC_VERIFIED",
            script_tests_claim=False,
        ),
    )
    converged, status = session.evaluate_convergence(prop, allow_converge=True)
    assert converged is True
    assert status == "CONVERGED_SPEC_VERIFIED"

    # Non-SPEC_VERIFIED still gets vetoed by script_tests_claim=False
    prop.verification.trust_level = "SELF_VERIFIED"
    converged2, status2 = session.evaluate_convergence(prop, allow_converge=True)
    assert converged2 is False
    assert status2 == "NOT_CONVERGED"
    assert httpx is not None
