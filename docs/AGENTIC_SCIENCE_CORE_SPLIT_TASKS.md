# Agentic Science - Core (`agentic-science-core`) Split Task List

**Target Architecture:** Split `virtual_physics_institute` into **`agentic-science-core`** (domain-agnostic multi-agent research engine) and **`vpi-physics`** (theoretical/observational physics plugin), with clean entry-point seams for **VIBE** (`vibe-bio`, Virtual Institute of Bio Engineering) and **Chemistry** (`vci-chemistry`).  
**Strategy:** Strangler-fig refactoring inside this repository (Phases 0–5), followed by physical `uv` workspace package extraction and domain scaffolds (Phases 6–7). Every phase must leave CI green with zero regressions in existing VPI functionality.

## Standard Verification Gate

Run after every phase (and after each high-risk task):

```bash
.venv/bin/ruff check .
.venv/bin/mypy --cache-dir=/dev/null
.venv/bin/bandit -q -r backend sandbox_service -c pyproject.toml
.venv/bin/pytest -m "not e2e"
```

For sandbox/container tasks (Phases 3, 6, 7), also run:

```bash
VPI_TEST_REAL_VERIFY=1 .venv/bin/pytest
```

## Progress Summary

| Phase | Scope | Progress |
| :--- | :--- | :---: |
| **Phase 0** | Pre-Flight Decisions & Baseline Lock | `3 / 3` |
| **Phase 1** | Core Contracts, Env Shim & Physics Plugin Shell | `0 / 5` |
| **Phase 2** | Schema, Payload, LLM Block-Fields & MCTS Decoupling | `0 / 5` |
| **Phase 3** | Zero-Egress Sandbox Service & Verifier Registry Split | `0 / 5` |
| **Phase 4** | Persistence, App Factory & Manifest-Driven Frontend | `0 / 5` |
| **Phase 5** | Orchestrator, Evals & Safety Gate Decoupling | `0 / 5` |
| **Phase 6** | Physical `uv` Workspace Split, PyPI Packaging & VIBE / Chemistry Scaffolds | `0 / 7` |
| **Phase 7** | Domain-Purity CI Guardrails, PyPI Release & Final Verification | `0 / 5` |
| **Total** | **All Split Tasks** | **`3 / 40`** |

---

## Phase 0 — Pre-Flight Decisions & Baseline Lock

- [x] **T0-1: Create migration branch and lock clean CI baseline** ([`pyproject.toml`](../pyproject.toml)) — Create a dedicated git branch (`git checkout -b refactor/agentic-science-core-split`) and confirm the unmodified baseline passes `.venv/bin/ruff check .`, `.venv/bin/mypy --cache-dir=/dev/null`, `.venv/bin/bandit -q -r backend sandbox_service -c pyproject.toml`, and `.venv/bin/pytest -m "not e2e"`. *(Completed on `7c0c24a`; see [`AGENTIC_SCIENCE_CORE_SPLIT_PHASE0_BASELINE.md`](AGENTIC_SCIENCE_CORE_SPLIT_PHASE0_BASELINE.md).)*
- [x] **T0-2: Confirm workspace layout & database table-prefix policy** ([`backend/persistence.py`](../backend/persistence.py)) — Record final choices before editing code: (a) start as a `uv` workspace monorepo (`packages/*`) with independently publishable wheels, and (b) keep `table_prefix="vpi_"` as the backward-compatible default for `vpi-physics` while new `vibe-bio` and `vci-chemistry` installs default to `asc_`. *(Recorded in [`AGENTIC_SCIENCE_CORE_SPLIT_PHASE0_BASELINE.md`](AGENTIC_SCIENCE_CORE_SPLIT_PHASE0_BASELINE.md).)*
- [x] **T0-3: Snapshot public env vars and REST/SSE contract** ([`backend/app.py`](../backend/app.py), [`backend/security.py`](../backend/security.py), [`sandbox_service/server.py`](../sandbox_service/server.py)) — Inventory all `VPI_*` environment variables and `/api/*` routes (e.g., via `grep -rn 'VPI_' backend/ sandbox_service/`) so every variable gets an `ASC_*` canonical name with transparent `VPI_*` fallback and zero silent regressions. *(75 runtime + 1 test `VPI_*` env vars, 47 HTTP routes, and 36 SSE event types snapshotted in [`AGENTIC_SCIENCE_CORE_SPLIT_PHASE0_BASELINE.md`](AGENTIC_SCIENCE_CORE_SPLIT_PHASE0_BASELINE.md).)*

---

## Phase 1 — Core Contracts, Env Shim & Physics Plugin Shell

- [ ] **T1-1: Add `ASC_*` / `VPI_*` env compatibility shim** ([`backend/security.py`](../backend/security.py), [`backend/oidc.py`](../backend/oidc.py), [`backend/persistence.py`](../backend/persistence.py), [`backend/run_limits.py`](../backend/run_limits.py), [`backend/provers/sandbox.py`](../backend/provers/sandbox.py), [`sandbox_service/server.py`](../sandbox_service/server.py), [`backend/app.py`](../backend/app.py), [`backend/worker.py`](../backend/worker.py), [`backend/pubsub.py`](../backend/pubsub.py), [`backend/llm_provider.py`](../backend/llm_provider.py), [`backend/orchestrator/session.py`](../backend/orchestrator/session.py)) — Create `backend/core/env.py` providing `get_env(key: str, default: str = "", *, legacy_prefix: str = "VPI_") -> str` (reads `ASC_<key>`, falls back to `VPI_<key>`). Migrate env lookups incrementally and add `@pytest.mark.unit` tests in `tests/unit/test_core_env.py`.
  - *Verify:* `.venv/bin/pytest tests/unit/test_core_env.py tests/unit/test_env_file.py`
- [ ] **T1-2: Define Core domain extension protocols** (`backend/core/contracts.py`) — Create `ZoneSpec`, `RubricAxisSpec`, `DomainManifest`, `SandboxProfile`, `SafetyDecision`, `SafetyPolicyGate`, `VerificationPipeline`, `EvidenceDAGProtocol`, and `DomainPlugin` (Pydantic v2 + `typing.Protocol`), designed to accommodate Physics, VIBE (Bio Engineering), and Chemistry without domain-specific fields.
  - *Verify:* `.venv/bin/mypy --cache-dir=/dev/null`
- [ ] **T1-3: Add core SafetyPolicyGate primitives** (`backend/core/safety.py`) — Implement `NoOpSafetyPolicyGate` (default pass-through for Physics), `SafetyGateBlockedError`, and `SafetyAuditRecord` (with `session_id`, `phase`, `verdict`, `rule_id`, `reason`, `created_at`), ready for fail-closed Biosecurity (VIBE) and Chemical Hazmat (Chemistry) gates.
  - *Verify:* `.venv/bin/ruff check . && .venv/bin/mypy --cache-dir=/dev/null`
- [ ] **T1-4: Implement transitional `PhysicsDomainPlugin` wrapper** (`backend/domains/physics/plugin.py`) — Wrap existing VPI `DEFAULT_ROSTER`, `ROLE_FALLBACKS`, `PRESET_SCENARIOS`, 5 physics `ZoneSpec` rooms, 4 physics `RubricAxisSpec` axes, and existing verification/literature callables behind `DomainPlugin` with zero behavioral changes.
  - *Verify:* `.venv/bin/pytest tests/unit`
- [ ] **T1-5: Add plugin registry & entry-point loader** (`backend/core/registry.py`) — Implement `load_domain_plugin(domain_id: str)` supporting PEP 621 entry points (`agentic_science.domains`) plus explicit registration, defaulting to `"physics"` when `ASC_DOMAIN` is unset. Add unit tests and run the full Phase 1 Standard Verification Gate.
  - *Verify:* `.venv/bin/ruff check . && .venv/bin/mypy --cache-dir=/dev/null && .venv/bin/bandit -q -r backend sandbox_service -c pyproject.toml && .venv/bin/pytest -m "not e2e"`

---

## Phase 2 — Schema, Payload, LLM Block-Fields & MCTS Decoupling

- [ ] **T2-1: Generalize `VerificationArtifact` and `Proposal` schemas** ([`backend/schemas.py`](../backend/schemas.py)) — Change `ProverCheckResult.prover` from `Literal["sympy", "cadabra2", "lean4"]` to `str`; add `VerificationArtifact.code_artifacts: dict[str, str]` and `Proposal.domain_payload: dict[str, Any]`; retain backward-compatible `@property` / validator shims for `cadabra_code`, `lean4_code`, `core_ansatz_latex`, `physical_regime`, and `limiting_cases` so existing VPI tests and persisted snapshots remain compatible.
  - *Verify:* `.venv/bin/pytest tests/unit/test_winner_and_payload_validation.py tests/unit/test_verification_hardening.py`
- [ ] **T2-2: Generalize `RubricVote` to dynamic domain axes** ([`backend/schemas.py`](../backend/schemas.py)) — Support `RubricVote.axes: dict[str, float]` validated against `DomainManifest.rubric_axes` with weighted `raw_total`, preserving compatibility accessors for the 4 physics axes (`mathematical_consistency`, `limiting_case_recovery`, `empirical_compatibility`, `falsifiability`).
  - *Verify:* `.venv/bin/pytest tests/unit/test_winner_and_payload_validation.py`
- [ ] **T2-3: Move physics delimited-block field maps out of `llm_provider.py`** ([`backend/llm_provider.py`](../backend/llm_provider.py), `backend/domains/physics/plugin.py`) — Keep `parse_delimited_response()`, `BudgetedLLMClient`, provider routing, SSRF checks, and token/cost accounting in Core; move `PROPOSAL_BLOCK_FIELDS`, `LEMMA_PROOF_BLOCK_FIELDS`, `STE100_BLOCK_FIELDS`, `TECHNICAL_PAPER_BLOCK_FIELDS`, `CRITIQUE_BLOCK_FIELDS`, `REPAIR_BLOCK_FIELDS`, and `BRIDGE_BLOCK_FIELDS` into `PhysicsDomainPlugin.block_fields()` (leaving temporary re-exports if needed until Phase 5).
  - *Verify:* `.venv/bin/pytest tests/unit/test_anthropic_and_structured_output.py tests/unit/test_llm_client_resilience.py tests/unit/test_llm_security.py`
- [ ] **T2-4: Split `payloads.py` into generic coercion engine vs. physics JSON schemas** ([`backend/payloads.py`](../backend/payloads.py), `backend/domains/physics/payloads.py`) — Keep generic `coerce_payload()`, `coerce_steps()`, and generic `coerce_ballots()` in Core; move all 15 physics JSON schemas (`PROPOSAL_JSON_SCHEMA`, `CONSTRAINT_SPEC_JSON_SCHEMA`, `LEMMA_PLAN_JSON_SCHEMA`, `PHASE2_AUDIT_JSON_SCHEMA`, etc.) and physics-specific coercers into `backend/domains/physics/payloads.py` exposed via `PhysicsDomainPlugin.json_schemas()`.
  - *Verify:* `.venv/bin/pytest tests/unit/test_winner_and_payload_validation.py tests/unit/test_issue1_2_3_fixes.py`
- [ ] **T2-5: Inject `reward_scorer` into `MCTSDerivationTree`** ([`backend/mcts.py`](../backend/mcts.py), [`backend/orchestrator/mcts_runner.py`](../backend/orchestrator/mcts_runner.py)) — Parameterize `MCTSDerivationTree(..., reward_scorer=...)` and `add_child_checkpoint(...)` so `mcts.py` has zero references to `"cadabra2"` or `"lean4"`; move physics `compute_proposal_reward()` into `PhysicsDomainPlugin.score_proposal_reward()`. Run the full Phase 2 Standard Verification Gate.
  - *Verify:* `.venv/bin/pytest tests/unit/test_search_mode_schemas.py tests/integration/test_search_modes.py && .venv/bin/pytest -m "not e2e"`

---

## Phase 3 — Zero-Egress Sandbox Service & Verifier Registry Split

- [ ] **T3-1: Parameterize AST sandbox validation via `SandboxProfile`** ([`backend/provers/sandbox.py`](../backend/provers/sandbox.py)) — Update `validate_verification_ast(code, profile: SandboxProfile | None = None)` and subprocess runners to accept a domain `SandboxProfile` instead of hardcoding global physics `ALLOWED_MODULES`/`FORBIDDEN_SUBMODULES`/`FORBIDDEN_NAMES`. Preserve mandatory security invariants (`scipy.io`, `scipy.datasets`, `numpy.f2py`, `numpy.ctypeslib`, `numpy.testing` blocked; `OPENBLAS_MAIN_FREE=1` and `VECLIB_MAXIMUM_THREADS=1` enforced).
  - *Verify:* `.venv/bin/pytest tests/unit/test_sandbox_validators.py tests/unit/test_p0_security_and_sandbox_fixes.py`
- [ ] **T3-2: Add dynamic `SandboxVerifierRegistry`** (`sandbox_service/registry.py`) — Implement `SandboxVerifierRegistry` supporting `register_verifier(name, handler, toolchain_probe, is_native=False)` and loading domain verifier plugins via `ASC_SANDBOX_PLUGIN` / entry-point group `agentic_science.sandbox_verifiers`.
  - *Verify:* `.venv/bin/mypy --cache-dir=/dev/null`
- [ ] **T3-3: Decouple `sandbox_service/server.py` from physics provers** ([`sandbox_service/server.py`](../sandbox_service/server.py)) — Change `VerifyRequestBody.prover` from `Literal["sympy", "cadabra2", "lean4"]` to `str` validated against `registry.registered_names()` (returning HTTP `400` on unknown verifier), route `/v1/verify` and `/toolchains` through the registry, and remove all direct `sympy_prover`/`cadabra_prover`/`lean4_prover` imports from `server.py`.
  - *Verify:* `.venv/bin/pytest tests/unit/test_remote_sandbox.py tests/integration/test_remote_verifier_e2e.py`
- [ ] **T3-4: Extract Physics verifiers & coupling analyzer** ([`backend/provers/sympy_prover.py`](../backend/provers/sympy_prover.py), [`backend/provers/cadabra_prover.py`](../backend/provers/cadabra_prover.py), [`backend/provers/lean4_prover.py`](../backend/provers/lean4_prover.py), [`backend/provers/coupling.py`](../backend/provers/coupling.py), [`backend/provers/suite.py`](../backend/provers/suite.py), [`backend/verifier.py`](../backend/verifier.py)) — Move physics prover implementations and formula-coupling provenance into `backend/domains/physics/verifiers/` with `sandbox_plugin.py` registering `sympy`, `cadabra2`, and `lean4`; keep `backend/verifier.py` as a compatibility facade until Phase 6.
  - *Verify:* `.venv/bin/pytest tests/unit/test_phase3_provers_and_proxy.py tests/unit/test_verifier_concurrency.py tests/integration/test_verifiers.py`
- [ ] **T3-5: Split `Dockerfile.sandbox` into `asc-sandbox-base` + `vpi-sandbox`** ([`Dockerfile.sandbox`](../Dockerfile.sandbox)) — Extract `docker/Dockerfile.sandbox-base` (UBI9 minimal Python, non-root `65532:65532`, `prctl`, zero egress, `sandbox_service` shell) and make `Dockerfile.sandbox` a thin `FROM asc-sandbox-base` physics image installing `sympy`/`scipy`/`mpmath` (and optional `lean4`/`cadabra2`). Run real-sandbox verification and full Phase 3 gate.
  - *Verify:* `.venv/bin/pytest tests/unit/test_verifier_container.py tests/integration/test_verifier_container_smoke.py && VPI_TEST_REAL_VERIFY=1 .venv/bin/pytest tests/integration/test_verifiers.py`

---

## Phase 4 — Persistence, App Factory & Manifest-Driven Frontend

- [ ] **T4-1: Add `table_prefix` configurability and `domain_id` + `safety_audit` migration** ([`backend/persistence.py`](../backend/persistence.py), `migrations/017_domain_id_and_safety_audit.sql`) — Parameterize `PersistenceStore(table_prefix="asc_")` (with `PhysicsDomainPlugin` passing `"vpi_"` for existing VPI DB compatibility); add migration `017` + matching `_FALLBACK_*_DDL` registered in `_load_migration_files()` adding `domain_id` on sessions/projects and `<prefix>safety_audit` table (SQLite + PostgreSQL compatible).
  - *Verify:* `.venv/bin/pytest tests/integration/test_migrations_and_retention.py tests/integration/test_postgres_store.py tests/unit/test_postgres_pool.py`
- [ ] **T4-2: Extract hardcoded physics seeds out of core migrations** ([`backend/persistence.py`](../backend/persistence.py), [`migrations/005_researcher_roster.sql`](../migrations/005_researcher_roster.sql), [`migrations/007_projects.sql`](../migrations/007_projects.sql), [`migrations/009_qcd_vacuum_dark_energy.sql`](../migrations/009_qcd_vacuum_dark_energy.sql), [`migrations/015_tier2_live_projects.sql`](../migrations/015_tier2_live_projects.sql)) — Invoke idempotent `domain_plugin.seed_defaults(store)` and `domain_plugin.extra_migrations()` at store startup so Core creates schema only, while Physics/VIBE/Chemistry seed their own rosters, default projects, and auxiliary tables (e.g., `vibe_kb_cache`).
  - *Verify:* `.venv/bin/pytest tests/integration/test_projects.py tests/integration/test_researcher_roster.py`
- [ ] **T4-3: Refactor `backend/app.py` into `create_app(domain_plugin)` factory** ([`backend/app.py`](../backend/app.py)) — Turn module-level setup into `create_app(domain_plugin: DomainPlugin) -> FastAPI`, add `GET /api/domain/manifest` returning `domain_plugin.manifest.model_dump()`, mount `domain_plugin.extra_routers()` (moving arXiv LaTeX extraction endpoints to `vpi_physics`), and export `app = create_app(load_domain_plugin())` for `uvicorn backend.app:app`.
  - *Verify:* `.venv/bin/pytest tests/integration/test_app_lifecycle.py tests/integration/test_api_access_control.py tests/integration/test_project_references.py`
- [ ] **T4-4: Make `static/` frontend manifest-driven with pluggable domain JS** ([`static/index.html`](../static/index.html), [`static/js/main.js`](../static/js/main.js), [`static/js/map.js`](../static/js/map.js), [`static/js/chalkboard.js`](../static/js/chalkboard.js), [`static/js/report.js`](../static/js/report.js), [`tests/unit/test_frontend_assets.py`](../tests/unit/test_frontend_assets.py)) — Fetch `GET /api/domain/manifest` on boot to populate institute branding, 5 spatial room names/coordinates, and rubric headers; isolate physics KaTeX/SymPy/Cadabra/Lean card renderers into `static/js/domain_physics.js`; update `EXPECTED_JS_MODULES` in `test_frontend_assets.py` while strictly preserving zero external CDNs, no inline scripts/`on*=` handlers, `escapeHtml()`, and `safeHttpUrl()`.
  - *Verify:* `.venv/bin/pytest tests/unit/test_frontend_assets.py tests/unit/test_phase2_frontend_security.py tests/integration/test_frontend_serving.py`
- [ ] **T4-5: Run full Phase 4 verification gate** — Confirm all persistence, API, SSE, auth, and frontend CSP tests pass cleanly.
  - *Verify:* `.venv/bin/ruff check . && .venv/bin/mypy --cache-dir=/dev/null && .venv/bin/bandit -q -r backend sandbox_service -c pyproject.toml && .venv/bin/pytest -m "not e2e"`

---

## Phase 5 — Orchestrator, Evals & Safety Gate Decoupling

- [ ] **T5-1: Parameterize `roles.py` and `report_fallback.py` via `DomainPlugin`** ([`backend/orchestrator/roles.py`](../backend/orchestrator/roles.py), [`backend/orchestrator/report_fallback.py`](../backend/orchestrator/report_fallback.py)) — Update `role_candidates(profiles, role, fallbacks=...)` to read `domain_plugin.role_fallbacks()` and move physics-specific fallback report templates into `PhysicsDomainPlugin`.
  - *Verify:* `.venv/bin/pytest tests/integration/test_custom_team_api_e2e.py tests/integration/test_convergence_and_recovery.py`
- [ ] **T5-2: Remove all direct physics imports from `session.py` and `phases.py`** ([`backend/orchestrator/session.py`](../backend/orchestrator/session.py), [`backend/orchestrator/phases.py`](../backend/orchestrator/phases.py), [`backend/orchestrator/prompts.py`](../backend/orchestrator/prompts.py), [`backend/orchestrator/constraint_spec.py`](../backend/orchestrator/constraint_spec.py), [`backend/orchestrator/triangulation.py`](../backend/orchestrator/triangulation.py), [`backend/lemma_graph.py`](../backend/lemma_graph.py), [`backend/scenarios.py`](../backend/scenarios.py), [`backend/arxiv_client.py`](../backend/arxiv_client.py), [`backend/latex_extractor.py`](../backend/latex_extractor.py)) — Inject `plugin: DomainPlugin` into `DeliberationSession` and route Phase 0–5 literature fetching, spec formalization, prompt building, verification, DAG proving, triangulation, and report compilation exclusively through `self.plugin`.
  - *Verify:* `.venv/bin/pytest tests/integration/test_deliberation_e2e.py tests/integration/test_ws2_constraint_spec.py tests/integration/test_ws3_triangulation.py tests/integration/test_ws4_lemma_graph.py tests/integration/test_ws5_latex_grounding.py`
- [ ] **T5-3: Wire fail-closed `SafetyPolicyGate` checkpoints into Phases 0, 2, and 5** ([`backend/orchestrator/phases.py`](../backend/orchestrator/phases.py), [`backend/orchestrator/session.py`](../backend/orchestrator/session.py), [`backend/app.py`](../backend/app.py)) — Call `session.plugin.safety_gate.evaluate(...)` on Phase 0 intake, Phase 2 verification, and Phase 5 publication; fail closed (`BLOCK` or gate outage) and persist every verdict to `<prefix>safety_audit`. Add unit + integration tests covering `ALLOW`, `WARN`, `BLOCK`, and fail-closed exception behavior.
  - *Verify:* `.venv/bin/pytest tests/unit/test_safety_policy_gate.py tests/integration/test_safety_policy_gate_e2e.py`
- [ ] **T5-4: Split `backend/evals/` into Core eval runner vs. Physics eval cases & oracle** ([`backend/evals/runner.py`](../backend/evals/runner.py), [`backend/evals/baseline.py`](../backend/evals/baseline.py), [`backend/evals/report.py`](../backend/evals/report.py), [`backend/evals/schemas.py`](../backend/evals/schemas.py), [`backend/evals/cases.py`](../backend/evals/cases.py), [`backend/evals/cases_hard.py`](../backend/evals/cases_hard.py), [`backend/evals/grader.py`](../backend/evals/grader.py)) — Keep generic runner, baseline, report, and base `EvalCase`/`GradeOutcome` in Core; move `cases.py`, `cases_hard.py`, and the SymPy `RESULT_EXPR` oracle grader into `backend/domains/physics/evals/`.
  - *Verify:* `.venv/bin/pytest tests/unit/test_evals.py tests/unit/test_cases_hard.py tests/unit/test_eval_budget_matched_baseline.py tests/integration/test_eval_harness.py`
- [ ] **T5-5: Add Dummy/Echo `DomainPlugin` E2E test proving zero physics dependency** (`tests/integration/test_core_dummy_plugin_e2e.py`) — Implement a ~50-line mock `DomainPlugin` (with toy rubric axes, toy verifier, toy literature) and run full Phase 0–5 + MCTS + beam search + SSE replay + restart hydration to prove Core operates completely independently of Physics. Run the full Phase 5 Standard Verification Gate.
  - *Verify:* `.venv/bin/pytest tests/integration/test_core_dummy_plugin_e2e.py && .venv/bin/pytest -m "not e2e"`

---

## Phase 6 — Physical `uv` Workspace Split & VIBE / Chemistry Scaffolds

- [ ] **T6-1: Create `uv` workspace root & extract `packages/agentic-science-core/`** ([`pyproject.toml`](../pyproject.toml)) — Configure `[tool.uv.workspace] members = ["packages/*"]` at repo root; move Core code, Core SQL migrations, Core `sandbox_service`, Core `static/` shell, and Core tests into `packages/agentic-science-core/` (`name = "agentic-science-core"`, `src/agentic_science_core/`).
  - *Verify:* `uv sync --extra dev`
- [ ] **T6-2: Extract `packages/vpi-physics/`** — Move Physics verifiers, `arxiv_client`, `latex_extractor`, `constraint_spec`, `triangulation`, `lemma_graph`, `prompts`, `scenarios`, `evals`, `domain_physics.js`, `Dockerfile.sandbox`, and VPI tests into `packages/vpi-physics/` (`name = "vpi-physics"`, depending on `agentic-science-core`, declaring `[project.entry-points."agentic_science.domains"]` and `[project.entry-points."agentic_science.sandbox_verifiers"]`).
  - *Verify:* `.venv/bin/pytest packages/vpi-physics/tests -m "not e2e"`
- [ ] **T6-3: Update Docker, Compose & reference docs** ([`Dockerfile`](../Dockerfile), [`docker-compose.yml`](../docker-compose.yml), [`docs/ARCHITECTURE.md`](ARCHITECTURE.md), [`docs/DEPLOYMENT.md`](DEPLOYMENT.md)) — Update container builds to layer `vpi-sandbox` on `asc-sandbox-base`, wire `ASC_DOMAIN=physics` / `ASC_SANDBOX_PLUGIN=physics`, and document the two-part `Agentic Science - Core` + Domain Plugin architecture.
  - *Verify:* `.venv/bin/pytest tests/unit/test_deployment_assets.py` (at its migrated path)
- [ ] **T6-4: Scaffold `packages/vibe-bio/` (Virtual Institute of Bio Engineering)** — Create minimal installable skeleton package `packages/vibe-bio/` with `pyproject.toml` (entry point `vibe = "vibe_bio.plugin:VibeDomainPlugin"`), `VibeDomainPlugin` stub, `BiosafetyPolicyGate` fail-closed stub, and `Dockerfile.sandbox` stub (`FROM asc-sandbox-base`, ready for `biopython`/`rdkit`/`cobra`).
  - *Verify:* `.venv/bin/python -c "from agentic_science_core.registry import load_domain_plugin; p = load_domain_plugin('vibe'); assert p.manifest.domain_id == 'vibe'"`
- [ ] **T6-5: Scaffold `packages/vci-chemistry/` (Chemistry)** — Create minimal installable skeleton package `packages/vci-chemistry/` with `pyproject.toml` (entry point `chemistry = "vci_chemistry.plugin:ChemistryDomainPlugin"`), `ChemistryDomainPlugin` stub, `ChemSafetyPolicyGate` fail-closed stub, and `Dockerfile.sandbox` stub (`FROM asc-sandbox-base`, ready for `rdkit`/`scipy`).
  - *Verify:* `.venv/bin/python -c "from agentic_science_core.registry import load_domain_plugin; p = load_domain_plugin('chemistry'); assert p.manifest.domain_id == 'chemistry'"`
- [ ] **T6-6: Bundle non-Python package assets (`static/`, `migrations/`) inside wheels via `importlib.resources`** ([`backend/app.py`](../backend/app.py), [`backend/persistence.py`](../backend/persistence.py)) — Move `static/` (including vendored KaTeX) and core `migrations/*.sql` under `packages/agentic-science-core/src/agentic_science_core/` (and `domain_physics.js` under `packages/vpi-physics/src/vpi_physics/static/`), replace `BASE_DIR / ...` path lookups with `importlib.resources.files(...)`, and verify built wheel archives include all `.sql`, `.html`, `.css`, `.js`, and KaTeX font/asset files.
  - *Verify:* `uv build --package agentic-science-core && python3 -m zipfile -l dist/agentic_science_core-*.whl | grep -E 'migrations/|static/vendor/katex/'`
- [ ] **T6-7: Configure PyPI metadata, SemVer pinning, `[tool.uv.sources]`, & CLI entrypoints** (`packages/*/pyproject.toml`) — Keep `agentic-science-core` dependencies lean (`fastapi`, `uvicorn`, `pydantic`, `httpx`, `pyjwt`, `python-dotenv` + optional `[postgres]`, `[metrics]`, `[scale]`, `[sandbox]` extras); keep domain compute deps (`sympy`/`scipy`/`mpmath`, `biopython`/`rdkit`/`cobra`) in each domain package pinned to `agentic-science-core>=0.1.0,<0.2.0` with `[tool.uv.sources] agentic-science-core = { workspace = true }` for local dev; add `[project.scripts]` console entrypoints (`asc-server`, `vpi-server`, `vibe-server`) and check PyPI name availability.
  - *Verify:* `uv sync --all-packages --extra dev`

---

## Phase 7 — Domain-Purity CI Guardrails & Final Verification

- [ ] **T7-1: Add automated Core Domain-Purity static test** (`packages/agentic-science-core/tests/unit/test_core_domain_purity.py`) — Add a `@pytest.mark.static` AST and source scanner walking every `.py` and `.js` file under `packages/agentic-science-core/src/` and failing CI if any import or forbidden domain identifier appears (`vpi_physics`, `vibe_bio`, `vci_chemistry`, `cadabra`, `lean4`, `arxiv`, `qcd`, `black_hole`, `uniprot`, `biopython`, `rdkit`, `cobra`).
  - *Verify:* `.venv/bin/pytest packages/agentic-science-core/tests/unit/test_core_domain_purity.py`
- [ ] **T7-2: Verify isolated `agentic-science-core` wheel build & test** — Build the `agentic-science-core` wheel, install it into a clean temporary virtualenv **without** `vpi-physics`, `vibe-bio`, or `vci-chemistry`, and execute Core's unit tests + Dummy-Plugin Phase 0–5 E2E suite to prove true standalone portability.
  - *Verify:* `uv build --package agentic-science-core` + isolated venv `pytest`
- [ ] **T7-3: Run full workspace regression & security sign-off** — Run lint, type-check, SAST, full pytest suite, and real-sandbox verification across the entire workspace (`agentic-science-core`, `vpi-physics`, `vibe-bio`, `vci-chemistry`) and confirm zero regressions before merging the refactor branch.
  - *Verify:* `.venv/bin/ruff check . && .venv/bin/mypy --cache-dir=/dev/null && .venv/bin/bandit -q -r packages -c pyproject.toml && VPI_TEST_REAL_VERIFY=1 .venv/bin/pytest`
- [ ] **T7-4: Verify separate wheel builds & TestPyPI / clean-venv installation** — Run `uv build --package agentic-science-core` and `uv build --package vpi-physics`, inspect `METADATA` inside both wheels to confirm zero local path references and clean SemVer dependency ranges, install both wheels into a fresh temporary virtualenv (or from TestPyPI), and smoke-test `vpi-server` + `GET /api/domain/manifest`.
  - *Verify:* `uv build --package agentic-science-core && uv build --package vpi-physics` + clean-venv `pip install dist/*.whl` smoke check
- [ ] **T7-5: Add GitHub Actions PyPI Trusted Publishing (OIDC) & OCI sandbox release workflow** (`.github/workflows/release.yml`) — Automate ordered publishing on version tags (`agentic-science-core` first, then `vpi-physics` / `vibe-bio` / `vci-chemistry` via `uv publish` with PyPI Trusted Publishing OIDC) paired with OCI sandbox container releases (`asc-sandbox-base`, `vpi-sandbox`, `vibe-sandbox`) to GHCR/Docker Hub.
  - *Verify:* Dry-run build & workflow validation against TestPyPI before first production tag.
