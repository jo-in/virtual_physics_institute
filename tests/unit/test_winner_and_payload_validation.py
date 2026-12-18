"""Unit tests: winner selection, LLM payload validation/coercion, custom-vs-preset scenario setup, eviction guard."""

from __future__ import annotations

import json
import math
from typing import Any

import pytest

from backend import app as app_module
from backend.orchestrator import DeliberationSession
from backend.payloads import (
    AuditPayload,
    BallotPayload,
    BridgePayload,
    CritiquePayload,
    MCTSScorePayload,
    RepairPatchPayload,
    SignoffPayload,
    coerce_ballots,
    coerce_payload,
    coerce_steps,
)
from backend.schemas import LLMConfig, PhaseId, Proposal


def _session(**kwargs: Any) -> DeliberationSession:
    params: dict[str, Any] = {
        "problem": "Derive SU(N) k-string scaling",
        "scenario_key": "qcd_k_string",
        "budget_per_agent": 25,
        "max_generations": 2,
        "pace_seconds": 0.0,
    }
    params.update(kwargs)
    return DeliberationSession(**params)


def _proposal(session: DeliberationSession, pid: str, status: str, score: float, pruned: bool = False) -> Proposal:
    tpl = session._blueprint["gen2_refined_proposal"]
    prop = session._build_proposal_from_data(
        proposal_id=pid, author_id="theorist", author_name="t", is_scholar=False, data={}, tpl=tpl
    )
    prop.verification.status = status  # type: ignore[assignment]
    prop.average_score = score
    prop.pruned = pruned
    return prop


@pytest.fixture(autouse=True)
def _clean_registries() -> Any:
    app_module.SESSIONS.clear()
    app_module.SESSION_TASKS.clear()
    yield
    app_module.SESSIONS.clear()
    app_module.SESSION_TASKS.clear()


@pytest.mark.unit
def test_select_winner_on_empty_session_raises_clear_error() -> None:
    with pytest.raises(RuntimeError, match="no proposals"):
        _session()._select_winner()


@pytest.mark.unit
def test_select_winner_skips_failed_and_pruned_declared_winner() -> None:
    s = _session()
    s.proposals = [
        _proposal(s, "A", "VERIFIED", 7.0),
        _proposal(s, "B", "VERIFIED", 9.0, pruned=True),
        _proposal(s, "C", "FAILED", 9.9),
    ]
    s.winning_proposal_id = "C"
    assert s._select_winner().proposal_id == "A"
    s.winning_proposal_id = "B"
    assert s._select_winner().proposal_id == "A"


@pytest.mark.unit
def test_select_winner_keeps_valid_declared_winner() -> None:
    s = _session()
    s.proposals = [_proposal(s, "A", "VERIFIED", 9.0), _proposal(s, "B", "VERIFIED", 9.5)]
    s.winning_proposal_id = "A"
    assert s._select_winner().proposal_id == "A"


@pytest.mark.unit
def test_select_winner_falls_back_to_best_overall_when_nothing_valid() -> None:
    s = _session()
    s.proposals = [_proposal(s, "A", "FAILED", 2.0), _proposal(s, "B", "FAILED", 3.0, pruned=True)]
    assert s._select_winner().proposal_id == "B"


@pytest.mark.unit
def test_coerce_payload_validates_each_field_independently() -> None:
    fallback = {
        "target_step_number": 2,
        "objection": "canned",
        "suggested_fix_latex": "x",
        "rebuttal": "r",
        "resolved": False,
    }
    out = coerce_payload(
        {"target_step_number": "two", "objection": "real objection", "resolved": True},
        CritiquePayload,
        fallback,
    )
    assert out["target_step_number"] == 2  # bad -> fallback
    assert out["objection"] == "real objection"  # good field kept
    assert out["resolved"] is True
    assert out["rebuttal"] == "r"  # missing -> fallback


@pytest.mark.unit
def test_coerce_payload_handles_non_dict() -> None:
    assert coerce_payload(["x"], CritiquePayload, {"resolved": True})["resolved"] is True


@pytest.mark.unit
def test_coerce_steps_drops_bad_entries_and_falls_back() -> None:
    fallback = [{"step_number": 1, "statement": "s", "latex": "l"}]
    assert coerce_steps("not a list", fallback) == fallback
    assert coerce_steps([1, None, "x"], fallback) == fallback
    kept = coerce_steps([{"statement": "ok", "latex": "z"}, "junk", {"step_number": "bad", "statement": "ok2"}], fallback)
    assert [s["statement"] for s in kept] == ["ok", "ok2"]
    assert all(isinstance(s["step_number"], int) for s in kept)


@pytest.mark.unit
def test_coerce_ballots_rejects_unknown_targets_nan_and_duplicates() -> None:
    defaults = {"P1": {"mathematical_consistency": 8.0, "limiting_case_recovery": 8.0,
                       "empirical_compatibility": 8.0, "falsifiability": 8.0, "rationale": "d"}}
    raw = [
        {"target_proposal_id": "P1", "mathematical_consistency": math.nan, "limiting_case_recovery": 9, "rationale": "r"},
        {"target_proposal_id": "P1", "mathematical_consistency": 1},  # duplicate: ignored
        {"target_proposal_id": "NOT-ASKED", "mathematical_consistency": 10},
        "junk",
    ]
    out = coerce_ballots(raw, defaults)
    assert list(out) == ["P1"]
    assert out["P1"]["mathematical_consistency"] == 8.0  # NaN -> default
    assert out["P1"]["limiting_case_recovery"] == 9.0
    assert coerce_ballots("garbage", defaults) == {}
    assert set(BallotPayload.model_fields) >= {"mathematical_consistency", "rationale"}


@pytest.mark.unit
def test_build_proposal_from_garbage_uses_template_fields() -> None:
    s = _session()
    tpl = s._blueprint["gen2_refined_proposal"]
    garbage = {
        "title": 123,
        "steps": "not a list",
        "assumptions": "not a list",
        "limiting_cases": {"a": 1},
        "sympy_code": "",
        "falsifiable_prediction": ["x"],
    }
    prop = s._build_proposal_from_data(
        proposal_id="PX", author_id="theorist", author_name="t", is_scholar=False, data=garbage, tpl=tpl
    )
    assert prop.title == tpl["title"]
    assert prop.assumptions == tpl["assumptions"]
    assert prop.limiting_cases == tpl["limiting_cases"]
    assert prop.verification.code == tpl["sympy_code"]
    assert len(prop.steps) == len(tpl["steps"])


@pytest.mark.asyncio
@pytest.mark.unit
async def test_eviction_skipped_while_session_lock_is_held() -> None:
    s = _session()
    s.phase = PhaseId.COMPLETED
    app_module.SESSIONS[s.session_id] = s
    async with s._lock:
        app_module._evict_if_finished(s.session_id, s)
        assert s.session_id in app_module.SESSIONS
    app_module._evict_if_finished(s.session_id, s)
    assert s.session_id not in app_module.SESSIONS


@pytest.mark.unit
def test_critique_payload_validates_severity_with_fallback() -> None:
    fallback = {
        "target_step_number": 1,
        "severity": "MAJOR",
        "objection": "fallback objection",
        "suggested_fix_latex": "",
        "rebuttal": "",
        "resolved": False,
    }
    valid = coerce_payload(
        {"severity": "FATAL", "objection": "sign flip"},
        CritiquePayload,
        fallback,
    )
    assert valid["severity"] == "FATAL"
    assert valid["objection"] == "sign flip"

    for bad_sev in ("BOGUS", 123):
        out = coerce_payload(
            {"severity": bad_sev, "objection": "real objection"},
            CritiquePayload,
            fallback,
        )
        assert out["severity"] == "MAJOR"
        assert out["objection"] == "real objection"


@pytest.mark.unit
def test_live_mode_payload_models_validate_and_fallback_per_field() -> None:
    repair_fb = {
        "explanation": "fb expl",
        "new_ansatz_latex": "x=1",
        "patched_sympy_code": "assert 1 == 1",
        "patched_cadabra_code": "",
        "patched_lean4_code": "",
    }
    repair_out = coerce_payload(
        {"explanation": "fixed sign", "patched_sympy_code": "", "patched_cadabra_code": "assert_zero(x)"},
        RepairPatchPayload,
        repair_fb,
    )
    assert repair_out["explanation"] == "fixed sign"
    assert repair_out["patched_sympy_code"] == "assert 1 == 1"
    assert repair_out["patched_cadabra_code"] == "assert_zero(x)"

    score_fb = {"score": 7.5, "rationale": "default"}
    assert coerce_payload({"score": 9.2, "rationale": "solid"}, MCTSScorePayload, score_fb) == {
        "score": 9.2,
        "rationale": "solid",
    }
    assert coerce_payload({"score": math.nan, "rationale": 42}, MCTSScorePayload, score_fb) == score_fb
    assert coerce_payload({"score": math.inf}, MCTSScorePayload, score_fb)["score"] == 7.5

    audit_fb = {"fatal_flags": [], "summary": "ok"}
    audit_out = coerce_payload(
        {"fatal_flags": ["P1 failed"], "summary": 99},
        AuditPayload,
        audit_fb,
    )
    assert audit_out["fatal_flags"] == ["P1 failed"]
    assert audit_out["summary"] == "ok"

    bridge_fb = {"bridge_idea": "fb bridge", "suggested_ansatz_latex": "a+b"}
    bridge_out = coerce_payload(
        {"bridge_idea": "duality map", "suggested_ansatz_latex": 123},
        BridgePayload,
        bridge_fb,
    )
    assert bridge_out["bridge_idea"] == "duality map"
    assert bridge_out["suggested_ansatz_latex"] == "a+b"

    signoff_fb = {"approved": False, "caveats": ["default caveat"]}
    signoff_out = coerce_payload(
        {"approved": True, "caveats": "not-a-list"},
        SignoffPayload,
        signoff_fb,
    )
    assert signoff_out["approved"] is True
    assert signoff_out["caveats"] == ["default caveat"]


@pytest.mark.unit
def test_custom_live_session_uses_empty_scaffold_without_qcd_or_bh_bleed() -> None:
    s = DeliberationSession(
        problem="Derive the Casimir energy between parallel conducting plates in 3+1D.",
        scenario_key="custom",
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
    )
    assert s.is_preset_scenario is False
    assert s.benchmark_only_notice == ""
    snap = s.snapshot()
    assert snap["is_preset_scenario"] is False
    assert snap["benchmark_only_notice"] == ""

    serialized = json.dumps(s._blueprint)
    for forbidden in ("k-string", "Douglas-Shenker", "Casimir-Sine", "Page curve", "Bekenstein"):
        assert forbidden not in serialized


@pytest.mark.unit
def test_preset_session_sets_is_preset_scenario_and_empty_notice() -> None:
    s = _session(scenario_key="qcd_k_string")
    assert s.is_preset_scenario is True
    assert s.benchmark_only_notice == ""
    snap = s.snapshot()
    assert snap["is_preset_scenario"] is True
    assert snap["benchmark_only_notice"] == ""
