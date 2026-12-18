-- 009: Seed third default project (Dynamical Dark Energy from Non-Perturbative QCD Vacuum Topology).

INSERT INTO vpi_projects (
    project_id, title, core_question, boundary_conditions, symmetries, known_constraints,
    is_default, created_at, updated_at
)
VALUES (
    'qcd_vacuum_dark_energy',
    'Dynamical Dark Energy from Non-Perturbative QCD Vacuum Topology',
    'Derive and verify a self-consistent dynamical dark energy equation of state w_eff(z) and vacuum energy density rho_DE(H) arising from the non-perturbative topological response of the 3+1D QCD gluon vacuum in an expanding FLRW universe, reconciling the observed scale rho_DE ~ H Lambda_QCD^3, DESI-preferred phantom-divide crossing w(z) = -1, and freedom from propagating ghost instabilities.',
    'Spatially flat 3+1D FLRW expanding spacetime with Hubble rate H(t) and redshift z, in natural units hbar = c = 1. Flat Minkowski limit H -> 0 where renormalized topological vacuum energy vanishes. Late-time asymptotic de Sitter limit H -> H_inf > 0 where w_eff -> -1. Early radiation/matter eras where rho_DE << rho_m.',
    '3+1D FLRW spatial homogeneity and isotropy. SU(3)_c gauge invariance and covariant conservation of the total stress-energy tensor nabla_mu T^{mu nu} = 0. 2*pi periodicity of the QCD theta-vacuum and topological charge quantization across winding sectors.',
    'In natural units, [rho_DE] = E^4 must match [H Lambda_QCD^3] = E * E^3 = E^4, reproducing rho_DE ~ (2.3 meV)^4 for Lambda_QCD ~ 100 MeV and H_0 ~ 1.5e-33 eV without 10^120 fine-tuning. Effective equation of state w_eff(z) = -1 - (1/3)(d ln rho_DE / d ln a) must allow phantom crossing (w < -1 to w > -1) near z ~ 0.67 with no propagating ghost instability and satisfy DESI/CMB/SNe bounds.',
    1,
    '2026-01-01T00:00:03+00:00',
    '2026-01-01T00:00:03+00:00'
)
ON CONFLICT (project_id) DO NOTHING;
