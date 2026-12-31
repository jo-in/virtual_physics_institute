# Virtual Physics Institute

A self-contained multi-agent virtual world for frontier theoretical & observational physics deliberation across **Quantum Chromodynamics / Lattice Gauge Theory** (`qcd_k_string`), **Quantum Gravity / Black Hole Thermodynamics** (`black_hole_page_curve`), **Cosmology / Non-Perturbative QCD Vacuum Dark Energy** (`qcd_vacuum_dark_energy`), two pre-seeded **Live LLM Only** Tier 2 exact-solution starter benchmarks (`qcd_beta_2loop_caswell`, `holographic_rt_interval_cft2`, problem + qualitative constraints only with no bundled solutions), and custom research projects.

## Key Features

1. **Customizable Role-Based Epistemic Roster & Projects:**
   - Default 6-agent roster: **Theory Chair** (*Formal Theorist* — Chalkboard Hall), **Compute Lead** (*Computational & Lattice Specialist* — Compute Lab), **Observational Lead** (*Phenomenologist & Observationalist* — arXiv Library), **Chief Referee** (*Adversarial Referee* — Seminar Podium), **Geometry Fellow ★** (*PhD Scholar, Quantum Info & Geometry* — Scholars' Commons), and **Emergence Fellow ★** (*PhD Scholar, Emergent & Non-Perturbative* — Scholars' Commons).
   - The researcher roster (adding custom specialists, assigning roles, deactivating members, or restoring defaults) and top-level research **Projects** (with persisted default search strategies) can be managed directly from the UI.
2. **6-Phase Deliberation (Phase 0–5) + Pluggable Search Strategies & Branch Forking:**
   - Multi-generation 6-phase loop (optional Phase 0 `spec_formalization` for frozen physics constraint specs, followed by `grounding_and_brainstorm`, `formalize_and_verify`, `adversarial_debate`, `referee_gate_and_vote`, `synthesize_and_publish`) with four configurable search modes: **UCT MCTS** (`mcts`, default), **Verifier-Guided Beam Search** (`beam_search`, configurable `beam_width`), **Sequential Halving** (`sequential_halving`, successive elimination across escalating fidelity rounds), and **Linear Multi-Gen** (`standard`), plus checkpoint snapshots, manual branch forking, and live Chair directives.
3. **Strict Per-Agent Call Quotas (`BudgetGuard`) & USD Ceilings:**
   - Supports `equal` (default: every agent receives the exact same hard call quota `B`, API range `4..250`, default `B = 25`; UI tiers `B = 5, 25, 100, 200`) and `compute_heavy` (80/20 role-weighted allocation concentrating calls on mathematical derivation, compute, and referee roles), plus optional `skip_ste100` to conserve calls. Attempts past an agent's cap raise `QuotaExhaustedError` and are hard-blocked alongside server-enforced USD cost ceilings (`VPI_DEFAULT_MAX_USD_BUDGET`, `VPI_MAX_USD_BUDGET`).
4. **Heterogeneous Multi-LLM Routing & Decorrelation Presets:**
   - Supports `benchmark` (keyless local simulator), `gemini`, `anthropic` (default `claude-sonnet-5-6` with per-model adaptive thinking / sampling routing and truncation checks), `openai`, `deepseek`, `ollama`, and `openai_compatible` (any OpenAI-compatible proxy such as OpenRouter, Groq, Together, Mistral, xAI, LiteLLM, or vLLM via `base_url`), with per-agent model overrides, decorrelation presets (`uniform`, `frontier_decorrelated`, `reasoning_tiered`, `local_ollama_ensemble`, `custom_per_agent`), hybrid delimited blocks (`<<<BLOCK:...>>>`) outside JSON for LaTeX/code-heavy payloads + native `json_schema` structured outputs with hardened control-character validation + parse retry for metadata calls, a pre-flight **Test Connection** endpoint (`POST /api/llm/test`), and fail-closed live runs (live providers never substitute canned demo data).
5. **Multi-Prover Verification, Compute REPL, Frozen Specs, Triangulation, Lemma DAGs & arXiv LaTeX Grounding:**
   - Runs **SymPy / SciPy / mpmath** (symbolic dimensional/asymptotic checks + numerical ODE/eigenvalue/quadrature verification + interactive multi-turn Compute Lab scratchpad REPL), **Cadabra2** (native binary or SymPy tensor bridge), and **Lean 4 / PhysLean** (native `lake`/`lean` or SymPy equational kernel fallback), with hardened AST tautology/formula-coupling trust tiers (`SPEC_VERIFIED` reserved for user-written or user-approved Phase 0 specs; self-authored passing scripts display as `Script Passed` across `TRIANGULATED_VERIFIED` down to `SELF_VERIFIED_WEAK`), explicit Referee script-relevance assessments (`script_tests_claim`) with honest convergence (`converged = True` requires `SPEC_VERIFIED`; non-spec winners report `UNCONFIRMED_CONSENSUS`), Phase 0 frozen `PhysicsConstraintSpec` checks (`spec_pass_rate`, `POST /api/sessions/{session_id}/constraint-spec/approve`), Cross-Method Triangulation across orthogonal tracks, Verified Lemma DAGs (`derivation_mode="lemma_dag"`), deep SSRF-safe arXiv LaTeX equation/convention extraction (with explicit warnings and zero silent fallback papers when arXiv is unreachable), PhD scholar self-repair, bounded verification concurrency (`VPI_MAX_CONCURRENT_VERIFICATIONS`, default `4`), and an optional native toolchain installer (`scripts/setup_native_provers.sh`).
6. **Blackboard State Compression & Persistent Event Store:**
   - Compresses active equations, prover diagnostics, and unresolved objections (`compress_blackboard`), backed by SQLite (WAL) or PostgreSQL event sourcing with restart hydration, resumable SSE streaming (`Last-Event-ID` / `?after_seq=`), and idempotent intra-phase retries so resuming after an outage skips already-completed proposals, critiques, and ballots.
7. **Dual-Format Final Deliverable & Partial-Work Recovery:**
   - **Part I:** Plain Simplified Technical English Report (**ASD-STE100** style).
   - **Part II:** Full Technical Physics Paper with complete LaTeX derivations and multi-prover verification appendix.
   - Aborted runs preserve partial work via an auto-compiled (or on-demand `POST /api/sessions/{id}/partial-report`) **`[INCOMPLETE]`** downloadable report alongside visible **↻ Resume Run** controls (suppressed when a session is blocked by a domain fail-closed `SafetyPolicyGate`, which emits terminal `safety_gate_blocked`).
8. **Modular 5-Package `uv` Workspace (`agentic-science-*`):**
   - Organized into `packages/agentic-science-sandbox/` (minimal zero-egress sandbox runtime, `asc-sandbox`), `packages/agentic-science-core/` (domain-agnostic engine, manifest-driven UI via `GET /api/domain/manifest`, `SafetyPolicyGate`, `asc-server`), `packages/vpi-physics/` (physics plugin, `vpi-server`), `packages/vibe-bio/` (VIBE bioengineering DBTL plugin, `vibe-server`, see [`packages/vibe-bio/README.md`](packages/vibe-bio/README.md)), and `packages/vci-chemistry/` (`vci-server`) scaffold. All `VPI_*` environment variables support canonical `ASC_*` equivalents (with `ASC_*` taking precedence).

## Documentation

| Document | Contents |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System topology, design decisions (ADRs) and the module map |
| [`docs/AUTHENTICATION.md`](docs/AUTHENTICATION.md) | OIDC login, opaque sessions, service tokens and the local-development exception |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Docker Compose + PostgreSQL + nginx (TLS) + `vpi-sandbox`, cost limits, rate limits, retention and observability |
| [`docs/KUBERNETES.md`](docs/KUBERNETES.md) | Reference manifests for Kubernetes / OpenShift (untested on a live cluster; read the constraints first) |
| [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) | Using the UI and running a research session |
| [`docs/CODE_REVIEW_CHECKLIST.md`](docs/CODE_REVIEW_CHECKLIST.md) | Tracked code quality and architecture review items |
| [`docs/requirements_specification.md`](docs/requirements_specification.md) | Functional & non-functional requirements reference |
| [`benchmarks/README.md`](benchmarks/README.md) | Standalone opt-in paid LLM ablation harness (outside `pytest`, cost-/call-matched against a single model) |

## Quickstart

```bash
uv sync --all-packages                   # creates .venv with all workspace packages from uv.lock
.venv/bin/vpi-server                     # or: .venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8090
```

Then open `http://127.0.0.1:8090` in your browser. The default benchmark LLM engine needs no API keys. When running via `asc-server` with multiple domain plugins installed, set `ASC_DOMAIN=physics` (or `vibe` / `chemistry`); for the remote verifier sandbox (`asc-sandbox`), set `ASC_SANDBOX_PLUGIN=physics`. For a production-style stack (PostgreSQL, nginx with TLS, and the isolated `vpi-sandbox` service) see [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

**Configuration and secrets** are read from a `.env` file in the project root (copy `.env.example`, `chmod 600 .env`). The file is gitignored and loaded at startup by `agentic_science_core/__init__.py` (re-exported via `backend/__init__.py`); variables already set in the real environment always win. Set `ASC_ENV_FILE` / `VPI_ENV_FILE` to load another file or `ASC_DISABLE_DOTENV=1` / `VPI_DISABLE_DOTENV=1` to skip loading (the test suite does). Every `VPI_*` variable below also accepts a canonical `ASC_*` name (which takes precedence). Note that setting `VPI_API_TOKEN`, `VPI_API_TOKENS` or OIDC turns off the loopback-only development mode, so the UI will ask you to sign in.

### Optional Native Provers (Lean 4 / PhysLean & Cadabra2)

Out of the box (`uv sync --all-packages` and the default `sympy` target in [`docker/docker-compose.yml`](docker/docker-compose.yml)), **neither Lean 4 (including bare `lean4-native`) nor Cadabra2 is installed**. Until those native toolchains are present, [`lean4_prover.py`](packages/vpi-physics/src/vpi_physics/verifiers/lean4_prover.py) falls back to `lean4-equational-kernel` (a SymPy symbolic identity check, explicitly labelled as *not* a formal Lean proof) and [`cadabra_prover.py`](packages/vpi-physics/src/vpi_physics/verifiers/cadabra_prover.py) falls back to `cadabra2-sympy-tensor-bridge`.

- **Local host install:** Run [`scripts/setup_native_provers.sh`](scripts/setup_native_provers.sh) to install `elan` (Lean 4), initialize a PhysLean/Mathlib Lake workspace, and install (or print package-manager instructions for) Cadabra2:
  ```bash
  ./scripts/setup_native_provers.sh
  export PHYSLEAN_PROJECT_DIR="$HOME/.cache/virtual_physics_institute/physlean_ws"
  .venv/bin/vpi-server
  ```
  - **Lean 4 modes:** If `lean` is on `PATH` or in `~/.elan/bin` without `PHYSLEAN_PROJECT_DIR`, VPI automatically runs bare `lean4-native` and strips `import Mathlib`/`import PhysLean` lines (so proofs using Mathlib/PhysLean tactics or `ℝ` require a Lake workspace). Setting `PHYSLEAN_PROJECT_DIR` upgrades to `lean4-lake-physlean` (`lake env lean`).
  - **Cadabra2:** Once `cadabra2` (or `cadabra2python`) is on `PATH` (via Homebrew on macOS, `apt`/`dnf` on Linux, or [cadabra.science](https://cadabra.science/download.html)), VPI automatically upgrades to `cadabra2-native`.
- **Docker sandbox (`vpi-sandbox`):** The `full` stage of [`docker/Dockerfile.vpi-sandbox`](docker/Dockerfile.vpi-sandbox) defaults to `INSTALL_LEAN4=1` and pre-compiles Mathlib + Physlib (formerly PhysLean) `.olean` caches into read-only `/opt/physlean` (pass `--build-arg INSTALL_LEAN4=0` to skip, or `--build-arg INSTALL_CADABRA2=1` to add Cadabra2). For standalone [`docker/Dockerfile.sandbox`](docker/Dockerfile.sandbox), build with `--target full --build-arg INSTALL_LEAN4=1 --build-arg ELAN_SHA256=<sha256>` and/or `--build-arg INSTALL_CADABRA2=1`; see [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) for full flags and isolation notes.

## Security & Runtime Configuration

| Variable | Purpose |
|---|---|
| `VPI_API_TOKEN` / `VPI_API_TOKENS` | Service tokens for scripts and CI (`Authorization: Bearer …`). `VPI_API_TOKEN` is a single admin token; `VPI_API_TOKENS` maps several users and roles (`alice:secretA:user,boss:secretB:admin`, or JSON). Without OIDC, the UI sign-in dialog exchanges a token for an opaque server-side session cookie (`vpi_session`, HttpOnly). **When no token and no OIDC is configured, only direct loopback clients (without proxy forwarding headers) and loopback `Host` headers (`localhost`, `127.0.0.1`, `::1`) are served; this is a local-development exception.** Set a token or OIDC before exposing the service through a proxy. |
| `VPI_ALLOWED_HOSTS` | Comma-separated trusted `Host` header allowlist (e.g. `vpi.example.com,localhost`). Enforced automatically as loopback-only (`localhost`, `127.0.0.1`, `::1`) in unauthenticated local mode to block DNS-rebinding attacks; requests with any other `Host` receive HTTP `400`. |
| `VPI_OIDC_ISSUER` / `VPI_OIDC_CLIENT_ID` / `VPI_OIDC_CLIENT_SECRET` / `VPI_OIDC_REDIRECT_URI` | Enable OpenID Connect login (authorization code + PKCE). Issuer and redirect URI must be `https` (loopback `http` allowed for development). Startup fails if the configuration is incomplete. Optional: `VPI_OIDC_SCOPES`, `VPI_OIDC_USER_ID_CLAIM`, `VPI_OIDC_GROUPS_CLAIM`, `VPI_OIDC_ADMIN_GROUPS`, `VPI_OIDC_ALLOWED_GROUPS`. |
| `VPI_AUTH_SESSION_MAX_HOURS` / `VPI_AUTH_SESSION_IDLE_MINUTES` | Absolute lifetime (default 8 h) and idle timeout (default 120 min) of login sessions. See [`docs/AUTHENTICATION.md`](docs/AUTHENTICATION.md) for the login flow and IdP setup. |
| `VPI_ALLOWED_LLM_HOSTS` / `VPI_OLLAMA_BASE_URL` / `VPI_LLM_TIMEOUT_SECONDS` | Comma-separated hostnames allowed as a custom LLM `base_url` even if private/loopback (e.g. an internal gateway or local vLLM). Otherwise `base_url` must be public `https`; loopback Ollama requires an explicit `VPI_OLLAMA_BASE_URL` in authenticated/production mode (and is restricted to port `11434` in unauthenticated local dev). **Only these hosts, and the vendor default endpoints, ever receive the server's `*_API_KEY`.** A request with any other `base_url` must supply its own `api_key`. `VPI_LLM_TIMEOUT_SECONDS` sets the per-request HTTP timeout (default `120` s, clamped `5..600`). |
| `VPI_ANTHROPIC_MAX_TOKENS` / `VPI_LIVE_LLM_BREAKER_THRESHOLD` / `VPI_LIVE_LLM_FATAL_THRESHOLD` | `VPI_ANTHROPIC_MAX_TOKENS` sets the Anthropic `max_tokens` cap (default `16384`, clamped `1024..64000`). `VPI_LIVE_LLM_BREAKER_THRESHOLD` (default `3`) and `VPI_LIVE_LLM_FATAL_THRESHOLD` (default `2`, for HTTP 400/401/403/404 or missing-key/SSRF errors) abort a live phase fail-closed instead of substituting canned demo data. |
| `VPI_SESSIONS_PER_MINUTE` | Per-client cap on `POST /api/sessions` (default 10). |
| `VPI_MAX_ACTIVE_RUNS_PER_USER` / `VPI_MAX_ACTIVE_RUNS_GLOBAL` | Concurrent auto-run caps (defaults 5 per principal, 20 overall; `429` with `Retry-After` above them). In external worker mode the global cap bounds the queued jobs. |
| `VPI_DEFAULT_MAX_USD_BUDGET` / `VPI_MAX_USD_BUDGET` | USD cost ceiling applied when a client sends no `max_usd_budget` (default 10) and the highest ceiling a client may request (default 100). Invalid values fall back to the defaults. |
| `VPI_REDIS_URL` / `VPI_RATE_LIMIT_FAIL_MODE` | Share rate limits across replicas through Redis. If Redis is unreachable, the login and OIDC limiters fail closed (`503`); `closed`/`open` applies one behaviour to every limiter. See [Horizontal Scaling](#horizontal-scaling-optional). |
| `VPI_ENV` / `VPI_ENABLE_DOCS` | Set `VPI_ENV=production` to disable `/docs`, `/redoc`, and `/openapi.json` by default (override with `VPI_ENABLE_DOCS=1`/`0`). |
| `VPI_TRUSTED_PROXIES` / `VPI_TRUST_PROXY_HEADERS` / `VPI_FORWARDED_ALLOW_IPS` / `VPI_COOKIE_SECURE` / `VPI_BEARER_AUTH_FAILURES_PER_MINUTE` | Set `VPI_TRUSTED_PROXIES` (comma-separated proxy CIDRs) or `VPI_TRUST_PROXY_HEADERS=1` behind a trusted reverse proxy so rate limiters and CSRF checks read `X-Forwarded-For` / `X-Forwarded-Proto`, with `VPI_FORWARDED_ALLOW_IPS` narrowing which proxy IPs uvicorn trusts (default `127.0.0.1` in `docker/Dockerfile`, nginx's IP in `docker/docker-compose.yml`). `VPI_COOKIE_SECURE` (`auto|true|false`; `auto` for the app, `true` in `docker/docker-compose.yml`) forces `Secure` cookies and emits `Strict-Transport-Security` when `true` or HTTPS. `VPI_BEARER_AUTH_FAILURES_PER_MINUTE` (default `20`) throttles invalid Bearer token attempts per IP. |
| `VPI_VERIFIER_MODE` | Verification isolation mode: `remote` (production default when `VPI_ENV=production`, delegating to the standalone `vpi-sandbox` service via `VPI_VERIFIER_URL` and `VPI_SANDBOX_AUTH_TOKEN` / `VPI_SANDBOX_AUTH_TOKEN_FILE`, requiring `https://` unless `VPI_ALLOW_INSECURE_VERIFIER_URL=1` on an internal network, with optional mTLS `VPI_VERIFIER_CA_BUNDLE` / `VPI_VERIFIER_CLIENT_CERT` / `VPI_VERIFIER_CLIENT_KEY` and circuit breaker `VPI_SANDBOX_BREAKER_THRESHOLD`), `subprocess` (local-dev default; disallowed in production unless break-glass `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1` is set), or `container` (deprecated). |
| `VPI_MAX_CONCURRENT_VERIFICATIONS` / `VPI_SESSION_RETENTION_DAYS` | `VPI_MAX_CONCURRENT_VERIFICATIONS` bounds concurrent verification suites (default `4`). `VPI_SESSION_RETENTION_DAYS` enables automatic pruning of old sessions after N days (disabled by default; `30` in `docker/docker-compose.yml`). |
| `VPI_SYMPY_TIMEOUT_SECONDS` / `VPI_NUMERIC_TIMEOUT_SECONDS` / `VPI_LEAN_TIMEOUT_SECONDS` | Configurable per-prover sandbox execution timeouts (defaults `15` s for SymPy, `30` s for numerical/REPL checks, `45` s for Lean 4). |

In local `subprocess` mode and inside the `vpi-sandbox` service (`docker/Dockerfile.sandbox` / `sandbox_service/`), verification scripts execute in a locked-down subprocess (AST pre-filter, isolated interpreter, scratch cwd, scrubbed env, CPU/file-size rlimits, and an audit hook that blocks process spawning, networking, file writes, and reads outside the interpreter paths). The Lean 4 "equational kernel" fallback is a SymPy identity check, **not** a Lean proof; it is labelled as such in reports.

**Observability:** Unauthenticated probes are exposed at `/healthz` and `/readyz`, while detailed storage/prover/sandbox diagnostics (`/api/admin/readiness`) and Prometheus exposition metrics (`/metrics`, enabled by default; toggle with `VPI_ENABLE_METRICS=0`, backed by `prometheus-client` with `--extra metrics` or a built-in fallback registry) require **admin** authentication.

## Horizontal Scaling (optional)

By default a single process runs everything: auto-runs are asyncio tasks in the API process and live events are fanned out in memory. For several API replicas or a separate worker install the `scale` extra (`uv sync --extra scale`, which adds `redis` and `arq`) and set `VPI_REDIS_URL`:

| Variable | Effect |
|---|---|
| `VPI_REDIS_URL` | Redis pub/sub fans live `WorldEvent`s out to SSE clients on any replica, and rate limits are shared across replicas. |
| `VPI_WORKER_MODE=external` | Together with `VPI_REDIS_URL`: `POST /api/sessions` (with `auto_run`) enqueues a job in a Redis queue instead of running in the API process, and per-session locks (`advance`, `mcts-rollout`, `fork`) become Redis locks shared with the workers. Start workers with `python -m backend.worker` (requires `VPI_REDIS_URL` and the same database; use PostgreSQL). Client-supplied API keys are never persisted, so such sessions need server-side provider keys (otherwise `409`). |
| `VPI_MAX_CACHED_SESSIONS` | LRU cap on sessions kept in memory per API process (default 64); evicted sessions are rehydrated from the store. |

The Docker image (`docker/Dockerfile`) already installs the `postgres`, `metrics`, and `scale` extras (the bundled `docker/docker-compose.yml` does not include Redis or a separate worker service by default); see [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) for per-replica run caps.

## Development Checks

```bash
uv sync --all-packages --extra dev       # installs all workspace packages + locked dev deps from uv.lock (add `--extra postgres` for PostgreSQL)
.venv/bin/ruff check .                   # lint (config in pyproject.toml; `--fix` applies safe fixes)
.venv/bin/mypy                           # type-check packages/*, backend/, and sandbox_service/
.venv/bin/bandit -q -r packages backend sandbox_service -c pyproject.toml   # SAST; silent when clean
.venv/bin/pip-audit --local              # known-vulnerability scan of the installed dependencies
```

The same checks run in CI (`.github/workflows/ci.yml`) on every push and pull request, plus a weekly scheduled run so new advisories are caught without a code change. Tagged releases are automated via `.github/workflows/release.yml` (ordered PyPI Trusted Publishing OIDC + GHCR OCI sandbox images). CI has separate jobs for lint/types (`ruff`, `mypy`), SAST and dependency audit (`bandit`, `pip-audit`), the test suite on Python 3.11 and 3.13, the PostgreSQL integration tests, and a full run with `VPI_TEST_REAL_VERIFY=1`. A Bandit finding that is a reviewed false positive carries an inline `# nosec Bxxx` with the reason on the line above.

**PostgreSQL:** SQLite is the default and needs nothing extra. To persist to PostgreSQL set `DATABASE_URL=postgresql://…` (or `VPI_DATABASE_URL`) and install the optional driver: `uv sync --all-packages --extra postgres` (or `pip install "agentic-science-core[postgres]"`). Versioned migrations (`001`–`017`, bundled in `agentic-science-core` and synced with root `migrations/`) run automatically at startup.

## Running Tests

```bash
.venv/bin/pytest -m "not e2e"     # fast feedback (~10 s): unit + static + integration
.venv/bin/pytest                  # everything
VPI_TEST_REAL_VERIFY=1 .venv/bin/pytest   # everything, with every verification hitting the real sandbox
```

Tests live across `tests/unit/`, `tests/integration/`, `packages/agentic-science-core/tests/unit/`, and `packages/vpi-physics/tests/unit/` (configured in `pyproject.toml` `testpaths`). Run just unit/static tests with `.venv/bin/pytest tests/unit packages/agentic-science-core/tests/unit packages/vpi-physics/tests/unit`.
Every test carries exactly one category marker, and its folder must match; both are enforced at collection time in `tests/conftest.py`:

| Marker | Meaning |
|---|---|
| `unit` | One function/class in isolation: no subprocess, database or HTTP, no full run |
| `static` | Assertions on source/asset file contents |
| `integration` | Several components, or a real external resource (sandbox subprocess, SQLite, ASGI app) |
| `e2e` | A complete 5-phase deliberation or a complete HTTP flow |

End-to-end runs verify the same canned benchmark derivations repeatedly, so the orchestrator's
`run_verification_suite` calls are memoised for the test session. Tests that call the verifier directly
(sandbox/prover tests) are unaffected; `VPI_TEST_REAL_VERIFY=1` disables the cache.

## Evaluation & Ablation Harness

`backend/evals/` provides a 15-case ground-truth physics benchmark ladder (`6` foundational + `9` hard cases across `tier1_quals`, `tier2_arxiv`, and `tier3_numeric` with independent sandboxed SymPy/SciPy/mpmath oracles), single-model baselines (`baseline_single`, `baseline_retry`, and cost-/call-matched best-of-5 `baseline_budget_matched`), and an ablation runner across VPI search modes (`vpi_standard`, `vpi_mcts`, `vpi_mcts_no_repl`, `vpi_beam`, `vpi_halving`, `vpi_phase0_compute_heavy`, `vpi_phase_b_full`, `vpi_lemma_dag`, `vpi_phase_c_full`) and multi-model decorrelation presets (`vpi_mcts_decorrelated`, `vpi_mcts_ollama_ensemble`). It reports independent ground-truth pass rate, self-verification false positives (`internal_verified and not ground_truth_passed`), fallback rate, token/USD spend, and passes per dollar.

For standalone opt-in **dollar-consuming** live comparisons against `baseline_budget_matched` on Tier 2 exact-oracle problems (kept outside `tests/` so `pytest` never executes it, and gated by `--confirm-paid-run` + `--max-usd-total`), see [`benchmarks/README.md`](benchmarks/README.md) and `benchmarks/ablation_harness.py`.

```bash
.venv/bin/python -m backend.evals --list-cases
.venv/bin/python -m backend.evals --list-cases --tier hard
.venv/bin/python -m backend.evals --list-arms

# Synthetic dry-run smoke check (no API keys; marked DRY-RUN in report)
.venv/bin/python -m backend.evals --cases casimir_plates_3d --arms baseline_single

# Live multi-arm ablation sweep on hard tiers writing eval_results.json and eval_summary.md
.venv/bin/python -m backend.evals \
  --provider openai --model gpt-4o \
  --tier hard --arms baseline_single,baseline_retry,vpi_mcts,vpi_phase0_compute_heavy \
  --max-usd-per-run 1.00 --output-dir eval_out/
```

## Security, Licensing & Responsible Use

### Security Warning

Virtual Physics Institute executes LLM-generated verification code (SymPy, SciPy, Cadabra2, Lean 4, and domain verifier scripts). While local development mode (`VPI_VERIFIER_MODE=subprocess`) applies AST filtering, Python audit hooks, and resource limits, **a local subprocess is not a hard VM or kernel isolation boundary**:

- For any shared, untrusted, or production deployment, **always** run verification in the isolated, zero-egress, non-root sandbox container (`VPI_VERIFIER_MODE=remote` with `vpi-sandbox` / `vibe-sandbox`).
- Never expose unauthenticated loopback development mode to a network, and carefully protect sensitive data, `.env` files, and LLM or database credentials.
- **Deployment Scope:** Intended for local (single-user) workstation use or a trusted internal team; it is **not** designed or hardened for public multi-tenant SaaS deployment.

### Licensing & Third-Party Components

- **Repository License:** This repository and its workspace packages are licensed under the **MIT License**.
- **Integrated Tools, Provers & Databases:** Optional provers, libraries, models, and external scientific databases integrated with VPI/VIBE carry their own licenses and terms of use—some of which are copyleft or restrict commercial use (for example: **Cadabra2** is GPL-3.0, **ChEMBL** is CC BY-SA 3.0, **UniProt** is CC BY 4.0, **arXiv** papers carry author-selected licenses, and third-party LLM APIs have their own Terms of Service). Review each component's license carefully before commercial or redistribution use.

### AI Disclosure & Responsible Use

- **AI Disclosure in Publications:** Any manuscripts, preprints, reports, or derivations produced with or assisted by this software should **clearly and prominently disclose the use of AI**, including the models/providers used and the verification provenance (`SPEC_VERIFIED` vs. `Script Passed` / `UNCONFIRMED_CONSENSUS`). All outputs must be independently verified by qualified human researchers before publication or laboratory execution.
- **Responsible AI Use:** Users are expected to adhere to **Responsible AI** principles and all applicable biosecurity, chemical safety, and dual-use regulations, including never bypassing the built-in fail-closed `SafetyPolicyGate` / `BiosafetyPolicyGate`.

