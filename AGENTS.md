# AGENTS.md

Instructions and repository invariants for coding agents working in **Virtual Physics Institute** (`virtual_physics_institute`).

## Overview

Virtual Physics Institute is a multi-agent theoretical and observational physics deliberation platform built on a 5-package `uv` workspace (`packages/*`):
- **Sandbox Runtime (`packages/agentic-science-sandbox/`)**: Minimal zero-egress AST/subprocess/container verification runtime and `SandboxVerifierRegistry` (`asc-sandbox`, zero `httpx`/`fastapi`/`python-dotenv`/domain dependencies).
- **Core Engine (`packages/agentic-science-core/`)**: Domain-agnostic FastAPI application (`create_app`), 6-phase (Phase 0–5) + UCT MCTS / Beam / Sequential Halving orchestrator, budget/LLM routing, SQLite/PostgreSQL persistence with `table_prefix`, fail-closed `SafetyPolicyGate`, bundled SQL migrations and manifest-driven `static/` UI via `importlib.resources` (`asc-server`).
- **Domain Plugins (`packages/vpi-physics/`, `packages/vibe-bio/`, `packages/vci-chemistry/`)**: Physics plugin (`vpi-server`, SymPy/Cadabra2/Lean4 verifiers, arXiv/LaTeX extraction, constraint specs, triangulation, lemma DAG, evals, `domain_physics.js`), VIBE bio-engineering DBTL plugin (`vibe-server`, 3-pillar bio-verification + sensitivity sweeps + RDKit SMILES/PAINS/Brenk + contradiction detection, Europe PMC JATS full-text XML extraction, 3 preset scenarios, 14-arm eval suite, `domain_bio.js`), and chemistry (`vci-server`) scaffold — all with fail-closed safety gates.
- **Compatibility Shims & Synced Root Assets (`backend/`, `sandbox_service/`, `static/`, `migrations/`)**: `backend/` and `sandbox_service/` are thin compatibility shims (`sys.modules` aliases / thin VPI wrappers). Root `static/` and `migrations/` are kept byte-for-byte synced with canonical package assets (no symlinks on Windows), enforced by CI (`test_root_static_and_migrations_stay_synced_with_packages`).

## Repository Layout

- `packages/agentic-science-sandbox/src/agentic_science_sandbox/` — Minimal verifier runtime (`sandbox.py`, `server.py`, `registry.py`, `models.py`, `scratchpad.py`, `env.py`, `cli.py`).
- `packages/agentic-science-core/src/agentic_science_core/` — Domain-agnostic FastAPI app (`app.py`), domain contracts & registry (`contracts.py`, `registry.py`, `safety.py`, `resources.py`), auth/OIDC (`auth_sessions.py`, `oidc.py`, `security.py`), LLM router (`llm_provider.py`), persistence (`persistence.py`), URL paper resolver (`paper_resolver.py`), MCTS (`mcts.py`), orchestrator (`orchestrator/`), evals runner (`evals/`), worker/pubsub (`worker.py`, `pubsub.py`), bundled `migrations/` (`001`–`017`), and bundled `static/` UI (excluding domain JS).
- `packages/vpi-physics/src/vpi_physics/` — `PhysicsDomainPlugin` (`plugin.py`, `cli.py`, `router.py`, `roster.py`, `seeds.py`, `scenarios.py`, `scoring.py`, `payloads.py`, `report_fallback.py`), physics verifiers (`verifiers/`), arXiv/LaTeX (`arxiv_client.py`, `arxiv_resolver.py`, `latex_extractor.py`), `constraint_spec.py`, `triangulation.py`, `lemma_graph.py`, `evals/`, and `static/domain_physics.js`.
- `packages/vibe-bio/` — Full VIBE bio-engineering plugin (`vibe-server`, `BiosafetyPolicyGate`, 3-pillar verifiers + sensitivity sweeps + RDKit PAINS/Brenk + contradiction detection, `bio_gateway/`, Europe PMC JATS XML `literature.py`, `mechanism_dag.py`, 3 preset scenarios, 14-arm `evals/`, `static/domain_bio.js`).
- `packages/vci-chemistry/` — Installable chemistry domain plugin scaffold (`vci-server`) with fail-closed `ChemSafetyPolicyGate`.
- `backend/`, `sandbox_service/` — Thin compatibility shims aliasing `agentic_science_core.*`, `agentic_science_sandbox.*`, and `vpi_physics.*` (plus VPI-defaulting wrappers in `backend/app.py`, `backend/evals/{baseline,runner}.py`, `backend/verifier.py`).
- `docker/` — All Dockerfiles and Compose manifests: `Dockerfile` (app), `Dockerfile.sandbox` (standalone VPI sandbox), `Dockerfile.sandbox-base` (minimal UBI9 `asc-sandbox-base`, non-root `65532:65532`), layered `Dockerfile.{vpi,vibe,vci}-sandbox`, `docker-compose.yml`, and `docker-compose.vibe.yml`. (`.dockerignore` remains at repo root for the build context.)
- `static/`, `migrations/` — Root compatibility copies synced with `packages/agentic-science-core/src/agentic_science_core/{static,migrations}` (plus `static/js/domain_physics.js` synced with `packages/vpi-physics/src/vpi_physics/static/domain_physics.js`).
- `tests/`, `packages/agentic-science-core/tests/`, `packages/vpi-physics/tests/` — All three are registered in `testpaths`; `unit`/`static` markers live in `*/unit/` and `integration`/`e2e` markers live in `*/integration/`.
- `benchmarks/` — Standalone opt-in dollar-consuming live ablation harness (`ablation_harness.py`, `README.md`), excluded from `pytest`.
- `scripts/` — Helper scripts such as `setup_native_provers.sh`.
- `docs/` — Architecture, authentication, deployment, Kubernetes, user guide, split baseline/tasks, and code review docs.

## Setup & Running Locally

```bash
uv sync --all-packages --extra dev   # Installs all 5 workspace packages + locked dev deps into .venv
                                     # Optional extras: --extra postgres, --extra metrics, --extra scale
.venv/bin/vpi-server                 # Or: .venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8090
```

- **CLI entrypoints**: `vpi-server` (physics), `asc-server` (requires `ASC_DOMAIN=<id>` when multiple plugins are installed), `asc-sandbox` (`ASC_SANDBOX_PLUGIN=physics`), `vibe-server`, `vci-server`.
- **External worker mode** (`ASC_WORKER_MODE=external` / `VPI_WORKER_MODE=external` + `ASC_REDIS_URL` / `VPI_REDIS_URL`):
  ```bash
  .venv/bin/python -m backend.worker
  ```
- **Environment variables**: `ASC_*` is the canonical prefix and takes precedence over legacy `VPI_*` fallbacks (via `agentic_science_sandbox.env.get_env`). `.env` is auto-loaded by `agentic_science_core/__init__.py` (re-exported by `backend/__init__.py`; override path with `ASC_ENV_FILE`/`VPI_ENV_FILE`, disable with `ASC_DISABLE_DOTENV=1`/`VPI_DISABLE_DOTENV=1`). Never commit `.env`, API keys, or tokens.

## Verification & CI Commands

Run the relevant checks before finishing any change:

- **Lint**: `.venv/bin/ruff check .`
  - Line length is `120`; `E501` and `UP042` are ignored in `pyproject.toml` — keep existing `class Foo(str, Enum)` definitions rather than converting to `StrEnum`.
- **Type-check**: `.venv/bin/mypy` (or `.venv/bin/mypy --platform linux` on Windows; covers all 5 `packages/*`, `backend/`, and `sandbox_service/`).
- **SAST**: `.venv/bin/bandit -q -r packages backend sandbox_service -c pyproject.toml`
  - Reviewed false positives must carry an inline `# nosec Bxxx` comment with the justification on the line above.
- **Fast tests (unit + static + integration)**: `.venv/bin/pytest -m "not e2e"`
- **Unit & static tests only**: `.venv/bin/pytest tests/unit packages/agentic-science-core/tests/unit packages/vpi-physics/tests/unit`
- **Full test suite**: `.venv/bin/pytest`
- **Real sandbox verification (no memoization cache)**: `VPI_TEST_REAL_VERIFY=1 .venv/bin/pytest`

## Testing Rules

- **Strict marker & folder pairing** (enforced at collection time in `tests/conftest.py`):
  - Every test must carry **exactly one** category marker: `unit`, `static`, `integration`, or `e2e`.
  - `unit` and `static` tests belong in `tests/unit/`; `integration` and `e2e` tests belong in `tests/integration/`.
- `asyncio_mode = "auto"` is enabled in `pyproject.toml`.
- `tests/conftest.py` sets `VPI_DISABLE_DOTENV=1` before importing `backend`; tests must never depend on a developer's local `.env`.

## Frontend & CSP Invariants

Enforced by `tests/unit/test_frontend_assets.py` and `tests/unit/test_phase2_frontend_security.py`:

- **No third-party assets**: `static/index.html` must not reference external CDN URLs. KaTeX is vendored in `static/vendor/katex/` and verified by SHA-384 hashes.
- **No inline scripts or event handlers**: Do not add inline `<script>` tags or inline `on*=` attributes anywhere in `static/`. Use `data-*` attributes with delegated event listeners in `static/js/`.
- **XSS prevention**: Escape all dynamic or LLM-supplied text and LaTeX interpolations with `escapeHtml(...)`, and sanitize URLs with `safeHttpUrl(...)`.
- **ES module layout**: `static/js/` must match `EXPECTED_JS_MODULES` in `tests/unit/test_frontend_assets.py` (9 modules: `api.js`, `chalkboard.js`, `domain_physics.js`, `main.js`, `map.js`, `mcts.js`, `report.js`, `sse.js`, `state.js`). Domain JS (`domain_physics.js`, canonical in `packages/vpi-physics/src/vpi_physics/static/domain_physics.js`) is loaded dynamically from `/static/domain/domain_physics.js` via `GET /api/domain/manifest` and must import `/static/js/state.js` (same-origin absolute path). Keep root `static/` synced with `packages/agentic-science-core/src/agentic_science_core/static/` (+ `domain_physics.js`).
- **SSE client (`static/js/sse.js`)**: Deduplicate incoming events by `ev.seq` (`if (ev.seq <= state.lastEventSeq) return;`) and close `EventSource` (`es.close()`) on terminal events (`session_completed`, `session_failed`, `session_cancelled`, `safety_gate_blocked`).

## Backend, Security & Domain Invariants

- **Authentication**: Unauthenticated loopback-only dev mode applies *only* when neither `VPI_API_TOKEN`/`VPI_API_TOKENS` nor OIDC is configured and no proxy forwarding headers are present; `TrustedHostGuardMiddleware` also restricts the `Host` header to `localhost`/`127.0.0.1`/`::1` in local mode (or `VPI_ALLOWED_HOSTS` when configured) to prevent DNS rebinding.
- **LLM routing & SSRF**: Custom `base_url` endpoints must pass `assert_endpoint_resolves_safely`. Server `*_API_KEY` env vars are only sent to vendor default endpoints or `VPI_ALLOWED_LLM_HOSTS`. Client-supplied API keys are never persisted. Per-request HTTP timeouts use `VPI_LLM_TIMEOUT_SECONDS` (default `120.0`, clamped `5..600`). LaTeX/code-heavy live calls use hybrid delimited blocks (`<<<BLOCK:...>>>`) outside JSON via `parse_delimited_response()` (with `use_delimited=True` omitting provider JSON-only API flags), while metadata calls use native `json_schema` structured outputs with hardened control-character validation + 1 parse retry, cross-provider truncation checks, and per-model Anthropic routing (`claude-sonnet-5-6` default; no `temperature` on Claude 5+ / 4.7+); live providers must never fall back to canned demo payloads.
- **Orchestrator quotas & errors**: Per-agent call quotas (`BudgetGuard`, supporting `equal` and `compute_heavy` 80/20 policies) and USD budgets are strict. Live-provider sessions are fail-closed via the consecutive-failure breaker (`VPI_LIVE_LLM_BREAKER_THRESHOLD` / `VPI_LIVE_LLM_FATAL_THRESHOLD`) and never replay demo blueprints (which are strictly for `benchmark` mode). Only user-written or user-approved Phase 0 specs earn `SPEC_VERIFIED` and `converged = True` (`CONVERGED_SPEC_VERIFIED`); non-spec passing scripts display as `Script Passed` (`UNCONFIRMED_CONSENSUS` at high score), and Phase 2 Referee emits `script_assessments` (`script_tests_claim`) penalizing irrelevant scripts. Intra-phase retries in Phases 1–4 skip already-completed agent work, and `mark_failed()` auto-compiles a zero-LLM-cost `is_incomplete=True` report (also available via `POST /api/sessions/{id}/partial-report`) without marking `COMPLETED`. Raise `PhaseExecutionError` for user-visible phase failures (triggers `pre_phase`/`pre_gen` rollback in `advance_one_phase()` and HTTP `502` on `/advance`) and `SandboxUnavailableError` for verifier sandbox outages (HTTP `503`).
- **SafetyPolicyGate**: Fail-closed safety checkpoints run in Phases 0, 2, and 5 via `session.plugin.safety_gate.evaluate(...)` and persist every verdict to `<prefix>safety_audit` (migration `017`). `SafetyGateBlockedError` sets `safety_blocked=True`, emits terminal `safety_gate_blocked`, suppresses `mark_failed()` partial-report auto-compilation, and blocks `POST /api/sessions/{id}/partial-report`.
- **Verification sandbox**: Never execute untrusted or LLM-generated Python, Lean, or Cadabra code inside the API process. Always route through `agentic_science_sandbox` / `vpi_physics.verifiers` (`sandbox.py`, container mode, or `asc-sandbox` / `sandbox_service`) and never weaken AST (`ast.MatchClass` blocked), `sys.meta_path`, or audit-hook (`os.posix_spawn*` prefix, `code.__new__`, `sys.settrace`/`setprofile`) restrictions, or native Lean (`include_str`, `@[init]`, `_root_`) / Cadabra (`gi_frame`) / sandbox token-scrubbing checks. Keep `vpi_physics/verifiers` importable without `agentic_science_core`, `fastapi`, `httpx`, or `python-dotenv` (minimal sandbox image invariant). `scipy` and `mpmath` are allowed, while `scipy.io`, `scipy.datasets`, `numpy.f2py`, `numpy.ctypeslib`, `numpy.testing`, `sympy.printing.preview`, `sympy.utilities.runtests`, and `sympy.interactive` must stay blocked; keep `OPENBLAS_MAIN_FREE=1` and `VECLIB_MAXIMUM_THREADS=1` set in sandbox env and container args.
- **arXiv LaTeX extraction**: Keep SSRF host/redirect validation with DNS-pinned dialing (`vpi_pinned_ip`) and bounded HTTP streaming (`client.stream`), and extract archives strictly in memory via lazy streaming (`tarfile.open(..., mode="r|")` + `_BoundedReadStream` + `MAX_TAR_MEMBERS` + `tar.extractfile()`, never `tar.getmembers()`, `tar.extractall()`, or `tar.extract()`), preserving archive and decompressed TeX size caps.
- **Database migrations**: Add schema changes as sequentially numbered SQL files in **both** `packages/agentic-science-core/src/agentic_science_core/migrations/` and root `migrations/` (kept byte-for-byte synced by CI, SQLite + PostgreSQL compatible, using `vpi_` table names rewritten by `table_prefix`), and add a verbatim-matching `_FALLBACK_*_DDL` constant registered in `packages/agentic-science-core/src/agentic_science_core/persistence.py::_load_migration_files()`. Domain seed data belongs in `domain_plugin.seed_defaults(store)`, not core SQL migrations.

## Reference Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — System topology, ADRs, and module map
- [`docs/AUTHENTICATION.md`](docs/AUTHENTICATION.md) — OIDC, opaque sessions, and service tokens
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — Docker Compose, PostgreSQL, nginx, limits, and observability
- [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) — End-user guide and research playbook
- [`docs/CODE_REVIEW_CHECKLIST.md`](docs/CODE_REVIEW_CHECKLIST.md) — Tracked code quality and architecture review items
