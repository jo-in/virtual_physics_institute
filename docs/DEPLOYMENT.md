# Production Deployment Guide — Virtual Physics Institute

## 1. Quick Start (Docker Compose + PostgreSQL 16)

All secrets live in a `.env` file at the repository root; pass `--env-file .env -f docker/docker-compose.yml` to Compose. It is gitignored and excluded from the Docker build context (`.dockerignore`), so it never enters an image.

```bash
cp .env.example .env && chmod 600 .env
# Fill in POSTGRES_PASSWORD and VPI_API_TOKEN (and/or the VPI_OIDC_* values), for example:
openssl rand -hex 24   # POSTGRES_PASSWORD
openssl rand -hex 32   # VPI_API_TOKEN
# TLS certificate and key for nginx (see section 2); the stack does not start without them
mkdir -p certs && chmod 700 certs
# Shared authentication token between vpi-app and vpi-sandbox (both run as GID 65532)
mkdir -p secrets && chmod 750 secrets
openssl rand -hex 32 > secrets/sandbox_token && chmod 640 secrets/sandbox_token
# On Linux hosts, give GID 65532 read access so both vpi-app and vpi-sandbox can read the secret:
# sudo chgrp 65532 secrets secrets/sandbox_token
# Start PostgreSQL + vpi-sandbox + app + nginx
docker compose --env-file .env -f docker/docker-compose.yml up -d --build
```

`docker compose` refuses to start while `POSTGRES_PASSWORD` is empty. Real environment variables always override `.env`; use `ASC_ENV_FILE` / `VPI_ENV_FILE` to load a different file, or `ASC_DISABLE_DOTENV=1` / `VPI_DISABLE_DOTENV=1` to disable loading. Every `VPI_*` variable in this guide also accepts a canonical `ASC_*` equivalent (which takes precedence over `VPI_*`).

Verify health:
- `GET /healthz` -> `{"status": "ok"}` (unauthenticated liveness check)
- `GET /readyz` -> `{"status": "ok"}` (`200`), or `{"status": "degraded"}` (`503`) if the database is unreachable. It reveals nothing else.
- `GET /api/admin/readiness` (admin only) -> storage location (credentials redacted) and prover inventory.

---

## 2. TLS, Reverse Proxy & SSE Requirements

### TLS in the compose stack

The bundled `nginx` service terminates TLS (TLS 1.2 and 1.3, AEAD ECDHE cipher suites only). Port 80 answers `/healthz` and redirects everything else to HTTPS (`308`). Put a certificate and key in `./certs/tls.crt` and `./certs/tls.key`; the directory is mounted read-only and is gitignored and excluded from the Docker build context. nginx does not start without them.

- **Production:** use a certificate from your organisation's CA or an ACME client. Never reuse a development certificate.
- **Local trial only** (self-signed, browsers will warn):

  ```bash
  openssl req -x509 -newkey rsa:3072 -sha256 -days 30 -nodes \
    -keyout certs/tls.key -out certs/tls.crt \
    -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
  chmod 640 certs/tls.key
  # nginx runs as uid/gid 101; on a Linux host give that group read access (see below)
  sudo chgrp 101 certs certs/tls.key && chmod 750 certs
  ```

nginx runs unprivileged: as uid 101 with a read-only root filesystem, a bounded `/tmp` tmpfs (`64m`), all capabilities dropped and `no-new-privileges`. Inside the container it listens on 8080 (HTTP) and 8443 (HTTPS with HTTP/2); compose publishes them as host ports 80 and 443. On port 8080, `map $http_host $vpi_host_allowed` restricts `308` HTTPS redirects to explicitly allowed hostnames (defaulting to `localhost`, `127.0.0.1`, and `[::1]`) and returns `421 Misdirected Request` for unlisted hosts to prevent open redirects — add your production hostname(s) to `$vpi_host_allowed` (and `VPI_ALLOWED_HOSTS`) before exposing port 80 publicly. Because the container user is not root, `certs/` must be traversable and `certs/tls.key` readable by gid 101 (as above, or an equivalent ACL); do not make the key world-readable. `server_tokens` is off, and nginx rate-limits `/api/auth/*` (30 requests/min per address, burst 20) and `POST /api/sessions` (10 requests/min, burst 10), answering `429`.

The app trusts `X-Forwarded-*` headers only from the nginx container. Compose puts every service on the `vpi_net` network (subnet `VPI_NET_SUBNET`, default `172.28.0.0/24`), gives nginx the fixed address `VPI_NGINX_IP` (default `172.28.0.10`), and sets both `VPI_FORWARDED_ALLOW_IPS` and `VPI_TRUSTED_PROXIES` to that address (so peer containers such as `vpi-sandbox` or `postgres` cannot spoof `X-Forwarded-For` or `X-Forwarded-Proto`). If the default subnet clashes with your network, change `VPI_NET_SUBNET` and `VPI_NGINX_IP` together. Uvicorn binds `0.0.0.0` inside the app container because the proxy cannot reach loopback there; port 8090 is never published, so only services on `vpi_net` can connect.


The published ports bind to `127.0.0.1` by default. Set `VPI_BIND_ADDR` to the interface you want to expose, and `VPI_HTTP_PORT` / `VPI_HTTPS_PORT` to change the host ports. nginx forwards the client-visible `Host` (including a non-standard port) and `X-Forwarded-Proto: https`, and the app derives the effective scheme via `effective_request_scheme()` / `effective_scope_scheme()` (honoring `X-Forwarded-Proto` from trusted proxies even under `VPI_COOKIE_SECURE=auto`), while compose sets `VPI_COOKIE_SECURE=true` so session cookies always carry `Secure` and responses carry HSTS.

### Your own TLS terminator

The application runs Uvicorn with `--proxy-headers --forwarded-allow-ips "${VPI_FORWARDED_ALLOW_IPS:-127.0.0.1}"`; set `VPI_FORWARDED_ALLOW_IPS` to your proxy's address. If you terminate TLS elsewhere (Caddy, cloud ALB), keep the proxy's port-80 listener off the public network, keep `VPI_COOKIE_SECURE=true`, forward the original `Host` with its port, and disable response buffering so Server-Sent Events (`/api/sessions/{id}/events`) flush immediately. See [`nginx.conf`](../nginx.conf) for a working reference; the essential proxy directives are:

```nginx
location / {
    proxy_pass http://127.0.0.1:8090;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $remote_addr;

    # Required for live SSE event streaming:
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
}
```

Set:
- `VPI_ENV=production` (disables `/docs`, `/redoc`, `/openapi.json` by default unless `VPI_ENABLE_DOCS=1`, and defaults `VPI_LOG_FORMAT=json`)
- `VPI_TRUST_PROXY_HEADERS=1` (rate limiters key on the right-most `X-Forwarded-For` entry, i.e. the address your single trusted proxy saw; the proxy must overwrite, not append to, client-supplied `X-Forwarded-For`)
- `VPI_COOKIE_SECURE=true` (forces `Secure` login cookies and emits `Strict-Transport-Security: max-age=31536000; includeSubDomains`)
- `VPI_TRUSTED_PROXIES=172.28.0.10/32` (optional comma-separated CIDR allowlist of reverse proxies trusted to supply `X-Forwarded-For` and `X-Forwarded-Proto`; falls back to `VPI_TRUST_PROXY_HEADERS=1` when unset)
- `VPI_ALLOWED_HOSTS=vpi.example.com` (optional comma-separated trusted `Host` header allowlist; enforced automatically as `localhost`/`127.0.0.1`/`::1` in unauthenticated local mode to prevent DNS rebinding)
- `VPI_OLLAMA_BASE_URL=http://127.0.0.1:11434` (required to permit loopback Ollama endpoints in authenticated or production mode)
- `VPI_BEARER_AUTH_FAILURES_PER_MINUTE=20` (fail-closed per-IP rate limit on invalid `Authorization: Bearer` tokens)

---

## 3. Authentication, Ownership & API Keys

Browser users should sign in through OIDC; tokens are for scripts and CI. Both produce the same `Principal`. Login sessions are opaque, server-side and revocable. Full details are in [`AUTHENTICATION.md`](AUTHENTICATION.md).

| Variable | Behavior |
|---|---|
| `VPI_OIDC_ISSUER`, `VPI_OIDC_CLIENT_ID`, `VPI_OIDC_CLIENT_SECRET`, `VPI_OIDC_REDIRECT_URI` | Enable OIDC login (authorization code + PKCE, `https` required except loopback). The app refuses to start if the configuration is incomplete. Register `<public origin>/api/auth/oidc/callback` as the redirect URI. When OIDC is on, the token-to-session exchange (`POST /api/auth/login`) returns `403`. |
| `VPI_OIDC_SCOPES`, `VPI_OIDC_USER_ID_CLAIM`, `VPI_OIDC_GROUPS_CLAIM`, `VPI_OIDC_ADMIN_GROUPS`, `VPI_OIDC_ALLOWED_GROUPS` | Claim mapping. Members of an admin group get `role="admin"`; if an allow-list is set, other users are refused. |
| `VPI_AUTH_SESSION_MAX_HOURS`, `VPI_AUTH_SESSION_IDLE_MINUTES` | Session absolute lifetime (default 8 h) and idle timeout (default 120 min). |
| `VPI_API_TOKEN` | Single admin token (`user_id="admin"`, `role="admin"`). When none of `VPI_API_TOKEN`, `VPI_API_TOKENS` or `VPI_OIDC_ISSUER` is set, only direct non-proxied loopback callers are accepted (local-development exception). |
| `VPI_API_TOKENS` | Multi-user mapping in CSV (`alice:secretA:user,boss:secretB:admin`) or JSON (`{"secretA": {"user_id": "alice", "role": "user"}}`). Non-admin callers may only access and list their own sessions (`owner_id`), while global roster (`POST/DELETE /api/researchers*`) and project creation (`POST /api/projects`) require `role="admin"`. |
| Provider keys (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`) | Recommended server-side credentials. Client-supplied `api_key` values are never persisted; resuming an in-flight live session created with client-only keys returns `409` if server credentials are absent. |

---

## 4. Verification Sandbox Isolation

- **Production Mode (`VPI_VERIFIER_MODE=remote`):** Untrusted verification scripts run in a separate, dedicated `vpi-sandbox` container service reachable over an internal network with zero egress (`internal: true`).
  - Authentication, Secret Hygiene & TLS: `X-Sandbox-Token` configured via `VPI_SANDBOX_AUTH_TOKEN` or `VPI_SANDBOX_AUTH_TOKEN_FILE` (set `VPI_SANDBOX_UNLINK_TOKEN_FILE=1` when staging the token in a writable tmpfs file to unlink it immediately after startup read). `/v1/verify` rejects lone UTF-16 surrogates (`400`) before acquiring concurrency slots and scrubs/fails any prover response containing the sandbox auth token. `vpi-sandbox` enforces TLS 1.2+ when TLS is configured, and both server and client fail closed on half-configured TLS/mTLS (e.g. cert without key).
  - Resilience: Outages report `UNAVAILABLE` status, skipping LLM repair loops; consecutive outages trip the sustained-outage circuit breaker (`VPI_SANDBOX_BREAKER_THRESHOLD`, default `3`) with phase and generation rollback.
  - Observability: `vpi_sandbox_up` gauge reflects live readiness and verification outcomes; alert on `vpi_sandbox_up == 0` or `vpi_prover_runs_total{status="UNAVAILABLE"}`.
  - Break-Glass: In emergency scenarios without sandbox connectivity, `VPI_VERIFIER_MODE=subprocess` with `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1` allows in-process fallback.
- **Development Mode (`VPI_VERIFIER_MODE=subprocess`):** Local AST-validated SymPy/SciPy/mpmath with restricted builtins, AST sympification guard, `sys.meta_path` submodule blocking, scratch `HOME`, CPU/fsize rlimits, and audit hook containment.
- **Timeouts & Native Prover Toolchains:** Configure per-prover timeouts with `VPI_SYMPY_TIMEOUT_SECONDS` (default `15`), `VPI_NUMERIC_TIMEOUT_SECONDS` (default `30`), and `VPI_LEAN_TIMEOUT_SECONDS` (default `45`). The `full` stage of `docker/Dockerfile.vpi-sandbox` defaults to `INSTALL_LEAN4=1` with pinned `elan` per-arch checksums and populates read-only `/opt/physlean` with pre-compiled Mathlib + Physlib (formerly PhysLean) `.olean` caches (`--build-arg INSTALL_LEAN4=0` skips Lean 4, and `--build-arg INSTALL_CADABRA2=1` adds Cadabra2). For standalone `docker/Dockerfile.sandbox`, build `--target full --build-arg INSTALL_LEAN4=1 --build-arg ELAN_VERSION=4.0.0 --build-arg ELAN_SHA256=<sha256> --build-arg INSTALL_CADABRA2=1` (`INSTALL_LEAN4=1` fails closed without `ELAN_SHA256` and `INSTALL_CADABRA2=1` fails if `cadabra2` is unavailable) and point `PHYSLEAN_PROJECT_DIR` (default `/opt/physlean`) to the Lake project directory. When native provers are enabled, isolate them from persistent token files via a separate UID/mount namespace (or `bwrap` / tmpfs + `VPI_SANDBOX_UNLINK_TOKEN_FILE=1`).
- **Deprecated Container Mode (`VPI_VERIFIER_MODE=container`):** Single-container CLI invocation, superseded by `remote` mode.

---

## 4b. Cost-Abuse and Rate Limits

Every authenticated caller can start LLM-backed runs, so the server bounds what one principal can spend. All values are environment variables; an invalid or non-positive value is ignored with a warning and the default applies, so a typo never removes a limit.

| Variable | Default | Effect |
|---|---|---|
| `VPI_MAX_ACTIVE_RUNS_PER_USER` | `5` | Concurrent auto-runs one principal may have. Above it, `POST /api/sessions` (with `auto_run`) and `POST /api/sessions/{id}/resume?auto_run=true` return `429` with `Retry-After`. Runs are charged to the session owner. |
| `VPI_MAX_ACTIVE_RUNS_GLOBAL` | `20` | Concurrent auto-runs across all principals. In `VPI_WORKER_MODE=external` it caps the number of queued jobs instead. |
| `VPI_DEFAULT_MAX_USD_BUDGET` | `10` | USD ceiling applied when a client omits `max_usd_budget`. Never above `VPI_MAX_USD_BUDGET`. |
| `VPI_MAX_USD_BUDGET` | `100` | Highest ceiling a client may request; larger values are lowered to it. |
| `VPI_SESSIONS_PER_MINUTE` | `10` | Per-address limit on session creation. |
| `VPI_ANTHROPIC_MAX_TOKENS` | `16384` | Anthropic output `max_tokens` cap (clamped `1024..64000`). |
| `VPI_LIVE_LLM_BREAKER_THRESHOLD` | `3` | Consecutive live LLM call failures before aborting the phase fail-closed (no canned fallback). |
| `VPI_LIVE_LLM_FATAL_THRESHOLD` | `2` | Consecutive fatal live LLM errors (HTTP 400/401/403/404, missing API key, SSRF block) before aborting. |

Notes: the active-run caps count runs in the API process; with several replicas each replica applies them separately, and in external worker mode the number of running jobs is bounded by the number of workers. Sessions created before the USD ceiling existed keep the budget they were created with.

When `VPI_REDIS_URL` is set, rate limits are shared across replicas through Redis. If Redis is unreachable (or the `redis` package is missing), the login and SSO limiters **fail closed** and answer `503`, because per-process counters would multiply the allowed attempts by the replica count. The other limiters (for example session creation) fall back to per-process counters and log a warning. Set `VPI_RATE_LIMIT_FAIL_MODE=closed` or `open` to apply one behaviour to every limiter. Without `VPI_REDIS_URL`, per-process counters are used by design; run a single replica or set it for any multi-replica deployment.

---

## 5. Database, Retention & Observability

- **PostgreSQL Pool:** `DATABASE_URL=postgresql://...` enables `psycopg_pool.ConnectionPool` (`VPI_DB_POOL_MIN=2`, `VPI_DB_POOL_MAX=10`). Versioned SQL migrations (`001`–`017`, bundled inside `agentic-science-core` and synced with root `migrations/`) run automatically on startup and are recorded in `<prefix>schema_migrations` (`vpi_schema_migrations` for `vpi-physics`, domain-prefixed for new domains), followed by idempotent `domain_plugin.seed_defaults(store)` and `domain_plugin.extra_migrations()`.
- **SQLite file permissions:** a new SQLite database directory is created `0700` and the database file is forced to `0600` on startup (SQLite gives `-wal`/`-shm` the same mode). Use PostgreSQL in production.
- **Retention Pruning:** Configure `VPI_SESSION_RETENTION_DAYS` and invoke `PersistenceStore.prune_expired_sessions()` on a cron/maintenance schedule.
- **Metrics & Logging:** `GET /metrics` (gated by `VPI_ENABLE_METRICS=1`, protected by admin auth `_require_admin`) serves Prometheus text exposition; storage locations are redacted on non-admin routes. `VPI_LOG_FORMAT=json` emits redacted single-line JSON logs with `request_id` (`X-Request-ID`) and `session_id`.

---

## 6. CI & Release Workflows

- **CI:** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs lint (`ruff`), type-check (`mypy`), SAST (`bandit`), `pip-audit`, Python 3.11/3.13 tests, PostgreSQL integration tests, and `VPI_TEST_REAL_VERIFY=1` runs.
- **Release:** [`.github/workflows/release.yml`](../.github/workflows/release.yml) automates ordered PyPI Trusted Publishing (OIDC: `agentic-science-sandbox` → `agentic-science-core` → `vpi-physics` / `vibe-bio` / `vci-chemistry`) and GHCR OCI sandbox image builds (`asc-sandbox-base`, `vpi-sandbox`, `vibe-sandbox`, `vci-sandbox`).

---

## 7. Kubernetes / OpenShift

See [`KUBERNETES.md`](KUBERNETES.md) for reference manifests and the constraints that differ from Compose (PostgreSQL required, TLS-enabled `vpi-sandbox` remote verifier service in `deploy/k8s/vpi-sandbox.yaml`, single replica unless Redis and workers are added).

---

## 8. Multi-Package Workspace & Sandbox Image Layering

- Install all workspace packages locally with `uv sync --all-packages --extra dev`.
- Set `ASC_DOMAIN=physics` (or `vibe` / `chemistry`) for the API server (`asc-server` / `vpi-server`) and `ASC_SANDBOX_PLUGIN=physics` for the remote verifier sandbox (`asc-sandbox`).
- **Docker Compose (`docker/Dockerfile.sandbox`):** Self-contained multi-stage UBI9 build installing the `sandbox` dependency group (`agentic-science-sandbox` + `sympy`/`numpy`/`scipy`/`mpmath`) and `packages/vpi-physics` with `--no-deps` so `httpx`, `fastapi`, `python-dotenv`, and `agentic_science_core` stay absent.
- **Layered OCI Releases (`docker/Dockerfile.sandbox-base` + `docker/Dockerfile.{vpi,vibe,vci}-sandbox`):** Build the minimal base image from `docker/Dockerfile.sandbox-base` (`asc-sandbox-base`, installing only `agentic-science-sandbox`), then layer domain verifiers in `docker/Dockerfile.{vpi,vibe,vci}-sandbox` (`FROM asc-sandbox-base:latest`, installing domain compute libraries + `--no-deps` plugin package with build-time checks verifying `httpx`, `fastapi`, `python-dotenv`, and `agentic_science_core` are absent).
