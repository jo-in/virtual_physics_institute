# Requirements Specification: Virtual Physics Institute

> [!IMPORTANT]
> Standard free-form LLM group chat fails on frontier physics (QCD, General Relativity, Quantum Gravity, and Particle Phenomenology) due to sycophancy, rhetorical anchoring, and unverified algebra. This specification defines a **tool-grounded, budget-equalized, state-machine-driven virtual institute** where theoretical claims are structured as derivation graphs, dynamically challenged by senior specialists and cross-stage PhD scholars, verified through a **tri-prover suite (`SymPy` + `Cadabra2` + `Lean 4 / PhysLean`)** and literature retrieval (`arXiv`), and compiled into a dual-format final publication.

---

## 1. Purpose & Scope

The **Virtual Physics Institute** is an autonomous, tool-grounded scientific deliberation platform where AI physicist agents—comprising senior methodological specialists and roaming PhD scholars—collaborate, cross-examine, and debate advanced theoretical and observational physics problems inside an interactive 2D spatial environment.

Users act as the **Seminar Chair**: they pose an open problem (or select a frontier benchmark), configure equal per-agent LLM call budgets (and optional USD spend limits), watch agents move across specialized rooms in real time, inspect rendered LaTeX derivations and multi-prover verification outputs, steer exploration with Monte Carlo Tree Search (MCTS) or branch forking, inject mid-debate constraints, and export a unified final publication containing both **ASD-STE100 Plain Simplified Technical English** and a **Full Technical Physics Paper** with complete mathematical derivations.

---

## 2. User & System Personas

### 2.1 Human Role
* **Seminar Chair (User):** Submits the physics problem or selects a benchmark scenario, configures LLM providers, model ensembles, and equal per-agent call budgets $B$, steps or auto-runs deliberation phases, triggers automated MCTS rollouts or forks historical checkpoints, injects steering directives, and downloads published manuscripts.

### 2.2 Autonomous Epistemic Agent Roles (Senior Specialists + Cross-Stage PhD Scholars)
Rather than generic personality tropes, the roster pairs **4 senior methodological specialists** with **2 roaming PhD scholars** who inject unorthodox ideas across any stage of deliberation within their equal call quota:

| Agent ID | Name & Role | Epistemic Responsibility | Home Zone | Stage Participation |
| :--- | :--- | :--- | :--- | :--- |
| `theorist` | **Dr. Noether** (Formal Theorist) | Symmetries, gauge/Lorentz invariance, unitarity, anomaly cancellation, and asymptotic limiting cases ($g_s \to 0$, $\hbar \to 0$, $c \to \infty$). | Chalkboard Hall | Scheduled specialist turns |
| `computational` | **Dr. Landau** (Computational & Lattice Specialist) | Translating ansätze into executable `SymPy` checks, dimensional analysis ($\hbar = c = 1$), `Cadabra2` tensor checks, and numerical toy models. | Compute Lab | Scheduled specialist turns |
| `phenomenologist` | **Dr. Rubin** (Phenomenologist & Observationalist) | Grounding proposals in `arXiv` literature and confronting predictions with PDG, collider, lattice, or cosmological bounds. | arXiv Library | Scheduled specialist turns |
| `referee` | **Dr. Pauli** (Adversarial Referee) | Red-teaming derivations, identifying sign/factor errors, hidden assumptions, violations of known no-go theorems, and running pre-vote verification audits. | Seminar Podium | Verification audit, red-team & gate |
| `scholar_1` | **Maya Lin** (PhD Scholar — Quantum Info & Geometric Physics) | Injects lateral analogies (e.g., entanglement/information-theoretic dualities, topological shortcuts) or wildcard ansätze whenever orthodoxy stalls. | Scholars' Commons (Roams all zones) | **Any stage** (budget-permitting) |
| `scholar_2` | **Leo Alvarez** (PhD Scholar — Emergent & Non-Perturbative Systems) | Proposes unorthodox toy models, rescues failing verification formalizations with repair patches, and bridges competing derivations across phases. | Scholars' Commons (Roams all zones) | **Any stage** (budget-permitting) |

---

## 3. Functional Requirements

### FR-1: Five-Phase Deliberation State Machine & Evolutionary Search
The backend orchestrator MUST enforce strict transitions across five sequential phases while exposing **Interjection Hooks** for PhD Scholars (`scholar_1`, `scholar_2`) at every stage where they hold exploratory budget:

```mermaid
stateDiagram-v2
    [*] --> GroundingAndBrainstorm
    GroundingAndBrainstorm --> FormalizeAndVerify : Parallel Isolated Ansätze + Scholar Wildcards
    FormalizeAndVerify --> FormalizeAndVerify : Inner Multi-Prover Self-Repair Loop
    FormalizeAndVerify --> AdversarialDebate : Verified / Patched Mathematical Derivations
    AdversarialDebate --> FormalizeAndVerify : Multi-Turn Counter-Derivation & Re-Check
    AdversarialDebate --> RefereeGateAndVote : Step Critiques, Rebuttals & Lateral Reframings
    RefereeGateAndVote --> GroundingAndBrainstorm : Gen g+1 Evolution (Prune Disproven Branches & Mutate)
    RefereeGateAndVote --> SynthesizeAndPublish : Converged OR Closing Reserve Reached
    SynthesizeAndPublish --> [*] : Part I (ASD-STE100) + Part II (Full Technical Paper)
```

1. **Phase 1 — Literature Grounding & Isolated Brainstorm (Generation $g$):**
   * Query `export.arxiv.org` Atom API (with safe XML parsing and DNS validation) to populate reference cards with preprint abstracts and key constraints.
   * Run proposing agents **in parallel without visibility into each other's drafts** to prevent early anchoring. PhD Scholars may spend calls to submit unorthodox wildcard ansätze or branch hybrid mutations.
2. **Phase 2 — Formalize & Iterative Multi-Prover Self-Repair Loop:**
   * Each proposal MUST attach verification code for at least one supported formal system (`SymPy`, `Cadabra2`, or `Lean 4 / PhysLean`).
   * **Inner Repair Loop:** When verification returns `FAILED`, the author (or an interjecting PhD Scholar) may iterate (`Diagnose → Patch Math/Script → Re-Execute`, up to `max_repair_retries = 2`) to fix minor indexing, sign, or prefactor errors before peer debate.
3. **Phase 3 — Multi-Round Adversarial Debate:**
   * Reviewers conduct structured cross-examination targeting **specific numbered derivation steps** (`Objection → Counter-Derivation → Limiting-Case Check → Concession or Hybrid Patch`).
   * Reviewer pairings are scheduled dynamically across rounds to ensure all active proposals receive orthogonal critiques without duplicating prior rounds.
4. **Phase 4 — Referee Gate, Rubric Evaluation & Evolutionary / MCTS Decision:**
   * **Deterministic Referee Gate:** Proposals whose verification status remains `FAILED` receive automatic penalties and are disqualified from winning.
   * **Anti-Self Multi-Axis Rubric:** Agents score surviving proposals (1–10) across four axes—*Mathematical Consistency*, *Limiting-Case Recovery*, *Empirical Compatibility*, and *Falsifiability*—with self-voting strictly prohibited.
   * **Convergence vs. Next Generation ($g \to g+1$):** If the top candidate passes verification, resolves fatal Referee objections, and meets the rubric threshold (or if closing budget reserves are reached), advance to Phase 5; otherwise prune disproven branches and mutate surviving frameworks into Generation $g+1$.
5. **Phase 5 — Converge, Refine & Dual-Format Publication:**
   * The winning framework, verified derivations, and accepted scholar refinements are compiled into the **Dual-Format Final Report** (FR-4) and subjected to final computational and Referee sign-off audits.

---

### FR-2: Tri-Prover Formal Verification Suite (`SymPy` + `Cadabra2` + `Lean 4 / PhysLean`)
The verification engine MUST evaluate mathematical derivations across three complementary formal systems with conjunction semantics (all attached provers must succeed for `VERIFIED` status):

1. **`SymPy` Symbolic & Dimensional Sandbox:**
   * Verifies dimensional homogeneity in natural units ($\hbar = c = 1$), asymptotic scaling limits ($1/N_c$, $1/N_c^2$, weak/strong coupling), algebraic identities, and differential extremization.
   * Requires at least one non-trivial assertion per script.
2. **`Cadabra2` Field-Theory & Tensor Verifier:**
   * Executes native `cadabra2` / `cadabra2python` when present, or compiles `.cdb` tensor declarations into an AST-whitelisted Python kernel verifying Riemann tensor cyclic Young symmetries, non-commutative Yang-Mills Jacobi identities, and 4D Dirac spinor Fierz identities.
3. **`Lean 4 / PhysLean` Formal Proof Verifier:**
   * Enforces a strict **Soundness & Anti-Metaprogramming Gate** (blocking `sorry`, `admit`, `axiom`, `unsafe`, `native_decide`, `elab`, `run_cmd`, `#eval`, `IO.*`, and non-`PhysLean`/`Mathlib` imports).
   * Runs native `lake env lean` when available, falling back to an isolated symbolic equational kernel (explicitly labeled in all artifacts as a symbolic check, not a formal Lean kernel proof).
4. **Execution Isolation & Bounded Concurrency:**
   * Subprocesses run with temporary scratch `HOME`, CPU/file-size `rlimits`, scrubbed environment variables, and runtime audit hooks blocking I/O and process spawning.
   * In production mode (`VPI_VERIFIER_MODE=container`), execution is isolated inside a rootless container image (`Dockerfile.verifier`) with `--network=none`, `--read-only`, and `--cap-drop=ALL`.
   * Concurrent verifications are strictly bounded by `VPI_MAX_CONCURRENT_VERIFICATIONS`.

---

### FR-3: Derivation Graph Blackboard & Bounded Context Compression
To scale cleanly across **hundreds of LLM turns (`150–1,200+` calls)** without context window degradation:
* **Structured Derivation Schema:** Every proposal on the shared blackboard conforms to a strict Pydantic schema:
  * `title`, `author_id`, `generation`, `regime_of_validity`.
  * `assumptions`: Bulleted list of approximations and physical boundaries.
  * `core_ansatz_latex`: Primary mathematical formulation in display LaTeX.
  * `steps`: Ordered list of `DerivationStep` items with inline/display equations.
  * `limiting_cases`: Explicit recovery of asymptotic and classical limits.
  * `falsifiable_prediction`: Concrete observable or scaling relation.
  * `verification`: Code, status (`VERIFIED`, `FAILED`, `UNVERIFIED`), stdout/stderr, and runtime checks.
* **Bounded Context Compression (`compress_blackboard`):** Prompts never receive raw cumulative transcripts. Prompts are fed a bounded snapshot capped at `BLACKBOARD_MAX_PROPOSALS = 5`, `BLACKBOARD_MAX_STEPS = 6`, and `BLACKBOARD_CHAR_BUDGET = 9000` chars, while the full history remains in persistent storage.

---

### FR-4: BudgetGuard Quotas, Token Extraction & Cost Ceilings
* **Equal Per-Agent Integer Quotas ($B$):** Every agent (all 4 senior specialists and 2 PhD scholars) is assigned the exact same integer call quota $B$ (`default B = 25`, presets `B = 5`, `B = 25`, `B = 100`, custom up to `B = 250`).
* **Hard Gateway Invariant:** Every LLM call passes through `BudgetGuard.consume(agent_id)` first. Once `calls_used[a] == B`, any further request raises `QuotaExhaustedError` and blocks network dispatch.
* **Closing Reserve Scheduling:** The final call (`closing_reserve = 1`) within each agent's quota $B$ is reserved exclusively for final voting and Phase 5 publication, ensuring exploratory loops never starve final synthesis.
* **Multi-Provider Token & USD Accounting:** Extracts `prompt_tokens` and `completion_tokens` from provider metadata, calculates estimated spend via configurable pricing tables (`VPI_MODEL_PRICING_JSON`), and enforces optional session-wide `max_usd_budget` ceilings.

---

### FR-5: UCT Monte Carlo Tree Search (MCTS) & Checkpoint Forking
* **Automated MCTS Exploration:** Evaluates derivation branches using the Upper Confidence bounds applied to Trees (UCT) formula:
  $$\mathrm{UCT}(v) = Q(v) + c \cdot P(v) \sqrt{\frac{\ln(N_{\text{parent}} + 1)}{N_v + 1}}$$
  Masks pruned `FAILED` branches and backpropagates multi-prover verification rewards $r \in [0, 1]$.
* **Interactive Checkpoint Forking (`POST /api/sessions/{id}/fork`):** Seminar Chairs can branch a new deliberation path from any historical `MCTSNodeCheckpoint` in the derivation tree without corrupting existing session branches.

---

### FR-6: Heterogeneous LLM Providers & Model Decorrelation
* **Pluggable Provider Backends:** Supports **Google Gemini**, **Anthropic Claude** (with extended thinking/reasoning budgets), **OpenAI GPT & o-series** (`o1`, `o3`, `o4` reasoning effort), **DeepSeek** (`deepseek-reasoner` `<think>` stripping), **Local Ollama**, and an offline **Benchmark Simulation Engine**.
* **Model Decorrelation Ensembles:** Supports per-agent model routing (`agent_llm_overrides`) and curated presets (`frontier_decorrelated`, `local_ollama_ensemble`) to isolate **Dr. Pauli** (`referee`) on a reasoning family disjoint from proposing agents, eliminating correlated pretraining blind spots.
* **Decorrelation Metrics:** Calculates `unique_families_count`, `pairwise_diversity_index` $\in [0, 1]$, and `referee_decorrelated` flag for inclusion in session metadata and final reports.

---

### FR-7: Dual-Format Final Publication (ASD-STE100 + Technical Physics Paper)
Phase 5 compiles a unified final deliverable (`DualFormatReport`) with two mandatory sections in fixed order:

1. **Part I — Plain Simplified Technical English Report (ASD-STE100 Style):**
   * Short, direct active-voice sentences (target $\le 20$ words for procedural statements, max $25$ words for descriptive statements; one thought per sentence).
   * Controlled non-metaphorical technical vocabulary structured into four explicit subsections: (1) *The Physics Problem*, (2) *Competing Ideas Tested*, (3) *Why the Winning Solution Passed Verification*, and (4) *How Scientists Can Test It*.
2. **Part II — Full Technical Physics Paper (LaTeX / KaTeX):**
   * Rigorous theoretical manuscript complete with abstract, symmetry analysis, regime of validity, `arXiv` literature context, step-by-step mathematical derivations, multi-prover verification appendices (exact scripts and outputs), and falsifiable predictions.
   * Includes formal verification caveats whenever fallback derivations or partial prover passes are involved.

---

### FR-8: Interactive 2D Spatial World & Resilient Streaming
* **5-Room 2D Spatial Floorplan (SVG):** Visualizes *arXiv Library*, *Chalkboard Hall*, *Compute Lab*, *Seminar Podium*, and *Scholars' Commons*, with animated avatars displaying speech bubbles and real-time `used / B` budget meters.
* **Chalkboard & Derivation Inspector:** Displays rendered KaTeX equations, numbered derivation step cards, step-pinned critiques, and interactive MCTS tree graphs.
* **Resilient SSE Streaming (`GET /api/sessions/{id}/events`):** Emits event frames with `id: <seq>`. Automatically honors `Last-Event-ID` on reconnection to replay missed events, deduplicates on the client by `seq`, and drops slow consumers when subscriber queues saturate.

---

### FR-9: Database-Backed Researcher Roster & Dynamic Team Management
* **Database-Backed Truth:** All researcher profiles are persisted in the `vpi_researchers` table (`migrations/005_researcher_roster.sql`), seeded with the canonical 6 default researchers.
* **Dynamic Team Management API:** Exposes endpoints to query active researchers (`GET /api/researchers`), add custom researchers with designated rooms and specialties (`POST /api/researchers`), soft-deactivate researchers (`DELETE /api/researchers/{id}`), and restore the default team (`POST /api/researchers/restore-defaults`).
* **Soft Deletion Invariant:** Researcher deletion sets `is_active = 0` without hard deletions, preserving historical integrity for past session replays and budget ledgers.
* **Dynamic Orchestrator Scheduling:** Deliberation sessions load the active database roster dynamically, automatically budgeting and dispatching custom researchers across brainstorming, verification, debate, voting, and MCTS derivation rollouts.

---

### FR-10: Projects
* **Database-Backed Projects:** A project (title, core question, boundary conditions, symmetries, known constraints) is persisted in `vpi_projects` (`migrations/007_projects.sql`). The two benchmark scenarios are seeded as default projects.
* **Project API:** `GET /api/projects` lists projects and `POST /api/projects` creates one (title up to 200 characters, core question up to 1,500, each other field up to 750). `GET /api/sessions?project_id=` filters sessions, and `POST /api/sessions` accepts an optional `project_id` (`404` if unknown).
* **Project-Scoped Sessions:** Every session records its `project_id`. Sessions created before this feature are back-filled to a matching seeded project or to an `Unassigned Sessions` project.
* **Project-Dependent UI:** The header subtitle shows the active project's title, and a top-right **Projects** button opens a modal to switch or create projects. All views except *Research Team & Models* are project-dependent. The Launch Console project list is filled from the database.
* **No Edit or Delete:** Projects can be listed, created, and switched only.

---

## 4. Non-Functional, Security & Operational Requirements

* **Workspace & Module Isolation:** All application code, assets, and tests reside strictly inside `virtual_physics_institute/`.
* **Hard Quota Invariant:** For every session with budget $B$ and every agent $a \in \mathcal{A}$, the invariant $0 \le \text{calls}(a) \le B$ MUST hold deterministically under all execution modes.
* **Dual Persistence Engine:** Supports **SQLite with WAL mode** and **PostgreSQL with `psycopg_pool.ConnectionPool`** (`VPI_DB_POOL_MIN=2`, `VPI_DB_POOL_MAX=10`), with ordered, idempotent SQL schema migrations (`migrations/001`–`007`, including `vpi_researchers` and `vpi_projects`) and automatic session TTL retention cleanup (`VPI_SESSION_RETENTION_DAYS`).
* **Multi-User Identity & RBAC:** Supports single-token (`VPI_API_TOKEN`) and multi-user (`VPI_API_TOKENS`) authentication mapping to `Principal(user_id, role)`. Enforces strict session ownership (`owner_id`) across all API routes.
* **Network & Proxy Safety:** Validates all external `base_url` endpoints against SSRF (disallowing private/loopback IPs except for local Ollama), emits `SecurityHeadersMiddleware` CSP (`script-src 'self'`), `nosniff`, and `Strict-Transport-Security` headers, and supports proxy-safe IP resolution (`VPI_TRUST_PROXY_HEADERS`).
* **Observability & Health Checks:** Unauthenticated `/healthz` liveness probe, storage-aware `/readyz` probe, Prometheus `/metrics` endpoint (`VPI_ENABLE_METRICS=1`), and structured JSON correlation logging (`VPI_LOG_FORMAT=json`) propagating `request_id` (`X-Request-ID`) and `session_id`.
* **Horizontal Scaling Primitives:** Supports external worker execution (`backend/worker.py` :: `DeliberationWorker`), distributed session locks (`PostgresAdvisoryLock` / `RedisSessionLock`), and cross-replica SSE fanout (`backend/pubsub.py` :: `RedisPubSub` / `PostgresNotifyPubSub`).

---

## 5. Acceptance Criteria

1. **Spatial UI & Budget Transparency:** Launching the service presents the 5-room Virtual Physics Institute UI with active researchers displaying active coordinates and live `0 / B` budget meters.
2. **Cross-Stage PhD Scholar Activity:** PhD Scholars dynamically roam between rooms and interject fresh ansätze, repair patches, and debate reframings across multiple stages.
3. **Deterministic Budget Enforcement:** Attempting a $(B+1)$-th call for any agent raises `QuotaExhaustedError` and is rejected at the gateway; at session completion, every agent satisfies $\text{calls\_used} \le B$, and optional `max_usd_budget` spend limits are strictly respected.
4. **Tri-Prover Execution & Sandbox Integrity:** At least one verification script executes live in Phase 2; algebraic flaws or dimensional errors are flagged by `SymPy`, `Cadabra2`, or `Lean 4` / `PhysLean`, and the Referee Gate penalizes unverified proposals.
5. **UCT MCTS & Checkpoint Forking:** Automated MCTS rollouts select and score branches via UCT and multi-prover rewards, and manual branch forking creates independent derivation lines from historical checkpoints.
6. **Dual-Format Publication Quality:** Phase 5 produces a verified `DualFormatReport` containing **Part I** in plain **ASD-STE100 Simplified Technical English** followed by **Part II**, the **Full Technical Physics Paper** with rendered KaTeX equations, complete derivations, and prover appendices.
7. **Production Observability & Resilience:** Server starts cleanly under Docker Compose, passes `/healthz` and `/readyz` checks, logs structured JSON with `request_id` correlation, and recovers in-flight session streams via SSE `Last-Event-ID` replay.
8. **Dynamic Roster Management & Soft Deletion:** Researchers can be added, deactivated (soft-deleted with `is_active = 0`), and restored via UI and API without breaking historical sessions.
9. **Project Scoping:** The header shows the active project's title. Switching projects clears every view except *Research Team & Models* and shows only that project's sessions. Sessions created before projects existed remain reachable.
