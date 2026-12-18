# Security Remediation Plan

Tracks the findings from the architecture, code and security-posture reviews. Tick a box only when
the **Done when** condition is met and verified. Update the "Last verified" line when you do.

- `[x]` fixed and verified
- `[ ]` open

Last verified: 2026-12-14 after H1, M1, M2, M3, M4, M5, M6, M7, L3, L4 and the nginx/uvicorn parts of H3 (ruff, mypy, bandit, pip-audit clean; `pytest -m "not e2e"` 402 passed, 3 skipped; `pytest -m e2e` 16 passed). `nginx.conf` and the compose changes are covered by static tests only: no container runtime was running, so `nginx -t` and `docker compose up` have not been run. Do that before deploying.

Standard validation for every item:

```bash
.venv/bin/ruff check . && .venv/bin/mypy
.venv/bin/bandit -q -r backend -c pyproject.toml
.venv/bin/pip-audit --local
.venv/bin/pytest -m "not e2e" && .venv/bin/pytest -m e2e
```

---

## 0. Already fixed

- [x] **Verifier bypass.** Verification scripts could pass by calling `exit()`/`SystemExit` or by swallowing `AssertionError`.
  - Fixed in `backend/provers/sandbox.py`. Tests: `tests/unit/test_sandbox_validators.py`, `tests/integration/test_sandbox_runtime.py`.
- [x] **X-Forwarded-For spoofing.** Rate limits could be evaded by rotating left-hand header entries.
  - `extract_client_ip` uses the right-most entry and `nginx.conf` overwrites the header. Test: `tests/unit/test_client_ip.py`.
- [x] **Version control and CI.** `.gitignore` covers `.env`, `*.db` and `.venv`; CI workflow copied to the repo root.
- [x] **Browser login used the raw API token as the cookie.** Replaced by OIDC login plus opaque server-side sessions (`backend/oidc.py`, `backend/auth_sessions.py`, migration `008`).
  - Docs: `docs/AUTHENTICATION.md`, ADR-14. Tests: `tests/integration/test_oidc_login.py`, `tests/unit/test_oidc_helpers.py`.

---

## 1. Critical

- [x] **C1. Server-held LLM API keys can be sent to an attacker-controlled host.** Fixed 2026-12-14.
  - Where: `backend/schemas.py` (`LLMConfig._validate_endpoint`), `backend/llm_provider.py` (`_call_gemini/_anthropic/_openai/_deepseek`).
  - Fix: use the server's environment key only when `base_url` is empty (vendor default) or its host is in `VPI_ALLOWED_LLM_HOSTS`. Any other `base_url` needs a client-supplied `api_key`.
  - Done when:
    - [x] A request with a public `https` `base_url`, no `api_key` and a server key set never sends the server key (regression test with a mock transport, per provider).
    - [x] A client-supplied `api_key` with a custom `base_url` still works.
    - [x] A `base_url` in `VPI_ALLOWED_LLM_HOSTS` still receives the server key.
    - [x] The misleading comment in `schemas.py` is corrected.

---

## 2. High

- [x] **H1. No TLS; cookies are not `Secure`.**
  - Where: `nginx.conf` (`listen 80`, `X-Forwarded-Proto $scheme`), `docker-compose.yml`.
  - Fix: terminate TLS 1.2+ (prefer 1.3) in nginx, or require an upstream terminator and set `VPI_COOKIE_SECURE=true`. Stop overwriting `X-Forwarded-Proto` with a plain-HTTP value.
  - Done when:
    - [x] Compose serves HTTPS, or fails to start production mode without `VPI_COOKIE_SECURE=true`.
    - [x] The session cookie carries `Secure` and the response carries HSTS in the compose stack.
    - [x] `docs/DEPLOYMENT.md` describes the TLS setup and a test covers the nginx/compose settings.
- [x] **H2. Verifier sandbox is weak by default.** Fixed 2026-12-14.
  - Where: `backend/provers/sandbox.py`, `backend/provers/remote_client.py`, `sandbox_service/`, `docker-compose.yml`, `Dockerfile.sandbox`.
  - Fix: run verification in a separate dedicated rootless sandbox service (`vpi-sandbox`) with zero egress, token authentication, circuit breaker, and production default `VPI_VERIFIER_MODE=remote`.
  - Done when:
    - [x] Compose production profile sets `VPI_VERIFIER_MODE=remote` and connects to `vpi-sandbox`.
    - [x] The app container has no container-runtime socket mounted.
    - [x] The app refuses to start in production without a working sandbox configuration or break-glass.
    - [x] `Dockerfile.sandbox` locks dependencies via PEP 735 sandbox group on Red Hat UBI minimal base.
- [ ] **H3. Infrastructure policy violations.**
  - [ ] Images come from `registry.redhat.io` (postgres, nginx, python base for app and verifier).
  - [x] `POSTGRES_PASSWORD` has no default and compose fails when it is unset; the `DATABASE_URL` default no longer embeds a password.
  - [x] uvicorn no longer binds `0.0.0.0` outside a container network boundary, or the exception is documented and justified. (Documented in `Dockerfile` and `docs/DEPLOYMENT.md`; port 8090 is only `expose`d on `vpi_net`.)
  - [x] nginx runs unprivileged, with `server_tokens off` and `limit_req` on `/api/auth/*` and `POST /api/sessions`. (uid 101, read-only root, no capabilities, listens on 8080/8443; 429 on excess.)
  - [x] `--forwarded-allow-ips` default narrowed to the nginx service address. (Fixed `vpi_net` subnet and `VPI_NGINX_IP`; the `Dockerfile` default is `127.0.0.1`.)
  - Done when `tests/unit/test_deployment_assets.py` asserts each of the above. Only the Red Hat registry images remain; the static tests for the other items exist.

---

## 3. Medium

- [x] **M1. Cost abuse by an authenticated user.** Session creation is limited per IP only; there is no concurrency cap; `max_usd_budget` is optional.
  - Done when:
    - [x] A per-principal limit and a global cap on concurrent auto-runs exist and return 429. (`VPI_MAX_ACTIVE_RUNS_PER_USER` default 5, `VPI_MAX_ACTIVE_RUNS_GLOBAL` default 20; applied on create and on resume with `auto_run`. In external worker mode only the queued-job backlog is capped, globally; there is no per-principal cap there because the queue cannot be queried per owner.)
    - [x] A server-side default and maximum USD ceiling apply when the client omits or exceeds it. (`VPI_DEFAULT_MAX_USD_BUDGET` 10, `VPI_MAX_USD_BUDGET` 100; `backend/run_limits.py`. Sessions created earlier keep their stored budget.)
    - [x] Tests cover both caps. (`tests/integration/test_cost_abuse_limits.py`, `tests/unit/test_run_limits.py`.)
- [x] **M2. `/readyz` discloses the database location and prover details without authentication.**
  - Done when unauthenticated `/readyz` returns only status, and detail is available to admins only (`GET /api/admin/readiness`). Test added.
- [x] **M3. Database file is world-readable (`data/physics_institute.db` is mode 644).**
  - Done when a newly created database directory is 0700 and the SQLite file is forced to 0600 at startup (existing files are tightened), with a test. An existing, shared parent directory is left unchanged.
- [x] **M4. `str(exc)` is returned to clients.** `backend/app.py` fork, rollout and SSE handlers.
  - Done when every client-facing `detail` that could carry internals is a fixed string, the original error is logged, and a test asserts no exception text leaks. Curated domain messages (`QuotaExhaustedError`, `TooManySubscribersError`) are written by the app, contain only agent ids and numbers, and are still returned.
- [x] **M5. `follow_redirects=True` on the shared client** in `backend/arxiv_client.py`.
  - Done when redirects are disabled or each hop is re-validated, with a test. (Disabled; `tests/unit/test_arxiv_atom_parsing.py`.)
- [x] **M6. Rate limiter silently falls back to in-process counters when Redis fails.**
  - Done when the login and OIDC limiters fail closed (or the behaviour is configurable and documented), with a test. (Both fail closed with a generic 503 by default; `VPI_RATE_LIMIT_FAIL_MODE=closed|open` overrides every limiter; a missing `redis` package with `VPI_REDIS_URL` set counts as a failure. Tests: `tests/unit/test_rate_limit_fail_mode.py`, `tests/integration/test_cost_abuse_limits.py`.)
- [x] **M7. Cookie CSRF check fails behind nginx on a non-standard port** (`Host $host` drops the port).
  - Done when nginx uses `$http_host` and a test covers an `Origin` with a port.

---

## 4. Low and hygiene

- [x] **L1.** Add `.dockerignore` (`.env*`, `.venv`, `data/`, `.git`, caches). Add `.env.example` with placeholders only.
- [ ] **L2.** `POST /api/sessions/{id}/directive` takes the session mutation lock; `app.py` stops calling private `session._flush_persistence`, `_lock` and `_requires_client_api_key`.
- [x] **L3.** Remove `"testclient"` from `_LOOPBACK_CLIENTS` and have tests set the client address explicitly. (No test relied on it; a regression test was added.)
- [x] **L4.** API responses carry `Cache-Control: no-store`. (`/api/*` via `SecurityHeadersMiddleware`; SSE responses keep their own `no-cache`.)
- [ ] **L5.** Replace `style-src 'unsafe-inline'` with nonces or hashes (accepted risk until then; script injection is already blocked).
- [ ] **L6.** Return the same status for missing and foreign sessions.
- [ ] **L7.** Remove the three stale `# nosec B608` markers in `backend/persistence.py`.
  - Checked 2026-12-14: bandit prints "nosec encountered, but no failed test" for them, but removing them makes B608 fire on lines 788, 1180 and 1187 (multi-line statement line mismatch). They are **not** stale. Replace the string-built SQL with a fixed query (or fix the marker placement), then close this item.
- [ ] **L8.** OIDC follow-ups: refresh roles from the IdP (or shorten sessions), back-channel logout, an admin endpoint for `AuthSessionStore.revoke_user`, hashed or vault-backed static tokens.

---

## 5. Secrets and configuration (`.env` request)

- [x] Add `python-dotenv` (latest stable) to `pyproject.toml` and `uv.lock`.
- [x] Load `.env` in one place at startup, never overriding real environment variables, and skip it when `VPI_DISABLE_DOTENV=1`.
- [x] `tests/conftest.py` sets `VPI_DISABLE_DOTENV=1` so a developer's `.env` never affects tests.
- [x] Create `.env` (mode 0600, gitignored) with generated `POSTGRES_PASSWORD` and `VPI_API_TOKEN`, and empty provider key slots.
- [x] Create `.env.example` with placeholders for every variable in the README and `docker-compose.yml`.
- [x] `docker-compose.yml` reads every secret from `.env`; no secret has a default value.
- [x] README and `docs/DEPLOYMENT.md` document the `.env` workflow.
- Done when `git ls-files` and `git check-ignore -v .env` show `.env` is ignored and untracked, and the standard validation passes.

---

## 6. Structural items from the code review

- [ ] Replace module-level mutable state in `backend/app.py` with an application-state object.
- [ ] Split `persistence.py`, `orchestrator/phases.py` and `orchestrator/session.py` into smaller modules.
- [ ] `list_sessions` stops loading `state_json` for every row.
- [ ] Enforce the USD budget during a call, not only before it.
- [ ] Surface canned-fallback payloads to the user in the report, not only in logs and events.

---

## Progress

| Section | Done | Total |
|---|---|---|
| 0. Already fixed | 4 | 4 |
| 1. Critical | 1 | 1 |
| 2. High | 1 | 3 |
| 3. Medium | 7 | 7 |
| 4. Low | 3 | 8 |
| 5. Secrets and configuration | 1 | 1 |
| 6. Structural | 0 | 5 |

Update the counts when you tick a box.
