"""Validation of untrusted LLM JSON payloads with per-field fallback.

An LLM can return syntactically valid JSON whose fields have the wrong type (`steps` as a string,
`target_step_number` as "two", a score of NaN...). Each payload model below describes the fields the
orchestrator consumes; `coerce_payload` validates every field *independently* and substitutes the
matching fallback value for any field that is missing or invalid, so one bad field never discards
(or crashes on) the rest of the response.
"""

from __future__ import annotations

import copy
import logging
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


class ProposalPayload(_Payload):
    title: _NonEmptyTitle
    physical_regime: str = Field(max_length=_MAX_TEXT)
    assumptions: list[_ShortItem] = Field(max_length=_MAX_LIST)
    core_ansatz_latex: str = Field(max_length=_MAX_TEXT)
    limiting_cases: list[_ShortItem] = Field(max_length=_MAX_LIST)
    falsifiable_prediction: str = Field(max_length=_MAX_TEXT)
    sympy_code: _NonEmptyCode
    cadabra_code: str = Field(max_length=_MAX_CODE)
    lean4_code: str = Field(max_length=_MAX_CODE)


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


class BallotPayload(_Payload):
    mathematical_consistency: float = Field(allow_inf_nan=False)
    limiting_case_recovery: float = Field(allow_inf_nan=False)
    empirical_compatibility: float = Field(allow_inf_nan=False)
    falsifiability: float = Field(allow_inf_nan=False)
    rationale: str = Field(max_length=_MAX_TEXT)


class RepairPatchPayload(_Payload):
    explanation: _NonEmptyText
    new_ansatz_latex: str = Field(max_length=_MAX_TEXT)
    patched_sympy_code: _NonEmptyCode
    patched_cadabra_code: str = Field(default="", max_length=_MAX_CODE)
    patched_lean4_code: str = Field(default="", max_length=_MAX_CODE)


class MCTSScorePayload(_Payload):
    score: float = Field(allow_inf_nan=False)
    rationale: str = Field(default="", max_length=_MAX_TEXT)


class AdversarialCheckSpec(_Payload):
    target_proposal_id: _NonEmptyId
    rationale: str = Field(default="", max_length=_MAX_TEXT)
    sympy_code: _NonEmptyCode


class ScriptAssessmentSpec(_Payload):
    target_proposal_id: _NonEmptyId
    tests_claim: bool
    rationale: str = Field(default="", max_length=_MAX_TEXT)


class AuditPayload(_Payload):
    fatal_flags: list[_ShortItem] = Field(max_length=_MAX_LIST)
    summary: _NonEmptyText
    suspicious_proposal_ids: list[_ShortItem] = Field(default_factory=list, max_length=_MAX_LIST)


class BridgePayload(_Payload):
    bridge_idea: _NonEmptyText
    suggested_ansatz_latex: str = Field(default="", max_length=_MAX_TEXT)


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


# ---------------------------------------------------------------------------
# Native Structured Output JSON Schemas (Anthropic, OpenAI, Gemini, Ollama)
# ---------------------------------------------------------------------------

_STEP_OBJECT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "step_number": {"type": "integer"},
        "statement": {"type": "string"},
        "latex": {"type": "string"},
    },
    "required": ["step_number", "statement", "latex"],
    "additionalProperties": False,
}

_PROPOSAL_PROPERTIES: dict[str, Any] = {
    "title": {"type": "string"},
    "physical_regime": {"type": "string"},
    "assumptions": {"type": "array", "items": {"type": "string"}},
    "core_ansatz_latex": {"type": "string"},
    "steps": {"type": "array", "items": _STEP_OBJECT_SCHEMA},
    "limiting_cases": {"type": "array", "items": {"type": "string"}},
    "falsifiable_prediction": {"type": "string"},
    "sympy_code": {"type": "string"},
    "cadabra_code": {"type": "string"},
    "lean4_code": {"type": "string"},
}

_PROPOSAL_REQUIRED: list[str] = list(_PROPOSAL_PROPERTIES.keys())

PROPOSAL_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": dict(_PROPOSAL_PROPERTIES),
    "required": list(_PROPOSAL_REQUIRED),
    "additionalProperties": False,
}

PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["proposal", "compute"]},
        "note": {"type": "string"},
        "code": {"type": "string"},
        **_PROPOSAL_PROPERTIES,
    },
    "required": ["action", "note", "code", *_PROPOSAL_REQUIRED],
    "additionalProperties": False,
}

REPAIR_PATCH_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string"},
        "new_ansatz_latex": {"type": "string"},
        "patched_sympy_code": {"type": "string"},
        "patched_cadabra_code": {"type": "string"},
        "patched_lean4_code": {"type": "string"},
    },
    "required": [
        "explanation",
        "new_ansatz_latex",
        "patched_sympy_code",
        "patched_cadabra_code",
        "patched_lean4_code",
    ],
    "additionalProperties": False,
}

PHASE2_AUDIT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "fatal_flags": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "suspicious_proposal_ids": {"type": "array", "items": {"type": "string"}},
        "script_assessments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "target_proposal_id": {"type": "string"},
                    "tests_claim": {"type": "boolean"},
                    "rationale": {"type": "string"},
                },
                "required": ["target_proposal_id", "tests_claim", "rationale"],
                "additionalProperties": False,
            },
        },
        "adversarial_checks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "target_proposal_id": {"type": "string"},
                    "rationale": {"type": "string"},
                    "sympy_code": {"type": "string"},
                },
                "required": ["target_proposal_id", "rationale", "sympy_code"],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "fatal_flags",
        "summary",
        "suspicious_proposal_ids",
        "script_assessments",
        "adversarial_checks",
    ],
    "additionalProperties": False,
}

CRITIQUE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "target_step_number": {"type": "integer"},
        "severity": {"type": "string", "enum": ["FATAL", "MAJOR", "MINOR", "SYNTHESIS_IDEA"]},
        "objection": {"type": "string"},
        "suggested_fix_latex": {"type": "string"},
        "rebuttal": {"type": "string"},
        "resolved": {"type": "boolean"},
    },
    "required": [
        "target_step_number",
        "severity",
        "objection",
        "suggested_fix_latex",
        "rebuttal",
        "resolved",
    ],
    "additionalProperties": False,
}

REBUTTAL_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "rebuttal": {"type": "string"},
        "resolved": {"type": "boolean"},
    },
    "required": ["rebuttal", "resolved"],
    "additionalProperties": False,
}

BALLOTS_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ballots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "target_proposal_id": {"type": "string"},
                    "mathematical_consistency": {"type": "number"},
                    "limiting_case_recovery": {"type": "number"},
                    "empirical_compatibility": {"type": "number"},
                    "falsifiability": {"type": "number"},
                    "rationale": {"type": "string"},
                },
                "required": [
                    "target_proposal_id",
                    "mathematical_consistency",
                    "limiting_case_recovery",
                    "empirical_compatibility",
                    "falsifiability",
                    "rationale",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["ballots"],
    "additionalProperties": False,
}

MCTS_SCORE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "number"},
        "rationale": {"type": "string"},
    },
    "required": ["score", "rationale"],
    "additionalProperties": False,
}

BRIDGE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "bridge_idea": {"type": "string"},
        "suggested_ansatz_latex": {"type": "string"},
    },
    "required": ["bridge_idea", "suggested_ansatz_latex"],
    "additionalProperties": False,
}

COMP_SIGNOFF_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verified": {"type": "boolean"},
        "summary": {"type": "string"},
    },
    "required": ["verified", "summary"],
    "additionalProperties": False,
}

STE100_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ste100_markdown": {"type": "string"},
    },
    "required": ["ste100_markdown"],
    "additionalProperties": False,
}

TECHNICAL_PAPER_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "technical_paper_markdown": {"type": "string"},
    },
    "required": ["title", "technical_paper_markdown"],
    "additionalProperties": False,
}

REFEREE_SIGNOFF_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "approved": {"type": "boolean"},
        "caveats": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["approved", "caveats"],
    "additionalProperties": False,
}

LEMMA_PROOF_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "latex": {"type": "string"},
        "sympy_code": {"type": "string"},
        "explanation": {"type": "string"},
    },
    "required": ["latex", "sympy_code", "explanation"],
    "additionalProperties": False,
}

LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["proposal", "compute"]},
        "note": {"type": "string"},
        "code": {"type": "string"},
        "latex": {"type": "string"},
        "sympy_code": {"type": "string"},
        "explanation": {"type": "string"},
    },
    "required": ["action", "note", "code", "latex", "sympy_code", "explanation"],
    "additionalProperties": False,
}

CONSTRAINT_SPEC_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "conventions": {"type": "object", "additionalProperties": {"type": "string"}},
        "target_quantity": {"type": "string"},
        "expected_symbols": {"type": "array", "items": {"type": "string"}},
        "symbol_assumptions": {"type": "object", "additionalProperties": {"type": "string"}},
        "checks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": [
                            "dimensional",
                            "symmetry",
                            "limit",
                            "positivity_causality",
                            "empirical_bound",
                        ],
                    },
                    "description": {"type": "string"},
                    "sympy_code": {"type": "string"},
                    "required": {"type": "boolean"},
                },
                "required": ["name", "category", "description", "sympy_code", "required"],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "title",
        "conventions",
        "target_quantity",
        "expected_symbols",
        "symbol_assumptions",
        "checks",
    ],
    "additionalProperties": False,
}

LEMMA_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "conventions": {
            "type": "object",
            "properties": {
                "metric_signature": {"type": "string"},
                "units": {"type": "string"},
                "conventions": {"type": "object", "additionalProperties": {"type": "string"}},
                "symbol_definitions": {"type": "object", "additionalProperties": {"type": "string"}},
            },
            "required": ["metric_signature", "units", "conventions", "symbol_definitions"],
            "additionalProperties": False,
        },
        "lemmas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "lemma_id": {"type": "string"},
                    "title": {"type": "string"},
                    "statement": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "exported_expr_name": {"type": "string"},
                },
                "required": ["lemma_id", "title", "statement", "depends_on", "exported_expr_name"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["conventions", "lemmas"],
    "additionalProperties": False,
}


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
