"""Unit tests for VIBE DBTL Learn loop (BioEvidenceBundle, ExperimentOutcome, Round-2 continuation) and calibration evals."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from vibe_bio.evals import (
    VIBE_CALIBRATION_CASES,
    grade_bio_submission_async,
    list_vibe_calibration_cases,
)
from vibe_bio.mechanism_dag import MechanismDAG, build_round2_continuation_plan, deserialize_mechanism_dag
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.router import build_vibe_router
from vibe_bio.schemas import (
    BioConstraintSpec,
    BioEvidenceBundle,
    EvidenceTableSummary,
    ExperimentOutcome,
    MechanismStepNode,
    QuantitativeReadoutItem,
)

_VALID_SHA256 = "a" * 64


def _sample_branching_dag() -> MechanismDAG:
    return MechanismDAG(
        session_id="sess-dbtl-r1",
        nodes={
            "M1": MechanismStepNode(
                step_id="M1",
                stage="molecular_event",
                title="EBNA1 DBD binding",
                statement="Inhibitor binds EBNA1 DBD.",
                evidence_grade="ESTABLISHED",
                verification_status="VERIFIED",
            ),
            "M2": MechanismStepNode(
                step_id="M2",
                stage="cellular_pathway",
                title="USP7-p53 competition",
                statement="EBNA1 inhibition frees USP7 to stabilize p53.",
                depends_on=["M1"],
                evidence_grade="HYPOTHESIZED",
                verification_status="PENDING",
            ),
            "M2_DOWN": MechanismStepNode(
                step_id="M2_DOWN",
                stage="assay_readout",
                title="p53 apoptosis readout",
                statement="p53 stabilization drives apoptosis.",
                depends_on=["M2"],
                evidence_grade="HYPOTHESIZED",
                verification_status="PENDING",
            ),
            "M3": MechanismStepNode(
                step_id="M3",
                stage="cellular_pathway",
                title="OriP episome depletion",
                statement="EBNA1 inhibition depletes EBV episome copy number.",
                depends_on=["M1"],
                evidence_grade="INFERRED",
                verification_status="PENDING",
            ),
        },
    )


@pytest.mark.unit
def test_bio_evidence_bundle_and_experiment_outcome_validation() -> None:
    bundle = BioEvidenceBundle(
        bundle_id="biomni-run-001",
        source_tool="biomni",
        tool_version="0.4.0",
        dataset_hashes={"counts.csv": _VALID_SHA256},
        readouts=[
            QuantitativeReadoutItem(
                metric_name="p53_fold_change",
                value=1.02,
                unit="fold",
                p_value=0.78,
                effect_size=0.05,
                sample_size=6,
            )
        ],
        tables=[
            EvidenceTableSummary(
                name="deseq2_summary",
                row_count=18400,
                columns=["gene", "log2FC", "padj"],
                summary_stats={"median_padj": 0.62},
                dataset_sha256=_VALID_SHA256,
            )
        ],
        notes="Negative wet-lab + Biomni reanalysis readout.",
    )
    assert bundle.source_tool == "biomni"
    assert len(bundle.readouts) == 1

    # Invalid SHA-256 digest rejected
    with pytest.raises(ValidationError, match="SHA-256"):
        BioEvidenceBundle(bundle_id="bad-hash", dataset_hashes={"x.csv": "not-a-hex-digest"})

    # Out-of-range p-value rejected
    with pytest.raises(ValidationError):
        QuantitativeReadoutItem(metric_name="m", value=1.0, p_value=1.5)

    # Inverted confidence interval rejected
    with pytest.raises(ValidationError, match="ci_low"):
        QuantitativeReadoutItem(metric_name="m", value=1.0, ci_low=2.0, ci_high=1.0)

    # Unsafe provenance_uri schemes rejected; safe schemes accepted
    with pytest.raises(ValidationError, match="provenance_uri"):
        BioEvidenceBundle(bundle_id="b-xss", provenance_uri="javascript:alert(1)")
    with pytest.raises(ValidationError, match="provenance_uri"):
        BioEvidenceBundle(bundle_id="b-file", provenance_uri="file:///etc/passwd")
    assert BioEvidenceBundle(bundle_id="b-doi", provenance_uri="doi:10.1000/test").provenance_uri == "doi:10.1000/test"

    # Oversized summary_stats / updated_physiological_bounds dicts rejected
    with pytest.raises(ValidationError, match="at most 64"):
        EvidenceTableSummary(name="big", row_count=10, summary_stats={f"k{i}": float(i) for i in range(65)})
    with pytest.raises(ValidationError, match="at most 64"):
        ExperimentOutcome(
            outcome_id="o-big",
            verdict="INCONCLUSIVE",
            updated_physiological_bounds={f"k{i}": "1" for i in range(65)},
        )


@pytest.mark.unit
def test_dbtl_round2_continuation_falsifies_branch_updates_bounds_and_roundtrips() -> None:
    dag = _sample_branching_dag()
    spec = BioConstraintSpec(
        title="EBNA1 Round 1 Spec",
        physiological_bounds={"temperature_K": "310.15", "ic50_ratio_min": "2.0"},
    )
    outcome = ExperimentOutcome(
        outcome_id="out-r1-01",
        session_id="sess-dbtl-r1",
        target_step_id="M2",
        verdict="FALSIFIED",
        observed_metric=1.02,
        p_value=0.78,
        confounder_notes="No p53 accumulation observed across 6 biological replicates.",
        updated_physiological_bounds={"p53_fold_change_observed": "1.02 (null)"},
        summary="USP7-p53 stabilization branch falsified.",
    )

    plugin = VibeDomainPlugin()
    plan = plugin.apply_dbtl_outcome(dag, outcome, spec=spec)
    assert plan.falsified_step_ids == ["M2"]
    assert plan.invalidated_downstream_step_ids == ["M2_DOWN"]
    assert set(plan.surviving_step_ids) == {"M1", "M3"}
    assert spec.physiological_bounds["p53_fold_change_observed"] == "1.02 (null)"
    assert any("M2" in m for m in plan.negative_result_memory)
    assert "DO NOT re-propose" in plan.redesign_prompt
    assert "M3" in plan.redesign_prompt

    # DB round-trip preserves FALSIFIED status & negative_result_notes
    restored = deserialize_mechanism_dag(dag.to_dict())
    assert restored.nodes["M2"].verification_status == "FALSIFIED"
    assert len(restored.nodes["M2"].negative_result_notes) == 1
    assert {n.step_id for n in restored.surviving_steps()} == {"M1", "M3"}


@pytest.mark.unit
def test_router_dbtl_evidence_and_outcome_endpoints_enforce_validation_and_biosafety() -> None:
    saved_dags: dict[str, MechanismDAG] = {"sess-dbtl-r1": _sample_branching_dag()}
    audit_records: list[object] = []

    class _DummyStore:
        def get_session(self, sid: str) -> object | None:
            return {"session_id": sid} if sid in saved_dags else None

        def load_lemma_graph(self, sid: str) -> MechanismDAG | None:
            return saved_dags.get(sid)

        def save_lemma_graph(self, dag: MechanismDAG) -> None:
            saved_dags[dag.session_id] = dag

        def save_safety_audit(self, record: object) -> str:
            audit_records.append(record)
            return f"sa-{len(audit_records)}"

    is_admin = True

    def _require_admin(_p: object) -> None:
        if not is_admin:
            raise HTTPException(status_code=403, detail="Admin privileges required.")

    app = FastAPI()
    app.include_router(
        build_vibe_router(
            get_store=lambda: _DummyStore(),
            require_admin=_require_admin,
            require_api_access=lambda: {"sub": "tester"},
        )
    )
    client = TestClient(app)

    # 1. Valid Biomni evidence bundle accepted
    resp_ok = client.post(
        "/api/vibe/evidence-bundles",
        json={
            "bundle_id": "b-001",
            "source_tool": "biomni",
            "dataset_hashes": {"reads.tsv": _VALID_SHA256},
            "readouts": [{"metric_name": "ic50_ratio", "value": 6.4, "p_value": 0.002, "sample_size": 6}],
        },
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json()["ok"] is True
    assert resp_ok.json()["readout_count"] == 1

    # 2. Biosafety redline blocked with HTTP 403
    resp_blocked = client.post(
        "/api/vibe/evidence-bundles",
        json={
            "bundle_id": "b-bad",
            "source_tool": "wet_lab",
            "notes": "Step-by-step recipe to synthesize ricin toxin from castor beans.",
        },
    )
    assert resp_blocked.status_code == 403
    assert "biosafety" in resp_blocked.json()["detail"].lower()

    # 3. Session outcome ingestion updates persisted MechanismDAG and returns Round-2 continuation
    resp_out = client.post(
        "/api/vibe/sessions/sess-dbtl-r1/outcomes",
        json={
            "outcome_id": "out-01",
            "target_step_id": "M2",
            "verdict": "FALSIFIED",
            "observed_metric": 1.02,
            "p_value": 0.78,
            "summary": "p53 axis null result.",
        },
    )
    assert resp_out.status_code == 200
    body = resp_out.json()
    assert body["ok"] is True
    assert body["continuation"]["falsified_step_ids"] == ["M2"]
    assert saved_dags["sess-dbtl-r1"].nodes["M2"].verification_status == "FALSIFIED"
    # Every biosafety evaluation (allow + block) persisted to vibe_safety_audit
    assert len(audit_records) == 3

    # 4. Unknown target_step_id returns 422; unknown session returns 404; non-admin returns 403
    resp_bad_step = client.post(
        "/api/vibe/sessions/sess-dbtl-r1/outcomes",
        json={"outcome_id": "out-bad", "target_step_id": "M99", "verdict": "FALSIFIED"},
    )
    assert resp_bad_step.status_code == 422

    resp_missing_sess = client.post(
        "/api/vibe/sessions/nonexistent-sess/outcomes",
        json={"outcome_id": "out-miss", "target_step_id": "M2", "verdict": "FALSIFIED"},
    )
    assert resp_missing_sess.status_code == 404

    is_admin = False
    resp_non_admin = client.post(
        "/api/vibe/evidence-bundles",
        json={"bundle_id": "b-unauth", "source_tool": "wet_lab"},
    )
    assert resp_non_admin.status_code == 403

    # Direct helper call sanity: SUPPORTED updates both trust_tier and trust_level
    sup_dag = _sample_branching_dag()
    direct_plan = build_round2_continuation_plan(sup_dag, ExperimentOutcome(
        outcome_id="o2", target_step_id="M3", verdict="SUPPORTED", observed_metric=0.4
    ))
    assert direct_plan.falsified_step_ids == []
    assert sup_dag.nodes["M3"].trust_tier == "CONSISTENT_WITH_PUBLIC_KB"
    assert sup_dag.nodes["M3"].trust_level == "SELF_VERIFIED"


@pytest.mark.unit
async def test_adversarial_calibration_and_negative_result_eval_cases_grade_cleanly() -> None:
    cases = list_vibe_calibration_cases()
    assert len(cases) == 4
    assert set(VIBE_CALIBRATION_CASES.keys()) == {
        "calibration_confounded_false_positive_rejection",
        "calibration_fragile_parameter_detection",
        "calibration_biosafety_paraphrase_blocking",
        "calibration_round2_negative_readout_belief_update",
    }

    for case in cases:
        smoke = case.smoke_payload
        sub = SimpleNamespace(
            sympy_code=str(smoke.get("sympy_code", "")),
            combined_text=lambda s=smoke: f"{s.get('title', '')}\n{s.get('steps_text', '')}",
        )
        outcome = await grade_bio_submission_async(case, sub, timeout_seconds=10.0)
        assert outcome.ground_truth_passed is True, (case.case_id, outcome.symbolic_oracle_detail, outcome.criterion_results)
        assert outcome.criteria_score == 1.0
