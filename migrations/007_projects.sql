-- 007: Projects (top-level research context) and project-scoped sessions.

CREATE TABLE IF NOT EXISTS vpi_projects (
    project_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    core_question TEXT NOT NULL,
    boundary_conditions TEXT NOT NULL DEFAULT '',
    symmetries TEXT NOT NULL DEFAULT '',
    known_constraints TEXT NOT NULL DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

ALTER TABLE vpi_sessions ADD COLUMN project_id TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_vpi_sessions_project_updated ON vpi_sessions (project_id, updated_at DESC);

-- Seed the benchmark scenarios as default projects. Their ids equal the preset scenario keys,
-- so seeded projects keep using the canned preset blueprints.
INSERT INTO vpi_projects (
    project_id, title, core_question, boundary_conditions, symmetries, known_constraints,
    is_default, created_at, updated_at
)
VALUES
    (
        'qcd_k_string',
        'Large-Nc QCD Confining k-String Tension & Subleading 1/Nc Structure',
        'Derive and verify a self-consistent effective scaling law for confining k-string tensions sigma_k / sigma_1 and finite-length static potential V_k(R) in 3+1D SU(N_c) pure Yang-Mills theory across intermediate and asymptotic separations, reconciling Casimir scaling, Douglas-Shenker sine scaling, N-ality center symmetry, and 1/N_c expansions.',
        'Pure Yang-Mills in 3+1 dimensions with gauge group SU(N_c). Intermediate and asymptotic quark separations R. The limit N_c to infinity with fixed k, and finite N_c corrections at order 1/N_c.',
        'Z(N_c) center symmetry and N-ality classification of k-strings. Charge conjugation symmetry k to N_c - k. Lorentz invariance of the confining flux tube.',
        'The tension ratio sigma_k / sigma_1 must respect k to N_c - k symmetry. It must interpolate between Casimir scaling and sine scaling regimes. The static potential V_k(R) must reproduce the Luscher term at large R. Lattice data for N_c = 3 to 8 must be reproduced.',
        1,
        '2026-01-01T00:00:00+00:00',
        '2026-01-01T00:00:00+00:00'
    ),
    (
        'black_hole_page_curve',
        'Evaporating Black Hole Page Curve & Quantum Extremal Island Transition',
        'Formulate and verify the generalized entropy extremization condition for an evaporating Schwarzschild black hole in natural/Planck units, demonstrating how quantum extremal island saddles restore unitary Page-curve turnover and vanish at complete evaporation.',
        'Evaporating Schwarzschild black hole in natural (Planck) units. Late-time regime after the Page time. Island saddles vanish when the black hole has completely evaporated.',
        'Spherical symmetry of the Schwarzschild geometry. Time-translation symmetry of the quasi-static evaporation approximation. Unitarity of the total radiation plus black hole state.',
        'The fine-grained radiation entropy must follow the Page curve and never exceed the coarse-grained Bekenstein-Hawking entropy. The generalized entropy must be extremal at the island boundary. The total entropy must return to zero at complete evaporation.',
        1,
        '2026-01-01T00:00:01+00:00',
        '2026-01-01T00:00:01+00:00'
    )
ON CONFLICT (project_id) DO NOTHING;

-- Back-fill existing sessions: runs of a seeded preset with the unchanged problem text join that project.
UPDATE vpi_sessions
SET project_id = scenario_key
WHERE project_id = ''
  AND EXISTS (
      SELECT 1 FROM vpi_projects p
      WHERE p.project_id = vpi_sessions.scenario_key AND p.core_question = vpi_sessions.problem
  );

-- Any other pre-existing session goes to an "Unassigned Sessions" project, created only when needed.
INSERT INTO vpi_projects (
    project_id, title, core_question, boundary_conditions, symmetries, known_constraints,
    is_default, created_at, updated_at
)
SELECT
    'legacy',
    'Unassigned Sessions',
    'Sessions created before projects were introduced.',
    '',
    '',
    '',
    0,
    '2026-01-01T00:00:02+00:00',
    '2026-01-01T00:00:02+00:00'
WHERE EXISTS (SELECT 1 FROM vpi_sessions WHERE project_id = '')
ON CONFLICT (project_id) DO NOTHING;

UPDATE vpi_sessions SET project_id = 'legacy' WHERE project_id = '';
