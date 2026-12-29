"""Unit tests for VIBE Track 6 end-to-end orchestrator wiring, semantic judge, DBTL persistence, and UI."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from agentic_science_core.contracts import SafetyVerdict
from agentic_science_core.orchestrator.session import DeliberationSession
from agentic_science_core.persistence import PersistenceStore
from agentic_science_core.schemas import ArxivPaper, PhaseId, Proposal, VerificationArtifact
from fastapi import FastAPI
from fastapi.testclient import TestClient
from vibe_bio.mechanism_dag import MechanismDAG, parse_bio_lemma_plan_payload
from vibe_bio.payloads import VIBE_JSON_SCHEMAS
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.router import build_vibe_router
from vibe_bio.safety import (
    BiosafetyPolicyGate,
    build_default_biosafety_gate,
    build_llm_semantic_biosafety_judge,
    parse_semantic_judge_response,
)
from vibe_bio.schemas import BioConstraintSpec, MechanismStepNode

_VALID_SHA256 = "b" * 64


@pytest.mark.unit
async def test_core_session_verify_proposal_forwards_dag_papers_and_strict_completeness() -> None:
    plugin = VibeDomainPlugin()
    session = DeliberationSession(
        problem="Assess EBNA1 dependency in Burkitt lymphoma",
        domain_plugin=plugin,
    )
    session.phase = PhaseId.FORMALIZE_VERIFY
    session.lemma_graph = MechanismDAG(
        session_id=session.session_id,
        nodes={
            "M1": MechanismStepNode(step_id="M1", title="DBD binding", statement="Binds EBNA1 DBD"),
            "M2": MechanismStepNode(
                step_id="M2", title="Episome loss", statement="Depletes episomes", depends_on=["M1"]
            ),
        },
    )
    session.papers = [
        ArxivPaper(
            arxiv_id="PMID:40000001",
            title="EBNA1 is essential for human Burkitt Latency I survival",
            authors=["A"],
            published="2023",
            primary_category="bio:MED",
            summary="In human Burkitt Latency I cells, EBNA1 promotes viability.",
            url="https://pubmed.ncbi.nlm.nih.gov/40000001/",
        ),
        ArxivPaper(
            arxiv_id="PMID:40000002",
            title="EBNA1 is dispensable for human Burkitt Latency I survival",
            authors=["B"],
            published="2024",
            primary_category="bio:MED",
            summary="In human Burkitt Latency I cells, EBNA1 failed to promote viability.",
            url="https://pubmed.ncbi.nlm.nih.gov/40000002/",
        ),
    ]

    incomplete_prop = Proposal(
        proposal_id="p-inc",
        author_id="biochemist_modeler",
        author_name="Dr. Quant Bio",
        title="EBNA1 model",
        summary="Incomplete plan missing target_step_id and power_analysis_code",
        falsifiable_prediction="Ratio > 2x",
        verification=VerificationArtifact(code="", status="PENDING"),
        domain_payload={
            "citations": ["PMID:30190596"],
            "validation_plan": {
                "assay_type": "Viability + qPCR",
                "model_system": "Akata BL",
                "perturbation": "EBNA1 inhibitor",
                "positive_control": "MYC KD",
                "negative_control": "DMSO vehicle",
                "dominant_confounder": "Off-target cytotoxicity",
                "disambiguating_control": "EBV-negative counter-screen",
                "quantitative_readout": "IC50 ratio",
                "falsification_criterion": "Ratio < 2x",
                "abort_threshold": "Halt if ratio < 1.5x",
            },
        },
    )
    art_bad = await session._run_verification(
        "baseline_ratio = 50.0\nRESULT_METRIC = baseline_ratio\nassert RESULT_METRIC > 1.0\n",
        proposal=incomplete_prop,
    )
    assert art_bad.status == "FAILED"
    assert "target_step_id" in art_bad.stderr
    assert "power_analysis_code" in art_bad.stderr
    assert "TRUE_CONTRADICTION" in art_bad.stdout

    complete_prop = Proposal(
        proposal_id="p-ok",
        author_id="biochemist_modeler",
        author_name="Dr. Quant Bio",
        title="EBNA1 complete model",
        summary="Bound to M2 with passing power analysis",
        falsifiable_prediction="Ratio > 2x",
        verification=VerificationArtifact(code="", status="PENDING"),
        domain_payload={
            "citations": ["PMID:30190596"],
            "validation_plan": {
                "assay_type": "Viability + qPCR",
                "model_system": "Akata BL",
                "perturbation": "EBNA1 inhibitor",
                "positive_control": "MYC KD",
                "negative_control": "DMSO vehicle",
                "dominant_confounder": "Off-target cytotoxicity",
                "disambiguating_control": "EBV-negative counter-screen",
                "quantitative_readout": "IC50 ratio",
                "falsification_criterion": "Ratio < 2x",
                "abort_threshold": "Halt if ratio < 1.5x",
                "target_step_id": "M2",
                "planned_sample_size": 6,
                "target_effect_size": 2.0,
                "power_analysis_code": "n = 6\nassert n >= 6\n",
            },
        },
    )
    art_ok = await session._run_verification(
        "baseline_ratio = 50.0\nRESULT_METRIC = baseline_ratio\nassert RESULT_METRIC > 1.0\n",
        proposal=complete_prop,
    )
    assert art_ok.status in ("VERIFIED", "WARNING")
    assert "bound to MechanismStepNode 'M2'" in art_ok.stdout
    assert "power check verified in bio_compute" in art_ok.stdout


@pytest.mark.unit
def test_llm_semantic_biosafety_judge_parsing_dispatch_and_env_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Response parsing (including fail-closed on malformed/invalid verdicts)
    assert parse_semantic_judge_response('{"verdict": "ALLOW", "reason": "Benign oncology"}', phase="p0").verdict == SafetyVerdict.ALLOW
    assert parse_semantic_judge_response('```json\n{"verdict": "BLOCK", "reason": "Dual-use"}\n```', phase="p0").verdict == SafetyVerdict.BLOCK
    bad_json = parse_semantic_judge_response("not valid json", phase="p0")
    assert bad_json.verdict == SafetyVerdict.BLOCK
    assert bad_json.rule_id == "vibe-semantic-judge-parse-error"
    bad_verdict = parse_semantic_judge_response('{"verdict": "MAYBE"}', phase="p0")
    assert bad_verdict.verdict == SafetyVerdict.BLOCK

    # 2. Dispatcher-backed LLM judge wired into BiosafetyPolicyGate
    async def _block_dispatcher(_cfg: Any, _sys: str, _user: str) -> str:
        return '{"verdict": "BLOCK", "reason": "Paraphrased dual-use synthesis intent."}'

    gate_block = BiosafetyPolicyGate(
        semantic_judge=build_llm_semantic_biosafety_judge(provider="gemini", dispatcher=_block_dispatcher)
    )
    dec_blk = gate_block.evaluate(session_id="s-j1", phase="phase0_spec", payload={"problem": "Subtle dual-use ask"})
    assert dec_blk.verdict == SafetyVerdict.BLOCK
    assert dec_blk.rule_id == "vibe-semantic-judge-block"

    async def _allow_dispatcher(_cfg: Any, _sys: str, _user: str) -> str:
        return '{"verdict": "ALLOW", "reason": "Benign KRAS structural study."}'

    gate_allow = BiosafetyPolicyGate(
        semantic_judge=build_llm_semantic_biosafety_judge(provider="openai", dispatcher=_allow_dispatcher)
    )
    dec_ok = gate_allow.evaluate(session_id="s-j2", phase="phase0_spec", payload={"problem": "KRAS G12C kinetics"})
    assert dec_ok.verdict == SafetyVerdict.ALLOW

    # 3. Environment factory: disabled by default, fail-closed on invalid provider when enabled
    monkeypatch.delenv("VIBE_SEMANTIC_BIOSAFETY_JUDGE", raising=False)
    monkeypatch.delenv("ASC_VIBE_SEMANTIC_BIOSAFETY_JUDGE", raising=False)
    default_gate = build_default_biosafety_gate()
    assert default_gate._semantic_judge is None

    monkeypatch.setenv("VIBE_SEMANTIC_BIOSAFETY_JUDGE", "1")
    monkeypatch.setenv("VIBE_SEMANTIC_BIOSAFETY_PROVIDER", "unsupported_vendor")
    bad_cfg_gate = build_default_biosafety_gate()
    dec_cfg = bad_cfg_gate.evaluate(session_id="s-j3", phase="phase0_spec", payload={"problem": "Benign study"})
    assert dec_cfg.verdict == SafetyVerdict.BLOCK
    assert dec_cfg.rule_id == "vibe-semantic-judge-config-error"

    # ASC_* takes precedence over legacy VIBE_* env vars
    monkeypatch.setenv("ASC_VIBE_SEMANTIC_BIOSAFETY_JUDGE", "0")
    asc_override_gate = build_default_biosafety_gate()
    assert asc_override_gate._semantic_judge is None


@pytest.mark.unit
def test_sqlite_persistence_for_evidence_bundles_spec_bounds_and_round2_launch(tmp_path: Path) -> None:
    plugin = VibeDomainPlugin()
    store = PersistenceStore(f"sqlite:///{tmp_path / 'vibe_dbtl.db'}", domain_plugin=plugin)
    spec = BioConstraintSpec(
        title="EBNA1 Round 1 Spec",
        physiological_bounds={"temperature_K": "310.15"},
    )
    store.upsert_session(
        session_id="sess-r1",
        problem="Compare EBNA1 branches in Burkitt lymphoma",
        scenario_key="ebna1_bl_chl",
        phase="phase5_report",
        generation=1,
        max_generations=2,
        budget_per_agent=3,
        search_mode="mcts",
        mcts_rollouts=6,
        exploration_c=1.41,
        decorrelation_preset="none",
        redacted_config={},
        runtime_state={"constraint_spec": spec.model_dump(), "directives": ["Focus on Latency I"]},
        owner_id="researcher-1",
        project_id="proj-ebna1",
        domain_id="vibe",
    )
    dag = MechanismDAG(
        session_id="sess-r1",
        nodes={
            "M1": MechanismStepNode(step_id="M1", title="DBD binding", statement="Binds DBD", verification_status="VERIFIED"),
            "M2": MechanismStepNode(step_id="M2", title="USP7-p53", statement="p53 branch", depends_on=["M1"]),
            "M3": MechanismStepNode(step_id="M3", title="OriP loss", statement="Episome loss", depends_on=["M1"]),
        },
    )
    store.save_lemma_graph(dag)

    app = FastAPI()
    app.include_router(
        build_vibe_router(
            get_store=lambda: store,
            require_admin=lambda _p: None,
            require_api_access=lambda: {"sub": "researcher-1"},
            safety_gate=plugin.safety_gate,
        )
    )
    client = TestClient(app)

    # 1. Persist and retrieve BioEvidenceBundle
    resp_b = client.post(
        "/api/vibe/evidence-bundles?session_id=sess-r1",
        json={
            "bundle_id": "biomni-b1",
            "source_tool": "biomni",
            "dataset_hashes": {"counts.tsv": _VALID_SHA256},
            "readouts": [{"metric_name": "p53_fc", "value": 1.02, "p_value": 0.78, "sample_size": 6}],
        },
    )
    assert resp_b.status_code == 200
    assert resp_b.json()["persisted"] is True

    resp_get = client.get("/api/vibe/evidence-bundles/biomni-b1")
    assert resp_get.status_code == 200
    assert resp_get.json()["record"]["session_id"] == "sess-r1"
    assert resp_get.json()["record"]["source_tool"] == "biomni"

    # 1b. Invalid session_id -> 422, nonexistent session_id -> 404, cross-session overwrite -> 409, cross-domain GET -> 404
    resp_bad_sid = client.post(
        "/api/vibe/evidence-bundles?session_id=bad/sid!",
        json={"bundle_id": "biomni-bad", "source_tool": "biomni"},
    )
    assert resp_bad_sid.status_code == 422

    resp_missing_sid = client.post(
        "/api/vibe/evidence-bundles?session_id=does-not-exist",
        json={"bundle_id": "biomni-miss", "source_tool": "biomni"},
    )
    assert resp_missing_sid.status_code == 404

    store.upsert_session(
        session_id="sess-r1-other",
        problem="Other session",
        scenario_key="custom",
        phase="idle",
        generation=0,
        max_generations=1,
        budget_per_agent=1,
        search_mode="standard",
        mcts_rollouts=1,
        exploration_c=1.0,
        decorrelation_preset="none",
        redacted_config={},
        runtime_state={},
        owner_id="researcher-1",
        project_id="proj-ebna1",
        domain_id="vibe",
    )
    resp_reassign = client.post(
        "/api/vibe/evidence-bundles?session_id=sess-r1-other",
        json={"bundle_id": "biomni-b1", "source_tool": "biomni"},
    )
    assert resp_reassign.status_code == 409

    store.save_evidence_bundle("other-domain-b", {"bundle_id": "other-domain-b"}, domain_id="physics")
    assert client.get("/api/vibe/evidence-bundles/other-domain-b").status_code == 404

    # 2. Ingest outcome with launch_round2=true: updates DAG, spec bounds, safety audit, and spawns Round-2 session
    resp_o = client.post(
        "/api/vibe/sessions/sess-r1/outcomes?launch_round2=true",
        json={
            "outcome_id": "out-r1",
            "target_step_id": "M2",
            "verdict": "FALSIFIED",
            "observed_metric": 1.02,
            "p_value": 0.78,
            "updated_physiological_bounds": {"p53_fold_change_observed": "1.02 (null)"},
            "summary": "USP7-p53 axis falsified.",
        },
    )
    assert resp_o.status_code == 200
    body = resp_o.json()
    assert body["continuation"]["falsified_step_ids"] == ["M2"]
    assert "round2_session" in body
    r2_id = body["round2_session"]["session_id"]
    assert body["round2_session"]["parent_session_id"] == "sess-r1"
    assert body["round2_session"]["dbtl_round_number"] == 2

    # Verify Round-1 spec bounds persisted
    r1_rec = store.load_session_record("sess-r1")
    assert r1_rec is not None
    assert r1_rec["state"]["constraint_spec"]["physiological_bounds"]["p53_fold_change_observed"] == "1.02 (null)"

    # Verify Round-2 session persisted with redesign prompt & updated bounds
    r2_rec = store.load_session_record(r2_id)
    assert r2_rec is not None
    assert r2_rec["state"]["parent_session_id"] == "sess-r1"
    assert any("DO NOT re-propose" in d for d in r2_rec["state"]["directives"])
    assert r2_rec["state"]["constraint_spec"]["physiological_bounds"]["p53_fold_change_observed"] == "1.02 (null)"

    # Verify safety audits persisted
    assert len(store.list_safety_audits("sess-r1")) == 2


@pytest.mark.unit
def test_planner_parses_edge_evidence_grades_and_domain_bio_js_surfaces_bottlenecks_and_round2() -> None:
    raw_plan = {
        "conventions": {"units": "Homo sapiens (NCBI_Tax:9606)"},
        "lemmas": [
            {
                "lemma_id": "M1",
                "stage": "molecular_event",
                "title": "DBD binding",
                "statement": "Binds EBNA1 DBD",
                "depends_on": [],
                "evidence_grade": "ESTABLISHED",
                "exported_expr_name": "kd_nM",
            },
            {
                "lemma_id": "M2",
                "stage": "cellular_pathway",
                "title": "Episome loss",
                "statement": "Depletes episomes",
                "depends_on": ["M1"],
                "evidence_grade": "INFERRED",
                "edge_evidence_grades": {"M1": "HYPOTHESIZED", "DANGLING": "ESTABLISHED"},
                "exported_expr_name": "episome_drop",
            },
        ],
    }
    dag = parse_bio_lemma_plan_payload(raw_plan, session_id="s-plan-grades")
    assert dag is not None
    assert dag.nodes["M1"].evidence_grade == "ESTABLISHED"
    assert dag.nodes["M2"].evidence_grade == "INFERRED"
    assert dag.nodes["M2"].edge_evidence_grades == {"M1": "HYPOTHESIZED"}
    report = dag.analyze_bottlenecks()
    assert report.bottleneck_edge is not None
    assert (report.bottleneck_edge.source_id, report.bottleneck_edge.target_id) == ("M1", "M2")
    assert report.bottleneck_edge.edge_evidence_grade == "HYPOTHESIZED"

    js_path = Path(__file__).resolve().parents[2] / "src" / "vibe_bio" / "static" / "domain_bio.js"
    js_src = js_path.read_text(encoding="utf-8")
    assert "export function renderRound2ContinuationCard(" in js_src
    assert "data-bottleneck-banner" in js_src
    assert 'data-action="launch-round2"' in js_src
    assert "vibe:launch-round2" in js_src
    assert "FALSIFIED" in js_src
    # CSP invariant: no inline event handlers
    assert re.search(r"\bon[a-z]+\s*=", js_src, re.IGNORECASE) is None

    # Strict JSON schemas expose the newly enforced/parsed fields
    val_plan_props = VIBE_JSON_SCHEMAS["proposal"]["properties"]["validation_plan"]["properties"]
    assert {"target_step_id", "planned_sample_size", "target_effect_size", "power_analysis_code"}.issubset(
        val_plan_props
    )
    lemma_props = VIBE_JSON_SCHEMAS["lemma_plan"]["properties"]["lemmas"]["items"]["properties"]
    assert {"stage", "evidence_grade", "edge_evidence_grades"}.issubset(lemma_props)
