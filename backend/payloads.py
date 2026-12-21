"""Validation of untrusted LLM JSON payloads with per-field fallback.

An LLM can return syntactically valid JSON whose fields have the wrong type (`steps` as a string,
`target_step_number` as "two", a score of NaN...). Each payload model below describes the fields the
orchestrator consumes; `coerce_payload` validates every field *independently* and substitutes the
matching fallback value for any field that is missing or invalid, so one bad field never discards
(or crashes on) the rest of the response.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

logger = logging.getLogger(__name__)

_MAX_TEXT = 20_000
_MAX_CODE = 40_000
_MAX_LIST = 40


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")


class StepPayload(_Payload):
    step_number: int = Field(ge=1, le=1000)
    statement: str = Field(max_length=_MAX_TEXT)
    latex: str = Field(default="", max_length=_MAX_TEXT)


class ProposalPayload(_Payload):
    title: str = Field(min_length=1, max_length=500)
    physical_regime: str = Field(max_length=_MAX_TEXT)
    assumptions: list[str] = Field(max_length=_MAX_LIST)
    core_ansatz_latex: str = Field(max_length=_MAX_TEXT)
    limiting_cases: list[str] = Field(max_length=_MAX_LIST)
    falsifiable_prediction: str = Field(max_length=_MAX_TEXT)
    sympy_code: str = Field(min_length=1, max_length=_MAX_CODE)
    cadabra_code: str = Field(max_length=_MAX_CODE)
    lean4_code: str = Field(max_length=_MAX_CODE)


class CritiquePayload(_Payload):
    target_step_number: int = Field(ge=1, le=1000)
    severity: Literal["FATAL", "MAJOR", "MINOR", "SYNTHESIS_IDEA"]
    objection: str = Field(min_length=1, max_length=_MAX_TEXT)
    suggested_fix_latex: str = Field(max_length=_MAX_TEXT)
    rebuttal: str = Field(max_length=_MAX_TEXT)
    resolved: bool


class RebuttalPayload(_Payload):
    rebuttal: str = Field(max_length=_MAX_TEXT)
    resolved: bool


class BallotPayload(_Payload):
    mathematical_consistency: float = Field(allow_inf_nan=False)
    limiting_case_recovery: float = Field(allow_inf_nan=False)
    empirical_compatibility: float = Field(allow_inf_nan=False)
    falsifiability: float = Field(allow_inf_nan=False)
    rationale: str = Field(max_length=_MAX_TEXT)


class RepairPatchPayload(_Payload):
    explanation: str = Field(min_length=1, max_length=_MAX_TEXT)
    new_ansatz_latex: str = Field(max_length=_MAX_TEXT)
    patched_sympy_code: str = Field(min_length=1, max_length=_MAX_CODE)
    patched_cadabra_code: str = Field(default="", max_length=_MAX_CODE)
    patched_lean4_code: str = Field(default="", max_length=_MAX_CODE)


class MCTSScorePayload(_Payload):
    score: float = Field(allow_inf_nan=False)
    rationale: str = Field(default="", max_length=_MAX_TEXT)


class AdversarialCheckSpec(_Payload):
    target_proposal_id: str = Field(min_length=1, max_length=64)
    rationale: str = Field(default="", max_length=_MAX_TEXT)
    sympy_code: str = Field(min_length=1, max_length=_MAX_CODE)


class AuditPayload(_Payload):
    fatal_flags: list[str] = Field(max_length=_MAX_LIST)
    summary: str = Field(min_length=1, max_length=_MAX_TEXT)
    suspicious_proposal_ids: list[str] = Field(default_factory=list, max_length=_MAX_LIST)


class BridgePayload(_Payload):
    bridge_idea: str = Field(min_length=1, max_length=_MAX_TEXT)
    suggested_ansatz_latex: str = Field(default="", max_length=_MAX_TEXT)


class SignoffPayload(_Payload):
    approved: bool
    caveats: list[str] = Field(max_length=_MAX_LIST)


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
            out[name] = fallback[name]
    return out


def coerce_steps(raw: Any, fallback_steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate a `steps` list entry by entry; drop invalid entries, fall back if none survive."""
    if not isinstance(raw, list):
        return list(fallback_steps)
    steps: list[dict[str, Any]] = []
    for idx, item in enumerate(raw[:_MAX_LIST]):
        if not isinstance(item, dict):
            continue
        candidate = {"step_number": idx + 1, **item}
        try:
            steps.append(StepPayload.model_validate(candidate).model_dump())
        except ValidationError:
            # A bad `step_number` alone should not drop the step: renumber and retry once.
            try:
                steps.append(StepPayload.model_validate({**item, "step_number": idx + 1}).model_dump())
            except ValidationError:
                continue
    return steps or list(fallback_steps)


def coerce_adversarial_checks(raw: Any) -> list[dict[str, str]]:
    """Validate optional referee-authored adversarial SymPy checks entry by entry."""
    if not isinstance(raw, list):
        return []
    checks: list[dict[str, str]] = []
    seen_targets: set[str] = set()
    for item in raw[:8]:
        if not isinstance(item, dict):
            continue
        try:
            validated = AdversarialCheckSpec.model_validate(item)
        except ValidationError:
            continue
        pid = validated.target_proposal_id.strip()
        code = validated.sympy_code.strip()
        if not pid or not code or pid in seen_targets:
            continue
        seen_targets.add(pid)
        checks.append(
            {
                "target_proposal_id": pid,
                "rationale": validated.rationale.strip(),
                "sympy_code": code,
            }
        )
    return checks


def coerce_ballots(
    raw: Any,
    default_by_target: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Map `target_proposal_id -> validated ballot`, defaulting each bad field for that target.

    Only targets present in `default_by_target` are accepted (a voter cannot score a proposal it was
    not asked about), and each target keeps its first ballot.
    """
    ballots: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, list):
        return ballots
    for entry in raw[: _MAX_LIST * 2]:
        if not isinstance(entry, dict):
            continue
        target = entry.get("target_proposal_id")
        if not isinstance(target, str) or target not in default_by_target or target in ballots:
            continue
        ballots[target] = coerce_payload(
            entry, BallotPayload, default_by_target[target], context=f"ballot:{target}"
        )
    return ballots
