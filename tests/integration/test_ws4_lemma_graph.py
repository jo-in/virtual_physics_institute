"""Integration tests for WS-4: 4-stage Verified Lemma DAG, SQLite persistence, and lemma-level MCTS repair."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.lemma_graph import ConventionRegistry, LemmaGraph, LemmaNode, verify_lemma_node
from backend.orchestrator import DeliberationSession
from backend.persistence import (
    _FALLBACK_LEMMA_GRAPH_DDL,
    MIGRATIONS_DIR,
    PersistenceStore,
    _split_sql_statements,
)
from backend.schemas import ArxivPaper, LLMConfig


async def _no_arxiv(_problem: str, _max_results: int) -> list[ArxivPaper]:
    return []


@pytest.mark.integration
def test_lemma_graph_migration_sync_and_4_stage_chained_sandbox_verification(
    tmp_path: Path,
) -> None:
    # 1. Verify migrations/012_lemma_graph.sql matches _FALLBACK_LEMMA_GRAPH_DDL verbatim.
    sql_text = (MIGRATIONS_DIR / "012_lemma_graph.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_LEMMA_GRAPH_DDL) == _split_sql_statements(sql_text)

    # 2. Build a 4-stage chained Klein-Gordon Lemma DAG where each lemma imports upstream expressions.
    graph = LemmaGraph(
        session_id="sess-dag-01",
        conventions=ConventionRegistry(
            metric_signature="(+,-,-,-)",
            units="natural (hbar = c = 1)",
            conventions={"dispersion": "omega^2 = k^2 + m^2"},
            symbol_definitions={"k": "wavenumber > 0", "m": "rest mass > 0"},
        ),
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L1",
            title="Relativistic Dispersion Relation",
            statement="Define positive-frequency dispersion omega(k) = sqrt(k^2 + m^2).",
            depends_on=[],
            exported_expr_name="OMEGA_K",
            latex=r"\omega(k) = \sqrt{k^2 + m^2}",
            sympy_code=(
                "import sympy as sp\n"
                "k, m = sp.symbols('k m', positive=True)\n"
                "OMEGA_K = sp.sqrt(k**2 + m**2)\n"
                "assert sp.simplify(OMEGA_K**2 - (k**2 + m**2)) == 0\n"
            ),
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L2",
            title="Group Velocity",
            statement="Differentiate OMEGA_K with respect to k to obtain v_g(k, m).",
            depends_on=["L1"],
            exported_expr_name="V_G",
            latex=r"v_g = \frac{k}{\sqrt{k^2 + m^2}}",
            sympy_code=(
                "V_G = sp.diff(OMEGA_K, k)\n"
                "assert sp.limit(V_G, k, sp.oo) == 1\n"
            ),
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L3",
            title="Phase Velocity",
            statement="Define phase velocity v_p = OMEGA_K / k.",
            depends_on=["L1"],
            exported_expr_name="V_P",
            latex=r"v_p = \frac{\sqrt{k^2 + m^2}}{k}",
            sympy_code=(
                "V_P = OMEGA_K / k\n"
                "assert sp.limit(V_P, k, sp.oo) == 1\n"
            ),
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L4",
            title="Phase-Group Velocity Identity",
            statement="Verify v_p * v_g = 1 using L2 and L3.",
            depends_on=["L2", "L3"],
            exported_expr_name="RESULT_EXPR",
            latex=r"v_p v_g = 1",
            sympy_code=(
                "RESULT_EXPR = sp.simplify(V_P * V_G)\n"
                "assert RESULT_EXPR == 1\n"
            ),
        )
    )

    # Verify all 4 lemmas in topological order inside the REAL sandbox!
    for lid in graph.topological_order():
        chk = verify_lemma_node(graph, lid, timeout_seconds=15.0)
        assert chk.status == "VERIFIED", f"{lid} failed: {chk.stderr}"
        assert graph.nodes[lid].verification_status == "VERIFIED"

    # 3. Persist & reload from SQLite PersistenceStore cleanly.
    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'lemma_test.db'}")
    store.save_lemma_graph(graph)
    loaded = store.load_lemma_graph("sess-dag-01")
    assert loaded is not None
    assert loaded.conventions.metric_signature == "(+,-,-,-)"
    assert loaded.topological_order() == graph.topological_order()
    assert all(n.verification_status == "VERIFIED" for n in loaded.nodes.values())


@pytest.mark.asyncio
@pytest.mark.integration
async def test_lemma_dag_session_and_focused_mcts_lemma_repair(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'dag_session.db'}")
    session = DeliberationSession(
        problem="Derive Klein-Gordon group velocity v_g(k, m) and verify v_p * v_g = 1.",
        scenario_key="custom_ws4_dag",
        budget_per_agent=15,
        max_generations=1,
        search_mode="mcts",
        mcts_rollouts=1,
        max_repair_retries=0,
        max_scratchpad_turns=0,
        derivation_mode="lemma_dag",
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws4-test"),
        pace_seconds=0.0,
        store=store,
        arxiv_fetcher=_no_arxiv,
    )

    l2_attempts = 0
    l2_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal l2_attempts
        if "Decompose the physics problem into a verified Lemma DAG" in system_prompt:
            return json.dumps(
                {
                    "conventions": {
                        "metric_signature": "(+,-,-,-)",
                        "units": "natural (hbar = c = 1)",
                        "conventions": {"dispersion": "omega^2 = k^2 + m^2"},
                        "symbol_definitions": {"k": "wavenumber > 0", "m": "mass > 0"},
                    },
                    "lemmas": [
                        {
                            "lemma_id": "L1",
                            "title": "Dispersion Relation",
                            "statement": "Define omega(k) = sqrt(k^2 + m^2).",
                            "depends_on": [],
                            "exported_expr_name": "OMEGA_K",
                        },
                        {
                            "lemma_id": "L2",
                            "title": "Group Velocity",
                            "statement": "Compute v_g = d(OMEGA_K)/dk.",
                            "depends_on": ["L1"],
                            "exported_expr_name": "RESULT_EXPR",
                        },
                    ],
                }
            )
        if "Target Lemma: [L1]" in user_prompt:
            return json.dumps(
                {
                    "latex": r"\omega(k) = \sqrt{k^2 + m^2}",
                    "sympy_code": (
                        "import sympy as sp\n"
                        "k, m = sp.symbols('k m', positive=True)\n"
                        "OMEGA_K = sp.sqrt(k**2 + m**2)\n"
                        "assert sp.simplify(OMEGA_K**2 - (k**2 + m**2)) == 0\n"
                    ),
                    "explanation": "Defined dispersion relation.",
                }
            )
        if "Target Lemma: [L2]" in user_prompt:
            l2_attempts += 1
            l2_prompts.append(user_prompt)
            if l2_attempts == 1:
                # Fail L2 on first pass so MCTS focused lemma repair is exercised!
                return json.dumps(
                    {
                        "latex": r"v_g = k / m",
                        "sympy_code": (
                            "RESULT_EXPR = k / m\n"
                            "assert sp.limit(RESULT_EXPR, k, sp.oo) == 1\n"
                        ),
                        "explanation": "Wrong non-relativistic guess.",
                    }
                )
            return json.dumps(
                {
                    "latex": r"v_g = \frac{k}{\sqrt{k^2 + m^2}}",
                    "sympy_code": (
                        "RESULT_EXPR = sp.diff(OMEGA_K, k)\n"
                        "assert sp.limit(RESULT_EXPR, k, sp.oo) == 1\n"
                    ),
                    "explanation": "Repaired L2 using upstream OMEGA_K.",
                }
            )
        return json.dumps({"score": 9.1, "rationale": "Verified lemma chain."})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)

    # Phase 1 plans DAG, verifies L1, fails L2 (max_repair_retries=0)
    await session.advance_one_phase()
    assert session.lemma_graph is not None
    assert session.lemma_graph.nodes["L1"].verification_status == "VERIFIED"
    assert session.lemma_graph.nodes["L2"].verification_status == "FAILED"
    assert len(session.proposals) == 1
    assert session.proposals[0].proposal_id == "P-DAG-1"
    assert any(e.event_type == "lemma_graph_planned" for e in session.events)

    # Focused MCTS lemma repair rollout targets ONLY failing lemma L2 (does NOT re-prove L1!)
    node = await session._execute_single_mcts_rollout()
    assert node is not None
    assert session.lemma_graph.nodes["L2"].verification_status == "VERIFIED"
    assert "OMEGA_K" in l2_prompts[1]
    assert "Prior failed lemma attempt" in l2_prompts[1]
    assert node.verification_status == "VERIFIED"

    # Persistence store round-trip keeps the repaired LemmaGraph
    reloaded = store.load_lemma_graph(session.session_id)
    assert reloaded is not None
    assert reloaded.nodes["L2"].verification_status == "VERIFIED"
