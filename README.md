# Virtual Physics Institute Prototype

A self-contained multi-agent virtual world for frontier theoretical & observational physics deliberation (Quantum Chromodynamics, Quantum Gravity / Black Hole Thermodynamics, Spacetime & Particle Physics).

## Key Features

1. **6-Agent Epistemic Roster (4 Senior Specialists + 2 Roaming PhD Scholars):**
   - **Dr. Emmy Noether** (*Formal Theorist* — Chalkboard Hall)
   - **Dr. Lev Landau** (*Computational & Lattice Specialist* — Compute Lab)
   - **Dr. Vera Rubin** (*Phenomenologist & Observationalist* — arXiv Library)
   - **Dr. Wolfgang Pauli** (*Adversarial Referee* — Seminar Podium)
   - **Maya Lin ★** (*PhD Scholar, Quantum Info & Geometry* — Roams from Scholars' Commons into any stage)
   - **Leo Alvarez ★** (*PhD Scholar, Emergent & Non-Perturbative Systems* — Roams from Scholars' Commons into any stage)
2. **Strict Equal Per-Agent LLM Call Quota (`BudgetGuard`):**
   - Every agent receives the exact same hard call quota `B` (default `B = 25` / `150` total calls, scaling up to `B = 250` / `1,500` calls). Attempts past `B` raise `QuotaExhaustedError` and are hard-blocked.
3. **AST-Checked `SymPy` Verification Sandbox & Inner Self-Repair Loop:**
   - Every proposal executes symbolic & dimensional checks in a 5-second isolated subprocess; PhD Scholars can rescue broken algebra mid-verification, while permanently broken proposals are penalized/pruned by the Referee Gate.
4. **Blackboard State Compression:**
   - Compresses active equations, `SymPy` diagnostics, and unresolved objections so context stays sharp across hundreds of calls.
5. **Dual-Format Final Deliverable:**
   - **Part I:** Plain Simplified Technical English Report (**ASD-STE100** style).
   - **Part II:** Full Technical Physics Paper with complete LaTeX derivations and `SymPy` verification appendix.

## Documentation

| Document | Contents |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System topology, design decisions (ADRs) and the module map |
| [`docs/AUTHENTICATION.md`](docs/AUTHENTICATION.md) | OIDC login, opaque sessions, service tokens and the local-development exception |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Docker Compose + PostgreSQL + nginx (TLS), cost limits, rate limits, retention and observability |
| [`docs/KUBERNETES.md`](docs/KUBERNETES.md) | Reference manifests for Kubernetes / OpenShift (untested on a live cluster; read the constraints first) |
| [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) | Using the UI and running a research session |
| [`docs/SECURITY_REMEDIATION.md`](docs/SECURITY_REMEDIATION.md) | Security findings and their remediation status |

## Quickstart

```bash
cd /Users/work/Antigravity/retrieval-v2/virtual_physics_institute
uv sync                                  # creates .venv from the locked versions in uv.lock
.venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8090
```

Then open `http://127.0.0.1:8090` in your browser. The default benchmark LLM engine needs no API keys. For a production-style stack (PostgreSQL, nginx with TLS) see [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

**Configuration and secrets** are read from a `.env` file in the project root (copy `.env.example`, `chmod 600 .env`). The file is gitignored and loaded at startup by `backend/__init__.py`; variables already set in the real environment always win. Set `VPI_ENV_FILE` to load another file or `VPI_DISABLE_DOTENV=1` to skip loading (the test suite does). Note that setting `VPI_API_TOKEN`, `VPI_API_TOKENS` or OIDC turns off the loopback-only development mode, so the UI will ask you to sign in.

## Security Configuration

| Variable | Purpose |
|---|---|
| `VPI_API_TOKEN` / `VPI_API_TOKENS` | Service tokens for scripts and CI (`Authorization: Bearer …`). `VPI_API_TOKEN` is a single admin token; `VPI_API_TOKENS` maps several users and roles (`alice:secretA:user,boss:secretB:admin`, or JSON). Without OIDC, the UI sign-in dialog exchanges a token for an opaque server-side session cookie (`vpi_session`, HttpOnly). **When no token and no OIDC is configured, only direct loopback clients (without proxy forwarding headers) are served; this is a local-development exception.** Set a token or OIDC before exposing the service through a proxy. |
| `VPI_OIDC_ISSUER` / `VPI_OIDC_CLIENT_ID` / `VPI_OIDC_CLIENT_SECRET` / `VPI_OIDC_REDIRECT_URI` | Enable OpenID Connect login (authorization code + PKCE). Issuer and redirect URI must be `https` (loopback `http` allowed for development). Startup fails if the configuration is incomplete. Optional: `VPI_OIDC_SCOPES`, `VPI_OIDC_USER_ID_CLAIM`, `VPI_OIDC_GROUPS_CLAIM`, `VPI_OIDC_ADMIN_GROUPS`, `VPI_OIDC_ALLOWED_GROUPS`. |
| `VPI_AUTH_SESSION_MAX_HOURS` / `VPI_AUTH_SESSION_IDLE_MINUTES` | Absolute lifetime (default 8 h) and idle timeout (default 120 min) of login sessions. See [`docs/AUTHENTICATION.md`](docs/AUTHENTICATION.md) for the login flow and IdP setup. |
| `VPI_ALLOWED_LLM_HOSTS` | Comma-separated hostnames allowed as a custom LLM `base_url` even if private/loopback (e.g. an internal gateway or local vLLM). Otherwise `base_url` must be public `https` (Ollama may use loopback). **Only these hosts, and the vendor default endpoints, ever receive the server's `*_API_KEY`.** A request with any other `base_url` must supply its own `api_key`. |
| `VPI_SESSIONS_PER_MINUTE` | Per-client cap on `POST /api/sessions` (default 10). |
| `VPI_MAX_ACTIVE_RUNS_PER_USER` / `VPI_MAX_ACTIVE_RUNS_GLOBAL` | Concurrent auto-run caps (defaults 5 per principal, 20 overall; `429` with `Retry-After` above them). In external worker mode the global cap bounds the queued jobs. |
| `VPI_DEFAULT_MAX_USD_BUDGET` / `VPI_MAX_USD_BUDGET` | USD cost ceiling applied when a client sends no `max_usd_budget` (default 10) and the highest ceiling a client may request (default 100). Invalid values fall back to the defaults. |
| `VPI_REDIS_URL` / `VPI_RATE_LIMIT_FAIL_MODE` | Share rate limits across replicas through Redis. If Redis is unreachable, the login and OIDC limiters fail closed (`503`); `closed`/`open` applies one behaviour to every limiter. See [Horizontal Scaling](#horizontal-scaling-optional). |
| `VPI_ENV` / `VPI_ENABLE_DOCS` | Set `VPI_ENV=production` to disable `/docs`, `/redoc`, and `/openapi.json` by default (override with `VPI_ENABLE_DOCS=1`/`0`). |
| `VPI_TRUST_PROXY_HEADERS` / `VPI_COOKIE_SECURE` | Set `VPI_TRUST_PROXY_HEADERS=1` behind a trusted reverse proxy so rate limiters read `X-Forwarded-For` / `X-Real-IP`. `VPI_COOKIE_SECURE` (`auto|true|false`; `auto` for the app, `true` in `docker-compose.yml`) forces `Secure` cookies and emits `Strict-Transport-Security` when `true` or HTTPS. |
| `VPI_VERIFIER_MODE` / `VPI_REQUIRE_CONTAINER_SANDBOX` | Set `VPI_VERIFIER_MODE=container` (using `VPI_VERIFIER_IMAGE`, default `vpi-verifier:latest`, on `VPI_CONTAINER_RUNTIME` `docker`/`podman`) to isolate untrusted scripts with `--network=none --read-only --cap-drop=ALL --pids-limit=64`; set `VPI_REQUIRE_CONTAINER_SANDBOX=1` in production to forbid fallback to host subprocess mode. |

Verification scripts run in a locked-down subprocess (isolated interpreter, scratch cwd, scrubbed env, CPU/file-size rlimits, and an audit hook that blocks process spawning, networking, file writes and reads outside the interpreter paths). The Lean "equational kernel" fallback is a SymPy identity check, **not** a Lean proof; it is labelled as such in reports.

## Horizontal Scaling (optional)

By default a single process runs everything: auto-runs are asyncio tasks in the API process and live events are fanned out in memory. For several API replicas or a separate worker install the `scale` extra (`uv sync --extra scale`, which adds `redis` and `arq`) and set `VPI_REDIS_URL`:

| Variable | Effect |
|---|---|
| `VPI_REDIS_URL` | Redis pub/sub fans live `WorldEvent`s out to SSE clients on any replica, and rate limits are shared across replicas. |
| `VPI_WORKER_MODE=external` | Together with `VPI_REDIS_URL`: `POST /api/sessions` (with `auto_run`) enqueues a job in a Redis queue instead of running in the API process, and per-session locks (`advance`, `mcts-rollout`, `fork`) become Redis locks shared with the workers. Start workers with `python -m backend.worker` (requires `VPI_REDIS_URL` and the same database; use PostgreSQL). Client-supplied API keys are never persisted, so such sessions need server-side provider keys (otherwise `409`). |
| `VPI_MAX_CACHED_SESSIONS` | LRU cap on sessions kept in memory per API process (default 64); evicted sessions are rehydrated from the store. |

The Docker image installs the `postgres` and `metrics` extras only; add `--extra scale` to its `uv sync` line to run Redis-backed replicas or workers, and see the notes in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) on per-replica run caps.

## Development Checks

```bash
uv sync --extra dev                      # installs the locked versions from uv.lock (add `--extra postgres` for PostgreSQL)
.venv/bin/ruff check .                   # lint (config in pyproject.toml; `--fix` applies safe fixes)
.venv/bin/mypy                           # type-check backend/
.venv/bin/bandit -q -r backend -c pyproject.toml   # SAST; silent when clean
.venv/bin/pip-audit --local              # known-vulnerability scan of the installed dependencies
```

The same checks run in CI (`.github/workflows/ci.yml`) on every push and pull request, plus a weekly scheduled run so new advisories are caught without a code change. CI has separate jobs for lint/types (`ruff`, `mypy`), SAST and dependency audit (`bandit`, `pip-audit`), the test suite on Python 3.11 and 3.13, the PostgreSQL integration tests, and a full run with `VPI_TEST_REAL_VERIFY=1`. A Bandit finding that is a reviewed false positive carries an inline `# nosec Bxxx` with the reason on the line above.

**PostgreSQL:** SQLite is the default and needs nothing extra. To persist to PostgreSQL set `DATABASE_URL=postgresql://…` (or `VPI_DATABASE_URL`) and install the optional driver: `uv sync --extra postgres` (or `pip install "virtual-physics-institute[postgres]"`). Versioned migrations in `migrations/` run automatically at startup.

## Running Tests

```bash
cd /Users/work/Antigravity/retrieval-v2/virtual_physics_institute
.venv/bin/pytest -m "not e2e"     # fast feedback (~10 s): unit + static + integration
.venv/bin/pytest                  # everything
VPI_TEST_REAL_VERIFY=1 .venv/bin/pytest   # everything, with every verification hitting the real sandbox
```

Tests live in two folders: `tests/unit/` (markers `unit`, `static`) and `tests/integration/` (markers `integration`, `e2e`).
Run just one folder, e.g. `.venv/bin/pytest tests/unit` (~0.1 s).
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
