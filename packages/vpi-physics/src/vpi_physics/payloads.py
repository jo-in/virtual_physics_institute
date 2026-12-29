"""Physics-specific delimited block field maps, JSON schemas, and payload coercers."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

_MAX_TEXT = 20_000
_MAX_CODE = 40_000
_MAX_LIST = 40
_MAX_LIST_ITEM = 2_000

_ShortItem = Annotated[str, Field(max_length=_MAX_LIST_ITEM)]
_NonEmptyTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
_NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=_MAX_TEXT)]
_NonEmptyCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=_MAX_CODE)]
_NonEmptyId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class _PhysicsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------------------
# Physics Delimited-Block Field Maps (Hybrid JSON + <<<BLOCK:...>>> responses)
# ---------------------------------------------------------------------------

PROPOSAL_BLOCK_FIELDS: tuple[str, ...] = (
    "core_ansatz_latex",
    "sympy_code",
    "cadabra_code",
    "lean4_code",
)
REPAIR_BLOCK_FIELDS: tuple[str, ...] = (
    "new_ansatz_latex",
    "patched_sympy_code",
    "patched_cadabra_code",
    "patched_lean4_code",
)
TECHNICAL_PAPER_BLOCK_FIELDS: tuple[str, ...] = ("technical_paper_markdown",)
STE100_BLOCK_FIELDS: tuple[str, ...] = ("ste100_markdown",)
CRITIQUE_BLOCK_FIELDS: tuple[str, ...] = ("suggested_fix_latex",)
BRIDGE_BLOCK_FIELDS: tuple[str, ...] = ("suggested_ansatz_latex",)
LEMMA_PROOF_BLOCK_FIELDS: tuple[str, ...] = ("latex", "proof_latex", "sympy_code", "code")

PHYSICS_BLOCK_FIELDS: dict[str, tuple[str, ...]] = {
    "proposal": PROPOSAL_BLOCK_FIELDS,
    "repair": REPAIR_BLOCK_FIELDS,
    "technical_paper": TECHNICAL_PAPER_BLOCK_FIELDS,
    "ste100": STE100_BLOCK_FIELDS,
    "critique": CRITIQUE_BLOCK_FIELDS,
    "bridge": BRIDGE_BLOCK_FIELDS,
    "lemma_proof": LEMMA_PROOF_BLOCK_FIELDS,
}


# ---------------------------------------------------------------------------
# Physics-Specific Payload Models & Coercers
# ---------------------------------------------------------------------------


class ProposalPayload(_PhysicsPayload):
    title: _NonEmptyTitle
    physical_regime: str = Field(max_length=_MAX_TEXT)
    assumptions: list[_ShortItem] = Field(max_length=_MAX_LIST)
    core_ansatz_latex: str = Field(max_length=_MAX_TEXT)
    limiting_cases: list[_ShortItem] = Field(max_length=_MAX_LIST)
    falsifiable_prediction: str = Field(max_length=_MAX_TEXT)
    sympy_code: _NonEmptyCode
    cadabra_code: str = Field(max_length=_MAX_CODE)
    lean4_code: str = Field(max_length=_MAX_CODE)


class BallotPayload(_PhysicsPayload):
    mathematical_consistency: float = Field(allow_inf_nan=False)
    limiting_case_recovery: float = Field(allow_inf_nan=False)
    empirical_compatibility: float = Field(allow_inf_nan=False)
    falsifiability: float = Field(allow_inf_nan=False)
    rationale: str = Field(max_length=_MAX_TEXT)


class RepairPatchPayload(_PhysicsPayload):
    explanation: _NonEmptyText
    new_ansatz_latex: str = Field(max_length=_MAX_TEXT)
    patched_sympy_code: _NonEmptyCode
    patched_cadabra_code: str = Field(default="", max_length=_MAX_CODE)
    patched_lean4_code: str = Field(default="", max_length=_MAX_CODE)


class AdversarialCheckSpec(_PhysicsPayload):
    target_proposal_id: _NonEmptyId
    rationale: str = Field(default="", max_length=_MAX_TEXT)
    sympy_code: _NonEmptyCode


class BridgePayload(_PhysicsPayload):
    bridge_idea: _NonEmptyText
    suggested_ansatz_latex: str = Field(default="", max_length=_MAX_TEXT)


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


# ---------------------------------------------------------------------------
# Native Structured Output JSON Schemas (Physics)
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
        "mismatches": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["approved", "caveats", "mismatches"],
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

PHYSICS_JSON_SCHEMAS: dict[str, dict[str, Any]] = {
    "proposal": PROPOSAL_JSON_SCHEMA,
    "proposal_with_scratchpad": PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA,
    "repair_patch": REPAIR_PATCH_JSON_SCHEMA,
    "phase2_audit": PHASE2_AUDIT_JSON_SCHEMA,
    "critique": CRITIQUE_JSON_SCHEMA,
    "rebuttal": REBUTTAL_JSON_SCHEMA,
    "ballots": BALLOTS_JSON_SCHEMA,
    "mcts_score": MCTS_SCORE_JSON_SCHEMA,
    "bridge": BRIDGE_JSON_SCHEMA,
    "comp_signoff": COMP_SIGNOFF_JSON_SCHEMA,
    "ste100": STE100_JSON_SCHEMA,
    "technical_paper": TECHNICAL_PAPER_JSON_SCHEMA,
    "referee_signoff": REFEREE_SIGNOFF_JSON_SCHEMA,
    "lemma_proof": LEMMA_PROOF_JSON_SCHEMA,
    "lemma_proof_with_scratchpad": LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA,
    "constraint_spec": CONSTRAINT_SPEC_JSON_SCHEMA,
    "lemma_plan": LEMMA_PLAN_JSON_SCHEMA,
}
