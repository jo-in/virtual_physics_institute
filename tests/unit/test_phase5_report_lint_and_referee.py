"""Unit tests for Phase-5 manuscript lint rewrite and Referee mismatch correction loops."""

from __future__ import annotations

import json
from typing import Any

import pytest
from agentic_science_core.budget import BudgetRecord
from agentic_science_core.llm_provider import LLMCallResult
from agentic_science_core.orchestrator.phases import run_phase5_synthesize_and_publish
from agentic_science_core.orchestrator.session import DeliberationSession
from agentic_science_core.schemas import (
    DerivationStep,
    LLMConfig,
    Proposal,
    VerificationArtifact,
)
from vpi_physics.plugin import PhysicsDomainPlugin


@pytest.mark.unit
async def test_phase5_lint_gate_rewrites_dirty_manuscript_and_sanitizes_caveats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = PhysicsDomainPlugin()
    session = DeliberationSession(
        problem="Derive ground-state energy of H = p^2/2 + x^2/2 + g*x^4 + h*x^6",
        scenario_key="custom",
        llm_config=LLMConfig(provider="openai", model="gpt-5-mini", api_key="sk-test-fake"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    winner = Proposal(
        proposal_id="P-G1-1",
        generation=1,
        author_id=next(iter(session.agents)),
        author_name="Dr. Emmy Noether",
        title="Quartic-Sextic Oscillator",
        core_ansatz_latex=r"E_0 = \frac{1}{2} + \frac{3}{4}g + \frac{15}{8}h",
        steps=[
            DerivationStep(
                step_number=1,
                statement="Matrix elements",
                latex=r"\langle 2|x^4|0\rangle = \frac{3}{\sqrt{2}}",
            )
        ],
        verification=VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        ),
    )
    session.proposals.append(winner)
    session.winning_proposal_id = winner.proposal_id

    async def _fake_run_verification(*args: Any, **kwargs: Any) -> VerificationArtifact:
        return VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        )

    monkeypatch.setattr(session, "_run_verification", _fake_run_verification)

    seen_purposes: list[str] = []
    signoff_prompt_captured: dict[str, Any] = {}

    async def _fake_call_agent_json_ex(
        *,
        agent_id: str,
        purpose: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
        **kwargs: Any,
    ) -> LLMCallResult:
        seen_purposes.append(purpose)
        rec = BudgetRecord(
            agent_id=agent_id,
            call_number=len(seen_purposes),
            max_calls=25,
            remaining_calls=24,
            generation=1,
            phase="synthesize_and_publish",
            purpose=purpose,
            provider="openai",
            model="gpt-5-mini",
        )
        if purpose == "Phase-5 Publication Appendix Multi-Prover Sign-off":
            return LLMCallResult(data={"verified": True, "summary": "Verified."}, record=rec)
        if purpose == "Phase-5 Part I ASD-STE100 Plain English Report":
            return LLMCallResult(data={"ste100_markdown": "# Summary\nClean plain English report."}, record=rec)
        if purpose == "Phase-5 Part II Full Technical Physics Paper":
            return LLMCallResult(
                data={
                    "title": "Quartic-Sextic Oscillator",
                    "technical_paper_markdown": (
                        "# Paper\n"
                        "Wait, let us check common denominator: Actually, let us re-compute.\n"
                    ),
                },
                record=rec,
            )
        if purpose == "Phase-5 Part II Lint Rewrite":
            return LLMCallResult(
                data={
                    "title": "Quartic-Sextic Oscillator",
                    "technical_paper_markdown": (
                        "# Paper\n"
                        r"Clean derivation: $\langle 2|x^4|0\rangle = \frac{3}{\sqrt{2}}$."
                        "\n"
                    ),
                },
                record=rec,
            )
        if purpose == "Phase-5 Final Referee Sign-off":
            prefix = "Manuscript Digest: "
            start = user_prompt.index(prefix) + len(prefix)
            end = user_prompt.index("\nConfirm validity boundaries")
            signoff_prompt_captured.update(json.loads(user_prompt[start:end]))
            return LLMCallResult(
                data={
                    "approved": True,
                    "caveats": [
                        r"Rayleigh-Schr\u00f6dinger series is valid in the asymptotic asymptotic regime."
                    ],
                },
                record=rec,
            )
        return LLMCallResult(data=fallback_payload, record=rec)

    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_call_agent_json_ex)

    await run_phase5_synthesize_and_publish(session)

    assert "Phase-5 Part II Lint Rewrite" in seen_purposes
    assert session.report is not None
    assert "Wait, let us check" not in session.report.technical_paper_markdown
    assert "Rayleigh-Schrödinger" in session.report.technical_paper_markdown
    assert "asymptotic asymptotic" not in session.report.technical_paper_markdown
    assert "m2_x4 = 3*sqrt(2)/2" in signoff_prompt_captured["verified_script_stdout"]
    assert "import sympy as sp" in signoff_prompt_captured["verified_script_code"]
    assert "Clean derivation" in signoff_prompt_captured["technical_paper_excerpt"]
    assert signoff_prompt_captured["manuscript_lint_issues"] == []


@pytest.mark.unit
@pytest.mark.parametrize("recheck_clears_mismatch", [True, False])
async def test_phase5_referee_mismatch_loop_corrects_once_and_fails_if_unresolved(
    monkeypatch: pytest.MonkeyPatch,
    recheck_clears_mismatch: bool,
) -> None:
    plugin = PhysicsDomainPlugin()
    session = DeliberationSession(
        problem="Derive ground-state energy of H = p^2/2 + x^2/2 + g*x^4 + h*x^6",
        scenario_key="custom",
        llm_config=LLMConfig(provider="openai", model="gpt-5-mini", api_key="sk-test-fake"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    winner = Proposal(
        proposal_id="P-G1-1",
        generation=1,
        author_id=next(iter(session.agents)),
        author_name="Dr. Emmy Noether",
        title="Quartic-Sextic Oscillator",
        core_ansatz_latex=r"E_0 = \frac{1}{2} + \frac{3}{4}g",
        steps=[],
        verification=VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        ),
    )
    session.proposals.append(winner)
    session.winning_proposal_id = winner.proposal_id

    async def _fake_run_verification(*args: Any, **kwargs: Any) -> VerificationArtifact:
        return VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        )

    monkeypatch.setattr(session, "_run_verification", _fake_run_verification)
    seen_purposes: list[str] = []

    async def _fake_call_agent_json_ex(
        *,
        agent_id: str,
        purpose: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
        **kwargs: Any,
    ) -> LLMCallResult:
        seen_purposes.append(purpose)
        rec = BudgetRecord(
            agent_id=agent_id,
            call_number=len(seen_purposes),
            max_calls=25,
            remaining_calls=24,
            generation=1,
            phase="synthesize_and_publish",
            purpose=purpose,
            provider="openai",
            model="gpt-5-mini",
        )
        if purpose == "Phase-5 Publication Appendix Multi-Prover Sign-off":
            return LLMCallResult(data={"verified": True, "summary": "Verified."}, record=rec)
        if purpose == "Phase-5 Part I ASD-STE100 Plain English Report":
            return LLMCallResult(data={"ste100_markdown": "# Summary\nClean summary."}, record=rec)
        if purpose == "Phase-5 Part II Full Technical Physics Paper":
            return LLMCallResult(
                data={
                    "title": "Quartic-Sextic Oscillator",
                    "technical_paper_markdown": (
                        r"# Paper\nMatrix element $\langle 2|x^4|0\rangle = \frac{3\sqrt{2}}{4}$."
                    ),
                },
                record=rec,
            )
        if purpose == "Phase-5 Final Referee Sign-off":
            return LLMCallResult(
                data={
                    "approved": False,
                    "caveats": ["Asymptotic series only."],
                    "mismatches": ["<2|x^4|0> is 3*sqrt(2)/4 in Part II vs 3*sqrt(2)/2 in script."],
                },
                record=rec,
            )
        if purpose == "Phase-5 Part II Referee Mismatch Correction":
            fixed_text = (
                r"# Paper\nMatrix element $\langle 2|x^4|0\rangle = \frac{3\sqrt{2}}{2}$."
                if recheck_clears_mismatch
                else r"# Paper\nMatrix element $\langle 2|x^4|0\rangle = \frac{3\sqrt{2}}{4}$."
            )
            return LLMCallResult(
                data={"title": "Quartic-Sextic Oscillator", "technical_paper_markdown": fixed_text},
                record=rec,
            )
        if purpose == "Phase-5 Final Referee Re-check":
            return LLMCallResult(
                data={
                    "approved": recheck_clears_mismatch,
                    "caveats": ["Asymptotic series only."],
                    "mismatches": (
                        []
                        if recheck_clears_mismatch
                        else ["<2|x^4|0> still disagrees with script stdout."]
                    ),
                },
                record=rec,
            )
        return LLMCallResult(data=fallback_payload, record=rec)

    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_call_agent_json_ex)

    await run_phase5_synthesize_and_publish(session)

    assert "Phase-5 Part II Referee Mismatch Correction" in seen_purposes
    assert "Phase-5 Final Referee Re-check" in seen_purposes
    assert session.report is not None
    if recheck_clears_mismatch:
        assert session.report.final_verification.status == "VERIFIED"
        assert r"\frac{3\sqrt{2}}{2}" in session.report.technical_paper_markdown
    else:
        assert session.report.final_verification.status == "FAILED"
        assert session.report.final_verification.trust_level == "UNVERIFIED"
        assert session.converged is False
        assert "after correction pass due to remaining script-vs-derivation mismatches" in (
            session.report.final_verification.stderr
        )
