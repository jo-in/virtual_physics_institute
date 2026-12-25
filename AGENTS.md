# AGENTS.md

Instructions and repository invariants for coding agents working in **Virtual Physics Institute** (`virtual_physics_institute`).

## Overview

Virtual Physics Institute is a multi-agent theoretical and observational physics deliberation platform consisting of:
- **Backend (`backend/`)**: FastAPI ASGI application (`backend/app.py`), multi-generation 6-phase (Phase 0–5) + UCT MCTS orchestrator (`backend/orchestrator/`), budget/LLM routing (`backend/budget.py`, `backend/llm_provider.py`), SQLite/PostgreSQL persistence (`backend/persistence.py`), and optional Redis pub/sub + external worker (`backend/pubsub.py`, `backend/worker.py`).
- **Verification Sandbox (`backend/provers/`, `sandbox_service/`)**: Isolated SymPy, Lean 4, and Cadabra verification via locked-down subprocesses, container sandboxes, or the remote `sandbox_service` HTTP server.
- **Frontend (`static/`)**: Zero-build vanilla HTML/CSS/ES-module UI (`static/index.html`, `static/styles.css`, `static/js/*.js`) with vendored KaTeX (`static/vendor/katex/`) and Server-Sent Events (`static/js/sse.js`).

## Repository Layout

- `backend/` — FastAPI routes (`app.py`), auth/OIDC (`auth_sessions.py`, `oidc.py`, `security.py`), LLM router (`llm_provider.py`), persistence (`persistence.py`), URL/arXiv paper resolver & LaTeX extractor (`paper_resolver.py`, `latex_extractor.py`), verified lemma DAG (`lemma_graph.py`), scenarios (`scenarios.py`), schemas (`schemas.py`), evals harness (`evals/`), and background worker (`worker.py`).
- `backend/orchestrator/` — 6-phase deliberation loop (`phases.py`, `session.py`), Phase 0 constraint specs (`constraint_spec.py`), cross-method triangulation (`triangulation.py`), MCTS & pluggable search runners (`mcts_runner.py`, `search_runners.py`), prompts (`prompts.py`), roles (`roles.py`), and report fallback (`report_fallback.py`).
- `backend/provers/` — Verifier suite (`suite.py`), local/container sandbox (`sandbox.py`), formula-coupling & trust provenance (`coupling.py`), interactive Compute Lab scratchpad REPL (`scratchpad.py`), remote sandbox client (`remote_client.py`), and SymPy/Lean4/Cadabra provers.
- `sandbox_service/` — Standalone containerized verifier service (`server.py`).
- `static/` — Frontend HTML, CSS, `theme-init.js`, `js/` ES modules, and `vendor/katex/`.
- `migrations/` — Sequentially numbered SQL migrations (`001_*.sql` …) run automatically at startup.
- `tests/` — `tests/unit/` (`unit`, `static` markers) and `tests/integration/` (`integration`, `e2e` markers).
- `benchmarks/` — Standalone opt-in dollar-consuming live ablation harness (`ablation_harness.py`, `README.md`), excluded from `pytest` (`testpaths = ["tests"]`).
- `scripts/` — Helper scripts such as `setup_native_provers.sh`.
- `docs/` — Architecture, authentication, deployment, user guide, and code review docs.

## Setup & Running Locally

```bash
uv sync --extra dev          # Installs locked dependencies from uv.lock into .venv
                             # Optional extras: --extra postgres, --extra metrics, --extra scale
.venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8090
```

- **External worker mode** (`VPI_WORKER_MODE=external` + `VPI_REDIS_URL`):
  ```bash
  .venv/bin/python -m backend.worker
  ```
- **Environment variables**: `.env` in the project root is auto-loaded by `backend/__init__.py` unless `VPI_DISABLE_DOTENV=1` is set. Never commit `.env`, API keys, or tokens.

## Verification & CI Commands

Run the relevant checks before finishing any change:

- **Lint**: `.venv/bin/ruff check .`
  - Line length is `120`; `E501` and `UP042` are ignored in `pyproject.toml` — keep existing `class Foo(str, Enum)` definitions rather than converting to `StrEnum`.
- **Type-check**: `.venv/bin/mypy` (or `.venv/bin/mypy --cache-dir=/dev/null` if the cache directory is read-only; covers `backend/` and `sandbox_service/`).
- **SAST**: `.venv/bin/bandit -q -r backend sandbox_service -c pyproject.toml`
  - Reviewed false positives must carry an inline `# nosec Bxxx` comment with the justification on the line above.
- **Fast tests (unit + static + integration)**: `.venv/bin/pytest -m "not e2e"`
- **Unit & static tests only**: `.venv/bin/pytest tests/unit`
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
- **ES module layout**: `static/js/` must match `EXPECTED_JS_MODULES` in `tests/unit/test_frontend_assets.py` (`api.js`, `chalkboard.js`, `main.js`, `map.js`, `mcts.js`, `report.js`, `sse.js`, `state.js`). Update `EXPECTED_JS_MODULES` if adding or renaming a module.
- **SSE client (`static/js/sse.js`)**: Deduplicate incoming events by `ev.seq` (`if (ev.seq <= state.lastEventSeq) return;`) and close `EventSource` (`es.close()`) on terminal events such as `session_failed`.

## Backend, Security & Domain Invariants

- **Authentication**: Unauthenticated loopback-only dev mode applies *only* when neither `VPI_API_TOKEN`/`VPI_API_TOKENS` nor OIDC is configured and no proxy forwarding headers are present; `TrustedHostGuardMiddleware` also restricts the `Host` header to `localhost`/`127.0.0.1`/`::1` in local mode (or `VPI_ALLOWED_HOSTS` when configured) to prevent DNS rebinding.
- **LLM routing & SSRF**: Custom `base_url` endpoints must pass `assert_endpoint_resolves_safely`. Server `*_API_KEY` env vars are only sent to vendor default endpoints or `VPI_ALLOWED_LLM_HOSTS`. Client-supplied API keys are never persisted. Per-request HTTP timeouts use `VPI_LLM_TIMEOUT_SECONDS` (default `120.0`, clamped `5..600`). LaTeX/code-heavy live calls use hybrid delimited blocks (`<<<BLOCK:...>>>`) outside JSON via `parse_delimited_response()` (with `use_delimited=True` omitting provider JSON-only API flags), while metadata calls use native `json_schema` structured outputs with hardened control-character validation + 1 parse retry, cross-provider truncation checks, and per-model Anthropic routing (`claude-sonnet-5-6` default; no `temperature` on Claude 5+ / 4.7+); live providers must never fall back to canned demo payloads.
- **Orchestrator quotas & errors**: Per-agent call quotas (`BudgetGuard`, supporting `equal` and `compute_heavy` 80/20 policies) and USD budgets are strict. Live-provider sessions are fail-closed via the consecutive-failure breaker (`VPI_LIVE_LLM_BREAKER_THRESHOLD` / `VPI_LIVE_LLM_FATAL_THRESHOLD`) and never replay demo blueprints (which are strictly for `benchmark` mode). Only user-written or user-approved Phase 0 specs earn `SPEC_VERIFIED` and `converged = True` (`CONVERGED_SPEC_VERIFIED`); non-spec passing scripts display as `Script Passed` (`UNCONFIRMED_CONSENSUS` at high score), and Phase 2 Referee emits `script_assessments` (`script_tests_claim`) penalizing irrelevant scripts. Intra-phase retries in Phases 1–4 skip already-completed agent work, and `mark_failed()` auto-compiles a zero-LLM-cost `is_incomplete=True` report (also available via `POST /api/sessions/{id}/partial-report`) without marking `COMPLETED`. Raise `PhaseExecutionError` for user-visible phase failures (triggers `pre_phase`/`pre_gen` rollback in `advance_one_phase()` and HTTP `502` on `/advance`) and `SandboxUnavailableError` for verifier sandbox outages (HTTP `503`).
- **Verification sandbox**: Never execute untrusted or LLM-generated Python, Lean, or Cadabra code inside the API process. Always route through `backend/provers/` (`sandbox.py`, container mode, or `sandbox_service`) and never weaken AST (`ast.MatchClass` blocked), `sys.meta_path`, or audit-hook (`os.posix_spawn*` prefix, `code.__new__`, `sys.settrace`/`setprofile`) restrictions, or native Lean (`include_str`, `@[init]`, `_root_`) / Cadabra (`gi_frame`) / `sandbox_service` token-scrubbing checks. `scipy` and `mpmath` are allowed, while `scipy.io`, `scipy.datasets`, `numpy.f2py`, `numpy.ctypeslib`, `numpy.testing`, `sympy.printing.preview`, `sympy.utilities.runtests`, and `sympy.interactive` must stay blocked; keep `OPENBLAS_MAIN_FREE=1` and `VECLIB_MAXIMUM_THREADS=1` set in sandbox env and container args.
- **arXiv LaTeX extraction**: Keep SSRF host/redirect validation with DNS-pinned dialing (`vpi_pinned_ip`) and bounded HTTP streaming (`client.stream`), and extract archives strictly in memory via lazy streaming (`tarfile.open(..., mode="r|")` + `_BoundedReadStream` + `MAX_TAR_MEMBERS` + `tar.extractfile()`, never `tar.getmembers()`, `tar.extractall()`, or `tar.extract()`), preserving archive and decompressed TeX size caps.
- **Database migrations**: Add schema or seed changes as sequentially numbered SQL files in `migrations/` compatible with both SQLite and PostgreSQL, and add a verbatim-matching `_FALLBACK_*_DDL` constant registered in `backend/persistence.py::_load_migration_files()`.

## Reference Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — System topology, ADRs, and module map
- [`docs/AUTHENTICATION.md`](docs/AUTHENTICATION.md) — OIDC, opaque sessions, and service tokens
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — Docker Compose, PostgreSQL, nginx, limits, and observability
- [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) — End-user guide and research playbook
- [`docs/CODE_REVIEW_CHECKLIST.md`](docs/CODE_REVIEW_CHECKLIST.md) — Tracked code quality and architecture review items
