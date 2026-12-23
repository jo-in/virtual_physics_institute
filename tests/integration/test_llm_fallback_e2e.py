"""End-to-end tests: visible LLM fallbacks and report integrity across a full deliberation."""

from __future__ import annotations

import pytest

from backend.orchestrator import DeliberationSession, PhaseExecutionError
from backend.schemas import LLMConfig

SECRET = "sk-test-SECRET-1234567890"


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_orchestrator_emits_event_and_does_not_apply_canned_repair_for_failed_live_scholar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=25,
        max_generations=1,
        search_mode="standard",
        llm_config=LLMConfig(provider="benchmark"),
        agent_llm_overrides={"scholar_2": LLMConfig(provider="openai", model="m", api_key=SECRET)},
        decorrelation_preset="custom_per_agent",
        pace_seconds=0.0,
    )

    async def _boom(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        raise RuntimeError("provider down")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _boom)
    with pytest.raises(PhaseExecutionError, match="repeated live LLM failures"):
        await session.run_all()

    kinds = [e.event_type for e in session.events]
    assert "llm_fallback" in kinds
    assert "repair_skipped" in kinds
    assert "scholar_patch_applied" not in kinds, "canned patch must not be attributed to a failed live scholar"
    p3 = next(p for p in session.proposals if p.proposal_id == "P3")
    assert p3.verification.status == "FAILED" and p3.verification.patched_by is None
    fallback_event = next(e for e in session.events if e.event_type == "llm_fallback")
    assert SECRET not in str(fallback_event.payload)


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_benchmark_report_has_no_caveat_and_still_verifies() -> None:
    session = DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=25,
        max_generations=2,
        pace_seconds=0.0,
    )
    await session.run_all()
    assert session.report is not None
    assert session.report.final_verification.status == "VERIFIED"
    assert session.report.final_verification_caveat == ""
    assert session.report.final_verification_subject == session.winning_proposal_id
