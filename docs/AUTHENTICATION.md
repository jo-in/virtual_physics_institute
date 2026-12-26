# Authentication & Sessions

The institute has three ways to identify a caller. They share one authorization model: a `Principal`
(`user_id`, `role`) owns sessions (`owner_id`); admins see everything, users see their own.

> **Environment & Cookie Namespacing:** Every `VPI_*` environment variable below also accepts a canonical `ASC_*` name (which takes precedence over `VPI_*`). Session and OIDC cookies are namespaced by the active `DomainManifest.namespace_prefix` (`{prefix}_session`, `{prefix}_oidc_bind`, `{prefix}_token` — i.e., `vpi_*` for `physics`, `vibe_*` for `vibe`, `vci_*` for `chemistry`).

| Caller | Credential | Intended use |
|---|---|---|
| Browser user | **OIDC login** → opaque server-side session cookie (`{prefix}_session`, `vpi_session` for Physics) | Production, multi-user |
| Script / worker / CI | `Authorization: Bearer <service token>` (`ASC_API_TOKEN`/`VPI_API_TOKEN`, `ASC_API_TOKENS`/`VPI_API_TOKENS`) | Service accounts |
| Developer on localhost | *Nothing* (loopback only) | **Local-development exception** — see below |

## 1. OIDC login with opaque sessions

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as VPI API
    participant I as Identity provider
    B->>A: GET /api/auth/oidc/login?next=/
    A->>A: store hash(state), nonce, PKCE verifier, hash(binding)
    A-->>B: 302 to IdP (state, nonce, S256 challenge) + vpi_oidc_bind cookie
    B->>I: authenticate (MFA, SSO policy)
    I-->>B: 302 /api/auth/oidc/callback?code&state
    B->>A: callback (+ vpi_oidc_bind cookie)
    A->>A: consume state once, compare binding, check expiry
    A->>I: POST token endpoint (code, PKCE verifier, client auth)
    I-->>A: id_token
    A->>A: verify signature (JWKS), iss, aud, azp, exp, iat, nonce
    A->>A: map claims -> Principal, create session row (hash only)
    A-->>B: 302 next + vpi_session cookie (random 256-bit id)
```

* The browser holds only a random identifier. Who the user is, their role and the expiry live in the
  `vpi_auth_sessions` table, keyed by the **SHA-256 hash** of the identifier, so a database leak cannot be
  replayed. Login transactions (`vpi_oidc_login_state`) are single-use and expire after 10 minutes.
* Cookies are `HttpOnly`; `vpi_session` is `SameSite=Strict`, `Secure` over HTTPS (`VPI_COOKIE_SECURE`).
  The short-lived `vpi_oidc_bind` cookie is `SameSite=Lax` (it must accompany the redirect back from the IdP)
  and is scoped to `/api/auth/oidc`; it binds the login to the browser that started it (login CSRF).
* Cookie-authenticated unsafe requests pass CSRF validation: `Sec-Fetch-Site: cross-site` is rejected, and `Origin` (or `Referer` when `Origin` is absent) must match the effective scheme (honoring `X-Forwarded-Proto` only from trusted proxies) and case-insensitive `Host`.
* Logout (`POST /api/auth/logout`) deletes the server-side row: revocation is immediate.
* `GET /api/auth/status` (unauthenticated) tells the UI whether authentication is required, whether the caller is
  signed in (`user_id`, `role`) and, when OIDC is on, the login URL (`/api/auth/oidc/login`).
* ID tokens must be signed with an asymmetric algorithm (`RS256/384/512`, `PS256/384/512`, `ES256/384`); `none` and
  HMAC are refused. `exp`, `iat`, `iss`, `aud` and `sub` are required, and a 60 s clock-skew leeway applies.
  The authorization-code redirect target is fixed by configuration, and `next` accepts same-site paths only.
* The issuer, discovery-document endpoints (authorization, token, JWKS) and redirect URI must use `https` (`http` only
  for loopback hosts). The IdP must advertise PKCE `S256` if it publishes `code_challenge_methods_supported`.
  Calls to the IdP time out after 10 s and never follow redirects.
* With a client secret the code exchange uses `client_secret_basic` unless the IdP only supports `client_secret_post`;
  without one, the client is treated as a public PKCE client.
* If the login cannot be started (IdP unreachable, bad discovery document) `/api/auth/oidc/login` answers `503`.
  A failed or denied callback redirects to `/?login_error=failed` or `/?login_error=denied`.
* `/api/auth/login`, `/api/auth/oidc/login` and `/api/auth/oidc/callback` are rate-limited per client address
  (10 and 30 requests per minute). These limiters **fail closed** (`503`) if a configured shared Redis backend is
  unavailable (see [Rate limiting](#rate-limiting)). All `/api/*` responses carry `Cache-Control: no-store`.

### Configuration

Setting `VPI_OIDC_ISSUER` turns OIDC on. The rest is validated at startup: an incomplete or unsafe
configuration makes the application **refuse to start** rather than fall open.

| Variable | Purpose |
|---|---|
| `VPI_OIDC_ISSUER` | Issuer URL; discovery is read from `<issuer>/.well-known/openid-configuration`. https required (http only for `localhost`). |
| `VPI_OIDC_CLIENT_ID` | Client id registered at the IdP. |
| `VPI_OIDC_CLIENT_SECRET` | Client secret for a confidential client (recommended). Omit for a public PKCE-only client. Supply it from a secret store/environment, never from the repository. |
| `VPI_OIDC_REDIRECT_URI` | Exact callback URL registered at the IdP, e.g. `https://vpi.example.com/api/auth/oidc/callback`. Its path must be `/api/auth/oidc/callback` with no query string. |
| `VPI_OIDC_SCOPES` | Default `openid profile email` (comma or space separated). `openid` is always included. Add the scope your IdP needs to emit groups. |
| `VPI_OIDC_USER_ID_CLAIM` | Claim used as the user id (default `sub`). Stored as `oidc:<value>` so it can never collide with `local`, `admin` or a service-token user. |
| `VPI_OIDC_GROUPS_CLAIM` | Claim with the user's groups (default `groups`; dotted paths like `realm_access.roles` work). **Must be present in the ID token.** |
| `VPI_OIDC_ADMIN_GROUPS` | Comma-separated groups that receive `role="admin"`. Everyone else is `user`. |
| `VPI_OIDC_ALLOWED_GROUPS` | Optional allow-list; users in none of these groups are denied (`/?login_error=denied`). |
| `VPI_AUTH_SESSION_MAX_HOURS` | Absolute session lifetime (default 8). |
| `VPI_AUTH_SESSION_IDLE_MINUTES` | Sliding inactivity timeout (default 120). |

IdP setup (any OIDC provider; Keycloak/Okta/Entra/IBM Verify differ only in menus):
1. Create an **Authorization Code** client with PKCE (S256) enabled; no implicit or password flows.
2. Register the exact redirect URI above. Do not use wildcards.
3. Add a "groups" claim to the **ID token** (for Keycloak: a *Group Membership* mapper with "Add to ID token").
4. Enforce MFA and session policy at the IdP; this application deliberately does not duplicate them.

## 2. Service tokens (non-browser callers)

`VPI_API_TOKEN` (single admin, `user_id="admin"`) and `VPI_API_TOKENS` (multi-user) are accepted as
`Authorization: Bearer …` and are the way scripts and CI authenticate. Tokens are compared in constant time. A presented
bearer credential that fails is a `401`; it never falls back to a cookie.

`VPI_API_TOKENS` is either CSV (`alice:secretA:user,boss:secretB:admin`; the role defaults to `user`) or JSON
(`{"secretA": {"user_id": "alice", "role": "user"}}` or a list of `{"token", "user_id", "role"}` objects). If a secret
appears in both `VPI_API_TOKEN` and `VPI_API_TOKENS`, `VPI_API_TOKEN` wins.

The external deliberation worker (`python -m backend.worker`, see [`ARCHITECTURE.md`](ARCHITECTURE.md) ADR-15) does not
call the HTTP API and has no credentials of its own: it reads the same database, and jobs carry the `owner_id` of the
principal that enqueued them.

Without OIDC, a browser can also exchange a service token once at `POST /api/auth/login`: the response sets an
**opaque `vpi_session` cookie**; the token itself is never stored in the browser. With OIDC enabled this
exchange is disabled (`403`) so browsers have exactly one login path.

## 3. Local-development exception (no authentication)

> **This is a deliberate exception to the "authenticate every caller" rule.** It exists so that
> `uvicorn backend.app:app` works out of the box on a developer machine.

When **neither** a service token **nor** `VPI_OIDC_ISSUER` is configured:

* only **direct loopback** peers (`127.0.0.1`, `::1`) are served, as `local` / `admin`;
* `TrustedHostGuardMiddleware` enforces a loopback-only `Host` header allowlist (`localhost`, `127.0.0.1`, `::1`, any port) and rejects any other `Host` header with HTTP `400 Invalid host header` to block DNS-rebinding attacks from malicious web pages (set `VPI_ALLOWED_HOSTS` to explicitly allowlist hostnames in any deployment mode);
* any request carrying any proxy forwarding header (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`, `X-Forwarded-Host`, `X-Forwarded-Proto`, or `CF-Connecting-IP`) is refused (`403`), so a reverse proxy in front of a
  forgotten configuration cannot expose the API;
* every remote peer is refused (`403`).

Configuring **any** service token or OIDC removes the exception entirely: loopback callers then need
credentials like everyone else (covered by `test_dev_mode_loopback_exception_applies_only_without_tokens_or_oidc`
and `test_loopback_bypass_is_disabled_when_oidc_is_configured`). Never run a shared or internet-reachable
deployment without one of them; the Docker Compose stack always sets `VPI_ENV=production` and is intended to
be configured with OIDC and/or a token.

## 4. Authorization

Every `/api/*` route except the `/api/auth/*` endpoints and `GET /api/domain/manifest` requires a `Principal`; `/healthz` and `/readyz` are public.

* **Sessions:** each session records its `owner_id`. Users can list and access only their own sessions; admins can
  access all of them (`403` otherwise).
* **Admin-only:** `POST`/`DELETE /api/researchers*`, `POST /api/researchers/restore-defaults`, `POST`/`PATCH`/`DELETE /api/projects*`, `POST`/`DELETE /api/projects/{id}/references*`, `POST /api/projects/{id}/references/{ref_id}/extract`, `GET /api/admin/readiness`, and `GET /metrics`. Non-admin callers also receive redacted storage summaries without local filesystem paths.
* **Run limits:** auto-runs are charged to the session owner against `VPI_MAX_ACTIVE_RUNS_PER_USER` and
  `VPI_MAX_ACTIVE_RUNS_GLOBAL`, and a client-requested `max_usd_budget` is capped by `VPI_MAX_USD_BUDGET`
  (see [`DEPLOYMENT.md`](DEPLOYMENT.md#4b-cost-abuse-and-rate-limits)).

### Rate limiting

Limiters key on the client address (`X-Forwarded-For` — falling back to `X-Real-IP` when `X-Forwarded-For` is absent — only from peers matching `VPI_TRUSTED_PROXIES`, or when `VPI_TRUST_PROXY_HEADERS=1`, using the right-most `X-Forwarded-For` entry). Invalid `Authorization: Bearer` attempts are throttled per IP via `VPI_BEARER_AUTH_FAILURES_PER_MINUTE` (default `20`), and lockout is checked *before* token validation (`ensure_not_limited_async`) so locked-out IPs receive `429` before candidate tokens are tested while clean IPs presenting valid tokens are never penalized. Without `VPI_REDIS_URL` counters are per process; with it they are shared across replicas. If the shared
backend fails, the login and OIDC limiters answer `503` instead of falling back to per-process counters, while others
(for example session creation) fall back and log a warning. `VPI_RATE_LIMIT_FAIL_MODE=closed|open` applies one
behaviour to every limiter. The bundled nginx additionally limits `/api/auth/*` to 30 requests/min per address.

## 5. Operations

* **Offboarding:** disable the user at the IdP, then end their sessions immediately with
  `AuthSessionStore(store).revoke_user("oidc:<sub>")` (programmatic; no admin endpoint yet). Otherwise their
  session ends at the idle/absolute timeout.
* **Housekeeping:** expired sessions and login transactions are deleted on use and pruned on every login start.
* **Rollout from the old scheme:** the `vpi_token` cookie (which held the raw API token) is no longer accepted
  and is cleared on the next login/logout. Users sign in once more.
* **Logs:** `OIDC login succeeded` / `denied` / `failed` are logged; tokens, codes and secrets never are.

## 6. Known limitations

* Roles and group policy are evaluated **at login**; a group change at the IdP applies to new sessions.
* Groups come from the ID token only (no `userinfo` call); access/refresh tokens are not retained.
* Logout ends the application session but not the IdP's SSO session, and back-channel logout is not implemented.
* `VPI_API_TOKEN(S)` values are plaintext environment secrets; rotate them through your secret manager.
