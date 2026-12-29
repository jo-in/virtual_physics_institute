"""Domain-specific structured output block fields and JSON schemas for VIBE."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentic_science_core.payloads import (
    CONSTRAINT_SPEC_JSON_SCHEMA,
    LEMMA_PLAN_JSON_SCHEMA,
    LEMMA_PROOF_JSON_SCHEMA,
    LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA,
    PROPOSAL_JSON_SCHEMA,
    REPAIR_PATCH_JSON_SCHEMA,
)

_CANONICAL_ENTITY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "entity_type": {
            "type": "string",
            "enum": ["protein", "gene", "small_molecule", "virus_strain", "cell_type", "pathway"],
        },
        "symbol_or_name": {"type": "string"},
        "registry": {
            "type": "string",
            "enum": [
                "UniProt",
                "HGNC",
                "Ensembl",
                "PubChem",
                "ChEMBL",
                "PDB",
                "AlphaFold",
                "NCBI_Tax",
                "Uberon",
                "CL",
                "Reactome",
            ],
        },
        "accession": {"type": "string"},
        "mutations": {"type": "array", "items": {"type": "string"}},
        "smiles": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["entity_type", "symbol_or_name", "registry", "accession"],
    "additionalProperties": False,
}

_VALIDATION_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "assay_type": {"type": "string"},
        "model_system": {"type": "string"},
        "perturbation": {"type": "string"},
        "positive_control": {"type": "string"},
        "negative_control": {"type": "string"},
        "dominant_confounder": {"type": "string"},
        "disambiguating_control": {"type": "string"},
        "quantitative_readout": {"type": "string"},
        "falsification_criterion": {"type": "string"},
        "abort_threshold": {"type": "string"},
        "target_step_id": {"type": "string"},
        "replicates_and_power": {"type": "string"},
        "power_analysis_code": {"type": "string"},
        "planned_sample_size": {"type": ["integer", "null"], "minimum": 1},
        "target_effect_size": {"type": ["number", "null"], "exclusiveMinimum": 0},
        "estimated_cost_time_note": {"type": "string"},
    },
    "required": [
        "assay_type",
        "model_system",
        "perturbation",
        "positive_control",
        "negative_control",
        "dominant_confounder",
        "disambiguating_control",
        "quantitative_readout",
        "falsification_criterion",
        "abort_threshold",
    ],
    "additionalProperties": False,
}

_VIBE_PROPOSAL_PROPERTIES: dict[str, Any] = {
    **PROPOSAL_JSON_SCHEMA["properties"],
    "canonical_entities": {"type": "array", "items": _CANONICAL_ENTITY_SCHEMA},
    "citations": {"type": "array", "items": {"type": "string"}},
    "validation_plan": _VALIDATION_PLAN_SCHEMA,
}

_VIBE_PROPOSAL_REQUIRED: list[str] = [
    *PROPOSAL_JSON_SCHEMA["required"],
    "canonical_entities",
    "citations",
    "validation_plan",
]

VIBE_PROPOSAL_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": dict(_VIBE_PROPOSAL_PROPERTIES),
    "required": list(_VIBE_PROPOSAL_REQUIRED),
    "additionalProperties": False,
}

VIBE_PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["proposal", "compute"]},
        "note": {"type": "string"},
        "code": {"type": "string"},
        **_VIBE_PROPOSAL_PROPERTIES,
    },
    "required": ["action", "note", "code", *_VIBE_PROPOSAL_REQUIRED],
    "additionalProperties": False,
}

VIBE_BLOCK_FIELDS: Mapping[str, tuple[str, ...]] = {
    "proposal": ("core_ansatz_latex", "sympy_code"),
    "repair": ("new_ansatz_latex", "patched_sympy_code"),
    "technical_paper": ("technical_paper_markdown",),
    "ste100": ("ste100_markdown",),
    "critique": ("suggested_fix_latex",),
    "bridge": ("suggested_ansatz_latex",),
    "lemma_proof": ("latex", "sympy_code"),
}

VIBE_LEMMA_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "conventions": LEMMA_PLAN_JSON_SCHEMA["properties"]["conventions"],
        "lemmas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    **LEMMA_PLAN_JSON_SCHEMA["properties"]["lemmas"]["items"]["properties"],
                    "stage": {
                        "type": "string",
                        "enum": [
                            "molecular_event",
                            "cellular_pathway",
                            "physiological_phenotype",
                            "assay_readout",
                        ],
                    },
                    "evidence_grade": {
                        "type": "string",
                        "enum": ["ESTABLISHED", "INFERRED", "HYPOTHESIZED"],
                    },
                    "edge_evidence_grades": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "string",
                            "enum": ["ESTABLISHED", "INFERRED", "HYPOTHESIZED"],
                        },
                    },
                },
                "required": list(LEMMA_PLAN_JSON_SCHEMA["properties"]["lemmas"]["items"]["required"]),
                "additionalProperties": False,
            },
        },
    },
    "required": list(LEMMA_PLAN_JSON_SCHEMA["required"]),
    "additionalProperties": False,
}

VIBE_JSON_SCHEMAS: Mapping[str, dict[str, Any]] = {
    "proposal": VIBE_PROPOSAL_JSON_SCHEMA,
    "proposal_with_scratchpad": VIBE_PROPOSAL_WITH_SCRATCHPAD_JSON_SCHEMA,
    "repair_patch": REPAIR_PATCH_JSON_SCHEMA,
    "constraint_spec": CONSTRAINT_SPEC_JSON_SCHEMA,
    "lemma_plan": VIBE_LEMMA_PLAN_JSON_SCHEMA,
    "lemma_proof": LEMMA_PROOF_JSON_SCHEMA,
    "lemma_proof_with_scratchpad": LEMMA_PROOF_WITH_SCRATCHPAD_JSON_SCHEMA,
}
