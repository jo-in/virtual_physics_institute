# Agentic Science - Core Split — Phase 0 Baseline & Contract Snapshot

This document records the locked Phase 0 pre-flight decisions, unmodified CI baseline, and public contract snapshots (`T0-1`, `T0-2`, `T0-3`) for splitting `virtual_physics_institute` into `agentic-science-core` + domain plugins (`vpi-physics`, `vibe-bio`, `vci-chemistry`).

- **Tracking Epic:** [#9](https://github.com/jo-in/virtual_physics_institute/issues/9) | **Phase 0 Issue:** [#10](https://github.com/jo-in/virtual_physics_institute/issues/10)
- **Master Checklist:** [`AGENTIC_SCIENCE_CORE_SPLIT_TASKS.md`](AGENTIC_SCIENCE_CORE_SPLIT_TASKS.md)
- **Migration Branch:** `refactor/agentic-science-core-split`
- **Locked Baseline Commit:** `7c0c24a` (`main` after PR #7 + PR #8)

---

## 1. Locked Unmodified CI Baseline (`T0-1`)

`.venv` was synced with `uv sync --extra dev` (upgrading `mypy` from `2.4.1` to `2.5.0` to match `pyproject.toml`). All four Standard Verification Gate checks passed on unmodified commit `7c0c24a`:

| Check | Tool Version | Command | Result |
| :--- | :--- | :--- | :--- |
| **Lint** | `ruff 0.17.7` | `.venv/bin/ruff check .` | `All checks passed!` |
| **Type-check** | `mypy 2.5.0` | `.venv/bin/mypy --cache-dir=/dev/null` | `Success: no issues found in 54 source files` |
| **SAST** | `bandit 1.9.4` | `.venv/bin/bandit -q -r backend sandbox_service -c pyproject.toml` | `0 issues` (reviewed `# nosec` annotations only) |
| **Fast Tests** | `pytest 9.2.0` (`Python 3.13.12`) | `.venv/bin/pytest -m "not e2e"` | **784 passed**, 5 skipped (optional native provers / Postgres), 20 deselected (`e2e`), **0 failed** |

---

## 2. Pre-Flight Architectural Decisions (`T0-2`)

### 2.1 Packaging & Workspace Layout
- **Decision:** Start as a `uv` workspace monorepo (`[tool.uv.workspace] members = ["packages/*"]`) containing **five independently publishable wheels**:
  - `packages/agentic-science-sandbox/` (`agentic-science-sandbox`, import path `agentic_science_sandbox`) — minimal zero-egress sandbox runtime (`pydantic`, `starlette`, `uvicorn` only; preserves `Dockerfile.sandbox`'s build-time invariant that `httpx`, `fastapi`, and `python-dotenv` are never installed inside sandbox containers).
  - `packages/agentic-science-core/` (`agentic-science-core`, import path `agentic_science_core`) — domain-agnostic engine, frontend shell, and core SQL migrations, depending on `agentic-science-sandbox>=0.1.0,<0.2.0`.
  - `packages/vpi-physics/` (`vpi-physics`, import path `vpi_physics`) — physics domain plugin + physics sandbox verifiers (`sympy`, `cadabra2`, `lean4`), depending on `agentic-science-core>=0.1.0,<0.2.0` and `agentic-science-sandbox>=0.1.0,<0.2.0`.
  - `packages/vibe-bio/` (`vibe-bio`) and `packages/vci-chemistry/` (`vci-chemistry`) — installable domain scaffolds with fail-closed safety gate stubs.
- Local development uses `[tool.uv.sources]` workspace overrides while built wheels carry clean SemVer dependency ranges with zero local path references.

### 2.2 Database `table_prefix` Policy
- **Decision (updated with post-PR #18 actuals):** Parameterize `PersistenceStore(table_prefix=...)` in Core:
  - `vpi-physics` (`PhysicsDomainPlugin`, `namespace_prefix="vpi"`) uses `table_prefix="vpi_"` (and bare `PersistenceStore()` keeps `DEFAULT_TABLE_PREFIX = "vpi_"` for backward compatibility with existing VPI installs/tests).
  - `vibe-bio` uses `table_prefix="vibe_"` (`namespace_prefix="vibe"`) and `vci-chemistry` uses `table_prefix="vci_"` (`namespace_prefix="vci"`).

### 2.3 Schema & Migration Inventory (Pre-Split Baseline → Post-PR #18 State)
At baseline `7c0c24a`, `migrations/` contained **16 migrations (`001`–`016`)** managing **12 tables**. Post-PR #18, Core bundles **17 migrations (`001`–`017`)** managing **13 tables** (synced with root `migrations/`), adding `017_domain_id_and_safety_audit.sql` (`domain_id` + `<prefix>safety_audit`), and physics seed rows were moved out of `005`/`006`/`007`/`009`/`015` into `vpi_physics/seeds.py`:

| Migration | Schema / Seed Operations | Phase 4 Split Notes |
| :--- | :--- | :--- |
| `001_initial_schema.sql` | `CREATE TABLE vpi_sessions, vpi_world_events, vpi_budget_ledger, vpi_mcts_checkpoints` | Core schema (`<prefix>*`) |
| `002_indexes.sql` | Indexes on core tables | Core schema |
| `003_budget_usage_columns.sql` | `ALTER TABLE vpi_budget_ledger` (token/cost columns) | Core schema |
| `004_session_owner_id.sql` | `ALTER TABLE vpi_sessions` (`owner_id`) | Core schema |
| `005_researcher_roster.sql` | `CREATE TABLE vpi_researchers`; `INSERT` default physics roster | Split seed rows -> `PhysicsDomainPlugin.seed_defaults()` (`T4-2`) |
| `006_researcher_roles.sql` | `ALTER TABLE vpi_researchers` (`role`); `UPDATE` default physics agent roles | Keep `ALTER TABLE` in Core; move default role updates -> `PhysicsDomainPlugin.seed_defaults()` (`T4-2`) |
| `007_projects.sql` | `CREATE TABLE vpi_projects`; `ALTER TABLE vpi_sessions`; `INSERT` default physics projects | Split seed rows -> `PhysicsDomainPlugin.seed_defaults()` (`T4-2`) |
| `008_auth_sessions.sql` | `CREATE TABLE vpi_auth_sessions, vpi_oidc_login_state` | Core schema |
| `009_qcd_vacuum_dark_energy.sql` | `INSERT INTO vpi_projects` (QCD vacuum project) | Move seed -> `PhysicsDomainPlugin.seed_defaults()` (`T4-2`) |
| `010_project_search_mode.sql` | `ALTER TABLE vpi_projects` (`search_mode`) | Core schema |
| `011_project_references.sql` | `CREATE TABLE vpi_project_references` | Core schema |
| `012_lemma_graph.sql` | `CREATE TABLE vpi_lemma_graphs, vpi_lemma_nodes` | Core EvidenceDAG schema (or plugin `extra_migrations`) |
| `013_reference_extractions.sql` | `CREATE TABLE vpi_reference_extractions` | Core / plugin reference extraction store |
| `014_session_agent_count.sql` | `ALTER TABLE vpi_sessions` (`agent_count`) | Core schema |
| `015_tier2_live_projects.sql` | `ALTER TABLE vpi_projects` (`requires_live_llm`); `INSERT` Tier-2 physics projects | Keep `ALTER TABLE` in Core; split seed rows -> `PhysicsDomainPlugin.seed_defaults()` (`T4-2`) |
| `016_mcts_intrinsic_value.sql` | `ALTER TABLE vpi_mcts_checkpoints` (`intrinsic_value`) | Core schema |

> **Migration Numbering Note:** Because `014`, `015`, and `016` already exist on `main`, Phase 4 (`T4-1`) must add **`migrations/017_domain_id_and_safety_audit.sql`** (with matching `_FALLBACK_*_DDL` in `backend/persistence.py`), not `014`. Both `PersistenceStore` and `AuthSessionStore` must honor `table_prefix` via a regex-validated (`^[a-z][a-z0-9_]*$`) `_table(name)` helper.

### 2.4 Non-Env Runtime Identifier & Legacy Column Policy
- **Decision:** Consolidate non-env `vpi_*` runtime identifiers under a single `namespace_prefix` on `DomainManifest` (`"vpi"` for `vpi-physics`, `"vibe"` for `vibe-bio`, `"vci"` for `vci-chemistry`, `"asc"` default for standalone Core):
  - Database tables (`{prefix}_*`) across `PersistenceStore` and `AuthSessionStore`.
  - Prometheus metrics (`{prefix}_*`) in `backend/metrics.py`.
  - Auth cookies (`{prefix}_session`, `{prefix}_oidc_bind`, `{prefix}_token`) in `backend/security.py` and `backend/app.py`.
  - Redis pub/sub channels (`{prefix}_events_{session_id}`) in `backend/pubsub.py`.
  - Worker advisory lock, job queue, and cancel keys (`{prefix}:{session_id}`, `{prefix}:lock:*`, `{prefix}:jobs:*`, `{prefix}:cancel:*`) in `backend/worker.py`.
  - This guarantees zero breaking changes for existing VPI Prometheus dashboards, logged-in browser sessions, and Redis/worker deployments while keeping Core domain-neutral.
- **Legacy SQL Columns (`001`–`016`):** Do **not** rename existing physics-named columns (`vpi_lemma_nodes.sympy_code`, `vpi_project_references.arxiv_id`, `vpi_reference_extractions.arxiv_id`, `vpi_projects.symmetries`) in-place, avoiding destructive SQLite table rebuilds on existing VPI databases; treat `012`/`013` as optional/domain tables and preserve the `007_projects.sql` pre-007 preset-session backfill inside `PhysicsDomainPlugin.seed_defaults(store)`.

---

## 3. Public Environment Variable Contract (`T0-3`)

All **75 runtime `VPI_*` environment variables** (plus **1 test-only variable**, `VPI_TEST_REAL_VERIFY`) must remain transparently supported via `get_env(key, default, legacy_prefix="VPI_")` (`T1-1`), which checks `ASC_<KEY>` first and falls back to `VPI_<KEY>`.

*Exclusion note:* `VPI_RES_` in `backend/evals/grader.py` (`__VPI_RES_<hex>__:`) is an internal stdout extraction delimiter, not an environment variable.

| Legacy Variable (`VPI_*`) | Canonical Variable (`ASC_*`) | Scope | Defining Files | Default / Notes |
| :--- | :--- | :--- | :--- | :--- |
| `VPI_ALLOWED_HOSTS` | `ASC_ALLOWED_HOSTS` | Core | `backend/security.py` | Empty (loopback-only when unset) |
| `VPI_ALLOWED_LLM_HOSTS` | `ASC_ALLOWED_LLM_HOSTS` | Core | `backend/security.py` | Empty (vendor default endpoints only) |
| `VPI_ALLOW_INSECURE_VERIFIER_URL` | `ASC_ALLOW_INSECURE_VERIFIER_URL` | Sandbox | `backend/provers/sandbox.py`, `sandbox_service/server.py` | `0` (`1` allows `http://` verifier URL in prod) |
| `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER` | `ASC_ALLOW_UNSAFE_SUBPROCESS_VERIFIER` | Sandbox | `backend/app.py`, `backend/provers/sandbox.py` | `0` (break-glass subprocess mode in prod) |
| `VPI_ANTHROPIC_MAX_TOKENS` | `ASC_ANTHROPIC_MAX_TOKENS` | Core | `backend/llm_provider.py` | `16384` |
| `VPI_API_TOKEN` | `ASC_API_TOKEN` | Core | `backend/app.py`, `backend/security.py` | Empty (dev loopback mode if no OIDC) |
| `VPI_API_TOKENS` | `ASC_API_TOKENS` | Core | `backend/security.py` | Empty (multi-token principal mapping) |
| `VPI_AUTH_SESSION_IDLE_MINUTES` | `ASC_AUTH_SESSION_IDLE_MINUTES` | Core | `backend/auth_sessions.py` | `120` |
| `VPI_AUTH_SESSION_MAX_HOURS` | `ASC_AUTH_SESSION_MAX_HOURS` | Core | `backend/auth_sessions.py` | `8` |
| `VPI_BEARER_AUTH_FAILURES_PER_MINUTE` | `ASC_BEARER_AUTH_FAILURES_PER_MINUTE` | Core | `backend/security.py` | `20` |
| `VPI_CONTAINER_RUNTIME` | `ASC_CONTAINER_RUNTIME` | Sandbox | `backend/provers/sandbox.py` | Auto-detect (`docker` / `podman`) |
| `VPI_COOKIE_SECURE` | `ASC_COOKIE_SECURE` | Core | `backend/security.py` | `auto` |
| `VPI_DATABASE_URL` | `ASC_DATABASE_URL` | Core | `backend/persistence.py` | SQLite default path |
| `VPI_DB_POOL_MAX` | `ASC_DB_POOL_MAX` | Core | `backend/persistence.py` | `DEFAULT_DB_POOL_MAX` |
| `VPI_DB_POOL_MIN` | `ASC_DB_POOL_MIN` | Core | `backend/persistence.py` | `DEFAULT_DB_POOL_MIN` |
| `VPI_DEFAULT_MAX_USD_BUDGET` | `ASC_DEFAULT_MAX_USD_BUDGET` | Core | `backend/run_limits.py` | `DEFAULT_USD_BUDGET` |
| `VPI_DISABLE_DOTENV` | `ASC_DISABLE_DOTENV` | Core | `backend/__init__.py` | `0` (`1` disables `.env` auto-load; set in `tests/conftest.py`) |
| `VPI_ENABLE_DOCS` | `ASC_ENABLE_DOCS` | Core | `backend/security.py` | Disabled in prod, enabled in dev |
| `VPI_ENABLE_METRICS` | `ASC_ENABLE_METRICS` | Core | `backend/metrics.py` | `1` |
| `VPI_ENV` | `ASC_ENV` | Core | `backend/logging_config.py`, `backend/provers/sandbox.py`, `backend/security.py`, `sandbox_service/server.py` | Empty (`production` enables prod hardening) |
| `VPI_ENV_FILE` | `ASC_ENV_FILE` | Core | `backend/__init__.py` | `.env` in repo root |
| `VPI_LEAN_TIMEOUT_SECONDS` | `ASC_LEAN_TIMEOUT_SECONDS` | Physics | `backend/provers/sandbox.py` | `45` (physics Lean 4 verifier timeout) |
| `VPI_LIVE_LLM_BREAKER_THRESHOLD` | `ASC_LIVE_LLM_BREAKER_THRESHOLD` | Core | `backend/orchestrator/session.py` | `3` |
| `VPI_LIVE_LLM_FATAL_THRESHOLD` | `ASC_LIVE_LLM_FATAL_THRESHOLD` | Core | `backend/orchestrator/session.py` | `2` |
| `VPI_LLM_MAX_RETRIES` | `ASC_LLM_MAX_RETRIES` | Core | `backend/llm_provider.py` | `2` |
| `VPI_LLM_TIMEOUT_SECONDS` | `ASC_LLM_TIMEOUT_SECONDS` | Core | `backend/llm_provider.py` | `120.0` (clamped `5..600`) |
| `VPI_LOG_FORMAT` | `ASC_LOG_FORMAT` | Core | `backend/logging_config.py` | `json` in prod, text in dev |
| `VPI_LOG_LEVEL` | `ASC_LOG_LEVEL` | Core | `backend/logging_config.py` | `INFO` |
| `VPI_MAX_ACTIVE_RUNS_GLOBAL` | `ASC_MAX_ACTIVE_RUNS_GLOBAL` | Core | `backend/run_limits.py` | `DEFAULT_MAX_ACTIVE_RUNS_GLOBAL` |
| `VPI_MAX_ACTIVE_RUNS_PER_USER` | `ASC_MAX_ACTIVE_RUNS_PER_USER` | Core | `backend/run_limits.py` | `DEFAULT_MAX_ACTIVE_RUNS_PER_USER` |
| `VPI_MAX_CACHED_SESSIONS` | `ASC_MAX_CACHED_SESSIONS` | Core | `backend/app.py` | In-memory LRU cap |
| `VPI_MAX_CONCURRENT_VERIFICATIONS` | `ASC_MAX_CONCURRENT_VERIFICATIONS` | Sandbox | `backend/provers/suite.py` | Verifier concurrency semaphore |
| `VPI_MAX_REQUEST_BODY_BYTES` | `ASC_MAX_REQUEST_BODY_BYTES` | Core | `backend/security.py` | Request body size limit |
| `VPI_MAX_SSE_PER_SESSION` | `ASC_MAX_SSE_PER_SESSION` | Core | `backend/orchestrator/session.py` | Concurrent SSE subscriber cap |
| `VPI_MAX_USD_BUDGET` | `ASC_MAX_USD_BUDGET` | Core | `backend/run_limits.py` | `DEFAULT_MAX_USD_BUDGET` |
| `VPI_MODEL_PRICING_JSON` | `ASC_MODEL_PRICING_JSON` | Core | `backend/budget.py` | Empty (override pricing table JSON) |
| `VPI_NUMERIC_TIMEOUT_SECONDS` | `ASC_NUMERIC_TIMEOUT_SECONDS` | Sandbox | `backend/provers/sandbox.py` | `30` (scratchpad/numeric timeout) |
| `VPI_OIDC_ADMIN_GROUPS` | `ASC_OIDC_ADMIN_GROUPS` | Core | `backend/oidc.py` | Empty |
| `VPI_OIDC_ALLOWED_GROUPS` | `ASC_OIDC_ALLOWED_GROUPS` | Core | `backend/oidc.py` | Empty |
| `VPI_OIDC_CLIENT_ID` | `ASC_OIDC_CLIENT_ID` | Core | `backend/oidc.py` | Required when OIDC enabled |
| `VPI_OIDC_CLIENT_SECRET` | `ASC_OIDC_CLIENT_SECRET` | Core | `backend/oidc.py` | Empty (public PKCE if unset) |
| `VPI_OIDC_GROUPS_CLAIM` | `ASC_OIDC_GROUPS_CLAIM` | Core | `backend/oidc.py` | `groups` |
| `VPI_OIDC_ISSUER` | `ASC_OIDC_ISSUER` | Core | `backend/oidc.py`, `backend/security.py` | Empty (enables OIDC when set) |
| `VPI_OIDC_REDIRECT_URI` | `ASC_OIDC_REDIRECT_URI` | Core | `backend/oidc.py` | Required when OIDC enabled |
| `VPI_OIDC_SCOPES` | `ASC_OIDC_SCOPES` | Core | `backend/oidc.py` | `openid profile email` |
| `VPI_OIDC_USER_ID_CLAIM` | `ASC_OIDC_USER_ID_CLAIM` | Core | `backend/oidc.py` | `sub` |
| `VPI_OLLAMA_BASE_URL` | `ASC_OLLAMA_BASE_URL` | Core | `backend/security.py` | Empty |
| `VPI_RATE_LIMIT_FAIL_MODE` | `ASC_RATE_LIMIT_FAIL_MODE` | Core | `backend/security.py` | Per-limiter default (`closed`/`open`) |
| `VPI_REDIS_URL` | `ASC_REDIS_URL` | Core | `backend/app.py`, `backend/pubsub.py`, `backend/security.py`, `backend/worker.py` | Empty |
| `VPI_REQUIRE_CONTAINER_SANDBOX` | `ASC_REQUIRE_CONTAINER_SANDBOX` | Sandbox | `backend/provers/sandbox.py` | `0` |
| `VPI_SANDBOX_AUTH_TOKEN` | `ASC_SANDBOX_AUTH_TOKEN` | Sandbox | `backend/provers/sandbox.py`, `sandbox_service/server.py` | Empty |
| `VPI_SANDBOX_AUTH_TOKEN_FILE` | `ASC_SANDBOX_AUTH_TOKEN_FILE` | Sandbox | `backend/provers/sandbox.py`, `sandbox_service/server.py` | Empty |
| `VPI_SANDBOX_BREAKER_THRESHOLD` | `ASC_SANDBOX_BREAKER_THRESHOLD` | Core | `backend/orchestrator/session.py` | `3` |
| `VPI_SANDBOX_HEALTH_PORT` | `ASC_SANDBOX_HEALTH_PORT` | Sandbox | `sandbox_service/__main__.py`, `sandbox_service/server.py` | `8092` |
| `VPI_SANDBOX_HOST` | `ASC_SANDBOX_HOST` | Sandbox | `sandbox_service/server.py` | `0.0.0.0` |
| `VPI_SANDBOX_MAX_CONCURRENT` | `ASC_SANDBOX_MAX_CONCURRENT` | Sandbox | `sandbox_service/server.py` | `4` |
| `VPI_SANDBOX_MAX_CONCURRENT_NATIVE` | `ASC_SANDBOX_MAX_CONCURRENT_NATIVE` | Sandbox | `sandbox_service/server.py` | `1` |
| `VPI_SANDBOX_MAX_REQUESTS` | `ASC_SANDBOX_MAX_REQUESTS` | Sandbox | `sandbox_service/server.py` | `0` (unlimited) |
| `VPI_SANDBOX_PORT` | `ASC_SANDBOX_PORT` | Sandbox | `sandbox_service/__main__.py`, `sandbox_service/server.py` | `8091` |
| `VPI_SANDBOX_TLS_CERT_FILE` | `ASC_SANDBOX_TLS_CERT_FILE` | Sandbox | `sandbox_service/server.py` | Empty |
| `VPI_SANDBOX_TLS_CLIENT_CA_FILE` | `ASC_SANDBOX_TLS_CLIENT_CA_FILE` | Sandbox | `sandbox_service/server.py` | Empty |
| `VPI_SANDBOX_TLS_KEY_FILE` | `ASC_SANDBOX_TLS_KEY_FILE` | Sandbox | `backend/provers/sandbox.py`, `sandbox_service/server.py` | Empty |
| `VPI_SANDBOX_UNLINK_TOKEN_FILE` | `ASC_SANDBOX_UNLINK_TOKEN_FILE` | Sandbox | `sandbox_service/server.py` | `0` |
| `VPI_SESSIONS_PER_MINUTE` | `ASC_SESSIONS_PER_MINUTE` | Core | `backend/security.py` | `10` |
| `VPI_SESSION_RETENTION_DAYS` | `ASC_SESSION_RETENTION_DAYS` | Core | `backend/persistence.py` | Empty (no auto-prune) |
| `VPI_SYMPY_TIMEOUT_SECONDS` | `ASC_SYMPY_TIMEOUT_SECONDS` | Physics | `backend/provers/sandbox.py` | `15` (physics SymPy/Cadabra verifier timeout) |
| `VPI_TEST_REAL_VERIFY` | `ASC_TEST_REAL_VERIFY` | Test | `tests/conftest.py`, `tests/unit/test_deployment_assets.py` | `0` (`1` disables test verification memoization) |
| `VPI_TRUSTED_PROXIES` | `ASC_TRUSTED_PROXIES` | Core | `backend/security.py` | Empty |
| `VPI_TRUST_PROXY_HEADERS` | `ASC_TRUST_PROXY_HEADERS` | Core | `backend/security.py` | `0` |
| `VPI_VERIFIER_CA_BUNDLE` | `ASC_VERIFIER_CA_BUNDLE` | Sandbox | `backend/provers/remote_client.py` | Empty |
| `VPI_VERIFIER_CLIENT_CERT` | `ASC_VERIFIER_CLIENT_CERT` | Sandbox | `backend/provers/remote_client.py` | Empty |
| `VPI_VERIFIER_CLIENT_KEY` | `ASC_VERIFIER_CLIENT_KEY` | Sandbox | `backend/provers/remote_client.py` | Empty |
| `VPI_VERIFIER_IMAGE` | `ASC_VERIFIER_IMAGE` | Sandbox | `backend/provers/sandbox.py` | `DEFAULT_VERIFIER_IMAGE` |
| `VPI_VERIFIER_MODE` | `ASC_VERIFIER_MODE` | Sandbox | `backend/provers/sandbox.py`, `sandbox_service/server.py` | Auto (`remote`/`container`/`subprocess`) |
| `VPI_VERIFIER_URL` | `ASC_VERIFIER_URL` | Sandbox | `backend/provers/remote_client.py`, `backend/provers/sandbox.py` | Empty |
| `VPI_WORKER_MODE` | `ASC_WORKER_MODE` | Core | `backend/app.py`, `backend/worker.py` | `inline` (`external` requires Redis) |

**New Core variables introduced during the split:** `ASC_DOMAIN` (selects domain plugin via `agentic_science.domains` entry points; in Core `registry.py`, when multiple plugins are installed and `ASC_DOMAIN` is unset, `load_domain_plugin()` raises `PluginNotFoundError` — `vpi-server` and the `backend/app.py` shim default to Physics) and `ASC_SANDBOX_PLUGIN` (selects sandbox verifier plugin via `agentic_science.sandbox_verifiers` entry points). *(Post-split note: canonical defining files moved from `backend/*` and `sandbox_service/*` into `packages/{agentic-science-core,agentic-science-sandbox,vpi-physics}/`, with `backend/` and `sandbox_service/` retained as thin compatibility shims.)*

---

## 4. REST API & Sandbox HTTP Contract (`T0-3`)

### 4.1 Main FastAPI Application (`agentic_science_core/app.py` + `vpi_physics/router.py` — 42 API/health routes + `/` + `/static` + `/static/domain`)

| Method | Path | Router / Auth | Handler | Target Owner |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/` | Public (`serve_index`) | `serve_index` | Core (manifest-driven shell) |
| `MOUNT` | `/static` | Public (`StaticFiles`) | `StaticFiles` | Core + plugin static assets |
| `GET` | `/healthz` | `public_api` | `healthz` | Core |
| `GET` | `/readyz` | `public_api` | `readyz` | Core |
| `GET` | `/api/admin/readiness` | `api` (auth) | `readiness_details` | Core |
| `GET` | `/metrics` | `api` (auth) | `get_metrics` | Core |
| `GET` | `/api/auth/status` | `public_api` | `auth_status` | Core |
| `POST` | `/api/auth/login` | `public_api` (rate-limited) | `auth_login` | Core |
| `GET` | `/api/auth/oidc/login` | `public_api` | `oidc_login` | Core |
| `GET` | `/api/auth/oidc/callback` | `public_api` | `oidc_callback` | Core |
| `POST` | `/api/auth/logout` | `public_api` | `auth_logout` | Core |
| `GET` | `/api/researchers` | `api` | `list_researchers` | Core |
| `POST` | `/api/researchers` | `api` | `create_or_update_researcher` | Core |
| `DELETE` | `/api/researchers/{agent_id}` | `api` | `delete_researcher` | Core |
| `POST` | `/api/researchers/restore-defaults` | `api` | `restore_default_researchers` | Core (delegates to plugin) |
| `GET` | `/api/projects` | `api` | `list_projects` | Core |
| `POST` | `/api/projects` | `api` | `create_project` | Core |
| `PATCH` | `/api/projects/{project_id}` | `api` | `update_project` | Core |
| `DELETE` | `/api/projects/{project_id}` | `api` | `delete_project` | Core |
| `GET` | `/api/projects/{project_id}/references` | `api` | `list_project_references` | Core |
| `POST` | `/api/projects/{project_id}/references` | `api` | `add_project_reference` | Core |
| `GET` | `/api/projects/{project_id}/references/{reference_id}/extraction` | `api` | `get_project_reference_extraction` | Physics plugin (`extra_routers`) |
| `POST` | `/api/projects/{project_id}/references/{reference_id}/extract` | `api` | `extract_project_reference_latex` | Physics plugin (`extra_routers`) |
| `DELETE` | `/api/projects/{project_id}/references/{reference_id}` | `api` | `delete_project_reference` | Core |
| `DELETE` | `/api/sessions/{session_id}/papers` | `api` | `delete_session_paper` | Core |
| `GET` | `/api/presets` | `api` | `get_presets` | Core (delegates to plugin) |
| `GET` | `/api/provers` | `api` | `get_provers` | Core (delegates to verifier registry) |
| `POST` | `/api/llm/test` | `api` | `test_llm_endpoint` | Core |
| `GET` | `/api/storage` | `api` | `get_storage` | Core |
| `GET` | `/api/sessions` | `api` | `list_persisted_sessions` | Core |
| `POST` | `/api/sessions` | `api` (rate-limited) | `create_session` | Core |
| `GET` | `/api/sessions/{session_id}` | `api` | `get_session` | Core |
| `POST` | `/api/sessions/{session_id}/advance` | `api` | `advance_session` | Core |
| `POST` | `/api/sessions/{session_id}/cancel` | `api` | `cancel_session` | Core |
| `POST` | `/api/sessions/{session_id}/resume` | `api` | `resume_persisted_session` | Core |
| `POST` | `/api/sessions/{session_id}/partial-report` | `api` | `compile_partial_report` | Core |
| `GET` | `/api/sessions/{session_id}/tree` | `api` | `get_mcts_tree` | Core |
| `POST` | `/api/sessions/{session_id}/mcts-rollout` | `api` | `trigger_mcts_rollouts` | Core |
| `POST` | `/api/sessions/{session_id}/fork` | `api` | `fork_checkpoint_branch` | Core |
| `POST` | `/api/sessions/{session_id}/directive` | `api` | `post_directive` | Core |
| `POST` | `/api/sessions/{session_id}/constraint-spec/approve` | `api` | `approve_session_constraint_spec` | Core (spec approval hook) |
| `GET` | `/api/sessions/{session_id}/report.md` | `api` | `download_report_markdown` | Core |
| `GET` | `/api/sessions/{session_id}/events` | `api` (SSE) | `stream_session_events` | Core |

**Shipped in Phase 4 (`T4-3`):** `GET /api/domain/manifest` (`public_api`, returning `domain_plugin.manifest.model_dump()`) and `MOUNT /static/domain` (serving plugin static assets such as `domain_physics.js`).

### 4.2 Standalone Sandbox Service (`agentic_science_sandbox/server.py` — 5 routes)

| Method | Path | Port / Scope | Handler | Target Owner |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/livez` | Main + Health port | `livez_endpoint` | Sandbox runtime (stays `200` while draining) |
| `GET` | `/healthz` | Main + Health port | `healthz_endpoint` | Sandbox runtime (`readyz` alias) |
| `GET` | `/readyz` | Main + Health port | `readyz_endpoint` | Sandbox runtime (`503` while draining) |
| `GET` | `/toolchains` | Main port (auth) | `toolchains_endpoint` | Sandbox runtime (via `SandboxVerifierRegistry`) |
| `POST` | `/v1/verify` | Main port (auth) | `verify_endpoint` | Sandbox runtime (routes `prover: str` via registry) |

---

## 5. SSE Event Contract (`T0-3`)

Streamed via `GET /api/sessions/{session_id}/events` (`WorldEvent` with monotonic `seq`, `event_type`, `payload`).

- **Client deduplication invariant (`static/js/sse.js`):** `if (ev.seq <= state.lastEventSeq) return;`
- **Terminal events (must close `EventSource` via `es.close()`):** `session_completed`, `session_failed`, `session_cancelled`, `safety_gate_blocked`.
- **Parity check:** All **38 event types** (36 baseline + 2 Phase 5 safety-gate events) have 1:1 parity between Core emitters and `static/js/sse.js` handlers:

| Category | Event Types |
| :--- | :--- |
| **Core Session, Lifecycle & Safety (12)** | `phase_changed`, `agent_moved`, `budget_updated`, `chair_directive_added`, `llm_fallback`, `partial_report_ready`, `synthesis_ready`, `safety_gate_warning`, `safety_gate_blocked` *(terminal)*, `session_completed` *(terminal)*, `session_failed` *(terminal)*, `session_cancelled` *(terminal)* |
| **Core Deliberation & Search (12)** | `proposal_posted`, `critique_posted`, `repair_skipped`, `scholar_patch_applied`, `vote_tallied`, `mcts_node_selected`, `mcts_tree_updated`, `mcts_branch_forked`, `beam_search_step`, `beam_pruned`, `halving_round_completed`, `scratchpad_executed` |
| **Core Verification & Evidence (9)** | `constraint_spec_approved`, `constraint_spec_frozen`, `constraint_spec_evaluated`, `verification_completed`, `verification_unavailable`, `verification_audited`, `adversarial_verification_completed`, `final_verification_signed_off`, `manuscript_signed_off` |
| **Domain / Physics-Specific (5)** | `arxiv_loaded`, `arxiv_fetch_failed`, `lemma_graph_planned`, `lemma_verified`, `triangulation_completed` |
