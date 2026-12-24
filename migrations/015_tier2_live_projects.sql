-- 015: Add requires_live_llm flag and seed two Tier 2 exact-solution live-LLM benchmark projects
-- (problem statements and qualitative constraints only — no solutions or canned blueprints).

ALTER TABLE vpi_projects ADD COLUMN requires_live_llm INTEGER NOT NULL DEFAULT 0;

INSERT INTO vpi_projects (
    project_id, title, core_question, boundary_conditions, symmetries, known_constraints,
    search_mode, is_default, requires_live_llm, created_at, updated_at
)
VALUES
(
    'qcd_beta_2loop_caswell',
    '2-Loop SU(N_c) Yang-Mills Beta-Function (Tier 2 Live Benchmark)',
    'Derive the exact 2-loop beta-function coefficient beta_1(N_c, N_f) in the renormalization-group equation mu * dg/dmu = -(beta_0 / (4 pi)^2) g^3 - (beta_1 / (4 pi)^4) g^5 for an SU(N_c) Yang-Mills gauge theory coupled to N_f Dirac fermions in the fundamental representation, and analyze both the pure SU(3) (N_f = 0) and Banks-Zaks infrared fixed-point (N_c = 3, N_f = 16) regimes.',
    'Perturbative 3+1D SU(N_c) Yang-Mills theory coupled to N_f fundamental Dirac flavors at weak coupling g << 1. Check the pure Yang-Mills limit (N_f -> 0), the large-N_c / Veneziano scaling, and the Banks-Zaks window near loss of asymptotic freedom.',
    'Local SU(N_c) gauge invariance with quadratic Casimirs C_A = N_c, C_F = (N_c^2 - 1)/(2 N_c), and fundamental Dynkin index T_F = 1/2. Mass-independent renormalization-scheme invariance of beta_0 and beta_1.',
    'Express beta_1(N_c, N_f) symbolically in terms of N_c and N_f (and group Casimirs C_A, C_F, T_F). Verify asymptotic freedom (beta_0 > 0) and the sign change of beta_1 that enables a perturbative Banks-Zaks infrared fixed point.',
    'mcts',
    0,
    1,
    '2026-01-01T00:00:04+00:00',
    '2026-01-01T00:00:04+00:00'
),
(
    'holographic_rt_interval_cft2',
    'Finite-Temperature 2D CFT Entanglement Entropy (Tier 2 Live Benchmark)',
    'Derive the exact entanglement entropy S(ell, beta, c, eps) of a single spatial interval of length ell in a 1+1D conformal field theory of central charge c at inverse temperature beta with UV cutoff eps, using either the holographic Ryu-Takayanagi geodesic length in a planar BTZ black brane or the Calabrese-Cardy conformal map.',
    '1+1D CFT on an infinite spatial line at thermal equilibrium (Euclidean cylinder of circumference beta = 1/T) with UV cutoff eps << ell, beta. Verify both the zero-temperature vacuum limit (beta -> infinity) and the high-temperature extensive limit (ell >> beta).',
    '2D conformal invariance (Virasoro algebra with central charge c), spatial translation invariance, thermal periodicity tau ~ tau + beta, and the AdS_3/CFT_2 Brown-Henneaux relation c = 3 L_AdS / (2 G_N).',
    'Must recover logarithmic vacuum entanglement scaling as beta -> infinity, cross over to an extensive thermal entropy density proportional to c / beta as ell -> infinity, and remain positive and UV-regulated for ell >> eps.',
    'mcts',
    0,
    1,
    '2026-01-01T00:00:05+00:00',
    '2026-01-01T00:00:05+00:00'
)
ON CONFLICT (project_id) DO NOTHING;
