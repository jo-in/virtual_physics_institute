# Implementation Plan: Production-Only `vpi-sandbox` Container

Status: **proposal, not implemented.** Goal: run untrusted, LLM-generated verification code (SymPy, Cadabra2, Lean 4) in a dedicated, network-isolated `vpi-sandbox` service for Docker Compose and Kubernetes/OpenShift, while development keeps using the local `subprocess` runner with zero Docker dependency.

Relevant code today: [`backend/provers/sandbox.py`](../backend/provers/sandbox.py), [`backend/provers/suite.py`](../backend/provers/suite.py), [`backend/schemas.py`](../backend/schemas.py), [`backend/app.py`](../backend/app.py), [`backend/worker.py`](../backend/worker.py), [`Dockerfile.verifier`](../Dockerfile.verifier), [`docker-compose.yml`](../docker-compose.yml). Today's production options are `subprocess` (in the app container) or `container` (the app shells out to `docker`/`podman`, which needs a container-runtime socket and is unusable in a Kubernetes pod; see [`KUBERNETES.md`](KUBERNETES.md)).

---

## 0. Decisions

| # | Question | Decision |
|---|---|---|
| D1 | Auth between app and sandbox | `X-Sandbox-Token` is **required when `VPI_ENV=production`** (service and app both refuse to start without it). Optional in development. Network isolation alone is not enough: Compose networks are shared, and not every CNI enforces `NetworkPolicy`. |
| D2 | Transport security | **`https://` is required in production** (TLS 1.2+; optional mTLS). Plain `http://` is allowed in production only with the explicit, logged opt-in `VPI_ALLOW_INSECURE_VERIFIER_URL=1`, intended for the Compose-internal network or a service mesh that provides mTLS. This keeps to the project rule of TLS 1.2+ on all network traffic and makes the exception visible. |
| D3 | `Dockerfile.verifier` | **Replace** it with `Dockerfile.sandbox` and delete `Dockerfile.verifier` (it is pinned to `python:3.12-slim` and `sympy==1.13.3`, which have drifted from `uv.lock`). Update every reference in `docs/` and `docker-compose.yml`. |
| D4 | SymPy string evaluation (`sp.S("2+2")`) | **Keep benign string sympification** (existing test [`test_benign_string_sympification_still_works`](../tests/integration/test_sandbox_runtime.py) stays green). Replace the regex deny-list in the `eval_expr` guard with an AST allow-list (see 1.4). |
| D5 | `container` mode | **Deprecated, not removed.** It still works and logs a deprecation warning; `remote` is the supported production mode. Removal is a later change. |
| D6 | `/readyz` and sandbox health | `/readyz` stays **database-only**. Sandbox health is reported in the admin-only `/api/admin/readiness` and exported as a metric. A sandbox outage must not remove every app pod from the Service and take down read-only history. |
| D7 | Sandbox outage vs. failed proof | Infrastructure errors are **never** reported as a refuted proof. Add an explicit `"UNAVAILABLE"` status to `VerificationStatus` (`backend/schemas.py`), mark client-detected infrastructure failures with `status="UNAVAILABLE"` (never accepted from the sandbox over the wire), skip the repair loop, avoid Phase 4 / MCTS pruning and penalties, and trip a circuit breaker on sustained outages (see 2.2, 2.3 and 3.3). |
| D8 | Base image | Build on a Red Hat UBI minimal Python image (project security policy), pinned by digest and selected through `ARG BASE_IMAGE` so CI and local builds without `registry.redhat.io` credentials can use the anonymously pullable `registry.access.redhat.com` mirror (see Phase 5). If a native prover (`cadabra2`, Lean) cannot be built on UBI, record that as an explicit exception in `Dockerfile.sandbox`. |

---

## Delivery order (separate PRs)

1. **PR A: Decouple the prover package from the app** (Phase 0). Unblocks the image.
2. **PR B: Runner hardening** (Phase 1.3 to 1.5) with the test updates listed in Phase 7.
3. **PR C: `UNAVAILABLE` status support** (`schemas.py`, `suite.py`, orchestrator, MCTS, UI/CSS; §3.3). Deployed **before** PR E so rolling back a build that can emit `UNAVAILABLE` will not break Pydantic session restoration (`session.py:288-297`).
4. **PR D: Independent prover fixes** (Track B). Not part of the remote-sandbox change; ship before or alongside PR E.
5. **PR E: Mode resolution, remote client, service, dispatch, readiness** (Phases 1.1/1.2, 2, 3, 4).
6. **PR F: Image, Compose, Kubernetes manifests** (Phases 5, 6).
7. **PR G: Documentation** (Phase 6.4).

Release note (breaking): once PR E lands, `VPI_ENV=production` without `VPI_VERIFIER_MODE` defaults to `remote` and **fails at startup** unless `VPI_VERIFIER_URL` and `VPI_SANDBOX_AUTH_TOKEN` are set. Existing production deployments must either deploy `vpi-sandbox` or set `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1` as a temporary, logged break-glass.

---

## Phase 0: Decouple `backend/provers/` from the application

**Problem found in review:** [`schemas.py:13`](../backend/schemas.py) imports `from .security import validate_llm_base_url`, and `security.py` imports `fastapi` and `starlette`. The sandbox image excludes `security.py`, so `import backend.provers` would fail at startup. `backend/provers/suite.py` also imports `..metrics`, and `backend/__init__.py` imports `dotenv` and loads a `.env` file.

* In [`backend/schemas.py`](../backend/schemas.py), move the `validate_llm_base_url` import into the validator that uses it (`:365`) so importing the models needs only `pydantic`.
* `backend/metrics.py` already falls back to a stdlib registry when `prometheus_client` is absent, so **copy it into the image unchanged**; no code change is needed in `suite.py`.
* `backend/__init__.py`: move `from dotenv import load_dotenv` inside `load_env_file()` *after* the `VPI_DISABLE_DOTENV == "1"` check so importing `backend.provers` never touches `dotenv` when disabled. In addition, the sandbox image installs a stub (`sandbox_service/backend_init_stub.py` copied to `backend/__init__.py`): a docstring only, no `dotenv`, no `.env` loading. The sandbox must never read a `.env` file.
* **Import discipline for the remote client.** `backend/provers/remote_client.py` imports `httpx`, which is deliberately not in the sandbox dependency group. No module that ships in the sandbox image may import `remote_client` (or `httpx`) at module top level: `sympy_prover.py`, `cadabra_prover.py`, `lean4_prover.py`, `suite.py`, `sandbox.py` and `backend/provers/__init__.py` must import it **lazily, inside** the `if get_verifier_mode() == "remote":` branch (or inside the function that needs it). The image build also deletes `remote_client.py` after copying `backend/provers/` (Phase 5), so a stray top-level import fails the build instead of the first request.
* Add a unit test that imports `backend.provers` in a subprocess with `fastapi`, `starlette`, `dotenv`, **`httpx`** and `backend.security` blocked via an import hook (`sys.modules[name] = None`), and another that imports `backend.provers.sandbox` / `suite` with `remote_client` blocked.

---

## Phase 1: Mode resolution and sandbox runner hardening ([`backend/provers/sandbox.py`](../backend/provers/sandbox.py))

### 1.1 Mode resolution

Extend `get_verifier_mode()` (`:344-366`) to `"subprocess" | "remote" | "container"`. Define `_is_production()` **locally** in `sandbox.py` (`VPI_ENV` stripped and lower-cased equals `production`, same semantics as [`security.py`](../backend/security.py)); the sandbox service must not import `security.py`.

| `VPI_ENV` | `VPI_VERIFIER_MODE` | Result |
|---|---|---|
| not production | empty / `subprocess` | `subprocess` (default, no Docker needed) |
| not production | `remote` | `remote` (needs `VPI_VERIFIER_URL`; `http://127.0.0.1` allowed) |
| production | empty | `remote` |
| production | `subprocess` | **startup error** unless `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1` (break-glass) |
| production | `remote` | requires `VPI_VERIFIER_URL`, token (D1), `https://` or the D2 opt-in |
| any | `container` | allowed; logs a deprecation warning (D5) |
| any | any other value | development: warn and use `subprocess` (current behaviour); **production: startup error** |

`VPI_REQUIRE_CONTAINER_SANDBOX=1` is satisfied by `container` **or** `remote`; any other effective mode raises `RuntimeError` as today.

Add `get_verifier_url()`, `get_verifier_auth_token()` (`VPI_SANDBOX_AUTH_TOKEN` or `VPI_SANDBOX_AUTH_TOKEN_FILE`; never logged) and `validate_verifier_settings() -> None`, which enforces the table above plus URL syntax (`http`/`https` only, no credentials in the URL). When the break-glass is active it logs a structured `WARNING` at startup, and `/api/admin/readiness` reports `"unsafe_subprocess_verifier": true`.

### 1.2 Refuse local execution in `remote` mode

`_execute_python_sandbox` (`:601`) and `_run_native_contained` (`:532`) raise `RemoteModeLocalExecutionError` when `get_verifier_mode() == "remote"`. This guarantees a missed call path can never silently execute untrusted code in the app process. The sandbox service itself forces `VPI_VERIFIER_MODE=subprocess` (the container *is* the sandbox), so it is unaffected.

**Exception ordering (required).** Today `_execute_python_sandbox` calls `get_verifier_mode()` at `:626` *inside* its `try:`, and the trailing `except RuntimeError` (`:698`) converts the error into `FAILED` with "Container Sandbox Error". A `RemoteModeLocalExecutionError(RuntimeError)` raised there would be swallowed and reported as a failed proof. Therefore:

* Make `RemoteModeLocalExecutionError` and `SandboxOutputLimitError` (1.5) subclasses of `Exception` that are **not** `RuntimeError` subclasses (or, if they must be, add an explicit `except (RemoteModeLocalExecutionError, SandboxOutputLimitError): raise` or specific handler *before* `except RuntimeError`).
* Perform the remote-mode check **before** the `try:` block, so no `except` clause can intercept it.
* Add a regression test (Phase 7) that calls `_execute_python_sandbox` in remote mode and asserts the exception propagates instead of returning `FAILED`.

### 1.3 Frame and code introspection names

Add `gi_frame`, `gi_code`, `cr_frame`, `cr_code`, `ag_frame`, `ag_code`, `f_back`, `f_globals`, `f_locals`, `f_builtins`, `f_code`, `tb_frame`, `tb_next`, `co_consts`, `format`, and `format_map` to `FORBIDDEN_NAMES` (`format`/`format_map` prevent `str.format` dunder attribute traversal without an `ast.Attribute` node; the frame/code names are not dunder names, so the existing `__` check does not cover them). Because banning `format`/`format_map` also rejects benign calls like `format(x, ".3f")` and `"{:.3f}".format(x)` in LLM-generated scripts, tell models to use f-strings instead of `.format()` or `format()`.

Define **one shared instruction constant** (for example `NO_FORMAT_INSTRUCTION` in [`backend/orchestrator/prompts.py`](../backend/orchestrator/prompts.py)) and include it at **all six** code-generating prompt sites; otherwise some generations will still emit banned calls. They are the four builders in `prompts.py` (about `:25`, `:44-45`, `:118`, `:132`), the inline Gen g+1 prompt in [`phases.py`](../backend/orchestrator/phases.py) (about `:997`), and the inline rescue prompt that asks for `patched_sympy_code` (about `:357`). Add a test asserting the constant appears in each of the six rendered prompts, plus the guard regression test.

### 1.4 Runner: restricted builtins and guarded string evaluation

Inside `_SANDBOX_RUNNER`:

* Build the namespace for `exec()` in a factory function; capture `_BLOCKED_EVENTS` (as a `frozenset`), `_BLOCKED_PREFIXES`, `_ALLOWED_READ` and the helpers in its closure, then delete them from the runner's module globals before `exec()`.
* Pass an explicit allowlisted `__builtins__` containing **at least**: `__import__` (a wrapper that only permits `ALLOWED_MODULES` roots), `__build_class__` (needed for `class` statements), `print`, `range`, `len`, `abs`, `sum`, `min`, `max`, `round`, `pow`, `divmod`, `sorted`, `reversed`, `enumerate`, `zip`, `map`, `filter`, `any`, `all`, `isinstance`, `issubclass`, `int`, `float`, `complex`, `str`, `bool`, `list`, `tuple`, `dict`, `set`, `frozenset`, `slice`, `repr`, `iter`, `next`, `object`, and the exception classes the script may raise (`AssertionError`, `ValueError`, `TypeError`, `ZeroDivisionError`, `ArithmeticError`, `OverflowError`, `StopIteration`, `NotImplementedError`, `RuntimeError`, `KeyError`, `IndexError`). `exit`, `quit`, `open`, `eval`, `exec`, `compile`, `getattr`, `setattr`, `globals`, `locals`, `vars`, `breakpoint`, `input`, `memoryview` stay absent. Keep the audit hook: it remains the second layer.
* Replace the regex deny-list in `_guarded_eval_expr` with a **positive allow-list evaluated against a fresh namespace**. The `global_dict` / `local_dict` handed to `eval_expr` must never be trusted:
  * **Why a "name exists in `global_dict`" check is unsafe (verified against SymPy 1.14.0):** when `parse_expr` is called with the default `global_dict=None`, SymPy builds it with `from sympy import *` **and then copies every builtin function into it** (`eval`, `exec`, `open`, `getattr`, `compile`, `globals`, `locals`, `vars`, `input`, `breakpoint`, ...), and `lambdify`, `parse_expr` and `sympify` are exported too. Setting `__builtins__ = {}` does not remove those names, so `sp.S("open('/etc/passwd')")` would still resolve `open`.
  * **`_SAFE_GLOBALS` (built once, before user code runs):** every name in `sympy.__all__` whose object is not a module and whose `__module__` starts with `sympy` (this alone excludes all copied builtins), minus an explicit side-effect deny-list (`lambdify`, `parse_expr`, `sympify`, `S`, `var`, `preview`, `init_session`, `init_printing`, `print_gtk`, `pager_print`, the `plot*` family, `test`, `doctest`); plus `max` mapped to `Max`, `min` mapped to `Min`, and the minimal builtin helpers `abs`, `pow`, `round` (extend only as scenario scripts and tests require). Set `_SAFE_GLOBALS["__builtins__"] = {}` explicitly (Python's `eval()` re-injects the real builtins when the key is absent). Evaluation always uses a shallow copy of this dict, **never** the caller's `global_dict`.
  * **`safe_locals`:** keep an entry of the caller's `local_dict` only if its value is an `int`, `float`, `complex` or `str`, or its type's module starts with `sympy` or `mpmath`; drop everything else.
  * **Validation is a recursive visitor, not `ast.walk`.** `ast.walk` also yields `Load`, `Add`, `USub` and other operator/context nodes, so checking it against a node-type allow-list would reject every expression. Walk explicitly and check `.op`, `.ops`, `.ctx` and `.keywords` where relevant:
    * `Expression` and `Constant` (numbers, bool, `None`, and `str` up to 1,000 characters; no `bytes`/`Ellipsis`).
    * `Name`: not starting with `_`, and present in `_SAFE_GLOBALS` or `safe_locals`.
    * `BinOp` with `Add`, `Sub`, `Mult`, `Div`, `FloorDiv`, `Mod`, `Pow`; `UnaryOp` with `USub`, `UAdd`, `Not`; `BoolOp`; `Compare` with `Eq`, `NotEq`, `Lt`, `LtE`, `Gt`, `GtE`; `Tuple` and `List` (Load context only).
    * `Call` whose `func` is a plain `Name`, **or** `Call(func=Name('Function'), args=[Constant(str)], keywords=[])` with a non-underscore identifier (unknown `f(x)` is stringified as `Function('f')(Symbol('x'))`; known `sin(x)` stays `sin(Symbol('x'))`). Reject `Starred` arguments and any keyword with `arg is None` (that is `**kwargs`); validate each remaining keyword value recursively.
    * Everything else (`Attribute`, `Lambda`, `Subscript`, comprehensions, `NamedExpr`, `JoinedStr` f-strings, `Dict`, `Set`, `Await`, `Yield`) raises `PermissionError`.
  * Outcome: `sp.S('2+2')` and `sp.S('sin(x) + cos(x)')` still work; `sp.S("open('/etc/passwd')")`, `eval(...)`, `getattr(S, '__class__')`, `lambdify(...)`, `parse_expr(...)`, `__import__('os')` and attribute chains are all refused. Remaining exposure is bounded by the runtime audit hook and, in production, the container. Large-exponent expressions (for example `Integer(9)**Integer(9)**Integer(9)`) are bounded by the CPU and address-space rlimits and the timeout, not by this guard.

### 1.5 Bounded subprocess helper

Add `_run_bounded_subprocess(argv, *, input_text, timeout_seconds, cwd, env, max_output_bytes=64 * 1024) -> subprocess.CompletedProcess[str]` and use it in `_execute_python_sandbox` (`:649-666`) and `_run_native_contained` (`:590-598`):

* `subprocess.Popen(..., start_new_session=True)` on POSIX; stdin is written from a thread (catching `(BrokenPipeError, OSError)` if the child exits early and always closing `proc.stdin`), stdout and stderr are drained concurrently (threads or `selectors`) so a full pipe can never deadlock.
* On timeout: `os.killpg(proc.pid, signal.SIGKILL)`, reap, and raise `subprocess.TimeoutExpired` (the existing handler at `:687` and the Cadabra/Lean handlers depend on that exception).
* On exceeding `max_output_bytes` per stream: kill the process group and raise a new `SandboxOutputLimitError`, mapped to `FAILED` with `stderr="Output exceeded 64 KiB limit."` (not "Container Sandbox Error"). `_execute_python_sandbox` handles it before any `except RuntimeError` (see 1.2). The **native** callers catch only `subprocess.TimeoutExpired` today (`cadabra_prover.py:348`, `lean4_prover.py:293`), so add `except SandboxOutputLimitError` there and return a `FAILED` `ProverCheckResult`; otherwise the sandbox service would answer such a request with a 500.
* **BLAS/OpenMP thread caps.** `_sandbox_env()` (`:483`) and `_native_env()` (`:520`) currently set only `PATH`/`HOME` (plus a few passthroughs for native). With `pids_limit: 128` (Compose), numpy's OpenBLAS may try to start one thread per host core and crash on many-core nodes. Set `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1` and `NUMEXPR_NUM_THREADS=1` in **both** functions (and in the `Dockerfile.sandbox` `ENV`, Phase 5). Add a test asserting these keys in both environments.
* Non-POSIX fallback: `proc.kill()` (development only; documented).
* Remains compatible with `resolve_verifier_hook` test patching; update the tests that patch `subprocess.run` (Phase 7).

---

## Phase 2: Remote sandbox client (`backend/provers/remote_client.py`)

A thin client used by `vpi-app` and `vpi-worker`, separate from the LLM HTTP pool.

### 2.1 Client

* One pooled `httpx.Client` (verification runs inside `asyncio.to_thread`): `trust_env=False`, `follow_redirects=False`, `limits=httpx.Limits(max_connections=16, max_keepalive_connections=8)`, TLS context with `minimum_version=TLSv1_2`, optional CA bundle `VPI_VERIFIER_CA_BUNDLE`, optional client certificate `VPI_VERIFIER_CLIENT_CERT` / `VPI_VERIFIER_CLIENT_KEY` (mTLS). Certificate validation is never disabled.
* `run_remote_verification(prover: Literal["sympy", "cadabra2", "lean4"], code: str, *, timeout_seconds: float, require_assertion: bool = False) -> ProverCheckResult`: `POST {VPI_VERIFIER_URL}/v1/verify`, header `X-Sandbox-Token`, and for **each attempt** a fresh `timeout=httpx.Timeout(connect=2.0, read=timeout_seconds + 3.0, write=2.0, pool=2.0)`. The execution budget is per attempt, not shared with the retry time (see 2.3), so a legitimate check that needs most of `timeout_seconds` is never turned into a false `ReadTimeout` by earlier retries.
* `fetch_remote_toolchains(ttl_seconds: float = 30.0)`: `GET /toolchains` with a short TTL cache; the service already strips executable paths.
* `check_remote_sandbox_health() -> bool`: `GET /healthz`, `2.0 s` timeout, result cached for 5 s.
* `close_remote_sandbox_client() -> None`: closes the pool on app and worker shutdown.

### 2.2 The remote response is untrusted input

The sandbox executes hostile code, so a compromised sandbox can return anything. The client therefore:

* streams the body and aborts above a hard cap (64 KiB);
* parses it into a strict model accepting **only** `{"VERIFIED", "WARNING", "FAILED"}` from the sandbox (`stdout`/`stderr` clipped to 3000 characters, `duration_ms` bounded); any other status (including `"UNAVAILABLE"`) is treated as a malformed response / infrastructure failure so a compromised sandbox cannot return `"UNAVAILABLE"` for a bad proof to dodge penalties or pruning;
* **overwrites `prover` and `code` locally** with the values it sent, and ignores any other field;
* **validates `engine_used` against an allow-list** of known engine names (today: `sympy-ast-subprocess`, `cadabra2-validator`, `cadabra2-native`, `cadabra2-sympy-tensor-bridge`, `lean4-soundness-gate`, `lean4-native`, `lean4-equational-kernel`, and the `engine_label` values at `lean4_prover.py:276,286`; hoist them into named constants in the provers and build the allow-list from those rather than retyping strings); an unknown value is replaced by `f"{prover}-sandbox"` because the UI and reports render this string.

Residual risk, documented in `ARCHITECTURE.md`: a fully compromised sandbox can still claim `VERIFIED`. The mitigations are isolation, minimal privileges, no secrets in the sandbox, and recycling.

### 2.3 Error taxonomy (D7)

| Condition | Handling |
|---|---|
| Sandbox returns `VERIFIED`, `WARNING` or `FAILED` | Use it |
| `503` (saturated), `ConnectError`, `ConnectTimeout` | Retry up to 3 times with jittered backoff (0.25 s, 0.5 s, 1 s). Total time spent **waiting between retries** is capped at about `2.0` s (honour `Retry-After` within that cap); every attempt gets its own full `timeout_seconds + 3.0` execution budget (2.1). Then return an **infrastructure failure** |
| `ReadTimeout` | **Do not retry** (the sandbox is likely still executing the script, so retrying triples load); return an **infrastructure failure** immediately |
| `401`/`403`, `413`, malformed response, or sandbox-supplied `"UNAVAILABLE"` | Infrastructure failure immediately (misconfiguration or attack, no retry) |

An infrastructure failure is `ProverCheckResult(status="UNAVAILABLE", engine_used=f"{prover}-sandbox-unavailable", stderr="SANDBOX_UNAVAILABLE: <short generic reason>")`. The detail goes to the structured log, never to the client. `suite.py` preserves `"UNAVAILABLE"` distinctly from `"FAILED"` (`"FAILED"` takes precedence over `"UNAVAILABLE"`, which takes precedence over `"WARNING"` / `"VERIFIED"`).

---

## Phase 3: Wire remote dispatch, startup guard, readiness

### 3.1 Dispatch

* Edit [`sympy_prover.py`](../backend/provers/sympy_prover.py), [`cadabra_prover.py`](../backend/provers/cadabra_prover.py), [`lean4_prover.py`](../backend/provers/lean4_prover.py): after the existing local pre-validation (`validate_verification_ast` looked up via `resolve_verifier_hook("validate_verification_ast", validate_verification_ast)` to preserve test monkeypatching / `validate_cadabra_code` / `validate_lean4_code`), if `get_verifier_mode() == "remote"`, do `from .remote_client import run_remote_verification` **inside that branch** (never at module top level; see Phase 0) and return `run_remote_verification(...)` instead of running locally. The service re-validates, so local validation is only a cheap fast-fail. The same lazy import applies to `suite.py`'s `fetch_remote_toolchains` call below.
* On success, `engine_used` is reported as the sandbox returns it (for example `sympy-ast-subprocess`, `cadabra2-native`); the UI ([`chalkboard.js`](../static/js/chalkboard.js), [`report.js`](../static/js/report.js)) only displays it, and existing tests match on those strings. Remote execution is visible through `verifier_mode` in `/api/admin/readiness`, the `isolation` field in `/api/provers`, and logs.
* [`suite.py`](../backend/provers/suite.py) `detect_prover_toolchains()` (`:30-77`): check `if get_verifier_mode() == "remote":` **before** calling `get_sympy_python()` (so `vpi-app` does not spawn a local `python -c "import sympy"` probe in remote mode) and return `fetch_remote_toolchains()` annotated with `"isolation": "remote-container"`; if the sandbox is unreachable, return `available: false` entries rather than raising. `/api/provers` sits behind `require_api_access` and exposes only the `isolation` label (never `VPI_VERIFIER_URL` or executable paths), so showing `isolation` to non-admins is intentional and safe.
* **Do not block the event loop.** `detect_prover_toolchains()` is a synchronous call that in remote mode performs HTTP I/O (up to the 2 s timeout), yet it is called directly from `async` handlers: readiness details (`app.py:434`), `/api/presets` (`:733`) and `/api/provers` (`:740`). Wrap all three in `await asyncio.to_thread(detect_prover_toolchains)`. Add a test that the handlers still respond while the sandbox is hung.

### 3.2 Startup and shutdown

* [`app.py`](../backend/app.py) `lifespan()` (`:111`): call `validate_verifier_settings()` right after `validate_oidc_settings()` (`:115`) so a misconfigured production deployment fails closed; call `close_remote_sandbox_client()` in the `finally:` block (`:126-153`) with the same `try/except` + warning pattern used there.
* [`worker.py`](../backend/worker.py): call `validate_verifier_settings()` at CLI worker startup and `close_remote_sandbox_client()` on shutdown.

### 3.3 Readiness and the repair loop

* `readyz()` (`:417`) is unchanged (D6). `readiness_details()` (`:426`) adds `verifier_mode`, `sandbox_ok` (via `asyncio.to_thread(check_remote_sandbox_health)`), and the break-glass flag; it returns `503` only when the database is down.
* Add a `vpi_sandbox_up` gauge in [`backend/metrics.py`](../backend/metrics.py), updated on every `run_remote_verification` outcome (success or infrastructure failure) and in `check_remote_sandbox_health()` (so admin readiness polls refresh it). **`/metrics` (`app.py:440`) must not probe the sandbox live** (a scrape would block on a 2 s timeout and amplify load); it exports the last-known value only. In `subprocess` and `container` modes the series must be **absent**, not `0`, so alerts on `vpi_sandbox_up == 0` do not fire in modes that have no sandbox service. Because both `prometheus_client` and `_FallbackRegistry` eagerly emit `0.0` for registered label-less gauges, register `vpi_sandbox_up` **lazily on the first `set_sandbox_up(ok: bool)` call** (or give it a label such as `mode="remote"`, and provide a test reset helper). Document in `DEPLOYMENT.md` that the gauge is only as fresh as the last verification or readiness poll, and alert on the existing `vpi_prover_runs_total{status="UNAVAILABLE"}` counter as well.
* Handle `"UNAVAILABLE"` across the orchestrator, MCTS, reports, and UI (D7; shipped in PR C before PR E to avoid rollback `ValidationError` when [`session.py:288-297`](../backend/orchestrator/session.py) restores persisted sessions through Pydantic):
  * [`schemas.py`](../backend/schemas.py): add `"UNAVAILABLE"` to `VerificationStatus` (`:34`), rank `"UNAVAILABLE": 1` (same tier as `"PENDING"`) in `_proposal_rank` (`:550`), and render it distinctly in `DualFormatReport.to_combined_markdown` (`:412-456`). The blackboard fills `sympy_diagnostic` from `stderr` only for `FAILED` (`:614-618`); change the condition to `in ("FAILED", "UNAVAILABLE")` so agents see why a proposal was not checked.
  * [`phases.py`](../backend/orchestrator/phases.py):
    * Phase 2 repair loop (`:237-330`) and re-verification (`:392`): when `status == "UNAVAILABLE"`, skip repair attempts/LLM calls, emit `verification_unavailable`, and leave the proposal unverified; in the Phase 2 audit (`:446`), keep `UNAVAILABLE` separate from `FAILED` flags/counts. Add a line to `build_phase2_audit_prompt` ([`prompts.py:49-55`](../backend/orchestrator/prompts.py)) telling referees that `UNAVAILABLE` means the check did not run and must **not** produce `fatal_flags`.
    * The inline rescue prompt (`:~357`) must also receive the no-`format()` instruction (1.3) and is skipped for `UNAVAILABLE`.
    * Phase 3 debate ranking (`:517-539`): add `"UNAVAILABLE": 1` to `status_rank` so it does not default to `0` (`FAILED`).
    * Phase 4 referee gate (`:760, 830, 855`): do **not** apply the `-3.5` referee penalty, do **not** prune `"UNAVAILABLE"` proposals, and keep them eligible as contenders. The empty-ballot fallback at `:826` (`8.5 if VERIFIED else 3.5`) needs an explicit neutral value for `UNAVAILABLE` (for example `6.0`), otherwise unchecked proposals are scored as if refuted.
    * Phase 5 final verification (`:1073` and `:1087-1106`): when `winner.verification.status == "UNAVAILABLE"` or `final_verif.status == "UNAVAILABLE"`, skip retrying `g2_tpl` against the down sandbox and attach an explicit `"Verification sandbox unavailable; derivation was not checked"` caveat (taking the unverified fallback path is the intended outcome when all checks are unavailable).
  * [`session.py`](../backend/orchestrator/session.py): verify `_select_winner` (`:626`) keeps `UNAVAILABLE` eligible, and add an explicit neutral branch for `UNAVAILABLE` in `_default_rubric_scores` (`:637-680`) so it does not fall through to high `"Verified..."` fallback scores.
  * [`mcts.py`](../backend/mcts.py) & [`mcts_runner.py`](../backend/orchestrator/mcts_runner.py): give `"UNAVAILABLE"` a neutral reward in `compute_proposal_reward` (`mcts.py:13-16`) instead of `0.12` or `0.80`; handle `"UNAVAILABLE"` explicitly in both verification sites:
    * automated rollouts, `mcts_runner.py:268-286` (currently `if verif.status == "VERIFIED": ... else:` prunes, applies the `-3.5` penalty and scores `2.5`);
    * manual forks, `mcts_runner.py:431-441` (currently any non-`VERIFIED` status gets `average_score = 2.5`; only `FAILED` is pruned, so `UNAVAILABLE` must get a neutral score instead of `2.5`).
  * **Sustained-outage circuit breaker.** Put the logic in the single choke point, `DeliberationSession._run_verification` ([`session.py:690`](../backend/orchestrator/session.py)), which Phases 2 and 5, automated MCTS rollouts and manual forks all use:
    * Count consecutive results whose `status == "UNAVAILABLE"` per session (reset on any other status). After `N` consecutive occurrences (default `3`, `VPI_SANDBOX_BREAKER_THRESHOLD`), raise `SandboxUnavailableError` (a `RuntimeError` subclass).
    * **Phase rollback (required for a correct resume).** Phases call `_set_phase(<this phase>)` at their start, and `advance_one_phase` chooses the next step from the *current* phase (`session.py:436-451`). Without rollback, a session interrupted in `FORMALIZE_VERIFY` would resume straight into Phase 3 and the remaining proposals would never be verified. Therefore `advance_one_phase` catches `SandboxUnavailableError`, restores `self.phase` **and `self.generation`** (see the MCTS item below) to the values that were current **before** the step began, and re-raises. The existing `finally: await self._flush_persistence()` persists the partial progress. On resume the interrupted phase runs again: it re-verifies every active proposal of the generation (cheap, no LLM), but `FAILED` proposals can spend repair LLM calls again; document this in `DEPLOYMENT.md`.
    * **Stopping the run.** [`app.py`](../backend/app.py) `_start_run_task` (`:296`) and its done-callback `_on_run_task_done` (`:305`), and [`worker.py:418`](../backend/worker.py), currently map any exception to `mark_failed("An internal error stopped this session. See server logs.")`. Catch `SandboxUnavailableError` first, emit `verification_unavailable` (or emit it inside `_run_verification` before raising `SandboxUnavailableError` so `advance_one_phase`'s `finally: await self._flush_persistence()` persists it, and Phase 5 / MCTS / forks receive it uniformly), and **then** call `session.mark_failed("Verification sandbox unavailable; resume this session when it is restored.")` (a generic, client-safe reason; log the detail). Emitting before `mark_failed` ensures SSE clients receive `verification_unavailable` before `session_failed` terminates the stream and triggers eviction. Going through `mark_failed` is deliberate: SSE streams only terminate on `session_completed` / `session_failed` / `session_cancelled` (`app.py:1062-1088`), so a silent stop would leave clients connected indefinitely. `run_all()` already clears `failure_reason` (`session.py:422`), so `POST /api/sessions/{id}/resume?auto_run=true` is the recovery path. Do **not** use `session._pause()`, which is only `asyncio.sleep`.
    * **Endpoints that call `_run_verification` directly:** `/fork` already maps `RuntimeError` to `502`; add an explicit `except SandboxUnavailableError` returning `503` (generic message) to both `/fork` and `/mcts-rollout` (`app.py:947`, which currently has no `RuntimeError` handler and would return `500`). `POST /api/sessions/{id}/advance` (`app.py:855-865`) also calls `advance_one_phase()` without catching it, so map `SandboxUnavailableError` to `503` there too.
    * **MCTS counters must survive a rollback.** `mcts_runner.py:143` does `session.generation += 1` at the start of a rollout batch, and `:174` does `mcts_rollouts_completed += 1` **before** verification (`:258`). If the breaker trips mid-batch and the session is resumed, `generation` would be incremented twice and rollout slots burned for rollouts that never completed. So: `advance_one_phase` restores `generation` as stated above; commit the rollout counter only after `_run_verification` returns (or decrement it in an `except SandboxUnavailableError` before re-raising); derive the `r_idx` used in proposal IDs as `completed + 1` so a retried rollout reuses its ID. The expansion LLM call of an interrupted rollout is already paid for and is spent again on resume; state this in `DEPLOYMENT.md`.
  * UI: add `.status-UNAVAILABLE` in [`static/styles.css`](../static/styles.css#L735-L752) and update status badge rendering in `chalkboard.js`, `mcts.js`, and `report.js`. In [`static/js/sse.js`](../static/js/sse.js) (`:131-145`) `stderr` is only printed when `status === "FAILED"`; also print it for `UNAVAILABLE`, and add a `case "verification_unavailable":` handler, otherwise the new event is silently dropped.

### Track B (PR D): independent prover fixes, not part of the remote change

* `cadabra_prover.py`: route `_BRIDGE_ONLY_DIRECTIVES` straight to the SymPy bridge before native `cadabra2`; enforce ASCII-only validation.
* `lean4_prover.py`: replace the regex in `_strip_lean_comments` (`:59`) with a linear Lean lexical scanner (handles `--`, strings, nested `/- ... -/`) and execute the stripped code.

---

## Phase 4: Sandbox service (`sandbox_service/`)

A minimal HTTP service with no database, no LLM client, no OIDC. It imports only `backend/provers/`, `backend/schemas.py` (after Phase 0), `backend/metrics.py` and the stub `backend/__init__.py`; never `app.py`, `persistence.py`, `security.py`, `oidc.py` or `llm_provider.py`.

* Stack: `Starlette` + `uvicorn`, started by `python -m sandbox_service` (reads `VPI_SANDBOX_HOST`, default `0.0.0.0`; this is the same documented in-container exception as the main [`Dockerfile`](../Dockerfile): the port is never published and is reachable only over the isolated network).
* Startup:
  * force `os.environ["VPI_VERIFIER_MODE"] = "subprocess"`;
  * on Linux call `prctl(PR_SET_DUMPABLE, 0)` so same-UID child processes cannot read `/proc/<pid>/mem` or `environ`;
  * read the token (`VPI_SANDBOX_AUTH_TOKEN` or `*_FILE`) into memory and delete it from `os.environ`; **refuse to start in production without a token**;
  * optional TLS: `VPI_SANDBOX_TLS_CERT_FILE` / `VPI_SANDBOX_TLS_KEY_FILE` (TLS 1.2 minimum), optional `VPI_SANDBOX_TLS_CLIENT_CA_FILE` to enforce mTLS (`ssl_cert_reqs=ssl.CERT_REQUIRED` on the main `:8091` listener—Uvicorn 0.56.0 does not populate peer certificates in ASGI scope, so middleware inspection cannot be used); in production, refuse to start without TLS unless `VPI_ALLOW_INSECURE_VERIFIER_URL=1`;
  * second, loopback-only health listener (`127.0.0.1:${VPI_SANDBOX_HEALTH_PORT:-8092}`) serving **only** `GET /healthz` over plain HTTP (never exposed via Compose ports or Kubernetes `Service`), so Compose and Kubernetes probes work cleanly under `CERT_REQUIRED` mTLS without needing a `localhost` SAN or mounting client credentials inside the sandbox. Implementation notes: run both `uvicorn.Server` instances in one event loop (`asyncio.gather`); only the main server installs signal handlers, and its shutdown (including the `SIGTERM` self-recycle) must also set `should_exit` on the health server; start the main listener first so the health port never answers before the main port can;
  * import `sympy` once to prove the toolchain works before reporting healthy.
* Guards:
  * Body cap **192 KiB** (40,000 characters × 4 bytes UTF-8 plus envelope), enforced on both `Content-Length` and the streamed body, returning `413`.
  * Token check on `/v1/verify` and `/toolchains` with `hmac.compare_digest` on **bytes** (`str` input with non-ASCII characters raises `TypeError`); `/healthz` stays unauthenticated for probes.
  * Non-blocking concurrency limits implemented as **plain integer counters** (check and increment in one event-loop step with no `await` between them; do not use `asyncio.Semaphore` with a non-blocking acquire): `VPI_SANDBOX_MAX_CONCURRENT` (default `4`) and `VPI_SANDBOX_MAX_CONCURRENT_NATIVE` (default `1`); saturation returns `503` with `Retry-After: 1`. Route each request to a limiter by what will actually run, using the **same native-vs-bridge predicate the provers use**: SymPy requests, and Cadabra/Lean requests that execute through the SymPy bridge, count against `MAX_CONCURRENT`; only requests that start native `cadabra2` or Lean count against `MAX_CONCURRENT_NATIVE`. Otherwise bridge-only Cadabra/Lean traffic would be serialized to one at a time. Factor the predicate into a helper that both the prover and the service call.
  * Optional self-recycle after `VPI_SANDBOX_MAX_REQUESTS` (default `0` = disabled; `500` in Compose): sets a `draining` flag (`/healthz` → `503`, new `/v1/verify` → `503` with `Retry-After: 1`) and sends `SIGTERM` to self (`os.kill(os.getpid(), signal.SIGTERM)`) so Uvicorn drains in-flight checks cleanly before the orchestrator restarts the container. With several replicas, add ±10% random jitter to the threshold per process so they do not all recycle together.
  * **Graceful shutdown:** set uvicorn `timeout_graceful_shutdown` to at least `35` s (the longest check is the `30 s` clamp plus overhead) and, in Kubernetes, `terminationGracePeriodSeconds: 45` (6.2), so in-flight checks finish instead of being reported to the app as `UNAVAILABLE`.
  * Generic error bodies (`{"error": "..."}`); no stack traces. Structured JSON logs record request id, prover, code length and a SHA-256 of the code, **never the code or the token**.
* Endpoints:
  * `GET /healthz` is served on **both** the main listener (`:8091`, unconditionally, including when mTLS is enforced) and the loopback health listener (`127.0.0.1:8092`), and returns `{"status": "ok"}` (or `503` while draining). The app's `check_remote_sandbox_health()` calls `{VPI_VERIFIER_URL}/healthz`, so it must exist on the main port; under `CERT_REQUIRED` mTLS the app's client certificate authenticates that call. Orchestrator probes (Compose, Kubernetes) use `127.0.0.1:8092` only.
  * `GET /toolchains` returns `detect_prover_toolchains()` with `executable` removed.
  * `POST /v1/verify`: `VerifyRequest` (`prover`, `code` max 40,000 characters, `timeout_seconds` clamped to `[1.0, 30.0]`, `require_assertion`), runs `run_sympy_check` / `run_cadabra_verification` / `run_lean4_verification` through `asyncio.to_thread`, and returns the serialized `ProverCheckResult`.
* Healthcheck command for Compose/Kubernetes: `python -m sandbox_service --healthcheck` (uses stdlib `urllib.request` to probe `http://127.0.0.1:${VPI_SANDBOX_HEALTH_PORT:-8092}/healthz`, **and** opens a plain TCP connection to `127.0.0.1:8091` to prove the main listener is accepting, without a TLS handshake or client certificate). It avoids needing `curl`, `httpx`, a `localhost` SAN, or client certs in the image, and a pod is never reported healthy with only the health listener running.

---

## Phase 5: Image and dependency lock ([`Dockerfile.sandbox`](../Dockerfile.sandbox), [`pyproject.toml`](../pyproject.toml))

* `pyproject.toml`: add a PEP 735 `[dependency-groups]` entry `sandbox = ["sympy>=1.12", "numpy>=1.26.0", "pydantic>=2.6.0", "starlette>=0.36.0", "uvicorn>=0.27.0"]` (unlike `--extra`, `--only-group sandbox` does **not** install `[project].dependencies` like `fastapi`, `pyjwt`, `python-dotenv`, or `httpx`), so `uv sync --frozen --no-default-groups --no-install-project --only-group sandbox` installs only the locked sandbox packages and CI `pip-audit` covers the same set. `requires-python` is `>=3.11`, so the UBI Python minor can differ from the app image; use the **same** base image for builder and runtime so the copied `.venv` matches.
* `Dockerfile.sandbox` (D3, D8):
  * **Builder:** UBI minimal Python image pinned by digest, selected through `ARG BASE_IMAGE` (declared before the first `FROM` and reused for both stages). Note that `ubi9/python-*-minimal` base images strip `pip`, so copy the static `uv` binary (`COPY --from=ghcr.io/astral-sh/uv:<version>@sha256:... /uv /usr/local/bin/uv`) or use the standard non-minimal UBI Python image for the builder stage and minimal for runtime. `registry.redhat.io` requires authentication, which breaks public CI and unauthenticated local builds. So either default `BASE_IMAGE` to the anonymously pullable `registry.access.redhat.com/ubi9/...` mirror of the same UBI image (still a Red Hat registry, still pinned by digest), or keep `registry.redhat.io` and document `docker login registry.redhat.io` plus the CI secret in `DEPLOYMENT.md`. Record the choice in the Dockerfile header. `uv sync --frozen --no-default-groups --no-install-project --only-group sandbox` installs into `/app/.venv`.
  * **Runtime, target `sympy`:** fresh UBI minimal Python image; UID/GID `65532:65532`; copy `.venv`, `sandbox_service/`, `backend/provers/`, `backend/schemas.py`, `backend/metrics.py` and the stub as `backend/__init__.py`, then `rm backend/provers/remote_client.py` (the sandbox never acts as a client, and `httpx` is not installed), and make `/app` world-readable (`chmod -R a+rX /app`) so OpenShift's arbitrary UIDs work cleanly. **Exclude** `app.py`, `persistence.py`, `security.py`, `oidc.py`, `llm_provider.py`, `migrations/`, `static/`, `.env*`.
  * **Environment (required, otherwise the container cannot start):** `ENV PATH="/app/.venv/bin:${PATH}" PYTHONPATH=/app PYTHONSAFEPATH=1 HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1`.
    * The four `*_NUM_THREADS=1` variables mirror the runner environments (1.5) so numpy's BLAS cannot spawn one thread per host core and exhaust `pids_limit`.
    * `PATH` makes `python` resolve to the venv interpreter that has the locked dependencies.
    * `PYTHONPATH=/app` is needed because `--no-install-project` installs no package and `WORKDIR /tmp` puts `/tmp`, not `/app`, on `sys.path` for `python -m sandbox_service` and `--healthcheck`; without it both fail with `ModuleNotFoundError: No module named 'sandbox_service'`.
    * `PYTHONSAFEPATH=1` (Python 3.11+) stops the interpreter prepending the current directory, so the writable `/tmp` working directory is never on `sys.path`.
    * `HOME=/tmp` gives arbitrary OpenShift UIDs a writable home. The child interpreters started by `sandbox.py` use `-I` and a scrubbed environment, so none of these variables leak into untrusted code.
  * **Build-time checks** (fail the build): `RUN python -c "import backend.provers, sandbox_service.server"` (run after the `ENV` lines, so it exercises the same `sys.path` as production), plus `RUN python -c "import importlib.util as u, sys; sys.exit(1 if u.find_spec('httpx') or u.find_spec('fastapi') or u.find_spec('dotenv') else 0)"` to prove the app-only dependencies are absent. CI additionally runs the built image as an arbitrary UID (`docker run --user 12345:0 ... python -m sandbox_service --healthcheck` style smoke test) to catch permission problems.
  * **Optional target `full`:** extends `sympy` with `cadabra2` / Lean 4 and a precompiled, read-only `/opt/physlean` (`chmod -R a-w`). Validate that `lake env lean` runs against a read-only tree (it may try to write build state); if not, build into a writable `emptyDir`.
  * `USER 65532:65532`, `WORKDIR /tmp`, `EXPOSE 8091`, `CMD ["python", "-m", "sandbox_service"]`.
  * **Keep the image usable by the deprecated `container` mode (D5).** That mode runs `docker run ... -w /work <image> python3 -I -B -c ...` (`sandbox.py:380-428`) with `DEFAULT_VERIFIER_IMAGE = "vpi-verifier:latest"` (`:339`). Therefore: define **no `ENTRYPOINT`** (an entrypoint would receive `python3 -I ...` as arguments), make `python3` resolve on `PATH` (the venv provides a `python3` symlink; assert it with a build-time `RUN python3 --version`), add `RUN mkdir -p /work && chmod 755 /work` so rootless Podman does not fail bind-mounting `-v workdir:/work` onto a missing directory on a read-only rootfs, change the default image name to `vpi-sandbox:latest` (or document that `VPI_VERIFIER_IMAGE` must be set), and update [`tests/unit/test_verifier_container.py`](../tests/unit/test_verifier_container.py) for the new default.
* Update [`.dockerignore`](../.dockerignore) only if `sandbox_service/` needs to be re-included; keep `tests/`, `docs/`, `certs/` excluded.
* Scan the image for vulnerabilities and verify its signature before deployment (project security policy).

---

## Phase 6: Compose, Kubernetes, documentation

### 6.1 [`docker-compose.yml`](../docker-compose.yml)

* New network `vpi_sandbox_net: { internal: true }`.
* `vpi-app` joins `vpi_net` and `vpi_sandbox_net`; `VPI_VERIFIER_MODE: ${VPI_VERIFIER_MODE:-remote}`, `VPI_VERIFIER_URL: ${VPI_VERIFIER_URL:-http://vpi-sandbox:8091}`, `VPI_ALLOW_INSECURE_VERIFIER_URL: "1"` (internal-only exception, D2), `VPI_SANDBOX_AUTH_TOKEN_FILE: /run/secrets/sandbox_token` from a top-level `secrets: { sandbox_token: { file: ./secrets/sandbox_token } }` block (add `secrets/` to `.gitignore` and `.dockerignore`, and document secret generation alongside `./certs/` in `DEPLOYMENT.md`); `depends_on: vpi-sandbox: condition: service_healthy`.
* Replace the profiled `vpi-verifier` block (`:105-110`) with an always-on `vpi-sandbox`: `image: vpi-sandbox:latest`, `restart: unless-stopped` (required so self-recycling restarts the container), `user: "65532:65532"`, `read_only: true`, `init: true`, `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, `tmpfs: ["/tmp:rw,noexec,nosuid,nodev,size=128m"]`, `mem_limit`/`memswap_limit` **3g** (SymPy target; size the `full` target separately, see below), `cpus: "2.0"`, `pids_limit: 128`, `environment: { VPI_ENV: production, VPI_ALLOW_INSECURE_VERIFIER_URL: "1", VPI_SANDBOX_AUTH_TOKEN_FILE: /run/secrets/sandbox_token, VPI_SANDBOX_MAX_REQUESTS: "500" }`, `secrets: [sandbox_token]`, `healthcheck: test: ["CMD", "python", "-m", "sandbox_service", "--healthcheck"]`, attached **only** to `vpi_sandbox_net`, with no app, DB, OIDC or LLM secrets (only the mounted `sandbox_token` secret). Explicitly setting `VPI_ENV: production` in both Compose and Kubernetes is mandatory so the sandbox never silently starts in development mode.
* `full` target sizing: Lean elaboration is capped at 8 GiB address space ([`sandbox.py:516`](../backend/provers/sandbox.py)), so the `full` container needs roughly 10 GiB and `VPI_SANDBOX_MAX_CONCURRENT_NATIVE=1`.

### 6.2 `deploy/k8s/vpi-sandbox.yaml`

* `Deployment`: `replicas: 2`, `terminationGracePeriodSeconds: 45` (matches the `>= 35` s uvicorn graceful-shutdown window in Phase 4), `automountServiceAccountToken: false`, `enableServiceLinks: false`, configurable `runtimeClassName` (for example `gvisor`), `env: [{ name: VPI_ENV, value: "production" }, { name: VPI_SANDBOX_AUTH_TOKEN_FILE, value: /var/run/vpi/sandbox/token }, ...]` (`VPI_ENV` is mandatory so the pod never silently boots in dev mode), read-only Secret volumes `vpi-sandbox-token` (key `token`, mounted at `/var/run/vpi/sandbox`) and, unless a mesh provides mTLS, `vpi-sandbox-tls` (`tls.crt`, `tls.key`, plus `ca.crt` when `VPI_SANDBOX_TLS_CLIENT_CA_FILE` is set) with `VPI_SANDBOX_TLS_CERT_FILE` / `VPI_SANDBOX_TLS_KEY_FILE` pointing at them (file mode `0440`, readable through `fsGroup` or the OpenShift-assigned group), `securityContext` `runAsNonRoot: true`, `seccompProfile: RuntimeDefault`, plus Kubernetes-only `runAsUser`/`runAsGroup`/`fsGroup: 65532` (marked to delete on OpenShift so `restricted-v2` SCC admits the pod); container `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`; `emptyDir` (`medium: Memory`, `sizeLimit: 128Mi`) at `/tmp` **counted inside the memory limit**; requests/limits sized per target; startup, liveness and readiness probes use `exec: python -m sandbox_service --healthcheck` against the loopback health listener (`127.0.0.1:8092`).
* `Service`: `ClusterIP`, port `8091`. TLS material comes from a Secret (or the mesh provides mTLS and the D2 opt-in is set).
* **Secrets.** The sandbox mounts **only** the dedicated `vpi-sandbox-token` Secret (and `vpi-sandbox-tls`). The shared `vpi-secrets` Secret from [`KUBERNETES.md`](KUBERNETES.md) (database, OIDC and LLM keys) must **never** be mounted into, or referenced by, the sandbox pods: no `envFrom`, no `secretKeyRef`, no volume. The same `vpi-sandbox-token` Secret is mounted into `vpi-app` and `vpi-worker` so both sides share one token. Add a manifest test that the sandbox Deployment references no Secret other than these two.
* `NetworkPolicy`:
  * On `vpi-sandbox`: `policyTypes: [Ingress, Egress]` stated explicitly (an empty `egress: []` without `Egress` in `policyTypes` does not deny egress); ingress only from pods labelled `app in (vpi-app, vpi-worker)` on TCP `8091`, with a `namespaceSelector` when they live in another namespace; `egress: []`. Note that enforcement depends on the CNI.
  * On `vpi-app` and `vpi-worker` (also update `KUBERNETES.md` section 6): add a matching `egress` rule allowing TCP `8091` to `podSelector: { app: vpi-sandbox }`, since `vpi-app`'s existing `NetworkPolicy` blocks private CIDR egress except DNS/Postgres/443.
* Update [`KUBERNETES.md`](KUBERNETES.md): it currently states the sandbox is subprocess-only; replace that section with the `remote` setup and keep `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1` only as the documented break-glass. Also add to the `vpi-app` and `vpi-worker` Deployments there: `VPI_VERIFIER_MODE=remote`, `VPI_VERIFIER_URL=https://vpi-sandbox:8091` (plus `VPI_VERIFIER_CA_BUNDLE` when using a private CA), and the same `vpi-sandbox-token` Secret mounted with `VPI_SANDBOX_AUTH_TOKEN_FILE`; remove the `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER` setting from the ConfigMap once the sandbox is deployed.

### 6.3 Configuration reference (`.env.example`)

`VPI_VERIFIER_MODE`, `VPI_VERIFIER_URL`, `VPI_SANDBOX_AUTH_TOKEN` / `_FILE`, `VPI_VERIFIER_CA_BUNDLE`, `VPI_VERIFIER_CLIENT_CERT` / `_KEY`, `VPI_ALLOW_INSECURE_VERIFIER_URL`, `VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER`, `VPI_SANDBOX_BREAKER_THRESHOLD` (app/worker side, default `3`), and the service-side `VPI_SANDBOX_*` variables (`MAX_CONCURRENT`, `MAX_CONCURRENT_NATIVE`, `MAX_REQUESTS`, `HOST`, `HEALTH_PORT`, `TLS_CERT_FILE`, `TLS_KEY_FILE`, `TLS_CLIENT_CA_FILE`). No secret value is ever committed.

### 6.4 Documentation to update

* [`DEPLOYMENT.md`](DEPLOYMENT.md): topology, secrets, TLS, the production default and the break-glass; section 4 (Verification Sandbox Isolation).
* [`KUBERNETES.md`](KUBERNETES.md): as above.
* [`ARCHITECTURE.md`](ARCHITECTURE.md): a new ADR (remote sandbox), the trust boundary and residual risk (2.2), the module map (`sandbox_service/`, `remote_client.py`). State the token threat model honestly: `prctl(PR_SET_DUMPABLE, 0)` stops same-UID children from reading the service's memory and environment, but the token is also mounted as a file the service user can read, and native Cadabra/Lean children have no Python audit hook, so a compromised native child can read it. The impact is limited: the token only authenticates callers *to* the sandbox (it grants no access to the database, LLM keys or OIDC), and a process that can already execute inside the sandbox can call it anyway. Mitigations are the isolated network, `NetworkPolicy`, recycling and, where available, mTLS.
* [`../README.md`](../README.md): the environment-variable table and the documentation index.
* [`SECURITY_REMEDIATION.md`](SECURITY_REMEDIATION.md): record the change.

---

## Phase 7: Tests and validation

Existing tests that must change (they currently assert behaviour this plan alters):

* [`tests/integration/test_sandbox_runtime.py`](../tests/integration/test_sandbox_runtime.py): `test_runtime_audit_hook_blocks_even_if_ast_filter_is_bypassed` feeds the runner `__import__('socket')` and similar and expects `PermissionError`. With restricted builtins, the restricted `__import__` must raise `PermissionError` for non-allowed modules, so rework the probes and add a dedicated test exercising the audit hook directly (e.g., via an allowed module) so both layers stay covered. `test_benign_string_sympification_still_works` stays as is (D4) and gains `sp.S("sin(x) + cos(x)")`; `test_implicit_sympy_string_eval_is_neutralised` stays and gains attribute-chain and f-string cases.
* [`tests/unit/test_verifier_container.py`](../tests/unit/test_verifier_container.py) and [`tests/unit/test_phase3_provers_and_proxy.py`](../tests/unit/test_phase3_provers_and_proxy.py): mode-resolution expectations, `VPI_REQUIRE_CONTAINER_SANDBOX` semantics, and the new default image name `vpi-sandbox:latest` (Phase 5).
* [`tests/unit/test_deployment_assets.py:29`](../tests/unit/test_deployment_assets.py) asserts `"Dockerfile.verifier" in compose`; update it in PR F to assert `Dockerfile.sandbox` and the new `vpi-sandbox` service (D3).
* **Facade re-exports.** New public helpers (`SandboxOutputLimitError`, `RemoteModeLocalExecutionError`, `get_verifier_url`, `validate_verifier_settings`, ...) must be re-exported through the existing facades so current import paths keep working. `backend/verifier.py` is app-only and re-exports many private names; it may import `remote_client` at module top. `backend/provers/__init__.py` ships in the sandbox image and must **not** (Phase 0).
* Tests that patch `subprocess.run` for the sandbox path (`_run_bounded_subprocess` replaces it).
* [`tests/integration/test_api_access_control.py:190`](../tests/integration/test_api_access_control.py) sets `VPI_ENV=production`; set `VPI_VERIFIER_MODE=subprocess` plus the break-glass (or a remote test double) there so the new fail-closed default does not break it.

New tests:

1. **`tests/unit/test_remote_sandbox.py`**
   * Mode matrix from 1.1, including invalid values, `VPI_REQUIRE_CONTAINER_SANDBOX`, https/insecure opt-in, missing token.
   * `RemoteModeLocalExecutionError` when `_execute_python_sandbox` / `_run_native_contained` are called in remote mode, **propagating** (not converted to `FAILED` by the `except RuntimeError` at `sandbox.py:698`).
   * `SandboxOutputLimitError`: `_execute_python_sandbox` returns `FAILED` with the output-limit message; the Cadabra and Lean native callers return `FAILED` instead of raising (so the service answers `200`, not `500`).
   * `_sandbox_env()` and `_native_env()` both set `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS` and `NUMEXPR_NUM_THREADS` to `1`.
   * `remote_client.py`: serialization, `X-Sandbox-Token`, retry/backoff on `503`/`ConnectError` (retry waiting capped near `2.0` s; each attempt gets a fresh `timeout_seconds + 3.0` read timeout, so a slow-but-legitimate check after a retry is not a false `ReadTimeout`), **no retry on `ReadTimeout`**, infrastructure-failure marker, response cap, untrusted-response validation (forged `prover`/`code` overwritten; unknown `engine_used` replaced; sandbox-supplied `"UNAVAILABLE"` or unknown status rejected as infrastructure failure), toolchain cache, health cache, TLS minimum version.
   * `sandbox_service` over the ASGI test client: loopback `/healthz` (`200` and `503` while draining) **and** `/healthz` on the main listener with mTLS enabled, `/toolchains` path redaction, `/v1/verify` for all three provers, body cap (`413`, including a chunked body without `Content-Length`), `401`, non-ASCII token header, `503` + `Retry-After`, no stack traces, no code in logs; the integer-counter limiter never over-admits under concurrent requests, and bridge-routed Cadabra/Lean requests are limited by `MAX_CONCURRENT`, not `MAX_CONCURRENT_NATIVE`.
   * App handlers `/api/presets`, `/api/provers` and admin readiness stay responsive while the sandbox hangs (`asyncio.to_thread`); `/metrics` does not call the sandbox and omits `vpi_sandbox_up` in `subprocess`/`container` modes.
   * `backend.provers` imports with `fastapi`, `starlette`, `dotenv`, **`httpx`** and `backend.security` blocked, and `backend.provers.sandbox` / `suite` import with `remote_client` blocked (Phase 0).
2. **Runner hardening regressions:** frame introspection (`gi_frame`, `f_back`) and `format`/`format_map` rejected; SymPy `_guarded_eval_expr` is exercised through the **real default path** (`parse_expr` / `sp.S` with `global_dict=None`, which is where SymPy copies the builtin functions into the namespace; a hand-built `global_dict` would hide this): `sp.S("open('/etc/passwd')")`, `eval`, `exec`, `getattr(S, '__class__')`, `compile`, `globals()`, `lambdify(...)`, `parse_expr(...)` and `sympify(...)` all raise `PermissionError`, while `sp.S('2+2')`, `sp.S('sin(x) + cos(x)')`, `sp.S('f(x) + 2.5 + 3!')` and `sp.S('max(1, 2)')` still evaluate; the visitor accepts operator/context nodes (`Load`, `Add`, `USub`), rejects `**kwargs`, `Starred`, `Attribute`, `Lambda`, `Subscript` and f-strings, and a `local_dict` entry bound to a non-SymPy callable is dropped; allowed imports and class definitions still work under restricted builtins; stdout/stderr cap kills the process group; timeout kills the whole process group (no orphan child).
3. **`tests/integration/test_remote_verifier_e2e.py`:** app (`VPI_VERIFIER_MODE=remote`) against a locally started `sandbox_service`: SymPy verification passes; stopping the service yields `SANDBOX_UNAVAILABLE`, **no repair attempts**, `/readyz` still `200`, and `/api/admin/readiness` reports `sandbox_ok: false`.
4. **Orchestrator, MCTS & report tests:** an `"UNAVAILABLE"` check skips the Phase 2 repair loop and emits `verification_unavailable`, avoids the `-3.5` referee penalty and pruning in Phase 4, stays out of `mcts_runner`'s `else:` prune/penalty branches and gets a neutral reward in `mcts.py`, uses the neutral default rubric in `session.py`, triggers the `SandboxUnavailableError` circuit breaker after `N` consecutive outages, and takes the unverified caveat path in Phase 5 (`phases.py:1087-1106`) without marking the proof refuted. Also: manual forks (`mcts_runner.py:431-441`) do not score `UNAVAILABLE` as `2.5`; the breaker counts only consecutive `UNAVAILABLE` results (any other status resets it); and **phase rollback**: trip the breaker partway through Phase 2 (some proposals verified, some not), assert the session is marked failed with the generic sandbox message and `session.phase` is restored to the preceding phase, then resume (`auto_run=true`) with a healthy sandbox and assert Phase 2 runs again and verifies the remaining proposals before the debate phase starts. `/fork`, `/mcts-rollout` and `/advance` return `503` on `SandboxUnavailableError`. Also: **MCTS rollback**: trip the breaker mid-rollout-batch, resume, and assert `generation` was incremented once (not twice), `mcts_rollouts_completed` counts only rollouts whose verification returned, and the retried rollout reuses its proposal ID; the Phase 4 empty-ballot fallback gives `UNAVAILABLE` the neutral score (not `3.5`); `sympy_diagnostic` is filled for `UNAVAILABLE`; the Phase 2 audit prompt contains the "do not emit `fatal_flags` for `UNAVAILABLE`" line; and a JS-level check (or a static test over `sse.js`) that `verification_unavailable` has a handler and `stderr` is printed for `UNAVAILABLE`.

Validation commands:

* `uv run pytest` (existing and new tests pass in development mode with no Docker).
* `uv run ruff check backend sandbox_service tests`
* `uv run mypy backend sandbox_service` (add `sandbox_service` to `[tool.mypy] files` in `pyproject.toml`; add it to the ruff/bandit/pytest configuration and the CI workflow, keeping the repo-root `vpi-ci.yml` copy in sync).
* `uv run bandit -r backend sandbox_service`
* `uv run pip-audit` (CI runs `uv sync --all-extras --group sandbox` so `pip-audit` covers the `sandbox` dependency group).
* Manifest lint: `kubeconform` on `deploy/k8s/` and `docker compose config` in CI.
* Image checks in CI: build `Dockerfile.sandbox` (`sympy` target), run the import smoke test, scan for vulnerabilities.
* Optional smoke test with a Docker daemon: `docker compose build vpi-sandbox vpi-app`; confirm `vpi-sandbox` has no egress (`internal: true`), answers `POST /v1/verify` with a valid token, and rejects it without one.
