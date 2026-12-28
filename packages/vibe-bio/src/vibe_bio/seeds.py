"""Idempotent default researcher and project seeding for the VIBE domain plugin."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .scenarios import EBNA1_BL_CHL_KEY, ECOLI_TYR_KEY, KRAS_G12C_KEY

VIBE_SEED_MARKER = "seed:vibe:v1"
VIBE_SEED_V2_MARKER = "seed:vibe:v2"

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

_V2_VIBE_PROJECTS: tuple[tuple[Any, ...], ...] = (
    (
        KRAS_G12C_KEY,
        "KRAS G12C GDP-State Covalent Trapping & Adaptive RTK-SHP2-SOS1 Reactivation",
        (
            "Model why switch-II pocket covalent KRAS G12C inhibitors (sotorasib/adagrasib) trap only the "
            "GDP-bound inactive state, quantify how adaptive RTK-SHP2-SOS1 feedback reactivates KRAS-MAPK "
            "signaling within 24-72 h by elevating nucleotide exchange (k_exch), and design the smallest "
            "decisive wet-lab experiment separating kinetic nucleotide-cycling escape from secondary "
            "switch-II pocket resistance (Y96D, R68S) or off-target cytotoxicity."
        ),
        (
            "Homo sapiens (NCBI_Tax:9606), epithelial lung/colorectal tumor cells (UBERON:0002048), "
            "plasma membrane inner leaflet; physiological 310.15 K, pH 7.2-7.4. "
            "Intrinsic GTPase hydrolysis rate k_hyd is preserved in KRAS G12C (~0.01-0.02 /min)."
        ),
        (
            "Canonical registries: KRAS4B (UniProt:P01116, HGNC:6407, mutation G12C, PDB:6OIM), "
            "SHP2/PTPN11 (UniProt:Q06124), SOS1 (UniProt:Q07889), EGFR (UniProt:P00533)."
        ),
        (
            "Must NOT claim sotorasib/adagrasib directly bind KRAS-GTP. "
            "Must include an isogenic KRAS G12D or KRAS-WT counter-screen, RBD-pulldown (KRAS-GTP) "
            "plus covalent mobility-shift Western blot, falsification criterion, and abort threshold."
        ),
        "mcts",
        1,
        0,
        "2026-01-01T00:00:01+00:00",
        "2026-01-01T00:00:01+00:00",
        "vibe",
    ),
    (
        ECOLI_TYR_KEY,
        "Allosteric Feedback Relief vs. Precursor Limitation in E. coli L-Tyrosine Biosynthesis",
        (
            "Explain quantitatively why 10x overexpression of wild-type DAHP synthase (AroG) and "
            "chorismate mutase/prephenate dehydrogenase (TyrA) plateaus at low L-tyrosine titers in "
            "Escherichia coli K-12, compare steady-state flux under cooperative Hill feedback inhibition "
            "versus feedback-resistant mutants (AroG:D146N, TyrA:M53I), and design the smallest decisive "
            "validation experiment separating allosteric product inhibition from PEP/E4P depletion or "
            "plasmid metabolic burden."
        ),
        (
            "Escherichia coli K-12 (NCBI_Tax:562), cytoplasmic shikimate pathway, M9 minimal glucose "
            "medium at 310.15 K, pH 7.0. Wild-type allosteric Ki ~ 10-50 uM with Hill n ~ 2-4."
        ),
        (
            "Canonical registries: AroG (UniProt:P0AB91, mutation D146N), TyrA (UniProt:P07023, "
            "mutation M53I), AroF (UniProt:P00888), NCBI_Tax:562."
        ),
        (
            "Must NOT assume raising Vmax alone overcomes high-Hill cooperative feedback once [P] >> Ki. "
            "Must include expression-matched WT vs. fbr controls, in vitro crude-lysate enzymatic assay "
            "with/without 1 mM exogenous L-tyrosine, intermediate profiling, falsification criterion, and abort threshold."
        ),
        "mcts",
        1,
        0,
        "2026-01-01T00:00:02+00:00",
        "2026-01-01T00:00:02+00:00",
        "vibe",
    ),
)


def seed_vibe_defaults(store: Any, roster: list[Any]) -> bool:
    """Idempotently seed default VIBE researchers and preset pilot projects (v1 + v2)."""
    now = datetime.now(UTC).isoformat()
    seeded_any = False
    with store.connection() as conn:
        cur = conn.cursor()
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
        insert_marker_sql = store.adapt_sql(
            """
            INSERT INTO vpi_schema_migrations (version, applied_at)
            VALUES (?, ?)
            ON CONFLICT (version) DO NOTHING
            """
        )

        cur.execute(
            store.adapt_sql("SELECT version FROM vpi_schema_migrations WHERE version = ?"),
            (VIBE_SEED_MARKER,),
        )
        if cur.fetchone() is None:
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
            for proj in _DEFAULT_VIBE_PROJECTS:
                cur.execute(insert_project_sql, proj)
            cur.execute(insert_marker_sql, (VIBE_SEED_MARKER, now))
            seeded_any = True

        cur.execute(
            store.adapt_sql("SELECT version FROM vpi_schema_migrations WHERE version = ?"),
            (VIBE_SEED_V2_MARKER,),
        )
        if cur.fetchone() is None:
            for proj in _V2_VIBE_PROJECTS:
                cur.execute(insert_project_sql, proj)
            cur.execute(insert_marker_sql, (VIBE_SEED_V2_MARKER, now))
            seeded_any = True

    return seeded_any
