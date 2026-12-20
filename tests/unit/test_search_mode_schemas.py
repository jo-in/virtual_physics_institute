"""Unit tests for search mode schemas and prompt builders."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.orchestrator.prompts import (
    NO_FORMAT_INSTRUCTION,
    build_beam_expansion_prompt,
    build_halving_refinement_prompt,
)
from backend.schemas import CreateProjectRequest, CreateSessionRequest, UpdateProjectRequest


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["mcts", "beam_search", "sequential_halving", "standard"])
def test_search_mode_accepted_across_request_schemas(mode: str) -> None:
    proj = CreateProjectRequest(title="Test", core_question="Q?", search_mode=mode)  # type: ignore[arg-type]
    upd = UpdateProjectRequest(search_mode=mode)  # type: ignore[arg-type]
    sess = CreateSessionRequest(problem="P", search_mode=mode)  # type: ignore[arg-type]
    assert proj.search_mode == mode
    assert upd.search_mode == mode
    assert sess.search_mode == mode


@pytest.mark.unit
def test_invalid_search_mode_and_beam_width_rejected() -> None:
    with pytest.raises(ValidationError):
        CreateProjectRequest(title="Test", core_question="Q?", search_mode="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        UpdateProjectRequest(search_mode="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        CreateSessionRequest(problem="P", search_mode="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        CreateSessionRequest(problem="P", search_mode="beam_search", beam_width=0)
    with pytest.raises(ValidationError):
        CreateSessionRequest(problem="P", search_mode="beam_search", beam_width=7)


@pytest.mark.unit
def test_beam_and_halving_prompt_builders_include_context_and_format_guard() -> None:
    beam_prompt = build_beam_expansion_prompt(
        "P1-G1",
        "Casimir Scaling Ansatz",
        depth=2,
        beam_width=3,
        checkpoint_bb_json='{"problem": "test"}',
        sibling_summaries=["P2-G1: Sine Scaling"],
    )
    assert "Beam Depth 2 (width=3)" in beam_prompt
    assert "P1-G1: Casimir Scaling Ansatz" in beam_prompt
    assert "P2-G1: Sine Scaling" in beam_prompt
    assert NO_FORMAT_INSTRUCTION in beam_prompt

    halving_r1 = build_halving_refinement_prompt(
        "P1-G1", "Ansatz A", round_number=1, survivors_target=2, checkpoint_bb_json="{}"
    )
    halving_r2 = build_halving_refinement_prompt(
        "P1-G1", "Ansatz A", round_number=2, survivors_target=1, checkpoint_bb_json="{}"
    )
    assert "Round 1 (advancing top 2)" in halving_r1
    assert "SymPy dimensional & asymptotic stress-test" in halving_r1
    assert "deep multi-prover" in halving_r2
    assert NO_FORMAT_INSTRUCTION in halving_r2
