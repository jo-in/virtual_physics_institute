-- 005: Persistent Researcher Roster with Soft Deletion and Default Restoration Tracking

CREATE TABLE IF NOT EXISTS vpi_researchers (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role_title TEXT NOT NULL,
    specialty TEXT NOT NULL,
    home_zone TEXT NOT NULL,
    is_scholar INTEGER NOT NULL DEFAULT 0,
    avatar_color TEXT NOT NULL,
    initials TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vpi_researchers_active ON vpi_researchers (is_active);

INSERT INTO vpi_researchers (
    agent_id, name, role_title, specialty, home_zone,
    is_scholar, avatar_color, initials, is_default, is_active, created_at, updated_at
)
VALUES
    ('theorist', 'Dr. Emmy Noether', 'Formal Theorist', 'Symmetries, gauge/Lorentz invariance, unitarity, anomaly cancellation, asymptotic limits', 'chalkboard', 0, '#60a5fa', 'EN', 1, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    ('computational', 'Dr. Lev Landau', 'Computational & Lattice Specialist', 'SymPy symbolic proofs, natural-unit dimensional checks, non-perturbative & lattice scaling', 'compute_lab', 0, '#34d399', 'LL', 1, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    ('phenomenologist', 'Dr. Vera Rubin', 'Phenomenologist & Observationalist', 'arXiv literature grounding, PDG/collider/cosmological bounds, falsifiable observables', 'library', 0, '#f59e0b', 'VR', 1, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    ('referee', 'Dr. Wolfgang Pauli', 'Adversarial Referee', 'Counterexamples, hidden assumptions, sign/prefactor errors, and no-go theorems', 'podium', 0, '#f87171', 'WP', 1, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    ('scholar_1', 'Maya Lin', 'PhD Scholar (Quantum Info & Geometry)', 'Cross-stage wildcard: holographic/entanglement dualities, geometric shortcuts, lateral ansätze', 'scholars_commons', 1, '#c084fc', 'ML', 1, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP),
    ('scholar_2', 'Leo Alvarez', 'PhD Scholar (Emergent & Non-Perturbative)', 'Cross-stage wildcard: effective toy models, SymPy rescue patches, bridging deadlocked derivations', 'scholars_commons', 1, '#2dd4bf', 'LA', 1, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
ON CONFLICT (agent_id) DO NOTHING;
