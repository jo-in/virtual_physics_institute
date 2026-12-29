# Architecture & Design Choices — Virtual Physics Institute

This document outlines the system architecture, key design decisions, and trade-offs behind the **Virtual Physics Institute** (`virtual_physics_institute/`): a tool-grounded, multi-agent virtual world built for deliberating advanced theoretical and observational physics problems (Quantum Chromodynamics, General Relativity, Quantum Gravity, Cosmology / QCD Vacuum Dark Energy, and Particle Phenomenology).

---

## 1. Design Philosophy: Why Standard Multi-Agent Chat Fails in Hard Physics

Putting multiple LLM agents in an unstructured group chat produces three predictable failure modes on frontier science problems:

1. **Anchoring & Groupthink:** Once the first agent proposes an ansatz, subsequent agents copy its framing rather than exploring orthogonal mathematical formulations.
2. **Rhetorical Eloquence over Mathematical Truth:** Agents frequently vote for fluent prose while overlooking broken gauge symmetries, missing factors, or dimensional inconsistencies.
3. **Context Window Degradation at Scale:** Scaling a session to `150–1,200+` LLM calls by appending raw chat transcripts fills context windows with abandoned algebra, causing reasoning quality to degrade after ~20 turns.

To overcome these failure modes, the architecture separates **the deliberation engine** (a tool-gated evolutionary state machine) from **the spatial world layer** (a 5-zone institute driven by real-time Server-Sent Events).

---

## 2. System Topology

```mermaid
flowchart TB
    subgraph Client["Browser Client (Zero-Build ES Modules + SVG + KaTeX)"]
        UI_Map["5-Zone Spatial Floorplan (Animated SVG Avatars)"]
        UI_Board["Chalkboard Derivation Graph (KaTeX Equations & Step Critiques)"]
        UI_Pub["Dual-Format Publication Reader (ASD-STE100 + Technical Math Paper)"]
        UI_Lab["Compute Lab Console, Rubric Matrix & Budget Meters"]
        UI_Chair["Seminar Chair Controls (Quotas, Stepping, Directives)"]
    end

    subgraph Ingress["Ingress / Reverse Proxy (nginx.conf)"]
        Nginx["NGINX Proxy (Unbuffered SSE, HTTP/1.1 Upstream Keepalive, Header Forwarding)"]
    end

    subgraph Server["FastAPI Backend (packages/agentic-science-core + packages/vpi-physics; thin backend/ shims)"]
        API["REST + SSE Endpoints + /api/domain/manifest (app.py)"]
        Orch["Multi-Generation & Pluggable Search Orchestrator: MCTS / Beam Search / Sequential Halving (orchestrator/ + mcts.py)"]
        Store["Persistent Event, Safety Audit & Checkpoint Store: SQLite WAL / PostgreSQL Pool (persistence.py)"]
        Compressor["Bounded Blackboard Compressor (schemas.py)"]
        Budget["Hard Equal Quota & Cost Enforcer (budget.py :: BudgetGuard)"]
        LLM["Pooled & Retried LLM Gateway (llm_provider.py)"]
        Sandbox["Multi-Prover Verifier: SymPy + Cadabra2 + Lean 4 (vpi_physics/verifiers + agentic_science_sandbox)"]
        Arxiv["arXiv Atom API Client (vpi_physics/arxiv_client.py)"]
        SecObs["OIDC / Sessions / RBAC, SafetyPolicyGate, Rate Limit, Run Limits, Logs & Prometheus Metrics"]
        Scale["Job Queue, Session Locks & Event Pub/Sub (worker.py, pubsub.py)"]
    end

    subgraph External["External / Isolated Execution"]
        Providers["Heterogeneous LLMs: Gemini / Claude / OpenAI & o-series / DeepSeek-R1 / Ollama / Benchmark"]
        Redis["Optional Redis (jobs, locks, pub/sub, shared rate limits) + external worker processes"]
        Subproc["vpi-sandbox / asc-sandbox Service (packages/agentic-science-sandbox + docker/Dockerfile.sandbox) or Local Isolated Subprocess"]
        ArxivAPI["export.arxiv.org"]
    end

    UI_Chair -->|"POST /api/sessions, /advance, /cancel, /directive"| Nginx
    Nginx -->|"Proxy with X-Forwarded-*, Host"| API
    API -->|"GET /api/sessions/{id}/events (SSE + Last-Event-ID)"| Nginx
    Nginx -->|"Unbuffered SSE Stream (X-Accel-Buffering: no)"| UI_Map
    Nginx -->|"SSE Events"| UI_Board
    Nginx -->|"SSE Events"| UI_Pub
    Nginx -->|"SSE Events"| UI_Lab

    API --> SecObs
    API --> Scale
    Scale -.->|"only with VPI_REDIS_URL"| Redis
    Redis -.->|"VPI_WORKER_MODE=external"| Orch
    API --> Orch
    Orch --> Store
    Orch --> Compressor
    Orch --> Budget
    Budget -->|"Blocks if calls_used == B or USD cap reached"| LLM
    LLM --> Providers
    Orch --> Sandbox
    Sandbox --> Subproc
    Orch --> Arxiv
    Arxiv --> ArxivAPI
```

---

## 3. Core Architectural Choices (ADRs)

### ADR-01: Evolutionary State Machine Instead of Free-Form Group Chat
* **Choice:** Enforce an explicit 6-phase state machine (optional `Phase 0: Spec Formalization` $\to$ `Phase 1: Grounding & Isolated Brainstorm` $\to$ `Phase 2: Formalize & Multi-Prover Self-Repair` $\to$ `Phase 3: Adversarial Debate` $\to$ `Phase 4: Referee Gate & Rubric Vote` $\to$ `Next Generation Evolution OR Phase 5: Dual-Format Publication`).
* **Rationale:**
  * **Optional first-class Phase 0 (`spec_formalization`):** When `enable_phase0_spec=True` (or a pre-built `constraint_spec` is provided), `advance_one_phase()` runs `SPEC_FORMALIZATION` as its own state before Phase 1 so manual stepping pauses cleanly for Chair inspection of the frozen `PhysicsConstraintSpec`. When disabled, `IDLE` transitions straight to `GROUNDING_BRAINSTORM` and the 6-node UI stepper marks node `0` as skipped.
  * **Phase 1 runs concurrently in isolation (`asyncio.gather`):** Proposing agents cannot see each other's drafts during initial brainstorming, eliminating early anchoring and forcing genuine diversity of ansätze.
  * **Multi-generation outer loop ($g = 1 \dots G$):** Frontier derivations rarely converge in one pass. After Phase 4 prunes invalid branches, surviving frameworks mutate and merge open critiques into Generation $g+1$ until mathematical and rubric convergence criteria pass (or closing budget reserves trigger final publication).

```mermaid
stateDiagram-v2
    [*] --> SpecFormalization : enable_phase0_spec=True
    [*] --> GroundingAndBrainstorm : Phase 0 skipped
    SpecFormalization --> GroundingAndBrainstorm : Frozen PhysicsConstraintSpec
    GroundingAndBrainstorm --> FormalizeAndVerify : Parallel Isolated Ansätze + Wildcards
    FormalizeAndVerify --> FormalizeAndVerify : Inner SymPy Self-Repair Loop
    FormalizeAndVerify --> AdversarialDebate : Verified / Patched Scripts
    AdversarialDebate --> RefereeGateAndVote : Step-Pinned Critiques & Rebuttals
    RefereeGateAndVote --> GroundingAndBrainstorm : Gen g+1 Evolution (Prune & Mutate)
    RefereeGateAndVote --> SynthesizeAndPublish : Converged OR Closing Reserve Reached
    SynthesizeAndPublish --> [*] : Part I (ASD-STE100) + Part II (Technical Paper)
```

---

### ADR-02: Methodological Specialists + Cross-Stage Roaming PhD Scholars
* **Choice:** Model the 6-agent roster as **4 senior methodological specialists** (`Theory Chair` Formal Theorist, `Compute Lead` Computational/Lattice Specialist, `Observational Lead` Phenomenologist, `Chief Referee` Adversarial Referee) paired with **2 roaming PhD Scholars** (`Geometry Fellow` and `Emergence Fellow`) based in **Scholars' Commons**.
* **Rationale:**
  * Generic personality prompts (*"Creative optimist"*) produce shallow physics. Splitting roles by epistemic lens (symmetries/limits vs. symbolic execution vs. empirical `arXiv`/PDG bounds vs. adversarial no-go hunting) forces orthogonal failure checks.
  * Senior specialists follow structured phase responsibilities, whereas the **2 PhD Scholars operate via cross-stage interjection hooks**: they can spend their call budget in *any* stage—injecting an unorthodox wildcard ansatz in Phase 1, rescuing an intriguing but algebraically broken `SymPy` script in Phase 2, proposing lateral dualities during Phase 3 deadlocks, voting in Phase 4, or co-authoring synthesis upgrades in Generation 2+.

---

### ADR-03: Gateway-Enforced Per-Agent LLM Quotas (`BudgetGuard`) & Budget Policies
* **Choice:** Enforce strict integer call quotas per agent (`default B = 25` / `150` total calls, configurable from `B = 4` up to `B = 250` / `1,500` calls) in `BudgetGuard` (`backend/budget.py`) with `closing_reserve = 1`, supporting two policies via `compute_budget_allocation()`: `equal` (default: identical quota $B$ for all agents) and `compute_heavy` (80/20 allocation concentrating calls on mathematical derivation, compute, and referee roles). Every session also carries a USD ceiling: the client's `max_usd_budget` is clamped by `effective_usd_budget()` (`backend/run_limits.py`) to `VPI_MAX_USD_BUDGET` (default `100`), and `VPI_DEFAULT_MAX_USD_BUDGET` (default `10`) applies when the client sends none.
* **Rationale:**
  * **Hard Invariant over Prompt Instructions:** Telling an LLM *"don't talk too much"* does not enforce a budget. Routing every `BudgetedLLMClient` call through `BudgetGuard.consume()` guarantees $0 \le \text{calls}(a) \le B$ at all times and raises `QuotaExhaustedError` before any network call can exceed $B$. Multi-provider token usage extraction (`extract_token_usage`) also tracks `prompt_tokens`, `completion_tokens`, and `estimated_cost_usd`, enforcing an optional session-wide `max_usd_budget` ceiling alongside per-agent call quotas.
  * **Equal Voice Across Hierarchy:** Giving PhD Scholars the exact same call budget $B$ as senior specialists prevents senior roles from monopolizing compute while forcing scholars to ration where across generations their interjections add peak value.
  * **Closing Reserve Protection:** Protecting the final call (`closing_reserve = 1`) from exploratory loops ensures agents never burn 100% of their budget in Generation 2 debate and starve Phase 5 publication.

---

### ADR-04: AST-Validated Multi-Prover Sandbox & Dedicated Container Service (`vpi-sandbox`)
* **Choice:** Require every proposal to carry executable verification scripts (SymPy, Cadabra2, or Lean 4), validate code ASTs against strict whitelists, and execute verification in a dedicated `vpi-sandbox` container service (`sandbox_service/`, `docker/Dockerfile.sandbox`) in production (`VPI_VERIFIER_MODE=remote`) over an internal network with zero egress (`internal: true`).
* **Rationale:**
  * **Truth Grounding & Anti-Gaming Hardening:** Symbolic and numerical checks (`SymPy`, `SciPy`, `mpmath`), interactive Compute Lab REPL turns (`scratchpad.py`), frozen Phase 0 `PhysicsConstraintSpec` checks (`spec_pass_rate`), tensor canonicalization (`Cadabra2`), and formal theorem verification (`Lean 4` / `PhysLean`) deterministically validate derivations. The AST pre-filter (`sandbox.py`) blocks file-I/O submodules (`scipy.io`, `scipy.datasets`, `numpy.f2py`, `numpy.ctypeslib`, `numpy.testing`) and rejects unreachable assertions (dead `if False:`/`while False:` branches and uncalled `def` bodies) and algebraic tautologies (`x - x == 0`, `simplify(x - x) == 0`, `x / x == 1`, `Eq(x, x)`, `... or True`). A static formula-coupling analyzer (`coupling.py`) classifies every passing artifact honestly by `trust_level` (`UNVERIFIED`, `SELF_VERIFIED_WEAK`, `SELF_VERIFIED`, `ADVERSARIALLY_VERIFIED`, `TRIANGULATED_VERIFIED`, `SPEC_VERIFIED`). Only proposals that pass a user-written or user-approved Phase 0 `PhysicsConstraintSpec` (`approved_by_user=True`, or via `POST /api/sessions/{session_id}/constraint-spec/approve`) earn `SPEC_VERIFIED` (`display_status="Spec Verified"`); self-authored passing checks display as `Script Passed` (`VerificationArtifact.display_status`) while preserving `"VERIFIED"` in the internal DB/wire enum for backwards compatibility. In Phase 2, the Adversarial Referee inspects both `core_ansatz_latex` and `sympy_code` to downgrade suspicious self-checks (`WARNING`) or run independent sandboxed adversarial SymPy checks that mechanically falsify (`FAILED`) or corroborate (`ADVERSARIALLY_VERIFIED`) surviving proposals before optional Cross-Method Triangulation promotes multi-track consensus to `TRIANGULATED_VERIFIED` (without downgrading `SPEC_VERIFIED`).
  * **Remote Microservice Isolation:** Untrusted LLM-generated code runs strictly in `vpi-sandbox` (non-root `65532:65532`, `read_only: true`, `cap_drop: [ALL]`, `pids_limit: 128`, `prctl(PR_SET_DUMPABLE, 0)`), authenticated via `X-Sandbox-Token`. The sandbox container mounts no database, LLM, or OIDC secrets.
  * **Outage Resilience & Circuit Breaker:** Outages result in `UNAVAILABLE` status, bypassing LLM repair loops and scoring neutral rewards in MCTS. Consecutive outages trip the circuit breaker (`VPI_SANDBOX_BREAKER_THRESHOLD`, default `3`) with phase and generation rollback.
  * **Inner Repair Loop:** Real physics derivations often fail first-pass verification due to minor index or normalization bugs; inner repair loops rescue viable theories while leaving broken physics marked `FAILED`.

---

### ADR-05: Structured "Derivation Graph" Blackboard & Bounded Context Compression
* **Choice:** Store proposals as structured Pydantic nodes (`assumptions`, `core_ansatz_latex`, numbered `DerivationStep` items, `limiting_cases`, `falsifiable_prediction`, `VerificationArtifact`) and feed agents bounded `compress_blackboard()` snapshots (`backend/schemas.py`, enforcing `BLACKBOARD_MAX_PROPOSALS = 5`, `BLACKBOARD_MAX_STEPS = 6`, and `BLACKBOARD_CHAR_BUDGET = 9000`).
* **Rationale:**
  * **Pinpoint Critiques:** Numbered derivation steps force critiques to target exact mathematical transitions (e.g., `Proposal P1 → Step 2`) rather than arguing in vague paragraphs.
  * **Hard Context Bounds at Scale:** `compress_blackboard()` caps surviving/latest proposals and derivation steps per proposal, trims critique/audit digests, and drops low-priority keys if serialized JSON exceeds `BLACKBOARD_CHAR_BUDGET` (9,000 chars), preventing prompt bloat as `MCTS` trees and generations grow while keeping the full event log intact in the store.

---

### ADR-06: Pre-Vote Referee Gate + Anti-Self Multi-Axis Rubric Tally
* **Choice:** Combine a deterministic pre-vote **Referee Gate** (penalizing and pruning `SymPy == FAILED` proposals) with a 4-axis JSON rubric tallied deterministically in Python with self-voting prohibited (`voter_id != proposal.author_id`).
* **Rationale:**
  * In theoretical physics, majority consensus cannot override a violated conservation law or broken symmetry. The Referee Gate prevents an eloquent but mathematically invalid ansatz from winning on rhetoric.
  * Computing averages and penalties in Python (rather than asking a moderator LLM to pick a winner) makes winner selection auditable, reproducible, and immune to self-promotion bias.

---

### ADR-07: Dual-Format Final Deliverable (ASD-STE100 + Full Technical Paper)
* **Choice:** Compile Phase 5 output into a single downloadable Markdown artifact (`DualFormatReport`) with two mandatory sections in fixed order:
  1. **Part I — Plain Simplified Technical English Report (ASD-STE100):** Short active-voice sentences ($\le 20\text{–}25$ words), one thought per sentence, controlled everyday technical vocabulary, explaining the problem, competing tests, verification outcome, and experimental testability.
  2. **Part II — Full Technical Physics Paper:** Rigorous theoretical manuscript with complete LaTeX derivations, `arXiv` references, validity caveats, and an executable `SymPy` verification appendix.
* **Rationale:** Frontier theoretical output is useless to broader engineering/leadership stakeholders if locked solely in tensor notation, and useless to physicists if stripped of derivations. Generating both from the same verified blackboard state guarantees consistency between the plain-language summary and the formal mathematics.

---

### ADR-08: FastAPI + SSE (`Last-Event-ID`) + Zero-Build ES Modules / SVG / KaTeX Stack
* **Choice:** Serve zero-build native ES modules (`static/index.html`, `static/styles.css`, `static/theme-init.js`, `static/js/*.js`) and vendored KaTeX (`static/vendor/katex/`) with strict `script-src 'self'` CSP headers, using **Server-Sent Events (SSE)** with `Last-Event-ID` replay for real-time world streaming, **SVG + CSS transforms** for the 5-room spatial map, and an **unbuffered NGINX reverse proxy layer** (`nginx.conf`) for production ingress.
* **Rationale:**
  * **SSE with Replay & Deduplication:** World state streaming is predominantly server-to-client, while client actions (`create session`, `advance phase`, `cancel`, `inject Chair directive`) are discrete transactional REST calls. Every SSE frame carries `id: <seq>` so reconnecting browsers send `Last-Event-ID`, `stream_session_events` replays only `seq > last_id`, `static/js/sse.js` deduplicates by `seq` and closes cleanly on terminal events (`session_completed`, `session_failed`, `session_cancelled`), and slow consumers are dropped once bounded per-subscriber queues (`maxsize=256`) saturate. At most `VPI_MAX_SSE_PER_SESSION` (default `20`) streams per session are accepted; more are answered with `429`. When an event pub/sub is configured (ADR-15), history is replayed from the persistent store and live events arrive through the bus, so the stream can be served by a replica that does not run the session.
  * **Production Reverse Proxy & SSE Buffer Bypassing:** When deployed behind NGINX in `docker/docker-compose.yml`, proxy buffering is disabled (`proxy_buffering off;`, `proxy_cache off;`, `X-Accel-Buffering: no`), upstream keepalive is maintained with HTTP/1.1 (`proxy_http_version 1.1; proxy_set_header Connection "";`), and proxy timeouts (`proxy_read_timeout 3600s;`) prevent premature termination of hours-long deliberation streams, while forwarding `X-Forwarded-*` headers to allow FastAPI's `SecurityHeadersMiddleware` and rate limiters to resolve client IPs accurately.
  * **5-Room Spatial Institute over Pixel-Sprite Game Engine:** Heavy 2D/3D game engines obscure dense LaTeX derivations. A crisp 5-room observatory floorplan (*arXiv Library*, *Chalkboard Hall*, *Scholars' Commons*, *Compute Lab*, *Seminar Podium*) gives immediate spatial intuition of *who is doing what where* while keeping HTML-escaped KaTeX equations and prover logs front and center.
  * **Pluggable Zero-Key Portability:** Supporting live `Gemini`, `Anthropic`, `OpenAI`, `DeepSeek`, and local `Ollama` alongside a built-in `Benchmark` engine (which still executes live `SymPy` subprocesses) ensures deterministic CI testing and instant evaluation without mandatory external credentials.

---

### ADR-09: Tri-Prover Verification Suite (`SymPy` + `Cadabra2` + `Lean 4 / PhysLean`)
* **Choice:** Structure `backend/provers/` (re-exported via compatibility facade `backend/verifier.py`) to execute a three-pillar verification pipeline (`run_verification_suite`, `run_verification_suite_async`) across every proposal and final publication appendix, pairing **native binary auto-detection** with **zero-dependency verified kernel bridges**:
  1. **`SymPy` Symbolic & Dimensional Sandbox (`sympy_prover.py`):** Natural-unit ($\hbar = c = 1$) dimensional homogeneity, $1/N_c$ asymptotic series, differential extremization, and zeta-regularized constants, requiring at least one non-trivial `assert`.
  2. **`Cadabra2` Field-Theory & GR Tensor Verifier (`cadabra_prover.py`):** Executes native `cadabra2python` / `cadabra2` when present (in contained scratch/rlimit or container mode), or compiles `.cdb` tensor declarations (`::Indices`, `::RiemannTensor`, `::AntiSymmetric`, `::Symmetric`, `canonicalise`, `young_project_tensor`, `bianchi_ym_cyclic_check`, `fierz_chiral_check`, `fierz_lr_check`, `assert_zero`) into an AST-whitelisted `sympy.tensor.tensor` Butler–Portugal canonicalizer (`canon_bp`), Riemann cyclic Young projector (`riemann_cyclic`), non-commutative Yang–Mills Jacobi commutator check, and 256-component 4D Dirac spinor Fierz identity checker (`mgamma`).
  3. **`Lean 4 / PhysLean` Verifier (`lean4_prover.py`):** Enforces a strict **Soundness & Anti-Metaprogramming Gate** (blocking `sorry`, `admit`, `axiom`, `unsafe`, `native_decide`, `elab`, `run_cmd`, `#eval`, `IO.*`, and non-`PhysLean`/`Mathlib` imports), runs native `lake env lean` (against `PHYSLEAN_PROJECT_DIR`) or `lean` when installed (`~/.elan/bin`), and otherwise falls back to an isolated **SymPy Equational & `calc`-Chain Kernel** that translates typed theorem binders, positivity hypotheses, and `calc` steps into symbolic algebraic checks (**explicitly labeled in outputs as a SymPy symbolic identity check, NOT a formal Lean kernel proof**).
* **Rationale:**
  * Different branches of theoretical physics fail in different ways: phenomenology fails on dimensions/limits (`SymPy`), gauge/gravity derivations fail on index symmetries, Bianchi identities, and spinor Fierz signs (`Cadabra2`), and theorem claims fail on hidden `sorry` assumptions or broken equational steps (`Lean 4 / PhysLean`).
  * **Conjunction Semantics & Bounded Concurrency:** `VerificationArtifact.status` resolves to `VERIFIED` **if and only if** every attached prover passes; failure in *any* single prover marks the proposal `FAILED`, and `run_verification_suite_async()` bounds simultaneous OS/container executions via `VPI_MAX_CONCURRENT_VERIFICATIONS`.

---

### ADR-10: Heterogeneous Multi-Model Decorrelation, Native Structured Outputs & Fail-Closed Live Routing
* **Choice:** Support per-agent `LLMConfig` routing (`agent_llm_overrides`) and curated cross-lab ensembles (`frontier_decorrelated`, `reasoning_tiered`, and `local_ollama_ensemble`) inside `BudgetedLLMClient` (`backend/llm_provider.py`), spanning seven provider backends: **Google Gemini**, **Anthropic Claude** (default `claude-sonnet-5-6`; per-model routing uses adaptive thinking `output_config.effort` without `temperature`/`top_p`/`top_k` on Claude 5+ and Opus/Sonnet 4.7+, with `VPI_ANTHROPIC_MAX_TOKENS=16384`, while preserving legacy 3.7/4.0–4.6 parameters), **OpenAI GPT & o-series** (`o1`/`o3`/`o4` reasoning-effort aware), **DeepSeek** (`deepseek-reasoner` `<think>`-strip aware), **Local Ollama** (`Qwen`, `DeepSeek-R1`, `Llama`, `Mistral`), **OpenAI-Compatible Proxies** (`openai_compatible`: OpenRouter, Groq, Together, Mistral, xAI, LiteLLM, vLLM), and **Benchmark**. All live JSON calls pass native `json_schema` structured outputs (`backend/payloads.py`), validate responses for LaTeX-induced ASCII control characters (`validate_no_control_chars`) with 1 format-repair retry, check provider stop/finish reasons for truncation, support pre-flight verification via `POST /api/llm/test`, and fail closed on repeated live provider failures (`VPI_LIVE_LLM_BREAKER_THRESHOLD=3`, `VPI_LIVE_LLM_FATAL_THRESHOLD=2`) rather than substituting canned demo payloads.
* **Rationale:**
  * **Eliminating Correlated Blind Spots:** Agents backed by a single base model tend to share identical pretraining misconceptions and validate each other's subtle errors during peer review.
  * **Adversarial Referee Independence (`referee_decorrelated`):** By isolating **Chief Referee** (`referee`) on a reasoning family disjoint from every proposing agent (`theorist`, `computational`, `phenomenologist`, `scholar_1`), adversarial red-teaming probes genuinely orthogonal failure modes.
  * **Quantified Diversity & Hard Quota Preservation:** `compute_decorrelation_summary()` calculates `unique_families_count`, `pairwise_diversity_index` $\in [0, 1]$, and `referee_decorrelated` (recorded in session snapshots and the final publication header), while **every per-agent dispatch still traverses the single shared `BudgetGuard.consume()` gate first**, preserving $0 \le \text{calls}(a) \le B$ identically across heterogeneous APIs and redacting `api_key` values from all snapshots/events.

---

### ADR-11: Persistent Event Store (SQLite WAL / PostgreSQL Pool) & Pluggable Search Strategies (UCT MCTS, Beam Search, Sequential Halving)
* **Choice:** Persist every session record, `WorldEvent` stream (`vpi_world_events`), `BudgetRecord` ledger (`vpi_budget_ledger`), `MCTSNodeCheckpoint` tree (`vpi_mcts_checkpoints`), dynamic researcher roster (`vpi_researchers`), projects (`vpi_projects`), pinned project references & extracted arXiv LaTeX payloads (`vpi_project_references`, `vpi_reference_extractions`), verified lemma DAGs (`vpi_lemma_graphs`, `vpi_lemma_nodes`), safety audit trail (`vpi_safety_audit`), and login sessions (`vpi_auth_sessions`, `vpi_oidc_login_state`) via a dual-driver `PersistenceStore` (`packages/agentic-science-core/src/agentic_science_core/persistence.py`) with configurable `table_prefix`, versioned SQL migrations (`migrations/001`–`017`, including `016_mcts_intrinsic_value.sql` and `017_domain_id_and_safety_audit.sql`, bundled in `agentic_science_core/migrations/` and recorded in `<prefix>schema_migrations`), off-hot-path batched async flushing (`asyncio.to_thread`), SQLite connection reuse / `psycopg_pool.ConnectionPool`, and optional retention pruning (`VPI_SESSION_RETENTION_DAYS`), paired with pluggable search strategies over the shared checkpoint tree (`mcts.py`, `orchestrator/mcts_runner.py`, `orchestrator/search_runners.py`):
  * **`mcts` (UCT Monte Carlo Tree Search, default):** Automated UCT rollouts and manual branch forking.
  * **`beam_search` (Verifier-Guided Beam Search):** Maintains the top-`beam_width` (`1..6`, default `2`) verified contenders per depth, expands sibling refinements, prunes lower-ranked branches (`beam_search_step`, `beam_pruned`), and updates checkpoints.
  * **`sequential_halving` (Successive Elimination):** Runs escalating-fidelity refinement rounds (`sympy_dimensional_stress` $\to$ `deep_tri_prover_refinement`), halving surviving contenders (`len(slots) // 2`) each round and pruning eliminated branches (`halving_round_completed`).
  * **`standard` (Linear Multi-Gen):** Sequential generation-by-generation refinement (`run_next_generation_evolution`).
* **Rationale:**
  * **Crash & Restart Resilience with Non-Blocking I/O:** Long `B = 100–250` sessions (`600–1,500` total LLM calls) flush event, ledger, and dirty checkpoint node batches at phase/rollout boundaries on worker threads rather than rewriting full JSON blobs per event. `DeliberationSession.restore_from_store()` rehydrates the timeline, checkpoints, search settings (`beam_width`, `search_batch_completed`), and exact `BudgetGuard` ledger across restarts without resetting quotas (and returns HTTP `409` on `/resume` if client-supplied live keys cannot be rehydrated).
  * **Unified Checkpointing & Budget Enforcement:** All four search strategies share `MCTSDerivationTree` checkpoints, tri-prover verification, and `BudgetGuard.consume()`, so switching strategies never bypasses per-agent quotas or USD ceilings, and any surviving checkpoint supports **manual Seminar Chair branch forking** (`POST /api/sessions/{id}/fork`).

---

### ADR-12: Database-Backed Researcher Roster with Soft Deletion & Default Restoration
* **Choice:** Store researcher profiles in the database (`<prefix>researchers` table), with schema created by migrations `005_researcher_roster.sql` and `006_researcher_roles.sql` and the canonical 6 default physics researchers seeded idempotently by `PhysicsDomainPlugin.seed_defaults()` (`packages/vpi-physics/src/vpi_physics/seeds.py`), with a per-researcher `role` (`proposer`, `formal_theorist`, `computational`, `phenomenologist`, `referee`, `scholar`, `repair_scholar`). Support runtime additions (`POST /api/researchers`), soft deletions via `is_active = 0` (`DELETE /api/researchers/{id}`), and one-click default team restoration (`POST /api/researchers/restore-defaults`), all admin-only, while enforcing that researchers are never hard deleted from historical records.
* **Rationale:**
  * **Dynamic Research Extensibility:** Physicists can introduce custom research specialists (e.g., relativistic Dirac spinors or lattice specialists) into the institute at runtime with dedicated rooms, specialties, and model overrides without editing source files.
  * **Any Team Can Run:** The orchestrator addresses agents by role, not by fixed id. `backend/orchestrator/roles.py` resolves the best-suited active researcher for each phase duty, falling back along an ordered role chain (`ROLE_FALLBACKS`), and `missing_required_roles()` requires at least 2 active researchers and at least one non-referee author. Deactivating a researcher that would break this returns `400`.
  * **Historical Integrity via Soft Deletes:** Deactivating a researcher marks `is_active = 0` but retains their profile in the database. Historical session replays, budget ledgers, and author citations remain fully resolvable across server restarts.
  * **Fail-Safe Default Restoration:** Flagging canonical members with `is_default = 1` allows users to reset the roster to the baseline 6-agent team without losing custom agent records.

---

### ADR-13: Projects as the Top-Level Context
* **Choice:** Store projects in `<prefix>projects` (schema via `007_projects.sql`, `010_project_search_mode.sql`, `015_tier2_live_projects.sql`, and `domain_id` in `017_domain_id_and_safety_audit.sql`) and link each session through `<prefix>sessions.project_id`. Expose `GET/POST /api/projects`, admin-only `PATCH /api/projects/{project_id}` (to update a project's default `search_mode`), and admin-only `DELETE /api/projects/{project_id}?cascade=true|false` (protecting seeded `is_default=1` projects, blocking `409` while any session in the project is actively running, and either cascading deletion to all dependent sessions/events/budgets/MCTS/lemma-graph/references/extractions or preserving them under `legacy`), an optional `project_id` filter on `GET /api/sessions`, and an optional `project_id` on `POST /api/sessions` (unknown ids return `404`; `requires_live_llm=1` projects reject purely `benchmark` sessions with `400`). Three benchmark scenarios are seeded as protected default projects (`qcd_k_string`, `black_hole_page_curve`, and `qcd_vacuum_dark_energy`) whose ids equal the preset scenario keys, and two deletable (`is_default=0`, `requires_live_llm=1`) Tier 2 exact-solution starter benchmarks (`qcd_beta_2loop_caswell` and `holographic_rt_interval_cft2`, problem + qualitative constraints only, no bundled solutions) are seeded idempotently by `PhysicsDomainPlugin.seed_defaults()` (`packages/vpi-physics/src/vpi_physics/seeds.py`). Existing sessions are back-filled to the matching seeded project, or to an `Unassigned Sessions` (`legacy`) project that exists only when needed.
* **Rationale:**
  * **One Problem, Many Runs:** A project holds the problem definition (core question, boundary conditions, symmetries, known constraints) and a default search strategy (`mcts`, `beam_search`, `sequential_halving`, or `standard`). Sessions are runs of that project; switching projects in the UI syncs the Launch Console's default search mode while still allowing per-run overrides.
  * **Project-Scoped UI, Global Team:** All views except *Research Team & Models* reset on a project switch and then load the newest session of the target project read-only. The roster stays global. The active project is kept in `localStorage` (`vpi-active-project`), so the server stays stateless.
  * **Safe Live Runs:** All live-provider sessions—including runs on seeded projects such as `qcd_k_string`—take the problem-agnostic path and never replay canned preset blueprints; demo blueprints are strictly limited to `benchmark` mode.

### ADR-14: OIDC Login with Opaque Server-Side Sessions
* **Choice:** Browser users authenticate through OpenID Connect (authorization code + PKCE, `backend/oidc.py`). After the callback the server issues a random opaque session id in an HttpOnly cookie (`vpi_session`) and stores only its SHA-256 hash in `vpi_auth_sessions` (migration `008_auth_sessions.sql`, `backend/auth_sessions.py`). Static `VPI_API_TOKEN(S)` remain for service callers; the UI token form exchanges a token for the same kind of session. Unauthenticated loopback use stays available only when neither tokens nor OIDC are configured.
* **Rationale:**
  * **No Credentials in the Browser:** The cookie holds neither the IdP token nor a static secret, so a stolen cookie can be revoked server-side (`revoke`, `revoke_user`) and expires on an absolute and an idle timeout.
  * **Strict Token Validation:** ID tokens are verified against the IdP JWKS with asymmetric algorithms only, and `iss`, `aud`, `azp`, `exp`, `iat` and `nonce` are checked. Login state is single-use and bound to the initiating browser by a `vpi_oidc_bind` cookie.
  * **CSRF and Redirects:** Cookie-authenticated mutations must be same-origin, and the post-login `next` target is restricted to local paths.
  * **Fail Closed:** Incomplete OIDC settings stop startup instead of silently disabling login. The login (`10`/min) and OIDC (`30`/min) endpoints are rate-limited per client address by limiters that answer `503` rather than fall back to per-process counters when a configured shared Redis backend fails (`VPI_RATE_LIMIT_FAIL_MODE` overrides this). nginx adds its own per-address limit in front.
  * **Details:** See [`AUTHENTICATION.md`](AUTHENTICATION.md) for the login flow, configuration and the loopback-only development exception.

---

### ADR-15: Optional Horizontal Scaling — External Workers, Distributed Locks & Event Pub/Sub
* **Choice:** Keep the single-process mode as the default (auto-runs are `asyncio` tasks in the API process, events fan out in memory) and add pluggable backends behind small protocols: `JobQueueBackend` (`InMemoryJobQueue`, `RedisJobQueue`), `SessionLockBackend` (`InMemorySessionLock`, `RedisSessionLock`, `PostgresAdvisoryLock`) and `EventPubSub` (`InMemoryPubSub`, `RedisPubSub`, `PostgresNotifyPubSub`) in `backend/worker.py` and `backend/pubsub.py`. Setting `VPI_REDIS_URL` enables Redis event pub/sub and shared rate limits; adding `VPI_WORKER_MODE=external` makes `POST /api/sessions` (and `/resume?auto_run=true`) enqueue a `DeliberationJob` that a separate `DeliberationWorker` (`python -m backend.worker`, or the ARQ `WorkerSettings`) executes. `PostgresAdvisoryLock` and `PostgresNotifyPubSub` exist for Redis-free setups but are not selected from environment variables; install them with `set_scale_backends()`. Requires the `scale` extra (`redis`, `arq`); the bundled Docker image and Compose stack do not include Redis or a worker service.
* **Rationale:**
  * **Single Writer per Session:** A worker holds a per-session lock (renewed by a heartbeat at one third of the TTL) while it runs phases, and API mutations (`advance`, `mcts-rollout`, `fork`) take the same lock (a shared Redis lock in external worker mode, otherwise a per-process one), so two processes never advance one session. A running API-side task also blocks them with `409`.
  * **Crash-Safe Delivery:** `RedisJobQueue` moves jobs to a processing list (`BLMOVE`) and acknowledges them after completion, so interrupted jobs can be requeued. Cancellation is a Redis flag the worker checks between phases.
  * **State Lives in the Store:** Workers rehydrate sessions with `DeliberationSession.restore_from_store()`, so the database (use PostgreSQL) is the shared source of truth; only server-held provider keys work in this mode because client-supplied keys are never persisted (such requests get `409`).
  * **Bounded Cost:** `VPI_MAX_ACTIVE_RUNS_PER_USER` and `VPI_MAX_ACTIVE_RUNS_GLOBAL` (`backend/run_limits.py`) cap concurrent auto-runs and answer `429` with `Retry-After`; in external mode the global cap bounds the queue length. Caps are counted per API process.

---

## 4. Module Responsibility Map

> **Note on Canonical Paths vs. Shims:** Canonical implementations live under `packages/agentic-science-sandbox/src/agentic_science_sandbox/`, `packages/agentic-science-core/src/agentic_science_core/`, and `packages/vpi-physics/src/vpi_physics/`. Root `backend/` and `sandbox_service/` modules are thin compatibility shims (`sys.modules` aliases or thin VPI-defaulting wrappers) preserving `backend.*` and `sandbox_service.*` imports.

| Path | Responsibility |
| :--- | :--- |
| `packages/agentic-science-sandbox/` (shim: `sandbox_service/`, `backend/provers/{sandbox,scratchpad}.py`) | Minimal zero-egress sandbox runtime (`sandbox.py`, `server.py`, `registry.py`, `models.py`, `scratchpad.py`, `env.py`, `cli.py`, `asc-sandbox`), AST/audit-hook containment, `SandboxVerifierRegistry`, and shared verifier Pydantic models (zero `httpx`/`fastapi`/`dotenv`/domain deps). |
| `packages/agentic-science-core/` (`contracts.py`, `registry.py`, `safety.py`, `resources.py`, `cli.py`) | `DomainPlugin` / `DomainManifest` / `SandboxProfile` protocols, PEP 621 `agentic_science.domains` plugin loader (`load_domain_plugin`), fail-closed `SafetyPolicyGate` / `SafetyGateBlockedError` / `SafetyAuditRecord`, `importlib.resources` loaders, and `asc-server` CLI. |
| `packages/vpi-physics/` (shims: `backend/{arxiv_client,latex_extractor,lemma_graph,scenarios}.py`, `backend/domains/physics/*`, `backend/provers/*`) | `PhysicsDomainPlugin`, `vpi-server` CLI, SymPy/Cadabra2/Lean4 verifiers (`verifiers/`), arXiv & LaTeX extraction, Phase 0 `constraint_spec.py`, `triangulation.py`, `lemma_graph.py`, `scenarios.py`, `seeds.py`, physics `evals/`, and `static/domain_physics.js`. |
| `packages/vibe-bio/` | **Virtual Institute of Bio Engineering (VIBE)** domain plugin (`vibe-server`): fail-closed `BiosafetyPolicyGate`, 3-pillar bio-verification suite (`bio_compute` + parameter-sensitivity sweeps `sensitivity.py`, `bio_kb_verifier.py` with RDKit SMILES/PAINS/Brenk checks, `bio_rigor_gate.py` with cross-paper contradiction detection `CONTESTED_IN_LITERATURE`), DNS-pinned `BioGatewayClient` + Europe PMC JATS full-text XML extraction (`literature.py`), `MechanismDAG`, 3 preset scenarios, 14-arm `evals/` suite, and `static/domain_bio.js`. |
| `packages/vci-chemistry/` | Installable chemistry domain plugin scaffold (`vci-server`) with fail-closed `ChemSafetyPolicyGate`. |
| `backend/schemas.py` | Pydantic domain schemas, `SearchMode` (`mcts`, `beam_search`, `sequential_halving`, `standard`), `Project` / `CreateProjectRequest` / `UpdateProjectRequest`, `MCTSNodeCheckpoint`, `LLMConfig` + `infer_model_family()`, `DecorrelationSummary`, `ProverCheckResult`, 6-agent `DEFAULT_ROSTER`, 5 `ZoneId` rooms, `DualFormatReport`, and bounded `compress_blackboard()`. |
| `backend/payloads.py` | Strict native `json_schema` definitions (`PROPOSAL_JSON_SCHEMA`, `is_openai_strict_schema`, etc.) and Pydantic validation (`coerce_payload`, `coerce_steps`, `coerce_ballots`) sanitizing untrusted LLM JSON payloads with per-field fallbacks. |
| `backend/budget.py` | `BudgetGuard` state tracker, `restore_from_ledger()`, closing reserve logic, provider/model/token/USD-tagged `BudgetRecord` ledger, `estimate_cost_usd()`, and `QuotaExhaustedError` enforcement. |
| `backend/persistence.py` | Unified **SQLite (WAL)** and **`psycopg_pool` PostgreSQL** repository, batched `write_rows()`, versioned migrations (`migrations/`), and retention cleanup. |
| `backend/mcts.py` | `MCTSDerivationTree` implementing UCT selection, `BlackboardSnapshot` checkpoint expansion, multi-prover reward scoring, dirty-node batching, reward backpropagation, and best-branch selection. |
| `backend/provers/` + `backend/verifier.py` | Modular verification engine (`sandbox.py`, `coupling.py`, `scratchpad.py`, `remote_client.py`, `sympy_prover.py`, `cadabra_prover.py`, `lean4_prover.py`, `suite.py`) + compatibility facade `verifier.py` providing AST tautology/reachability/`ast.MatchClass` gating, `sys.meta_path` & `os.posix_spawn*` audit enforcement (`scipy`/`mpmath` allowed; `scipy.io`/`scipy.datasets`/`numpy.f2py`/`numpy.ctypeslib`/`numpy.testing`/`sympy.printing.preview`/`sympy.utilities.runtests`/`sympy.interactive` blocked), native Lean `include_str`/`@[init]`/`_root_` & Cadabra `gi_frame` blocking, configurable per-prover timeouts, interactive multi-turn Compute Lab scratchpad (REPL), formula-coupling & `trust_level` provenance, subprocess/remote `vpi-sandbox` isolation, and bounded async concurrency. |
| `backend/arxiv_client.py` | Pooled async `export.arxiv.org` Atom XML client (safe XML parsing, DNS pinning) returning structured `ArxivFetchResult` errors and empty results on outage rather than silently substituting canned papers. |
| `backend/paper_resolver.py` | SSRF-guarded URL paper metadata resolver (`resolve_paper_from_url`, `extract_arxiv_id`, `extract_doi`) with DNS-pinned dialing (`vpi_pinned_ip`) and bounded HTTP streaming (`client.stream` + `aiter_bytes`) supporting arXiv, CrossRef DOI, and publisher HTML/JSON-LD pages for project reference pinning. |
| `backend/llm_provider.py` | `BudgetedLLMClient` pooled & jitter-retried router (`Gemini`, `Claude` with per-model adaptive thinking/sampling profiles, `OpenAI / o-series`, `DeepSeek-R1`, `Ollama`, `OpenAI-Compatible`, `Benchmark`), hybrid delimited blocks (`parse_delimited_response`, `PROPOSAL_BLOCK_FIELDS`, etc.; omits provider JSON-only flags via `use_delimited=True`) outside JSON for LaTeX/code-heavy payloads + native `json_schema` dispatch for metadata calls, hardened control-character validation + parse retry, truncation detection, `test_llm_connection()`, `DECORRELATION_PRESET_SPECS`, token extraction, and SSRF-safe `base_url` validation. |
| `backend/scenarios.py` | Multi-generation physics benchmarks (*Large-$N_c$ QCD $k$-Strings*, *Black Hole Page Curve Islands*, & *Dynamical Dark Energy from Non-Perturbative QCD Vacuum Topology*) and neutral custom-problem scaffolds. |
| `backend/latex_extractor.py` | WS-5 SSRF-guarded arXiv LaTeX e-print source fetcher & in-memory archive parser (`extract_tex_from_archive_bytes` using lazy streaming `mode="r|"`, `_BoundedReadStream`, and `MAX_TAR_MEMBERS`; `fetch_and_extract_arxiv_source` with DNS-pinned streaming; `parse_latex_source`, `query_reference_equations`, `format_literature_grounding_block`). |
| `backend/lemma_graph.py` | WS-4 Verified Lemma DAG & `ConventionRegistry` (`LemmaNode`, `LemmaGraph`, Kahn topological ordering, cycle rejection, bounded dependency context, dependency-chained sandbox script assembly, and `verify_lemma_node_async`). |
| `backend/orchestrator/` | Modular `DeliberationSession` package (`__init__.py`, `session.py`, `phases.py`, `constraint_spec.py`, `triangulation.py`, `mcts_runner.py`, `search_runners.py`, `prompts.py`, `report_fallback.py`, `roles.py`) managing state transitions, Phase 0 frozen physics constraint specs (`PhysicsConstraintSpec` & bounded/AST-validated `validate_client_constraint_spec()` returning `422`), Referee script-relevance assessments (`script_assessments`), honest convergence (`evaluate_convergence()` requiring `SPEC_VERIFIED` for `converged=True`), idempotent intra-phase retries (Phases 1–4), zero-LLM-cost incomplete reports (`compile_incomplete_report()`), WS-3 cross-method triangulation (`TRIANGULATED_VERIFIED`), WS-4 `lemma_dag` decomposition & focused lemma-level MCTS repair, compute-heavy budget rebalancing, batched persistence, MCTS rollouts/forks, Beam Search, Sequential Halving, role-based agent resolution, and bounded SSE fanout. |
| `backend/evals/` | Ground-truth physics evaluation & ablation harness (`schemas.py`, `cases.py`, `cases_hard.py`, `grader.py`, `baseline.py`, `runner.py`, `report.py`, `__main__.py`): 15-case 3-tier benchmark ladder (foundational, graduate quals, blind arXiv reproduction, and `scipy`/`mpmath` numerical-oracle problems), 2-step isolated sandboxed oracles (candidate `RESULT_EXPR` extraction + AST-validated `srepr`/numeric binding + randomized per-run pass token), single-model baselines (`baseline_single`, `baseline_retry`, `baseline_budget_matched`), multi-arm search/REPL/Phase-0/decorrelation sweeps, false-positive & cost-per-pass metrics, and JSON/Markdown reporting (`python -m backend.evals`). |
| `benchmarks/` | Standalone opt-in dollar-consuming live ablation harness (`ablation_harness.py`, `README.md`) kept outside `tests/` so `pytest` never collects it; compares `baseline_budget_matched` vs. VPI arms on Tier 2 exact-oracle cases under explicit `--confirm-paid-run` and `--max-usd-total` spend guards. |
| `backend/worker.py` | `DeliberationJob`, in-memory/Redis job queues, in-memory/Redis/PostgreSQL-advisory session locks, `DeliberationWorker` (heartbeat-renewed lock, cancellation check, `restore_from_store`), ARQ `WorkerSettings`, and the `python -m backend.worker` entrypoint. |
| `backend/pubsub.py` | `EventPubSub` backends (in-memory, Redis, PostgreSQL `LISTEN/NOTIFY`) delivering `WorldEvent`s to SSE subscribers on any replica; `build_pubsub_from_env()` selects Redis when `VPI_REDIS_URL` is set. |
| `backend/run_limits.py` | Env-driven cost-abuse limits: concurrent auto-runs per user/global and the default/maximum USD budget ceiling; invalid values fall back to safe defaults. |
| `backend/security.py`, `backend/logging_config.py`, `backend/metrics.py` | `TrustedHostGuardMiddleware` (`VPI_ALLOWED_HOSTS` and local-mode DNS-rebinding protection), multi-user RBAC (`VPI_API_TOKENS`, `Principal`), session-cookie and Bearer principal resolution (with pre-verification `ensure_not_limited_async` lockout via `VPI_BEARER_AUTH_FAILURES_PER_MINUTE`), sliding-window rate limiters with optional Redis backend and fail-closed mode, trusted-proxy CIDR allowlist (`VPI_TRUSTED_PROXIES`), `effective_request_scheme()`/`effective_scope_scheme()` & proxy-aware CSRF checks, SSRF-safe LLM `base_url` validation (including `VPI_OLLAMA_BASE_URL` pinning), CSP/HSTS headers, request/session-correlated JSON logging with key redaction, and admin-gated Prometheus `/metrics`. |
| `backend/oidc.py`, `backend/auth_sessions.py` | OIDC client (discovery, JWKS, PKCE, ID-token validation, claim-to-role mapping) and the hashed opaque login-session / single-use login-state store. |
| `backend/app.py` (canonical: `agentic_science_core/app.py`) | FastAPI application factory (`create_app`), `lifespan` (scale-backend wiring, OIDC validation, graceful shutdown), `/healthz` + `/readyz`, public `/api/domain/manifest`, `/static/domain` mount, admin-only `/api/admin/readiness`, `/api/auth/*` (`status`, `login`, `logout`, `oidc/login`, `oidc/callback`), `/api/llm/test`, `/api/presets`, `/api/provers`, `/api/storage`, admin-gated `/api/researchers*`, `/api/projects*` (including `/references`, `/references/{id}/extraction`, and `/references/{id}/extract` via plugin router), `/api/sessions` (scoped by `owner_id`, per-user/global run caps, `SESSION_LOCK`-guarded mutations, inline task or external-worker enqueue), `/constraint-spec/approve`, `/cancel`, `/resume`, `/partial-report`, `/mcts-rollout`, `/fork`, `/directive`, `Last-Event-ID` / `after_seq` SSE stream, and `.md` export. |
| `migrations/` (canonical: `agentic_science_core/migrations/`) | Versioned SQL DDL scripts (`001_initial_schema.sql` through `017_domain_id_and_safety_audit.sql`, including `016_mcts_intrinsic_value.sql` for `MCTSNodeCheckpoint.intrinsic_value` and `017_domain_id_and_safety_audit.sql` for `domain_id` and `<prefix>safety_audit`): schema, indexes, budget usage columns, session `owner_id` and `agent_count`, researcher roster and roles, projects, auth sessions, URL-pinned project references, verified lemma DAG tables, and extracted reference payloads. Kept byte-for-byte synced with root `migrations/` via CI. |
| `docker/` & `nginx.conf` | All Dockerfiles and Compose manifests live under `docker/`: minimal UBI9 `docker/Dockerfile.sandbox-base` (`asc-sandbox-base`), self-contained `docker/Dockerfile.sandbox` for Compose, layered `docker/Dockerfile.{vpi,vibe,vci}-sandbox` (`FROM asc-sandbox-base:latest`, `--no-deps` plugin install, zero `httpx`/`fastapi`/`dotenv`/`agentic_science_core`), production non-root `docker/Dockerfile`, `docker/docker-compose.yml`, and `docker/docker-compose.vibe.yml` (`.dockerignore` remains at repo root for the build context), plus NGINX reverse proxy (`nginx.conf`) with unbuffered SSE streaming. Kubernetes/OpenShift reference manifests are in `docs/KUBERNETES.md`, `deploy/k8s/vpi-sandbox.yaml`, and `deploy/k8s/vibe-sandbox.yaml`. |
| `static/` & `static/js/` (canonical: `agentic_science_core/static/` + `vpi_physics/static/domain_physics.js`) | Zero-build ES modules (`main.js`, `state.js`, `api.js`, `sse.js`, `map.js`, `chalkboard.js`, `mcts.js`, `report.js`, plus dynamically loaded `domain_physics.js` / `domain_bio.js` via `/api/domain/manifest` importing `/static/js/state.js`), vendored KaTeX, manifest-driven institute branding/zones/rubric headers, compact horizontal 6-phase workflow stepper (Phase 0–5), 5-zone SVG spatial floorplan, Chalkboard trust/spec/triangulation/lemma-DAG panels, Compute Lab REPL console, MCTS checkpoint tree, and Dual-Format Publication viewer. Kept byte-for-byte synced with root `static/` via CI. |
| `tests/`, `packages/agentic-science-core/tests/`, `packages/vpi-physics/tests/`, `packages/vibe-bio/tests/` | Unit/static tests (`unit`, `static`) and integration/E2E tests (`integration`, `e2e`) covering quotas across restarts/forks, SQLite/PostgreSQL migrations & pooling, auth/RBAC, SSRF/sandbox containment, domain purity, standalone Core/sandbox isolation, VIBE 3-pillar verification/evals/literature extraction, asset sync, SSE replay/backpressure, observability, and STE-100 bounds. |


## Workspace Package Architecture (`agentic-science-*`)

The repository is structured as a `uv` workspace (`[tool.uv.workspace] members = ["packages/*"]`) separating three layers:

1. **`agentic-science-sandbox`** (`packages/agentic-science-sandbox/`): Minimal zero-egress AST/subprocess/container verification runtime (`pydantic`, `starlette`, `uvicorn` only; zero HTTP clients, FastAPI, dotenv, or domain compute libraries). Exposes `asc-sandbox` and `SandboxVerifierRegistry` (`agentic_science.sandbox_verifiers` entry points).
2. **`agentic-science-core`** (`packages/agentic-science-core/`): Domain-agnostic multi-agent deliberation engine, 6-phase + MCTS/Beam/Halving orchestrator, SQLite/PostgreSQL persistence with `table_prefix`, fail-closed `SafetyPolicyGate`, bundled SQL migrations and manifest-driven `static/` UI (via `importlib.resources`). Exposes `asc-server` and `load_domain_plugin()` (`agentic_science.domains` entry points).
3. **Domain Plugins**:
   - **`vpi-physics`** (`packages/vpi-physics/`): Theoretical/observational physics plugin (`SymPy`, `Cadabra2`, `Lean 4`, arXiv/LaTeX extraction, `domain_physics.js`, `vpi-server`).
   - **`vibe-bio`** (`packages/vibe-bio/`): Virtual Institute of Bio Engineering DBTL co-pilot (`BiosafetyPolicyGate`, 3-pillar bio-verification + sensitivity sweeps + RDKit SMILES/PAINS/Brenk + contradiction detection, Europe PMC JATS full-text XML extraction, 3 preset scenarios, 14-arm eval suite, `domain_bio.js`, `vibe-server`).
   - **`vci-chemistry`** (`packages/vci-chemistry/`): Virtual Chemistry Institute scaffold (`ChemSafetyPolicyGate`, `vci-server`).
