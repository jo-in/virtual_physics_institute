# Kubernetes & OpenShift Reference Deployment — Virtual Physics Institute

This guide shows how to run the institute on Kubernetes or OpenShift. It is a **reference**: the manifests were written
from the application's code and configuration (`backend/`, `docker/Dockerfile`, `docker/docker-compose.yml`, `nginx.conf`) and have not
been applied to a live cluster in this repository. Review every value (image names, hostnames, CIDRs, resource sizes)
before use. The Docker Compose stack in [`DEPLOYMENT.md`](DEPLOYMENT.md) remains the tested path. Authentication details
are in [`AUTHENTICATION.md`](AUTHENTICATION.md); component roles are in [`ARCHITECTURE.md`](ARCHITECTURE.md).

Commands use `kubectl`; on OpenShift substitute `oc` (they accept the same arguments). Sections marked **OpenShift** or
**Kubernetes** apply to one platform only.

---

## 1. Target Topology

```mermaid
flowchart LR
    User["Browser / CI"] -->|"HTTPS"| Edge["OpenShift Route (edge TLS)<br/>or Kubernetes Ingress"]
    Edge -->|"HTTP :8090"| Svc["Service vpi-app (ClusterIP)"]
    Svc --> App["Deployment vpi-app<br/>1 replica (uvicorn)"]
    App -->|"TLS"| PG[("PostgreSQL<br/>operator or managed")]
    App -->|"HTTPS"| LLM["LLM providers, IdP, export.arxiv.org"]
    Cron["CronJob vpi-prune"] --> PG
    subgraph Optional["Optional: scale-out (section 8)"]
        Redis[("Redis")]
        Worker["Deployment vpi-worker<br/>python -m backend.worker"]
    end
    App -.-> Redis
    Worker -.-> Redis
    Worker -.-> PG
```

What replaces the Compose services:

| Compose | Kubernetes / OpenShift |
|---|---|
| `nginx` (TLS, redirect, SSE settings) | Route or Ingress controller (TLS termination, HTTP→HTTPS redirect, long timeouts) |
| `postgres` container | PostgreSQL operator or managed service (not a hand-written StatefulSet) |
| `vpi_net` + fixed nginx IP | `NetworkPolicy` + both `VPI_TRUSTED_PROXIES` and `VPI_FORWARDED_ALLOW_IPS` set to the router/ingress address range |
| `.env` file | `Secret` (credentials) and `ConfigMap` (everything else), injected as environment variables (`ASC_*` canonical prefix takes precedence over `VPI_*`) |
| `vpi-sandbox` container (`docker/Dockerfile.sandbox` over internal `vpi_sandbox_net`) | Dedicated `vpi-sandbox` Deployment + Service + zero-egress `NetworkPolicy` (`deploy/k8s/vpi-sandbox.yaml`; or `deploy/k8s/vibe-sandbox.yaml` for VIBE); see section 3 |

---

## 2. Constraints That Shape the Deployment

| Topic | Behaviour in the code | Consequence |
|---|---|---|
| **Replicas** | Auto-run tasks, the session cache, the SSE fan-out and (without Redis) rate limits live in process memory. | Run **one** `vpi-app` replica with `strategy: Recreate` unless you adopt section 8 (Redis + external workers + PostgreSQL). |
| **Database** | SQLite is the default and writes to `/app/data`, which is not writable under an arbitrary UID or a read-only root filesystem. | Always set `DATABASE_URL` to PostgreSQL. Migrations run at startup under a PostgreSQL advisory lock, so concurrent pods are safe. |
| **Verifier isolation** | `VPI_VERIFIER_MODE=remote` delegates verification to the standalone TLS-enabled `vpi-sandbox` service (`deploy/k8s/vpi-sandbox.yaml`). `VPI_VERIFIER_MODE=container` shells out to `docker`/`podman` and is deprecated. | Deploy `vpi-sandbox` with TLS (`VPI_VERIFIER_URL=https://vpi-sandbox.vpi.svc.cluster.local:8091`, `VPI_VERIFIER_CA_BUNDLE`, and `vpi-sandbox-token`). Keep `VPI_VERIFIER_MODE=subprocess` + `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1` as a break-glass fallback only. See section 3. |
| **TLS** | The app speaks plain HTTP on 8090 and binds `0.0.0.0` inside the pod (documented exception in the `Dockerfile`). | Terminate TLS at the Route/Ingress; expose the app only through a `ClusterIP` Service and restrict who may reach it with a `NetworkPolicy`. |
| **Client IP** | Rate limits and proxy-aware scheme detection key on the right-most `X-Forwarded-For` / `X-Forwarded-Proto` entry; `backend/security.py` enforces `VPI_TRUSTED_PROXIES` (CIDR allowlist) while Uvicorn's `--proxy-headers` uses `VPI_FORWARDED_ALLOW_IPS`. | Set both `VPI_TRUSTED_PROXIES` and `VPI_FORWARDED_ALLOW_IPS` to the router/ingress pods' address range, never `*` unless a `NetworkPolicy` guarantees only the router can connect. |
| **Cookies / HSTS** | `VPI_COOKIE_SECURE=true` forces `Secure` cookies and HSTS. | Required, because the pod itself only sees HTTP. |
| **Temp files** | Each verification uses a scratch directory from `tempfile` (`/tmp`). | With `readOnlyRootFilesystem: true`, mount an `emptyDir` at `/tmp`. |
| **Non-root user** | The image declares `USER vpi` by name. | OpenShift assigns a random UID, which works because the application files are world-readable. On Kubernetes, `runAsNonRoot` cannot verify a named user, so set a numeric `runAsUser`. |

### Base image

The repository `docker/Dockerfile` builds on `python:3.11-slim` from Docker Hub (pinned by digest). For clusters that follow the Red Hat registry
policy, rebuild both stages on a supported UBI 9 Python minimal image from `registry.redhat.io` (the application needs
Python ≥ 3.11) and pin the result by digest. This guide does not change the `Dockerfile`; the rebuilt image has not been
tested here.

---

## 3. Verification Sandbox on a Cluster

In Kubernetes and OpenShift environments, verification isolation is achieved by deploying the dedicated `vpi-sandbox`
service (`deploy/k8s/vpi-sandbox.yaml`) and configuring `VPI_VERIFIER_MODE=remote` and `VPI_VERIFIER_URL=https://vpi-sandbox.vpi.svc.cluster.local:8091`.

The `vpi-sandbox` pod (`deploy/k8s/vpi-sandbox.yaml`) runs with minimal privileges:
* Non-root UID/GID `65532:65532`, `allowPrivilegeEscalation: false`, all capabilities dropped, `seccompProfile: RuntimeDefault`, read-only root filesystem;
* `automountServiceAccountToken: false`, zero access to cluster API credentials or application secrets;
* `ASC_SANDBOX_PLUGIN: "physics"`, `terminationGracePeriodSeconds: 195`, split `--liveness` (`startupProbe`/`livenessProbe`) and `--readiness` (`readinessProbe`) exec probes, and a `PodDisruptionBudget` (`minAvailable: 1`);
* Dedicated Secret `vpi-sandbox-token` for `X-Sandbox-Token` authentication;
* `NetworkPolicy` enforcing strict ingress from `vpi-app` / `vpi-worker` on TCP 8091 and total denial of egress (`egress: []`);
* Optional cluster-specific sandboxed runtime (e.g., adding `runtimeClassName: gvisor` if your cluster provides one — not set in the stock manifest).

---

## 4. Namespace, Secret and ConfigMap

```bash
kubectl create namespace vpi        # OpenShift: oc new-project vpi
```

### Secret

Put credentials in a file outside the repository (`chmod 600`, never commit it) and create the Secret from it. Prefer an
external secret manager (External Secrets, Vault, Sealed Secrets) over long-lived manual Secrets.

```bash
# vpi-secrets.env  (KEY=value lines; generate tokens with `openssl rand -hex 32`)
#   DATABASE_URL=postgresql://vpi:<password>@<host>:5432/vpi?sslmode=verify-full
#   VPI_API_TOKEN=<token>                  # and/or VPI_API_TOKENS=alice:<secret>:user,boss:<secret>:admin
#   VPI_OIDC_CLIENT_SECRET=<secret>
#   GEMINI_API_KEY=... ANTHROPIC_API_KEY=... OPENAI_API_KEY=... DEEPSEEK_API_KEY=...   (only those you use)
kubectl -n vpi create secret generic vpi-secrets --from-env-file=vpi-secrets.env
```

Use `sslmode=verify-full` (or at least `require`) so the database connection is encrypted. Remove unused keys from the
file: an empty value is treated as "not configured".

### ConfigMap

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: vpi-config
  namespace: vpi
data:
  # Domain plugin selector (Dockerfile defaults to physics; set vibe/chemistry for other domains).
  # Every VPI_* setting below also accepts a canonical ASC_* equivalent (which takes precedence).
  ASC_DOMAIN: "physics"
  VPI_ENV: "production"
  VPI_LOG_FORMAT: "json"
  VPI_ENABLE_DOCS: "0"
  VPI_TRUST_PROXY_HEADERS: "1"
  VPI_COOKIE_SECURE: "true"
  # Address range of the router / ingress pods (see section 6). Example only.
  VPI_TRUSTED_PROXIES: "10.128.0.0/14"
  VPI_FORWARDED_ALLOW_IPS: "10.128.0.0/14"
  VPI_VERIFIER_MODE: "remote"
  VPI_VERIFIER_URL: "https://vpi-sandbox.vpi.svc.cluster.local:8091"
  VPI_SANDBOX_AUTH_TOKEN_FILE: "/var/run/vpi/sandbox/token"
  VPI_VERIFIER_CA_BUNDLE: "/var/run/vpi/sandbox-tls/ca.crt"
  VPI_MAX_CONCURRENT_VERIFICATIONS: "4"
  VPI_DB_POOL_MIN: "2"
  VPI_DB_POOL_MAX: "10"
  VPI_SESSION_RETENTION_DAYS: "30"
  VPI_MAX_ACTIVE_RUNS_PER_USER: "5"
  VPI_MAX_ACTIVE_RUNS_GLOBAL: "20"
  VPI_DEFAULT_MAX_USD_BUDGET: "10"
  VPI_MAX_USD_BUDGET: "100"
  # OIDC (non-secret parts); the client secret is in vpi-secrets
  VPI_OIDC_ISSUER: "https://idp.example.com/realms/vpi"
  VPI_OIDC_CLIENT_ID: "vpi"
  VPI_OIDC_REDIRECT_URI: "https://vpi.apps.example.com/api/auth/oidc/callback"
  VPI_OIDC_GROUPS_CLAIM: "groups"
  VPI_OIDC_ADMIN_GROUPS: "vpi-admins"
  VPI_OIDC_ALLOWED_GROUPS: "vpi-admins,vpi-users"
```

All variables are documented in [`../README.md`](../README.md), [`DEPLOYMENT.md`](DEPLOYMENT.md) and
[`AUTHENTICATION.md`](AUTHENTICATION.md). Configure at least one of OIDC or a service token; with neither, every proxied
request is rejected (the loopback development exception cannot apply behind a Route or Ingress).

---

## 5. Application Deployment and Service

Build and publish the image first.

```bash
# Kubernetes: build anywhere and push to your registry
docker build -t registry.example.com/vpi/vpi-app:1.0.0 . && docker push registry.example.com/vpi/vpi-app:1.0.0

# OpenShift: build in-cluster into the internal registry
oc -n vpi new-build --name vpi-app --binary --strategy=docker
oc -n vpi start-build vpi-app --from-dir=. --follow
# image: image-registry.openshift-image-registry.svc:5000/vpi/vpi-app:latest
```

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: vpi-app
  namespace: vpi
  labels: {app: vpi-app}
spec:
  replicas: 1                 # keep at 1 unless you adopt section 8
  strategy:
    type: Recreate            # never two pods writing the same sessions
  selector:
    matchLabels: {app: vpi-app}
  template:
    metadata:
      labels: {app: vpi-app}
    spec:
      automountServiceAccountToken: false
      terminationGracePeriodSeconds: 30
      securityContext:
        runAsNonRoot: true
        # Kubernetes only: match the image's numeric UID/GID (65532) so 0440 Secret mounts are readable.
        # OpenShift (restricted-v2 SCC): delete runAsUser and fsGroup; the cluster assigns UID/GID.
        runAsUser: 65532
        fsGroup: 65532
        seccompProfile: {type: RuntimeDefault}
      containers:
        - name: vpi-app
          image: registry.example.com/vpi/vpi-app:1.0.0   # pin by digest in production
          imagePullPolicy: IfNotPresent
          ports:
            - {name: http, containerPort: 8090}
          envFrom:
            - configMapRef: {name: vpi-config}
            - secretRef: {name: vpi-secrets}
          env:
            - {name: HOME, value: /tmp}
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities: {drop: ["ALL"]}
          startupProbe:
            httpGet: {path: /healthz, port: http}
            periodSeconds: 2
            failureThreshold: 30
          livenessProbe:
            httpGet: {path: /healthz, port: http}
            periodSeconds: 20
            timeoutSeconds: 3
          readinessProbe:
            httpGet: {path: /readyz, port: http}   # 503 when the database is unreachable
            periodSeconds: 10
            timeoutSeconds: 3
          resources:
            requests: {cpu: 500m, memory: 1Gi}
            limits: {cpu: "2", memory: 4Gi}
          volumeMounts:
            - {name: tmp, mountPath: /tmp}
            - {name: sandbox-token, mountPath: /var/run/vpi/sandbox, readOnly: true}
            - {name: sandbox-tls, mountPath: /var/run/vpi/sandbox-tls, readOnly: true}
      volumes:
        - name: tmp
          emptyDir: {sizeLimit: 256Mi}
        - name: sandbox-token
          secret:
            secretName: vpi-sandbox-token
            defaultMode: 0440
        - name: sandbox-tls
          secret:
            # Project ONLY ca.crt (never mount the sandbox's tls.key into vpi-app);
            # alternatively mount a dedicated CA ConfigMap/Secret.
            secretName: vpi-sandbox-tls
            defaultMode: 0440
            items:
              - key: ca.crt
                path: ca.crt
---
apiVersion: v1
kind: Service
metadata:
  name: vpi-app
  namespace: vpi
spec:
  type: ClusterIP
  selector: {app: vpi-app}
  ports:
    - {name: http, port: 8090, targetPort: http}
```

Notes:

* Resource figures are a starting point. With `VPI_VERIFIER_MODE: "remote"`, verification subprocesses run inside the
  `vpi-sandbox` pods (3 GiB memory limit in `deploy/k8s/vpi-sandbox.yaml`), not inside `vpi-app`; tune `vpi-app`
  memory for FastAPI/SSE/session-cache overhead from observed usage.
* On shutdown the application cancels running auto-run tasks and waits about 5 seconds. Sessions are persisted at phase
  boundaries; after a restart resume an interrupted run with `POST /api/sessions/{id}/resume?auto_run=true`. Runs that
  were started with client-supplied API keys cannot be resumed unless the same provider keys exist in `vpi-secrets`
  (the API answers `409`).
* Logs are JSON on stdout (`VPI_LOG_FORMAT=json`); collect them with the cluster logging stack. `GET /metrics` needs
  **admin** authentication (`role="admin"`), so scrape it with an admin bearer token or through an authenticated sidecar rather than anonymously.

---

## 6. Exposure and Network Policy

The application takes the public host from the `Host` header and the scheme from the proxy, so the Route or Ingress must
forward the original host. Set `VPI_OIDC_REDIRECT_URI` to `https://<public host>/api/auth/oidc/callback`.

### OpenShift: Route

```yaml
apiVersion: route.openshift.io/v1
kind: Route
metadata:
  name: vpi
  namespace: vpi
  annotations:
    haproxy.router.openshift.io/timeout: 1h        # long-lived SSE streams (/api/sessions/{id}/events)
spec:
  host: vpi.apps.example.com
  to: {kind: Service, name: vpi-app}
  port: {targetPort: http}
  tls:
    termination: edge
    insecureEdgeTerminationPolicy: Redirect
```

With no certificate in `tls`, the router's default certificate is used; provide your own (or use cert-manager's
OpenShift integration) for production. The default router **appends** to `X-Forwarded-For`, which suits the
application because it reads the right-most entry (the address the router saw).

### Kubernetes: Ingress (ingress-nginx example)

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: vpi
  namespace: vpi
  annotations:
    nginx.ingress.kubernetes.io/ssl-redirect: "true"
    nginx.ingress.kubernetes.io/proxy-read-timeout: "3600"   # SSE
    nginx.ingress.kubernetes.io/proxy-send-timeout: "3600"
    nginx.ingress.kubernetes.io/proxy-buffering: "off"       # SSE must not be buffered
    # cert-manager.io/cluster-issuer: <issuer>
spec:
  ingressClassName: nginx
  tls:
    - hosts: [vpi.example.com]
      secretName: vpi-tls
  rules:
    - host: vpi.example.com
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service: {name: vpi-app, port: {name: http}}
```

ingress-nginx, with its default configuration, replaces `X-Forwarded-For` with the address it saw. Other controllers
and Gateway API implementations need the same two properties: no response buffering for SSE, and the original `Host`.

If a cloud load balancer sits in front of the router and does not preserve the client address (no PROXY protocol or
`externalTrafficPolicy: Local`), the right-most `X-Forwarded-For` entry is the load balancer, and all clients then share
one rate-limit bucket. Fix the address preservation rather than widening trust.

### Network policies

The bundled nginx also rate-limits `/api/auth/*` and `POST /api/sessions` per path; a Route or Ingress cannot do that per
path, so only the application's own limiters (login 10/min, OIDC 30/min, invalid Bearer auth
`VPI_BEARER_AUTH_FAILURES_PER_MINUTE` default 20/min fail-closed, `/api/llm/test` 20/min, and session creation
`VPI_SESSIONS_PER_MINUTE`) apply. Add edge rate limiting through your controller if you need it.

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: vpi-app
  namespace: vpi
spec:
  podSelector:
    matchLabels: {app: vpi-app}
  policyTypes: [Ingress, Egress]
  ingress:
    - from:
        - namespaceSelector:
            matchLabels:
              # OpenShift: network.openshift.io/policy-group: ingress
              # ingress-nginx: kubernetes.io/metadata.name: ingress-nginx
              network.openshift.io/policy-group: ingress
      ports:
        - {protocol: TCP, port: 8090}
  egress:
    - to:                       # DNS
        - namespaceSelector: {}
      ports:
        - {protocol: UDP, port: 53}
        - {protocol: TCP, port: 53}
        # OpenShift DNS also listens on 5353
        - {protocol: UDP, port: 5353}
        - {protocol: TCP, port: 5353}
    - to:                       # vpi-sandbox verification service (TLS)
        - podSelector:
            matchLabels: {app: vpi-sandbox}
      ports:
        - {protocol: TCP, port: 8091}
    - to:                       # PostgreSQL; adjust selector or use an ipBlock for a managed service
        - podSelector:
            matchLabels: {app.kubernetes.io/name: postgresql}
      ports:
        - {protocol: TCP, port: 5432}
    - to:                       # HTTPS to LLM providers, the IdP and export.arxiv.org; private ranges excluded
        - ipBlock:
            cidr: 0.0.0.0/0
            except: [10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16]
      ports:
        - {protocol: TCP, port: 443}
```

Adjust the PostgreSQL rule to your database, and add rules for an internal LLM gateway or Ollama if you use one (and
list its host in `VPI_ALLOWED_LLM_HOSTS`). Standard `NetworkPolicy` cannot filter by hostname; use your CNI's FQDN
policy or an OpenShift `EgressFirewall` to allow only the specific provider hostnames. For the Route to reach the
pods, both `VPI_TRUSTED_PROXIES` and `VPI_FORWARDED_ALLOW_IPS` must match where router traffic originates: the pod network CIDR when routers run on the
pod network (`oc get network.config cluster -o jsonpath='{.spec.clusterNetwork[*].cidr}'`), or the node/machine network
when the router uses host networking.

---

## 7. Database, Retention and Operations

* **PostgreSQL:** use a Red Hat or community operator (for example CloudNativePG or Crunchy Postgres Operator) or a
  managed service, with TLS, backups and credentials delivered through a Secret. Keep
  `VPI_DB_POOL_MAX × (number of app and worker pods)` below the server's `max_connections`.
* **Retention:** the application does not prune on its own. Run the prune method on a schedule:

  ```yaml
  apiVersion: batch/v1
  kind: CronJob
  metadata:
    name: vpi-prune
    namespace: vpi
  spec:
    schedule: "17 3 * * *"
    concurrencyPolicy: Forbid
    jobTemplate:
      spec:
        template:
          spec:
            restartPolicy: Never
            automountServiceAccountToken: false
            securityContext:
              runAsNonRoot: true
              runAsUser: 65532          # Matches Dockerfile UID/GID 65532; delete on OpenShift
              runAsGroup: 65532
              seccompProfile: {type: RuntimeDefault}
            containers:
              - name: prune
                image: registry.example.com/vpi/vpi-app:1.0.0
                command: ["python", "-c", "from backend.persistence import PersistenceStore as S; s = S(); print(s.prune_expired_sessions()); s.close()"]
                envFrom:
                  - configMapRef: {name: vpi-config}
                  - secretRef: {name: vpi-secrets}
                securityContext:
                  allowPrivilegeEscalation: false
                  readOnlyRootFilesystem: true
                  capabilities: {drop: ["ALL"]}
                env:
                  - {name: HOME, value: /tmp}
                volumeMounts:
                  - {name: tmp, mountPath: /tmp}
            volumes:
              - name: tmp
                emptyDir: {sizeLimit: 64Mi}
  ```

  It deletes completed sessions older than `VPI_SESSION_RETENTION_DAYS` (set to a positive value) and their child rows.
* **Smoke test after a rollout:**

  ```bash
  kubectl -n vpi rollout status deploy/vpi-app
  curl -fsS https://vpi.example.com/healthz                      # {"status":"ok"}
  curl -fsS https://vpi.example.com/readyz                       # {"status":"ok"}
  curl -fsS -H "Authorization: Bearer $VPI_API_TOKEN" https://vpi.example.com/api/admin/readiness
  ```

* **Upgrades and rollback:** migrations are forward-only and run at startup. Rolling back the image does not undo schema
  changes, so take a database backup before upgrading. `Recreate` causes a short outage; it is the price of a single
  writer.
* **Key and token rotation:** update the Secret and restart the Deployment (`kubectl rollout restart deploy/vpi-app`);
  environment variables are read at process start. To end a user's sessions immediately see "Operations" in
  [`AUTHENTICATION.md`](AUTHENTICATION.md).

---

## 8. Optional: Scale-Out with Redis and External Workers

Only adopt this if one API pod is not enough or you need runs to survive API restarts. It needs PostgreSQL, Redis, and an
image built with the `scale` extra (included by default in the stock `Dockerfile` via `--extra scale`). Background and limits are in [`ARCHITECTURE.md`](ARCHITECTURE.md) (ADR-15).

1. Provide Redis with authentication and TLS (a managed service, or an operator-managed instance from
   `registry.redhat.io`), and add `VPI_REDIS_URL=rediss://:<password>@<host>:6379/0` to `vpi-secrets`.
2. Add to `vpi-config`: `VPI_WORKER_MODE: "external"`. Now `POST /api/sessions` enqueues a job instead of running it in the
   API pod, rate limits become shared, and SSE events reach every replica through Redis pub/sub. Only server-held
   provider keys work in this mode (client-supplied keys are not persisted, such requests get `409`).
3. Run workers with the same image, ConfigMap and Secret:

   ```yaml
   apiVersion: apps/v1
   kind: Deployment
   metadata:
     name: vpi-worker
     namespace: vpi
     labels: {app: vpi-worker}
   spec:
     replicas: 2
     selector:
       matchLabels: {app: vpi-worker}
     template:
       metadata:
         labels: {app: vpi-worker}
       spec:
         automountServiceAccountToken: false
         terminationGracePeriodSeconds: 60
         securityContext:
           runAsNonRoot: true
           # Kubernetes only; delete runAsUser and fsGroup on OpenShift (restricted-v2 SCC)
           runAsUser: 65532
           fsGroup: 65532
           seccompProfile: {type: RuntimeDefault}
         containers:
           - name: vpi-worker
             image: registry.example.com/vpi/vpi-app:1.0.0   # image built with --extra scale
             command: ["python", "-m", "backend.worker"]
             envFrom:
               - configMapRef: {name: vpi-config}
               - secretRef: {name: vpi-secrets}
             env:
               - {name: HOME, value: /tmp}
             securityContext:
               allowPrivilegeEscalation: false
               readOnlyRootFilesystem: true
               capabilities: {drop: ["ALL"]}
             resources:
               requests: {cpu: 500m, memory: 1Gi}
               limits: {cpu: "2", memory: 4Gi}
             volumeMounts:
               - {name: tmp, mountPath: /tmp}
               - {name: sandbox-token, mountPath: /var/run/vpi/sandbox, readOnly: true}
               - {name: sandbox-tls, mountPath: /var/run/vpi/sandbox-tls, readOnly: true}
         volumes:
           - name: tmp
             emptyDir: {sizeLimit: 256Mi}
           - name: sandbox-token
             secret:
               secretName: vpi-sandbox-token
               defaultMode: 0440
           - name: sandbox-tls
             secret:
               # Project ONLY ca.crt (never mount the sandbox's tls.key into vpi-worker).
               secretName: vpi-sandbox-tls
               defaultMode: 0440
               items:
                 - key: ca.crt
                   path: ca.crt
   ```

   The worker exposes no port and has no health endpoint, so the manifest has no probes or Service. Give it the same
   egress policy as the API (section 6) plus access to Redis.
4. Scale the API with `replicas: N` and switch the strategy to `RollingUpdate`. The application applies
   `VPI_MAX_ACTIVE_RUNS_*` per API process, and the number of running jobs equals the number of worker pods
   (with `VPI_MAX_ACTIVE_RUNS_GLOBAL` capping the queued backlog).

Operational notes for this mode:

* A job is moved to a Redis "processing" list while it runs and removed when the worker finishes it. On startup the worker
  calls `requeue_inflight(lock=lock)` to re-enqueue orphaned (unlocked) jobs from `{prefix}:jobs:deliberation:processing` (`vpi:jobs:deliberation:processing` for Physics), and handles `SIGTERM`
  gracefully to finish or release its active job cleanly. If a pod is hard-killed (`SIGKILL`), its session lock expires
  after its TTL (300 s) and you can also recover via `POST /api/sessions/{id}/resume?auto_run=true`.
* Cancelling a session sets a Redis flag that the worker checks between phases, so cancellation takes effect at the next
  phase boundary.
* Keep the pod count of API and workers consistent with the database connection limit (section 7).
