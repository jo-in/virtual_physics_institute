"""Idempotent default researcher and project seeding for the VIBE domain plugin."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .scenarios import EBNA1_BL_CHL_KEY

VIBE_SEED_MARKER = "seed:vibe:v1"

_DEFAULT_VIBE_PROJECTS: tuple[tuple[Any, ...], ...] = (
    (
        EBNA1_BL_CHL_KEY,
        "EBNA1 in Burkitt Lymphoma (Latency I) vs. Classical Hodgkin Lymphoma (Latency II)",
        (
            "Compare the mechanistic role, viral latency constraints, and selective targetability of "
            "EBNA1 in classic Burkitt lymphoma (Latency I) versus classical Hodgkin lymphoma (Latency II). "
            "Explicitly separate established facts from contested or unmeasured parameters, identify dominant "
            "confounders (MYC dosage in BL, LMP1/LMP2A co-expression and Reed-Sternberg cell dilution in cHL, "
            "Wp-restricted BL variants, and cross-strain EBNA1 residue numbering), and design the smallest "
            "decisive validation experiment with an EBV-negative counter-screen."
        ),
        (
            "Homo sapiens (NCBI_Tax:9606), lymph node B cells (UBERON:0000029, CL:0000236), nuclear compartment; "
            "EBV strain B95-8 reference (NCBI_Tax:10376, UniProt:P03211). "
            "Classic BL expresses Latency I (EBNA1 only; Wp-restricted variant expresses EBNA3A/B/C/LP + BHRF1); "
            "cHL expresses Latency II (EBNA1 + LMP1 + LMP2A/B)."
        ),
        (
            "Canonical registries: EBNA1 (UniProt:P03211), MYC (HGNC:7553), USP7 (UniProt:Q93009), "
            "TP53 (UniProt:P04637). Declare EBV strain explicitly whenever citing residue coordinates "
            "due to variable Gly-Ala repeat length."
        ),
        (
            "Must NOT assign Latency III proteins (EBNA2/LMP1) to classic BL. "
            "Must account for LMP1/LMP2A co-expression and HRS-cell (~1%) TME dilution in bulk cHL RNA-seq. "
            "Experimental validation plan must include a matched EBV-negative lymphoma counter-screen, "
            "MYC dosage check, latency-program typing, falsification criterion, and abort threshold."
        ),
        "mcts",
        1,
        0,
        "2026-01-01T00:00:00+00:00",
        "2026-01-01T00:00:00+00:00",
        "vibe",
    ),
)


def seed_vibe_defaults(store: Any, roster: list[Any]) -> bool:
    """Idempotently seed default VIBE researchers and the EBNA1 BL vs. cHL pilot project."""
    now = datetime.now(UTC).isoformat()
    with store.connection() as conn:
        cur = conn.cursor()
        cur.execute(
            store.adapt_sql("SELECT version FROM vpi_schema_migrations WHERE version = ?"),
            (VIBE_SEED_MARKER,),
        )
        if cur.fetchone() is not None:
            return False

        insert_researcher_sql = store.adapt_sql(
            """
            INSERT INTO vpi_researchers (
                agent_id, name, role_title, specialty, home_zone,
                is_scholar, avatar_color, initials, is_default, is_active,
                created_at, updated_at, role
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (agent_id) DO NOTHING
            """
        )
        for profile in roster:
            cur.execute(
                insert_researcher_sql,
                (
                    profile.agent_id,
                    profile.name,
                    profile.role_title,
                    profile.specialty,
                    profile.home_zone,
                    1 if profile.is_scholar else 0,
                    profile.avatar_color,
                    profile.initials,
                    1,
                    1,
                    now,
                    now,
                    str(profile.role),
                ),
            )

        insert_project_sql = store.adapt_sql(
            """
            INSERT INTO vpi_projects (
                project_id, title, core_question, boundary_conditions, symmetries, known_constraints,
                search_mode, is_default, requires_live_llm, created_at, updated_at, domain_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (project_id) DO NOTHING
            """
        )
        for proj in _DEFAULT_VIBE_PROJECTS:
            cur.execute(insert_project_sql, proj)

        cur.execute(
            store.adapt_sql(
                """
                INSERT INTO vpi_schema_migrations (version, applied_at)
                VALUES (?, ?)
                ON CONFLICT (version) DO NOTHING
                """
            ),
            (VIBE_SEED_MARKER, now),
        )
    return True
