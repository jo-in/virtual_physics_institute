"""Idempotent default researcher and project seeding for the Physics domain plugin."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

PHYSICS_SEED_MARKER = "seed:physics:v1"
PHYSICS_SEED_V2_MARKER = "seed:physics:v2"

_LEGACY_TO_ROLE_ROSTER_RENAMES: tuple[tuple[str, str, str, str], ...] = (
    ("theorist", "Dr. Emmy Noether", "Theory Chair", "TC"),
    ("computational", "Dr. Lev Landau", "Compute Lead", "CL"),
    ("phenomenologist", "Dr. Vera Rubin", "Observational Lead", "OL"),
    ("referee", "Dr. Wolfgang Pauli", "Chief Referee", "CR"),
    ("scholar_1", "Maya Lin", "Geometry Fellow", "GF"),
    ("scholar_2", "Leo Alvarez", "Emergence Fellow", "EF"),
)

_DEFAULT_RESEARCHERS: tuple[tuple[Any, ...], ...] = (
    (
        "theorist",
        "Theory Chair",
        "Formal Theorist",
        "Symmetries, gauge/Lorentz invariance, unitarity, anomaly cancellation, asymptotic limits",
        "chalkboard",
        0,
        "#60a5fa",
        "TC",
        1,
        1,
        "formal_theorist",
    ),
    (
        "computational",
        "Compute Lead",
        "Computational & Lattice Specialist",
        "SymPy symbolic proofs, natural-unit dimensional checks, non-perturbative & lattice scaling",
        "compute_lab",
        0,
        "#34d399",
        "CL",
        1,
        1,
        "computational",
    ),
    (
        "phenomenologist",
        "Observational Lead",
        "Phenomenologist & Observationalist",
        "arXiv literature grounding, PDG/collider/cosmological bounds, falsifiable observables",
        "library",
        0,
        "#f59e0b",
        "OL",
        1,
        1,
        "phenomenologist",
    ),
    (
        "referee",
        "Chief Referee",
        "Adversarial Referee",
        "Counterexamples, hidden assumptions, sign/prefactor errors, and no-go theorems",
        "podium",
        0,
        "#f87171",
        "CR",
        1,
        1,
        "referee",
    ),
    (
        "scholar_1",
        "Geometry Fellow",
        "PhD Scholar (Quantum Info & Geometry)",
        "Cross-stage wildcard: holographic/entanglement dualities, geometric shortcuts, lateral ansätze",
        "scholars_commons",
        1,
        "#c084fc",
        "GF",
        1,
        1,
        "scholar",
    ),
    (
        "scholar_2",
        "Emergence Fellow",
        "PhD Scholar (Emergent & Non-Perturbative)",
        "Cross-stage wildcard: effective toy models, SymPy rescue patches, bridging deadlocked derivations",
        "scholars_commons",
        1,
        "#2dd4bf",
        "EF",
        1,
        1,
        "repair_scholar",
    ),
)

_DEFAULT_PROJECTS: tuple[tuple[Any, ...], ...] = (
    (
        "qcd_k_string",
        "Large-Nc QCD Confining k-String Tension & Subleading 1/Nc Structure",
        (
            "Derive and verify a self-consistent effective scaling law for confining k-string tensions "
            "sigma_k / sigma_1 and finite-length static potential V_k(R) in 3+1D SU(N_c) pure Yang-Mills "
            "theory across intermediate and asymptotic separations, reconciling Casimir scaling, "
            "Douglas-Shenker sine scaling, N-ality center symmetry, and 1/N_c expansions."
        ),
        (
            "Pure Yang-Mills in 3+1 dimensions with gauge group SU(N_c). Intermediate and asymptotic "
            "quark separations R. The limit N_c to infinity with fixed k, and finite N_c corrections at order 1/N_c."
        ),
        (
            "Z(N_c) center symmetry and N-ality classification of k-strings. Charge conjugation symmetry "
            "k to N_c - k. Lorentz invariance of the confining flux tube."
        ),
        (
            "The tension ratio sigma_k / sigma_1 must respect k to N_c - k symmetry. It must interpolate "
            "between Casimir scaling and sine scaling regimes. The static potential V_k(R) must reproduce "
            "the Luscher term at large R. Lattice data for N_c = 3 to 8 must be reproduced."
        ),
        "mcts",
        1,
        0,
        "2026-01-01T00:00:00+00:00",
        "2026-01-01T00:00:00+00:00",
        "physics",
    ),
    (
        "black_hole_page_curve",
        "Evaporating Black Hole Page Curve & Quantum Extremal Island Transition",
        (
            "Formulate and verify the generalized entropy extremization condition for an evaporating "
            "Schwarzschild black hole in natural/Planck units, demonstrating how quantum extremal island "
            "saddles restore unitary Page-curve turnover and vanish at complete evaporation."
        ),
        (
            "Evaporating Schwarzschild black hole in natural (Planck) units. Late-time regime after the "
            "Page time. Island saddles vanish when the black hole has completely evaporated."
        ),
        (
            "Spherical symmetry of the Schwarzschild geometry. Time-translation symmetry of the "
            "quasi-static evaporation approximation. Unitarity of the total radiation plus black hole state."
        ),
        (
            "The fine-grained radiation entropy must follow the Page curve and never exceed the "
            "coarse-grained Bekenstein-Hawking entropy. The generalized entropy must be extremal at the "
            "island boundary. The total entropy must return to zero at complete evaporation."
        ),
        "mcts",
        1,
        0,
        "2026-01-01T00:00:01+00:00",
        "2026-01-01T00:00:01+00:00",
        "physics",
    ),
    (
        "qcd_vacuum_dark_energy",
        "Dynamical Dark Energy from Non-Perturbative QCD Vacuum Topology",
        (
            "Derive and verify a self-consistent dynamical dark energy equation of state w_eff(z) and "
            "vacuum energy density rho_DE(H) arising from the non-perturbative topological response of "
            "the 3+1D QCD gluon vacuum in an expanding FLRW universe, reconciling the observed scale "
            "rho_DE ~ H Lambda_QCD^3, DESI-preferred phantom-divide crossing w(z) = -1, and freedom from "
            "propagating ghost instabilities."
        ),
        (
            "Spatially flat 3+1D FLRW expanding spacetime with Hubble rate H(t) and redshift z, in "
            "natural units hbar = c = 1. Flat Minkowski limit H -> 0 where renormalized topological vacuum "
            "energy vanishes. Late-time asymptotic de Sitter limit H -> H_inf > 0 where w_eff -> -1. "
            "Early radiation/matter eras where rho_DE << rho_m."
        ),
        (
            "3+1D FLRW spatial homogeneity and isotropy. SU(3)_c gauge invariance and covariant "
            "conservation of the total stress-energy tensor nabla_mu T^{mu nu} = 0. 2*pi periodicity of "
            "the QCD theta-vacuum and topological charge quantization across winding sectors."
        ),
        (
            "In natural units, [rho_DE] = E^4 must match [H Lambda_QCD^3] = E * E^3 = E^4, reproducing "
            "rho_DE ~ (2.3 meV)^4 for Lambda_QCD ~ 100 MeV and H_0 ~ 1.5e-33 eV without 10^120 fine-tuning. "
            "Effective equation of state w_eff(z) = -1 - (1/3)(d ln rho_DE / d ln a) must allow phantom "
            "crossing (w < -1 to w > -1) near z ~ 0.67 with no propagating ghost instability and satisfy "
            "DESI/CMB/SNe bounds."
        ),
        "mcts",
        1,
        0,
        "2026-01-01T00:00:03+00:00",
        "2026-01-01T00:00:03+00:00",
        "physics",
    ),
    (
        "qcd_beta_2loop_caswell",
        "2-Loop SU(N_c) Yang-Mills Beta-Function (Tier 2 Live Benchmark)",
        (
            "Derive the exact 2-loop beta-function coefficient beta_1(N_c, N_f) in the "
            "renormalization-group equation mu * dg/dmu = -(beta_0 / (4 pi)^2) g^3 - (beta_1 / (4 pi)^4) g^5 "
            "for an SU(N_c) Yang-Mills gauge theory coupled to N_f Dirac fermions in the fundamental "
            "representation, and analyze both the pure SU(3) (N_f = 0) and Banks-Zaks infrared fixed-point "
            "(N_c = 3, N_f = 16) regimes."
        ),
        (
            "Perturbative 3+1D SU(N_c) Yang-Mills theory coupled to N_f fundamental Dirac flavors at weak "
            "coupling g << 1. Check the pure Yang-Mills limit (N_f -> 0), the large-N_c / Veneziano scaling, "
            "and the Banks-Zaks window near loss of asymptotic freedom."
        ),
        (
            "Local SU(N_c) gauge invariance with quadratic Casimirs C_A = N_c, C_F = (N_c^2 - 1)/(2 N_c), "
            "and fundamental Dynkin index T_F = 1/2. Mass-independent renormalization-scheme invariance "
            "of beta_0 and beta_1."
        ),
        (
            "Express beta_1(N_c, N_f) symbolically in terms of N_c and N_f (and group Casimirs C_A, C_F, "
            "T_F). Verify asymptotic freedom (beta_0 > 0) and the sign change of beta_1 that enables a "
            "perturbative Banks-Zaks infrared fixed point."
        ),
        "mcts",
        0,
        1,
        "2026-01-01T00:00:04+00:00",
        "2026-01-01T00:00:04+00:00",
        "physics",
    ),
    (
        "holographic_rt_interval_cft2",
        "Finite-Temperature 2D CFT Entanglement Entropy (Tier 2 Live Benchmark)",
        (
            "Derive the exact entanglement entropy S(ell, beta, c, eps) of a single spatial interval of "
            "length ell in a 1+1D conformal field theory of central charge c at inverse temperature beta "
            "with UV cutoff eps, using either the holographic Ryu-Takayanagi geodesic length in a planar "
            "BTZ black brane or the Calabrese-Cardy conformal map."
        ),
        (
            "1+1D CFT on an infinite spatial line at thermal equilibrium (Euclidean cylinder of "
            "circumference beta = 1/T) with UV cutoff eps << ell, beta. Verify both the zero-temperature "
            "vacuum limit (beta -> infinity) and the high-temperature extensive limit (ell >> beta)."
        ),
        (
            "2D conformal invariance (Virasoro algebra with central charge c), spatial translation "
            "invariance, thermal periodicity tau ~ tau + beta, and the AdS_3/CFT_2 Brown-Henneaux "
            "relation c = 3 L_AdS / (2 G_N)."
        ),
        (
            "Must recover logarithmic vacuum entanglement scaling as beta -> infinity, cross over to an "
            "extensive thermal entropy density proportional to c / beta as ell -> infinity, and remain "
            "positive and UV-regulated for ell >> eps."
        ),
        "mcts",
        0,
        1,
        "2026-01-01T00:00:05+00:00",
        "2026-01-01T00:00:05+00:00",
        "physics",
    ),
)


def seed_physics_defaults(store: Any) -> bool:
    """Seed canonical VPI researchers and projects once per store (v1 + v2).

    Guarded by ``PHYSICS_SEED_MARKER`` and ``PHYSICS_SEED_V2_MARKER`` in
    ``<prefix>schema_migrations`` so that user-deleted projects, soft-deleted
    researchers, or user-customized names are never overwritten on restart.
    Returns ``True`` if any seed step ran, or ``False`` if all markers were already present.
    """
    now = datetime.now(UTC).isoformat()
    seeded_any = False
    with store.connection() as conn:
        cur = conn.cursor()
        insert_marker_sql = store.adapt_sql(
            """
            INSERT INTO vpi_schema_migrations (version, applied_at)
            VALUES (?, ?)
            ON CONFLICT (version) DO NOTHING
            """
        )

        cur.execute(
            store.adapt_sql("SELECT version FROM vpi_schema_migrations WHERE version = ?"),
            (PHYSICS_SEED_MARKER,),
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
            update_role_sql = store.adapt_sql(
                """
                UPDATE vpi_researchers
                SET role = ?
                WHERE agent_id = ? AND is_default = 1 AND role = 'proposer'
                """
            )
            for row in _DEFAULT_RESEARCHERS:
                (
                    agent_id,
                    name,
                    role_title,
                    specialty,
                    home_zone,
                    is_scholar,
                    avatar_color,
                    initials,
                    is_default,
                    is_active,
                    role,
                ) = row
                cur.execute(
                    insert_researcher_sql,
                    (
                        agent_id,
                        name,
                        role_title,
                        specialty,
                        home_zone,
                        is_scholar,
                        avatar_color,
                        initials,
                        is_default,
                        is_active,
                        now,
                        now,
                        role,
                    ),
                )
                cur.execute(update_role_sql, (role, agent_id))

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
            for proj in _DEFAULT_PROJECTS:
                cur.execute(insert_project_sql, proj)

            # Back-fill pre-007 preset sessions that were unassigned or temporarily assigned to 'legacy'.
            cur.execute(
                store.adapt_sql(
                    """
                    UPDATE vpi_sessions
                    SET project_id = scenario_key
                    WHERE project_id IN ('', 'legacy')
                      AND EXISTS (
                          SELECT 1 FROM vpi_projects p
                          WHERE p.project_id = vpi_sessions.scenario_key
                            AND p.core_question = vpi_sessions.problem
                      )
                    """
                )
            )
            # Remove empty 'legacy' placeholder project if all pre-007 sessions were matched to presets.
            cur.execute(
                store.adapt_sql(
                    """
                    DELETE FROM vpi_projects
                    WHERE project_id = 'legacy'
                      AND NOT EXISTS (SELECT 1 FROM vpi_sessions WHERE project_id = 'legacy')
                    """
                )
            )

            cur.execute(insert_marker_sql, (PHYSICS_SEED_MARKER, now))
            seeded_any = True

        # v2: Migrate legacy historical-scientist roster names to role-based titles
        # for existing stores without overwriting any user-customized names.
        cur.execute(
            store.adapt_sql("SELECT version FROM vpi_schema_migrations WHERE version = ?"),
            (PHYSICS_SEED_V2_MARKER,),
        )
        if cur.fetchone() is None:
            rename_sql = store.adapt_sql(
                """
                UPDATE vpi_researchers
                SET name = ?, initials = ?, updated_at = ?
                WHERE agent_id = ? AND is_default = 1 AND name = ?
                """
            )
            for agent_id, legacy_name, new_name, new_initials in _LEGACY_TO_ROLE_ROSTER_RENAMES:
                cur.execute(rename_sql, (new_name, new_initials, now, agent_id, legacy_name))
            cur.execute(insert_marker_sql, (PHYSICS_SEED_V2_MARKER, now))
            seeded_any = True

    return seeded_any
