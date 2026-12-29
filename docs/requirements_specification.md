# Requirements Specification: Virtual Physics Institute

> [!IMPORTANT]
> Standard free-form LLM group chat fails on frontier physics (QCD, General Relativity, Quantum Gravity, and Particle Phenomenology) and bioengineering (mechanistic biology, kinetics, and DBTL validation) due to sycophancy, rhetorical anchoring, unverified math/models, and overlooked confounders. This specification defines a **tool-grounded, budget-equalized, state-machine-driven multi-domain scientific deliberation platform** built on `agentic-science-core` and `agentic-science-sandbox`, powering both the **Virtual Physics Institute (VPI)** (`SymPy` + `Cadabra2` + `Lean 4 / PhysLean` + `arXiv`) and the **Virtual Institute of Bio Engineering (VIBE)** (3-pillar bio-verification + `BioGateway` + Europe PMC JATS XML + `BiosafetyPolicyGate`).

---

## 1. Purpose & Scope

The **Virtual Physics Institute (VPI)** and its sister bioengineering plugin **Virtual Institute of Bio Engineering (VIBE)** form an autonomous, tool-grounded scientific deliberation platform built on a 5-package `agentic-science-*` `uv` workspace (`agentic-science-sandbox`, `agentic-science-core`, `vpi-physics`, `vibe-bio`, plus the `vci-chemistry` scaffold). Domain plugins are loaded dynamically via entry points and `GET /api/domain/manifest`, allowing `vibe-bio` (`vibe-server`) to run completely standalone with zero runtime or package dependency on `vpi-physics`. AI specialist agents—comprising senior methodological specialists and roaming PhD/postdoc fellows—collaborate, cross-examine, and debate frontier problems inside a manifest-driven interactive 2D spatial environment.

Users act as the **Seminar Chair**: they pose an open problem (or select a domain benchmark scenario), configure per-agent LLM call budgets (`equal` or `compute_heavy` 80/20 policy, plus optional USD spend limits), watch agents move across specialized rooms in real time, inspect rendered LaTeX derivations or biological `MechanismDAG`s and multi-prover verification outputs, steer exploration with pluggable search strategies (UCT MCTS, Verifier-Guided Beam Search, Sequential Halving, or Linear Multi-Gen) and manual branch forking, inject mid-debate constraints, rely on fail-closed domain `SafetyPolicyGate` checkpoints, and export a unified dual-format final publication (VPI: **ASD-STE100 Plain Simplified Technical English** + **Full Technical Physics Paper**; VIBE: **DBTL Decision Card & Plain-Language Summary** + **Mechanistic Analysis, Contradictions & Validation Matrix**).

---

## 2. User & System Personas

### 2.1 Human Role
* **Seminar Chair (User):** Submits the physics problem or selects a benchmark scenario, configures LLM providers, model ensembles, and equal per-agent call budgets $B$, steps or auto-runs deliberation phases, triggers automated MCTS rollouts or forks historical checkpoints, injects steering directives, and downloads published manuscripts.

### 2.2 Autonomous Epistemic Agent Roles (Senior Specialists + Cross-Stage PhD Scholars)
Rather than generic personality tropes, the roster pairs **4 senior methodological specialists** with **2 roaming PhD scholars** who inject unorthodox ideas across any stage of deliberation within their equal call quota:

| Agent ID | Name & Role | Epistemic Responsibility | Home Zone | Stage Participation |
| :--- | :--- | :--- | :--- | :--- |
| `theorist` | **Theory Chair** (Formal Theorist) | Symmetries, gauge/Lorentz invariance, unitarity, anomaly cancellation, and asymptotic limiting cases ($g_s \to 0$, $\hbar \to 0$, $c \to \infty$). | Chalkboard Hall | Scheduled specialist turns |
| `computational` | **Compute Lead** (Computational & Lattice Specialist) | Translating ansätze into executable `SymPy` checks, dimensional analysis ($\hbar = c = 1$), `Cadabra2` tensor checks, and numerical toy models. | Compute Lab | Scheduled specialist turns |
| `phenomenologist` | **Observational Lead** (Phenomenologist & Observationalist) | Grounding proposals in `arXiv` literature and confronting predictions with PDG, collider, lattice, or cosmological bounds. | arXiv Library | Scheduled specialist turns |
| `referee` | **Chief Referee** (Adversarial Referee) | Red-teaming derivations, identifying sign/factor errors, hidden assumptions, violations of known no-go theorems, and running pre-vote verification audits. | Seminar Podium | Verification audit, red-team & gate |
| `scholar_1` | **Geometry Fellow** (PhD Scholar — Quantum Info & Geometric Physics) | Injects lateral analogies (e.g., entanglement/information-theoretic dualities, topological shortcuts) or wildcard ansätze whenever orthodoxy stalls. | Scholars' Commons (Roams all zones) | **Any stage** (budget-permitting) |
| `scholar_2` | **Emergence Fellow** (PhD Scholar — Emergent & Non-Perturbative Systems) | Proposes unorthodox toy models, rescues failing verification formalizations with repair patches, and bridges competing derivations across phases. | Scholars' Commons (Roams all zones) | **Any stage** (budget-permitting) |

### 2.3 VIBE Bio-Engineering Agent Roster (`vibe-bio`)
When running under `ASC_DOMAIN=vibe` (`vibe-server`), `VibeDomainPlugin` provides a dedicated 6-agent bioengineering DBTL roster mapped to 5 biological rooms (*Bio Literature Library*, *Pathway & Mechanism Board*, *In-Silico Lab*, *Referee & IBC Podium*, and *Postdocs' Commons*):

| Agent ID | Name & Role | Epistemic Responsibility | Home Zone | Stage Participation |
| :--- | :--- | :--- | :--- | :--- |
| `structural_biologist` | **Dr. Structural Bio** (Structural & Molecular Biologist) | Protein interfaces, allostery, viral latency programs, and strain-explicit residue numbering. | Pathway & Mechanism Board | Scheduled specialist turns |
| `biochemist_modeler` | **Dr. Quant Bio** (Biochemist & Quantitative Modeler) | Kinetics, ODE parameter-sensitivity sweeps, thermodynamics, Biopython, and RDKit cheminformatics. | In-Silico Lab | Scheduled specialist turns |
| `systems_immunologist` | **Dr. Systems Immuno** (Cellular, Immunology & Virology Mechanist) | Signaling cascades, tumor microenvironment, single-cell vs. bulk omics caveats, and literature grounding. | Bio Literature Library | Scheduled specialist turns |
| `referee` | **Dr. Confounder Referee** (Adversarial Referee & Experimentalist) | Dominant confounders, off-target counter-screens, abort thresholds, failure modes, and IBC safety sign-off. | Referee & IBC Podium | Verification audit, red-team & gate |
| `scholar_1` | **Dr. Wildcard Fellow** (Roaming Postdoc — Evolutionary & Structural) | Cross-species comparisons, isoform quirks, and alternative mechanistic hypotheses. | Postdocs' Commons (Roams all zones) | **Any stage** (budget-permitting) |
| `scholar_2` | **Dr. Assay Rescue Fellow** (Roaming Postdoc — Systems & Assay Rescue) | Repairing failing kinetic/sensitivity scripts and bridging experimental deadlocks. | Postdocs' Commons (Roams all zones) | **Any stage** (budget-permitting) |

---

## 3. Functional Requirements

### FR-1: Six-Phase Deliberation State Machine (Phase 0–5) & Evolutionary Search
The backend orchestrator MUST enforce strict transitions across optional Phase 0 and five sequential phases while exposing **Interjection Hooks** for PhD Scholars (`scholar_1`, `scholar_2`) at every stage where they hold exploratory budget, plus fail-closed `SafetyPolicyGate` checkpoints in Phases 0, 2, and 5:

```mermaid
stateDiagram-v2
    [*] --> SpecFormalization : enable_phase0_spec=True
    [*] --> GroundingAndBrainstorm : Phase 0 skipped
    SpecFormalization --> GroundingAndBrainstorm : Frozen PhysicsConstraintSpec
    GroundingAndBrainstorm --> FormalizeAndVerify : Parallel Isolated Ansätze + Scholar Wildcards + REPL / Lemma DAG
    FormalizeAndVerify --> FormalizeAndVerify : Inner Multi-Prover Self-Repair Loop
    FormalizeAndVerify --> AdversarialDebate : Verified / Patched Derivations + Triangulation
    AdversarialDebate --> RefereeGateAndVote : Step Critiques, Rebuttals & Lateral Reframings
    RefereeGateAndVote --> GroundingAndBrainstorm : Gen g+1 Evolution (MCTS / Beam / Halving / Linear)
    RefereeGateAndVote --> SynthesizeAndPublish : Converged OR Closing Reserve Reached
    SynthesizeAndPublish --> [*] : Part I (ASD-STE100, optional) + Part II (Full Technical Paper)
```

0. **Phase 0 (Optional) — Frozen Domain Constraint Spec (`spec_formalization`):**
   * Compiles an executable domain constraint spec before brainstorming begins (`PhysicsConstraintSpec` in VPI; `BioConstraintSpec` with typed `BioFrozenCheck` rules in VIBE), or accepts a bounded, AST-validated client-supplied spec. User-written or user-approved specs (`POST /api/sessions/{id}/constraint-spec/approve`) unlock `SPEC_VERIFIED` trust status and `CONVERGED_SPEC_VERIFIED` convergence.
1. **Phase 1 — Literature Grounding & Isolated Brainstorm (Generation $g$):**
   * **VPI:** Queries `export.arxiv.org` Atom API (with safe XML parsing and DNS-pinned SSRF checks) and extracts arXiv LaTeX equations/conventions in memory. **VIBE:** Queries PubMed, Europe PMC (including XXE-safe JATS full-text XML extraction), and bioRxiv via DNS-pinned HTTPS clients. Both surface explicit warnings on outage with zero silent fallback papers.
   * Runs proposing agents **in parallel without visibility into each other's drafts** to prevent early anchoring. Supports interactive scratchpad REPL turns (`max_scratchpad_turns`), orthogonal methodology tracks for triangulation (`enable_triangulation`), and `EvidenceDAGProtocol` decomposition (`derivation_mode="lemma_dag"` — `LemmaDAG` in VPI, `MechanismDAG` in VIBE). PhD Scholars / Postdoc Fellows may spend calls to submit unorthodox wildcard hypotheses or branch hybrid mutations.
2. **Phase 2 — Formalize, Iterative Multi-Prover Self-Repair, Referee Audit & Triangulation:**
   * Each proposal MUST attach verification code for at least one supported formal system (`SymPy`/`SciPy`/`mpmath`, `Cadabra2`, or `Lean 4 / PhysLean`).
   * **Inner Repair Loop:** When verification returns `FAILED`, the author (or an interjecting PhD Scholar) may iterate (`Diagnose → Patch Math/Script → Re-Execute`, up to `max_repair_retries = 2`) to fix minor indexing, sign, or prefactor errors before peer debate.
   * **Referee Script Relevance & Triangulation:** The Adversarial Referee emits `script_assessments` (`script_tests_claim`) and optional independent adversarial checks, while Cross-Method Triangulation (`enable_triangulation`) cross-checks surviving proposals across orthogonal tracks (`TRIANGULATED_VERIFIED`).
3. **Phase 3 — Multi-Round Adversarial Debate:**
   * Reviewers conduct structured cross-examination targeting **specific numbered derivation steps** (`Objection → Counter-Derivation → Limiting-Case Check → Concession or Hybrid Patch`).
   * Reviewer pairings are scheduled dynamically across rounds to ensure all active proposals receive orthogonal critiques without duplicating prior rounds.
4. **Phase 4 — Referee Gate, Rubric Evaluation & Evolutionary / Search Decision:**
   * **Deterministic Referee Gate:** Proposals whose verification status remains `FAILED` receive automatic penalties and are disqualified from winning.
   * **Anti-Self Multi-Axis Rubric:** Agents score surviving proposals (1–10) across four equal-weighted axes—*Mathematical Consistency*, *Limiting-Case Recovery*, *Empirical Compatibility*, and *Falsifiability*—with self-voting strictly prohibited.
   * **Honest Convergence vs. Next Generation ($g \to g+1$):** Only `SPEC_VERIFIED` winners meeting the rubric and zero-fatal-critique bar achieve `CONVERGED_SPEC_VERIFIED` (`converged=True`); high-scoring non-spec winners report `UNCONFIRMED_CONSENSUS`. Otherwise prune disproven branches and evolve via the active search mode into Generation $g+1$.
5. **Phase 5 — Converge, Refine & Dual-Format Publication:**
   * The winning framework, verified derivations, and accepted scholar refinements are compiled into the **Dual-Format Final Report** (FR-7) and subjected to final computational, Referee, and `SafetyPolicyGate` sign-off audits.

---

### FR-2: Tri-Prover Formal Verification Suite (`SymPy`/`SciPy`/`mpmath` + `Cadabra2` + `Lean 4 / PhysLean`)
The verification engine MUST evaluate mathematical derivations across three complementary formal systems with conjunction semantics (all attached provers must succeed for `VERIFIED` status):

1. **`SymPy` / `SciPy` / `mpmath` Symbolic & Numerical Sandbox:**
   * Verifies dimensional homogeneity in natural units ($\hbar = c = 1$), asymptotic scaling limits ($1/N_c$, $1/N_c^2$, weak/strong coupling), algebraic identities, differential extremization, numerical quadrature/ODE/eigenvalue checks (`scipy`), and arbitrary-precision numerics (`mpmath`).
   * Requires at least one non-trivial assertion per verification script (interactive REPL turns run with `require_assertion=False`).
2. **`Cadabra2` Field-Theory & Tensor Verifier:**
   * Executes native `cadabra2` / `cadabra2python` when present, or compiles `.cdb` tensor declarations into an AST-whitelisted Python kernel verifying Riemann tensor cyclic Young symmetries, non-commutative Yang-Mills Jacobi identities, and 4D Dirac spinor Fierz identities.
3. **`Lean 4 / PhysLean` Formal Proof Verifier:**
   * Enforces a strict **Soundness & Anti-Metaprogramming Gate** (blocking `sorry`, `admit`, `axiom`, `unsafe`, `native_decide`, `elab`, `run_cmd`, `#eval`, `include_str`, `@[init]`, `_root_`, `IO.*`, and non-`PhysLean`/`Mathlib` imports).
   * Runs native `lake env lean` when available, falling back to an isolated symbolic equational kernel (explicitly labeled in all artifacts as a symbolic check, not a formal Lean kernel proof).
4. **Execution Isolation & Bounded Concurrency:**
   * Subprocesses run with temporary scratch `HOME`, CPU/file-size `rlimits`, scrubbed environment variables, `sys.meta_path` submodule blocking, and runtime audit hooks blocking I/O and process spawning.
   * In production mode (`ASC_VERIFIER_MODE=remote` / `VPI_VERIFIER_MODE=remote`), execution is delegated over an internal zero-egress network to the standalone `vpi-sandbox` / `vibe-sandbox` / `asc-sandbox` service (`docker/Dockerfile.sandbox`, `docker/Dockerfile.sandbox-base`, and layered `docker/Dockerfile.{vpi,vibe,vci}-sandbox`; non-root `65532:65532`, `--read-only`, `cap_drop: ALL`, `prctl(PR_SET_DUMPABLE, 0)`, zero `httpx`/`fastapi`/`python-dotenv`/`agentic_science_core`). Local `container` mode is deprecated.
   * Concurrent verifications are strictly bounded by `ASC_MAX_CONCURRENT_VERIFICATIONS` / `VPI_MAX_CONCURRENT_VERIFICATIONS`.

---

### FR-3: Derivation Graph Blackboard & Bounded Context Compression
To scale cleanly across **hundreds of LLM turns (`150–1,200+` calls)** without context window degradation:
* **Structured Derivation Schema:** Every proposal on the shared blackboard conforms to a strict Pydantic schema:
  * `title`, `author_id`, `generation`, `physical_regime` (plus `domain_payload` for domain extensions).
  * `assumptions`: Bulleted list of approximations and physical boundaries.
  * `core_ansatz_latex`: Primary mathematical formulation in display LaTeX.
  * `steps`: Ordered list of `DerivationStep` items with inline/display equations.
  * `limiting_cases`: Explicit recovery of asymptotic and classical limits.
  * `falsifiable_prediction`: Concrete observable or scaling relation.
  * `verification`: Code (`code` + `code_artifacts`), `VerificationStatus` (`PENDING`, `VERIFIED`, `WARNING`, `FAILED`, `UNAVAILABLE`), `VerificationTrustLevel` (`UNVERIFIED`, `SELF_VERIFIED_WEAK`, `SELF_VERIFIED`, `ADVERSARIALLY_VERIFIED`, `TRIANGULATED_VERIFIED`, `SPEC_VERIFIED`), stdout/stderr, and runtime checks.
* **Bounded Context Compression (`compress_blackboard`):** Prompts never receive raw cumulative transcripts. Prompts are fed a bounded snapshot capped at `BLACKBOARD_MAX_PROPOSALS = 5`, `BLACKBOARD_MAX_STEPS = 6`, and `BLACKBOARD_CHAR_BUDGET = 9000` chars, while the full history remains in persistent storage.

---

### FR-4: BudgetGuard Quotas, Policies, Token Extraction & Cost Ceilings
* **Per-Agent Integer Quotas ($B$) & Policies:** Supports `budget_policy = "equal"` (every agent receives the exact same hard quota $B$, API range `4..250`, default `25`, UI presets `5`, `25`, `100`, `200`) and `budget_policy = "compute_heavy"` (80/20 role-weighted allocation concentrating calls on mathematical derivation, compute, and referee roles).
* **Hard Gateway Invariant:** Every LLM call passes through `BudgetGuard.consume(agent_id)` first. Once an agent reaches its cap, any further request raises `QuotaExhaustedError` and blocks network dispatch.
* **Closing Reserve Scheduling:** The final call (`closing_reserve = 1`) within each agent's quota is reserved exclusively for final voting and Phase 5 publication, ensuring exploratory loops never starve final synthesis.
* **Multi-Provider Token & USD Accounting:** Extracts `prompt_tokens` and `completion_tokens` from provider metadata, calculates estimated spend via configurable pricing tables (`ASC_MODEL_PRICING_JSON` / `VPI_MODEL_PRICING_JSON`), and enforces server-clamped session-wide `max_usd_budget` ceilings (`VPI_DEFAULT_MAX_USD_BUDGET`, `VPI_MAX_USD_BUDGET`).

---

### FR-5: Pluggable Search Strategies (MCTS, Beam Search, Sequential Halving, Linear) & Checkpoint Forking
* **Four Search Modes (`search_mode`):**
  * **`mcts` (UCT Monte Carlo Tree Search, default):** Evaluates derivation branches using UCT:
    $$\mathrm{UCT}(v) = Q(v) + c \cdot P(v) \sqrt{\frac{\ln(N_{\text{parent}} + 1)}{N_v + 1}}$$
    Masks pruned `FAILED` branches and backpropagates multi-prover verification rewards $r \in [0, 1]$.
  * **`beam_search` (Verifier-Guided Beam Search):** Maintains the top-`beam_width` (`1..6`, default `2`) verified contenders per depth, expands sibling refinements, and prunes lower-ranked branches.
  * **`sequential_halving` (Successive Elimination):** Runs escalating-fidelity refinement rounds, halving surviving contenders each round until a finalist emerges.
  * **`standard` (Linear Multi-Gen):** Sequential generation-by-generation evolution.
* **Interactive Checkpoint Forking (`POST /api/sessions/{id}/fork`):** Seminar Chairs can branch a new deliberation path from any historical `MCTSNodeCheckpoint` in the derivation tree without corrupting existing session branches.

---

### FR-6: Heterogeneous LLM Providers, Structured Outputs & Model Decorrelation
* **Pluggable Provider Backends:** Supports **Google Gemini** (default `gemini-3.8-flash`), **Anthropic Claude** (default `claude-sonnet-5-6`; adaptive thinking without `temperature` on Claude 5+/4.7+ and legacy thinking budgets on older models), **OpenAI GPT & o-series** (`o1`, `o3`, `o4` reasoning effort), **DeepSeek** (`deepseek-reasoner` `<think>` stripping), **Local Ollama**, **OpenAI-Compatible Proxies** (`openai_compatible`: OpenRouter, Groq, Together, Mistral, xAI, LiteLLM, vLLM), and an offline **Benchmark Simulation Engine**, plus pre-flight `POST /api/llm/test`.
* **Payload Integrity:** Uses hybrid delimited blocks (`<<<BLOCK:...>>>`) outside JSON for LaTeX/code-heavy live calls (omitting provider JSON-only flags via `use_delimited=True`) and native `json_schema` structured outputs with control-character validation + parse retry for metadata calls; live providers fail closed via consecutive-failure breakers and never substitute canned demo payloads.
* **Model Decorrelation Ensembles:** Supports per-agent model routing (`agent_llm_overrides`) and curated presets (`uniform`, `frontier_decorrelated`, `reasoning_tiered`, `local_ollama_ensemble`, `custom_per_agent`) to isolate **Chief Referee** (`referee`) on a reasoning family disjoint from proposing agents.
* **Decorrelation Metrics:** Calculates `unique_families_count`, `pairwise_diversity_index` $\in [0, 1]$, and `referee_decorrelated` flag for inclusion in session metadata and final reports.

---

### FR-7: Dual-Format Final Publication & Partial Recovery
Phase 5 compiles a unified final deliverable (`DualFormatReport`) with two domain-labeled sections in fixed order (headers supplied by `DomainManifest.report_section_headers`):

1. **Part I — Plain Technical Summary / DBTL Decision Card (optional via `skip_ste100=True`):**
   * **VPI (ASD-STE100 Style):** Short, direct active-voice sentences (target $\le 20$ words for procedural statements, max $25$ words for descriptive statements; one thought per sentence) structured into four subsections: (1) *The Physics Problem*, (2) *Competing Ideas Tested*, (3) *Why the Winning Solution Passed Verification*, and (4) *How Scientists Can Test It*.
   * **VIBE (DBTL Decision Card & Plain-Language Summary):** Compact `BioDecisionCard` separating established facts from contested/unmeasured parameters, dominant confounders, and the smallest decisive validation experiment with counter-screens and abort thresholds.
2. **Part II — Full Technical Manuscript (LaTeX / KaTeX):**
   * **VPI:** Rigorous theoretical physics paper complete with abstract, symmetry analysis, regime of validity, `arXiv` literature context, step-by-step mathematical derivations, multi-prover verification appendices, and falsifiable predictions.
   * **VIBE:** Mechanistic analysis, cross-paper contradictions, sensitivity-sweep findings, canonical KB entity tables, and an experimental validation matrix.
   * Includes formal verification caveats whenever fallback derivations, in-silico-only checks, or partial prover passes are involved.
3. **Partial-Work Recovery:** Aborted runs auto-compile a zero-LLM-cost `[INCOMPLETE]` report using domain fallback builders (also triggerable via `POST /api/sessions/{id}/partial-report`), **except** when a session is blocked by a domain fail-closed `SafetyPolicyGate` (`safety_gate_blocked`), which suppresses partial-report compilation and blocks `/partial-report` / `/report.md` with HTTP `403`.

---

### FR-8: Manifest-Driven 2D Spatial World, Plugin UI & Resilient Streaming
* **Manifest-Driven 5-Room 2D Spatial Floorplan (SVG):** Renders the active domain's 5 zones from `GET /api/domain/manifest` (VPI: *arXiv Library*, *Chalkboard Hall*, *Compute Lab*, *Seminar Podium*, *Scholars' Commons*; VIBE: *Bio Literature Library*, *Pathway & Mechanism Board*, *In-Silico Lab*, *Referee & IBC Podium*, *Postdocs' Commons*), with animated avatars displaying speech bubbles and real-time `used / B` budget meters.
* **Domain Plugin UI Modules:** Dynamically loads `/static/domain/domain_physics.js` (VPI) or `/static/domain/domain_bio.js` (VIBE — inline SVG `MechanismDAG`, canonical entity badges, `escapeHtml`/`safeHttpUrl` CSP-safe rendering).
* **Chalkboard & Derivation Inspector:** Displays rendered KaTeX equations, numbered derivation/mechanism step cards, step-pinned critiques, interactive MCTS tree graphs, and explicit HTTP `403` `safety_blocked` UI states across directives, MCTS, and SSE streams.
* **Resilient SSE Streaming (`GET /api/sessions/{id}/events`):** Emits event frames with `id: <seq>`. Automatically honors `Last-Event-ID` on reconnection to replay missed events, deduplicates on the client by `seq`, closes `EventSource` on terminal events (including `safety_gate_blocked`), and drops slow consumers when subscriber queues saturate.

---

### FR-9: Database-Backed Researcher Roster & Dynamic Team Management
* **Database-Backed Truth:** All researcher profiles are persisted in the `<prefix>researchers` table (`migrations/005_researcher_roster.sql` + `006_researcher_roles.sql` schema), with the canonical 6 default physics researchers seeded idempotently by `PhysicsDomainPlugin.seed_defaults()` (`packages/vpi-physics/src/vpi_physics/seeds.py`).
* **Dynamic Team Management API:** Exposes endpoints to query active researchers (`GET /api/researchers`), add custom researchers with designated rooms and specialties (`POST /api/researchers`), soft-deactivate researchers (`DELETE /api/researchers/{id}`), and restore the default team (`POST /api/researchers/restore-defaults`).
* **Soft Deletion Invariant:** Researcher deletion sets `is_active = 0` without hard deletions, preserving historical integrity for past session replays and budget ledgers.
* **Dynamic Orchestrator Scheduling:** Deliberation sessions load the active database roster dynamically, automatically budgeting and dispatching custom researchers across brainstorming, verification, debate, voting, and search rollouts.

---

### FR-10: Projects & Literature References
* **Database-Backed Projects:** A project (title, core question, boundary conditions, symmetries/canonical registries, known constraints, default `search_mode`, `requires_live_llm`, `domain_id`) is persisted in `<prefix>projects` (`007_projects.sql`, `010_project_search_mode.sql`, `015_tier2_live_projects.sql`, `017_domain_id_and_safety_audit.sql`).
  * `PhysicsDomainPlugin.seed_defaults()` idempotently seeds **5** VPI projects: 3 protected defaults (`qcd_k_string`, `black_hole_page_curve`, `qcd_vacuum_dark_energy`) and 2 deletable `requires_live_llm=1` Tier 2 starter benchmarks (`qcd_beta_2loop_caswell`, `holographic_rt_interval_cft2`).
  * `VibeDomainPlugin.seed_defaults()` (`seed:vibe:v2`) idempotently seeds **3** VIBE bioengineering pilot projects: `ebna1_bl_vs_chl` (EBNA1 in Burkitt vs. Classical Hodgkin lymphoma), `kras_g12c_covalent_escape` (KRAS G12C GDP-state covalent trapping & adaptive RTK-SHP2-SOS1 escape), and `ecoli_tyrosine_feedback_relief` (allosteric feedback relief vs. precursor limitation in *E. coli* L-tyrosine biosynthesis).
* **Project & Reference API:** `GET/POST /api/projects`, admin-only `PATCH /api/projects/{project_id}` (default `search_mode`), admin-only `DELETE /api/projects/{project_id}?cascade=true|false` (protecting `is_default=1` projects and returning `409` while any session is running), plus URL-pinned reference and source extraction routes (`GET/POST/DELETE /api/projects/{project_id}/references*`, `GET/POST /api/projects/{project_id}/references/{reference_id}/extract*`, and VIBE diagnostics/scenarios at `GET /api/vibe/health` and `GET /api/vibe/scenarios`). `GET /api/sessions?project_id=` filters sessions, and `POST /api/sessions` accepts an optional `project_id` (`404` if unknown).
* **Project-Scoped Sessions & UI:** Every session records its `project_id` and `domain_id`. Direct DB lookups are scoped by `domain_id`. The header subtitle shows the active project's title, the Launch Console displays a read-only active project badge with a switch button to the **Projects** modal, and all views except *Research Team & Models* reset on project switch.

---

### FR-11: VIBE Bio-Engineering Verification, Literature, DAG & Evaluation Suite (`vibe-bio`)
The `vibe-bio` domain plugin extends the core engine with bioengineering-specific verification, grounding, safety, and benchmarking primitives:

1. **Three-Pillar Bio-Verification Suite (`vibe_bio.verifiers`):**
   * **Pillar 1 — In-Silico Compute & Parameter-Sensitivity Sweeps (`bio_compute`, `sensitivity.py`):** Executes kinetic/ODE/thermodynamic scripts in the zero-egress `vibe-sandbox` (`numpy`, `scipy`, `sympy`, `mpmath`, optional `Biopython` and `RDKit`) under a hardened `SandboxProfile` blocking network/disk bio APIs (`Bio.Entrez`, `Bio.Blast`, `Bio.ExPASy`, `Bio.PDB.PDBList`, `Bio.SeqIO`, `rdkit.Chem.rdmolfiles`, `MolFromMolFile`, `SDMolSupplier`, `read_sbml_model`). Runs automated parameter-sensitivity sweeps emitting honest fragility tags (`FRAGILE_TO_UNKNOWNS` / `UNCERTAINTY_QUANTIFIED`).
   * **Pillar 2 — Canonical KB & Cheminformatics Grounding (`bio_kb_verifier.py`, `bio_gateway`):** Validates `CanonicalBioEntity` identifiers, taxa, and strain-explicit residue coordinates against UniProt, HGNC, NCBI Taxonomy, PDB, PubChem, PubMed, and Europe PMC via a thread-safe SQLite TTL-cached, DNS-pinned HTTPS/allowlist SSRF-hardened async `BioGateway` client (with deterministic offline CI fixtures). Performs RDKit SMILES canonicalization and PAINS/Brenk structural alert checks when RDKit is installed.
   * **Pillar 3 — Literature Rigor, Contradiction & Biosafety Gate (`bio_rigor_gate.py`, `safety.py`):** Verifies citations, detects cross-paper empirical contradictions (`CONTESTED_IN_LITERATURE`), enforces confounder-hardened `ExperimentalValidationPlan` requirements (counter-screens, falsification criteria, abort thresholds), and enforces the fail-closed `BiosafetyPolicyGate` (select-agent / TaxID + GoF / screening-evasion rules audited to `vibe_safety_audit`).
2. **Bio-Literature Extraction, `MechanismDAG` & In-Silico Triangulation:**
   * Resolves PubMed, Europe PMC, and bioRxiv references with XXE-safe Europe PMC JATS full-text XML entity, strain, and cell-line extraction.
   * Implements `MechanismDAG` (`EvidenceDAGProtocol`) with cycle detection, dependency validation, code composition, and DB round-trip persistence, alongside 4 biological methodology tracks reporting honest in-silico convergence (`TRACKS_CONVERGED_IN_SILICO`).
3. **Bioengineering Eval & Ablation Suite (`python -m vibe_bio.evals`):**
   * Provides **14** configurable `VIBE_EVAL_ARMS`, **6 foundational + 6 hard/adversarial** ground-truth bioengineering cases, and a two-process isolated grader.

---

## 4. Non-Functional, Security & Operational Requirements

* **Workspace, Namespace & Deployment Isolation:** Structured as a 5-package `uv` workspace (`packages/agentic-science-sandbox`, `packages/agentic-science-core`, `packages/vpi-physics`, `packages/vibe-bio`, `packages/vci-chemistry`) with thin `backend/` and `sandbox_service/` compatibility shims and CLI entrypoints (`vpi-server`, `asc-server`, `asc-sandbox`, `vibe-server`, `vci-server`). Every `VPI_*` env var supports a canonical `ASC_*` equivalent (with `ASC_*` taking precedence). Domains isolate tables, cookies, metrics, and pub/sub channels by namespace prefix (`vpi` / `vibe`) and scope direct DB lookups by `domain_id`. All container manifests live under `docker/` (`docker/Dockerfile`, `docker/Dockerfile.sandbox-base`, `docker/Dockerfile.{vpi,vibe,vci}-sandbox`, `docker/docker-compose.yml`, `docker/docker-compose.vibe.yml`), complemented by Kubernetes hardening manifests (including `deploy/k8s/vibe-sandbox.yaml` with non-root `65532:65532`, `readOnlyRootFilesystem: true`, `RuntimeDefault` seccomp, TLS, `NetworkPolicy` `egress: []`, and `PodDisruptionBudget`).
* **Hard Quota Invariant:** For every session with budget $B$ and every agent $a \in \mathcal{A}$, the invariant $0 \le \text{calls}(a) \le \text{cap}(a)$ MUST hold deterministically under all execution modes and policies.
* **Dual Persistence Engine:** Supports **SQLite with WAL mode** and **PostgreSQL with `psycopg_pool.ConnectionPool`** (`VPI_DB_POOL_MIN=2`, `VPI_DB_POOL_MAX=10`), with configurable `table_prefix`, ordered idempotent SQL schema migrations (`001`–`017`, bundled in `agentic-science-core` and synced with root `migrations/`), fail-closed `<prefix>safety_audit` logging (`SafetyPolicyGate`), and automatic session TTL retention cleanup (`VPI_SESSION_RETENTION_DAYS`).
* **Multi-User Identity, OIDC & RBAC:** Supports OIDC authorization-code + PKCE browser login with hashed opaque server-side sessions (`{prefix}_session`, `/api/auth/*`) alongside single-token (`VPI_API_TOKEN`) and multi-user (`VPI_API_TOKENS`) Bearer authentication mapping to `Principal(user_id, role)`. Enforces strict session ownership (`owner_id`) across all API routes.
* **Network & Proxy Safety:** Validates all external `base_url` and reference URLs against SSRF with DNS-pinned dialing, enforces `TrustedHostGuardMiddleware`, `BodySizeLimitMiddleware`, and `SecurityHeadersMiddleware` (strict `script-src 'self'` CSP, `nosniff`, `Strict-Transport-Security`), and supports proxy-safe IP/scheme resolution (`VPI_TRUSTED_PROXIES`, `VPI_TRUST_PROXY_HEADERS`).
* **Observability, Redaction, Manifest & Health Checks:** Unauthenticated `/healthz`, `/readyz`, and `/api/domain/manifest` endpoints; admin-gated `/api/admin/readiness` and Prometheus `/metrics` (`VPI_ENABLE_METRICS=1`); and structured JSON correlation logging (`VPI_LOG_FORMAT=json`) propagating `request_id` (`X-Request-ID`) and `session_id` with secret redaction across core and plugin logger roots (`extra_roots`).
* **Horizontal Scaling Primitives:** Supports external worker execution (`agentic_science_core.worker` / `backend.worker` :: `DeliberationWorker`), distributed session locks (`PostgresAdvisoryLock` / `RedisSessionLock`), and cross-replica SSE fanout (`agentic_science_core.pubsub` / `backend.pubsub` :: `RedisPubSub` / `PostgresNotifyPubSub`).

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
10. **VIBE Standalone Isolation & 3-Pillar Verification:** `vibe-server` boots and runs its 3 preset scenarios with zero dependency on `vpi-physics`, enforces fail-closed `BiosafetyPolicyGate` checkpoints (audited to `vibe_safety_audit`), executes 3-pillar verification (`bio_compute` + sensitivity sweeps, `BioGateway` KB + RDKit checks, and citation/contradiction/confounder rigor gates), and renders `MechanismDAG` via `/static/domain/domain_bio.js`.
11. **VIBE Deployment & Evaluation Suite:** `docker/docker-compose.vibe.yml` and `deploy/k8s/vibe-sandbox.yaml` deploy VIBE cleanly with a zero-egress `vibe-sandbox`, and `python -m vibe_bio.evals` lists and grades the 14 `VIBE_EVAL_ARMS` across foundational and hard bioengineering cases in an isolated two-process grader.
