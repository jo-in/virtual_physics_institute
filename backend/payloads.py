"""Generic validation of untrusted LLM JSON payloads with per-field fallback.

An LLM can return syntactically valid JSON whose fields have the wrong type (`steps` as a string,
`target_step_number` as "two", a score of NaN...). Each payload model below describes the fields the
orchestrator consumes; `coerce_payload` validates every field *independently* and substitutes the
matching fallback value for any field that is missing or invalid, so one bad field never discards
(or crashes on) the rest of the response.

Physics-specific JSON schemas and payload models live in `backend/domains/physics/payloads.py`
and are temporarily re-exported at the bottom of this module until Phase 5 decouples orchestrator
callers.
"""

from __future__ import annotations

import copy
import logging
import math
from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

logger = logging.getLogger(__name__)

_MAX_TEXT = 20_000
_MAX_CODE = 40_000
_MAX_LIST = 40
_MAX_LIST_ITEM = 2_000

_ShortItem = Annotated[str, Field(max_length=_MAX_LIST_ITEM)]
_NonEmptyTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
_NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=_MAX_TEXT)]
_NonEmptyCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=_MAX_CODE)]
_NonEmptyId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")


class StepPayload(_Payload):
    step_number: int = Field(ge=1, le=1000)
    statement: str = Field(max_length=_MAX_TEXT)
    latex: str = Field(default="", max_length=_MAX_TEXT)


class CritiquePayload(_Payload):
    target_step_number: int = Field(ge=1, le=1000)
    severity: Literal["FATAL", "MAJOR", "MINOR", "SYNTHESIS_IDEA"]
    objection: _NonEmptyText
    suggested_fix_latex: str = Field(max_length=_MAX_TEXT)
    rebuttal: str = Field(max_length=_MAX_TEXT)
    resolved: bool


class RebuttalPayload(_Payload):
    rebuttal: str = Field(max_length=_MAX_TEXT)
    resolved: bool


class MCTSScorePayload(_Payload):
    score: float = Field(allow_inf_nan=False)
    rationale: str = Field(default="", max_length=_MAX_TEXT)


class ScriptAssessmentSpec(_Payload):
    target_proposal_id: _NonEmptyId
    tests_claim: bool
    rationale: str = Field(default="", max_length=_MAX_TEXT)


class AuditPayload(_Payload):
    fatal_flags: list[_ShortItem] = Field(max_length=_MAX_LIST)
    summary: _NonEmptyText
    suspicious_proposal_ids: list[_ShortItem] = Field(default_factory=list, max_length=_MAX_LIST)


class SignoffPayload(_Payload):
    approved: bool
    caveats: list[_ShortItem] = Field(max_length=_MAX_LIST)


class CompSignoffPayload(_Payload):
    verified: bool
    summary: _NonEmptyText


_ADAPTERS: dict[tuple[type[BaseModel], str], TypeAdapter[Any]] = {}


def _field_adapter(model: type[BaseModel], name: str) -> TypeAdapter[Any]:
    key = (model, name)
    adapter = _ADAPTERS.get(key)
    if adapter is None:
        info = model.model_fields[name]
        # Re-attach the field constraints (min/max length, ge/le...) to the bare annotation.
        adapter = TypeAdapter(_annotated(info))
        _ADAPTERS[key] = adapter
    return adapter


def _annotated(info: Any) -> Any:
    if not info.metadata:
        return info.annotation
    return Annotated[(info.annotation, *info.metadata)]


def coerce_payload(
    data: Any,
    model: type[BaseModel],
    fallback: dict[str, Any],
    *,
    context: str = "",
) -> dict[str, Any]:
    """Return `{field: value}` for every field of `model`.

    Each field of `data` is validated on its own; a missing or invalid field takes `fallback[field]`
    (or is omitted when the fallback has no such key). Invalid fields are logged without values.
    """
    source: dict[str, Any] = data if isinstance(data, dict) else {}
    out: dict[str, Any] = {}
    for name in model.model_fields:
        if name in source:
            try:
                out[name] = _field_adapter(model, name).validate_python(source[name])
                continue
            except ValidationError:
                logger.warning(
                    "Invalid LLM payload field; using fallback",
                    extra={"payload": model.__name__, "field": name, "context": context},
                )
        if name in fallback:
            out[name] = copy.deepcopy(fallback[name])
    return out


def coerce_steps(raw: Any, fallback_steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate a `steps` list entry by entry; drop invalid entries, fall back if none survive."""
    if not isinstance(raw, list):
        return copy.deepcopy(list(fallback_steps))
    steps: list[dict[str, Any]] = []
    for idx, item in enumerate(raw[:_MAX_LIST]):
        if not isinstance(item, dict):
            continue
        cleaned_item = dict(item)
        if cleaned_item.get("latex") is None:
            cleaned_item["latex"] = ""
        candidate = {"step_number": idx + 1, **cleaned_item}
        try:
            steps.append(StepPayload.model_validate(candidate).model_dump())
        except ValidationError:
            # A bad `step_number` alone should not drop the step: renumber and retry once.
            try:
                steps.append(
                    StepPayload.model_validate({**cleaned_item, "step_number": idx + 1}).model_dump()
                )
            except ValidationError:
                continue
    return steps or copy.deepcopy(list(fallback_steps))


def coerce_script_assessments(raw: Any) -> list[dict[str, Any]]:
    """Return validated per-proposal Referee verdicts on whether each script tests the claim."""
    if not isinstance(raw, list):
        return []
    assessments: list[dict[str, Any]] = []
    seen_targets: set[str] = set()
    for item in raw[:16]:
        if not isinstance(item, dict):
            continue
        try:
            validated = ScriptAssessmentSpec.model_validate(item)
        except ValidationError:
            continue
        pid = validated.target_proposal_id.strip()
        if not pid or pid in seen_targets:
            continue
        seen_targets.add(pid)
        assessments.append(
            {
                "target_proposal_id": pid,
                "tests_claim": bool(validated.tests_claim),
                "rationale": validated.rationale.strip(),
            }
        )
    return assessments


def _coerce_dynamic_ballot(
    entry: dict[str, Any],
    fallback: dict[str, Any],
    axis_ids: Sequence[str],
    *,
    context: str = "",
) -> dict[str, Any]:
    """Validate a domain-agnostic ballot with arbitrary rubric axis IDs."""
    out: dict[str, Any] = {}
    raw_axes = entry.get("axes")
    axes_source: dict[str, Any] = raw_axes if isinstance(raw_axes, dict) else entry
    raw_fb_axes = fallback.get("axes")
    fallback_axes: dict[str, Any] = raw_fb_axes if isinstance(raw_fb_axes, dict) else fallback
    coerced_axes: dict[str, float] = {}
    for axis_id in axis_ids:
        raw_val = axes_source.get(axis_id)
        if raw_val is None and axis_id in entry:
            raw_val = entry[axis_id]
        try:
            if raw_val is None or isinstance(raw_val, bool):
                raise ValueError("missing or bool rubric score")
            num = float(raw_val)
            if not math.isfinite(num):
                raise ValueError("non-finite score")
            coerced_axes[axis_id] = num
            out[axis_id] = num
        except (TypeError, ValueError):
            logger.warning(
                "Invalid LLM dynamic ballot axis; using fallback",
                extra={"axis": axis_id, "context": context},
            )
            fb_val = fallback_axes.get(axis_id, fallback.get(axis_id, 5.0))
            coerced_axes[axis_id] = float(fb_val)
            out[axis_id] = float(fb_val)
    out["axes"] = coerced_axes
    raw_rat = entry.get("rationale")
    if isinstance(raw_rat, str) and len(raw_rat) <= _MAX_TEXT:
        out["rationale"] = raw_rat
    else:
        out["rationale"] = str(fallback.get("rationale", ""))
    return out


def coerce_ballots(
    raw: Any,
    default_by_target: dict[str, dict[str, Any]],
    *,
    ballot_model: type[BaseModel] | None = None,
    axis_ids: Sequence[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Map `target_proposal_id -> validated ballot`, defaulting each bad field for that target.

    Only targets present in `default_by_target` are accepted (a voter cannot score a proposal it was
    not asked about), and each target keeps its first ballot.
    """
    ballots: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, list):
        return ballots
    model = ballot_model or BallotPayload
    for entry in raw[: _MAX_LIST * 2]:
        if not isinstance(entry, dict):
            continue
        target = entry.get("target_proposal_id")
        if not isinstance(target, str) or target not in default_by_target or target in ballots:
            continue
        if axis_ids is not None:
            ballots[target] = _coerce_dynamic_ballot(
                entry, default_by_target[target], axis_ids, context=f"ballot:{target}"
            )
        else:
            ballots[target] = coerce_payload(
                entry, model, default_by_target[target], context=f"ballot:{target}"
            )
    return ballots


def is_openai_strict_schema(schema: Any) -> bool:
    """Return True if every object node in `schema` sets `additionalProperties: False` (OpenAI strict mode)."""
    if not isinstance(schema, dict):
        return True
    if schema.get("type") == "object":
        if schema.get("additionalProperties") is not False:
            return False
        props = schema.get("properties")
        if isinstance(props, dict):
            for child in props.values():
                if not is_openai_strict_schema(child):
                    return False
    if schema.get("type") == "array" and "items" in schema:
        if not is_openai_strict_schema(schema["items"]):
            return False
    return True


# Transitional compatibility re-exports until Phase 5 decouples orchestrator callers.
from .domains.physics.payloads import (  # noqa: E402, F401
    _PROPOSAL_PROPERTIES,
    _PROPOSAL_REQUIRED,
    _STEP_OBJECT_SCHEMA,
    BALLOTS_JSON_SCHEMA,
    BRIDGE_JSON_SCHEMA,
    COMP_SIGNOFF_JSON_SCHEMA,
    CONSTRAINT_SPEC_JSON_SCHEMA,
    CRITIQUE_JSON_SCHEMA,
    LEMMA_PLAN_JSON_SCHEMA,
    LEMMA_PROOF_JSON_SCHEMA,
    LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA,
    MCTS_SCORE_JSON_SCHEMA,
    PHASE2_AUDIT_JSON_SCHEMA,
    PROPOSAL_JSON_SCHEMA,
    PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA,
    REBUTTAL_JSON_SCHEMA,
    REFEREE_SIGNOFF_JSON_SCHEMA,
    REPAIR_PATCH_JSON_SCHEMA,
    STE100_JSON_SCHEMA,
    TECHNICAL_PAPER_JSON_SCHEMA,
    AdversarialCheckSpec,
    BallotPayload,
    BridgePayload,
    ProposalPayload,
    RepairPatchPayload,
    coerce_adversarial_checks,
)
