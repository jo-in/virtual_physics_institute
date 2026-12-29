# Virtual Physics Institute — End-User Guide & Research Playbook

This guide explains how to use the **Virtual Physics Institute** (`virtual_physics_institute/`): a tool-grounded, multi-agent research platform designed to investigate complex problems in theoretical, computational, and observational physics (such as Quantum Chromodynamics, General Relativity, Quantum Gravity, Cosmology / QCD Vacuum Dark Energy, and Particle Phenomenology).

---

## 1. Overview and Core Philosophy

Standard multi-agent chat environments fail on frontier science problems due to three fundamental flaws:
1. **Anchoring and Groupthink:** Agents quickly copy the first proposed ansatz rather than exploring orthogonal mathematical formulations.
2. **Rhetorical Eloquence over Mathematical Truth:** Language models frequently praise mathematically invalid derivations due to fluent prose, overlooking broken gauge symmetries, index mistakes, or dimensional inconsistencies.
3. **Context Window Degradation:** Scaling deliberation across hundreds of LLM calls degrades reasoning quality when context windows are flooded with abandoned algebra.

The Virtual Physics Institute solves these challenges by combining:
* **The Project as Top-Level Context:** Every problem definition, derivation, chalkboard state, and saved run is scoped to a specific project.
* **A 6-Phase Evolutionary State Machine (Phase 0–5):** Replaces free-form group chat with structured, tool-gated deliberation phases, including an optional first-class Phase 0 Frozen Physics Constraint Spec step before brainstorming.
* **Isolated Multi-Model Brainstorming:** Prevents early anchoring by forcing theorists to work in isolation during initial proposal generation.
* **A Tri-Prover Verification Suite (`SymPy` / `SciPy` / `mpmath` + `Cadabra2` + `Lean 4`) & Interactive Compute REPL:** Deterministically verifies symbolic and numerical derivations in isolated sandboxes, lets agents run exploratory scratchpad calculations before committing proposals, and triggers automated algebraic self-repair loops.
* **Phase 0 Frozen Physics Constraint Specs, Cross-Method Triangulation & Verified Lemma DAGs:** Compiles frozen executable physics specs (`spec_pass_rate`), corroborates independent derivations across orthogonal analytical/formalism/numerical tracks (`TRIANGULATED_VERIFIED`), and decomposes multi-stage derivations into dependency-ordered verified lemma graphs.
* **Deep arXiv LaTeX Source Extraction:** Automatically parses labeled equations, conventions, and tables from pinned arXiv papers to ground Phases 0–2.
* **Heterogeneous Model Decorrelation & Role-Tiered Reasoning:** Eliminates shared pretraining blind spots by assigning independent model families across research roles and red-teaming referees, or concentrating frontier high-effort reasoning models on math/compute/referee roles.
* **Deterministic Referee Gating & Rubric Scoring:** Prunes mathematically disproven theories before anti-self rubric scoring.
* **Pluggable Search Strategies (UCT MCTS, Verifier-Guided Beam Search, Sequential Halving, Linear Multi-Gen) & Checkpoint Forking:** Enables systematic exploration of mathematical solution spaces—whether via UCT tree rollouts, fixed-width beam refinement, escalating-fidelity successive elimination, or linear generation evolution—plus interactive branch forking.
* **Dual-Format Final Publication:** Delivers an ASD-STE100 plain-English summary for broad dissemination alongside a rigorous LaTeX manuscript with executable verification scripts.

---

## 2. The Research Team and Rooms

The institute is modeled around five specialized rooms and six canonical researchers with distinct epistemic lenses:

```
+-----------------------------------------------------------------------------------+
|                                 5-ZONE INSTITUTE                                  |
|                                                                                   |
|   +-----------------------+                    +------------------------------+   |
|   |    📚 arXiv Library   | <--- Corridor ---> |      ∑ Chalkboard Hall       |   |
|   |  Observational Lead   |                    |         Theory Chair         |   |
|   +-----------------------+                    +------------------------------+   |
|               ^                                                ^                  |
|               |              +-------------------+             |                  |
|               +------------> | ★ Scholars' Commons| <----------+                  |
|                              | Geometry & Emerg. |                                |
|               +------------> +-------------------+ <-----------+                  |
|               |                                                |                  |
|               v                                                v                  |
|   +-----------------------+                    +------------------------------+   |
|   |    ⚙️ Compute Lab     | <--- Corridor ---> |      ⚖️ Seminar Podium        |   |
|   |     Compute Lead      |                    |        Chief Referee         |   |
|   +-----------------------+                    +------------------------------+   |
+-----------------------------------------------------------------------------------+
```

### Specialist Profiles
The six profiles provided out of the box are **default starter profiles**—they are not a fixed roster. You can add custom specialist profiles or remove (soft-deactivate) existing ones in **Research Team & Models** to tailor the institute to any domain or workflow (as long as at least 2 active researchers remain, including at least 1 non-referee author), and restore the starter team at any time with one click.

1. **Theory Chair (Formal Theorist)**
   - **Location:** Chalkboard Hall.
   - **Role:** Formal theorist. Builds rigorous mathematical frameworks, verifies continuous and discrete symmetries, enforces Noether currents, Ward identities, and asymptotic limits.
2. **Compute Lead (Computational Specialist)**
   - **Location:** Compute Lab.
   - **Role:** Computational and lattice specialist. Derives asymptotic series expansions, performs natural-unit dimensional checks, executes symbolic proofs, and assesses non-perturbative scaling.
3. **Observational Lead (Phenomenologist)**
   - **Location:** arXiv Library.
   - **Role:** Phenomenologist and observationalist. Grounds derivations against experimental bounds, PDG data, collider limits, and cosmological constraints.
4. **Chief Referee (Adversarial Referee)**
   - **Location:** Seminar Podium.
   - **Role:** Adversarial referee. Probes for hidden assumptions, sign/prefactor errors, broken conservation laws, and applicable no-go theorems (e.g., Coleman-Mandula, Weinberg-Witten).
5. **Geometry Fellow (PhD Scholar — Quantum Info & Geometry)**
   - **Location:** Scholars' Commons.
   - **Role:** Cross-stage wildcard scholar. Injects holographic/entanglement dualities, geometric shortcuts, and lateral ansätze.
6. **Emergence Fellow (PhD Scholar — Emergent & Non-Perturbative)**
   - **Location:** Scholars' Commons.
   - **Role:** Cross-stage repair scholar. Formulates effective toy models, authors symbolic repair patches for broken derivations, and bridges deadlocked debates.

#### How a Profile Shapes Research Activity
Every profile's metadata directly controls both **what the agent thinks about** and **which responsibilities it takes on** during deliberation:
- **Role Title & Specialty Description:** The agent's `Role Title` and `Specialty` are injected into its role prompt (`You are <Name>, <Role Title>. <Specialty>`), steering the physical regime, mathematical formalism, and ansätze it proposes in Phase 1 as well as the perspective it brings to critiques, repairs, search expansions, rubric ballots, and synthesis.
- **Team Role (`role`):** Determines phase-specific duties (with automatic role fallbacks if a specialist role is omitted):
  - Non-referee roles (`formal_theorist`, `computational`, `phenomenologist`, `proposer`, `scholar`, `repair_scholar`) author independent Phase 1 proposals and expand search branches (UCT MCTS, Beam Search, Sequential Halving).
  - `phenomenologist` leads Phase 1 `arXiv` literature grounding and drafts Part I (ASD-STE100 plain-English report) in Phase 5.
  - `computational` and `repair_scholar` drive Phase 2 symbolic verification and inner self-repair patches.
  - `referee` stays independent of proposal authorship—auditing prover logs in Phase 2, leading adversarial critiques in Phase 3, scoring search branches, and signing off in Phase 5.
  - `formal_theorist` leads multi-generation synthesis and drafts Part II (the technical LaTeX paper) in Phase 5.
- **PhD Roaming Scholar (`is_scholar`):** Flags an agent for cross-stage wildcard interjections—lateral ansätze, algebraic rescue patches, `SYNTHESIS_IDEA` debate interventions, and cross-derivation bridges.
- **Call Quotas & Voting:** Every active profile—starter or custom—receives an identical hard LLM call quota `B` in `equal` mode (or a role-weighted allocation in `compute_heavy` 80/20 mode) and casts independent, non-self Phase 4 rubric ballots.

---

## 3. Team Management, Model Routing & Decorrelation

Click the **Research Team & Models** tile to open the team configuration modal.

### Why Heterogeneous Model Decorrelation Matters
When all agents run on the same LLM family (e.g., only GPT or only Claude), they share systemic training biases and frequently approve each other's subtle mathematical mistakes.

To enforce genuine adversarial rigor:
1. Open **Research Team & Models**.
2. Select a **Decorrelation Preset** from the dropdown:
   - **Uniform Single-Backend:** All agents share one backend (standard baseline).
   - **Frontier Decorrelated:** Distributes Google Gemini, Anthropic Claude, OpenAI o-series, and DeepSeek across roles.
   - **Role-Tiered Reasoning (`reasoning_tiered`):** Concentrates frontier high-effort reasoning models on mathematical derivation, compute, and adversarial referee roles while assigning fast/low-cost models to summarization and utility roles.
   - **Local Ollama Multi-Family:** Distributes Qwen, DeepSeek-R1, Llama, and Mistral locally without external API dependencies.
   - **Custom Per-Agent Model Matrix:** Allows fine-grained per-agent selection of provider (including `openai_compatible` for OpenRouter, Groq, Together, Mistral, xAI, LiteLLM, or vLLM proxies), base URL, model name, and reasoning effort. (For private/local proxy hosts, list the hostname in `ASC_ALLOWED_LLM_HOSTS` / `VPI_ALLOWED_LLM_HOSTS`.)
3. **Best Practice for Red-Teaming:** Ensure **Chief Referee** (`referee`) is assigned to an independent reasoning model family disjoint from the proposing theorists. The header metric will show `· Referee Indep ✓` (e.g. `4 families · Div 0.80 · Referee Indep ✓`) when configured properly.
4. **Pre-Flight Connection Test:** In the **Launch Console**, click **🔌 Test Connection** (`POST /api/llm/test`) before starting a live session to validate API keys, model names, and provider-specific parameters. Live runs are fail-closed: repeated provider errors abort the phase rather than substituting canned demo data.

### Adding Custom Researchers
1. Click **➕ Add Researcher** to open the drawer.
2. Enter the **Agent ID (slug)** (e.g., `dirac`), **Full Name**, **Role Title**, **Team Role** (`proposer`, `formal_theorist`, `computational`, `phenomenologist`, `referee`, `scholar`, `repair_scholar`), **Home Room**, **Initials**, and **Avatar Color**.
3. Select **PhD Roaming Scholar** if the agent should operate across all stages.
4. Click **Save to Institute**. The agent is persisted in the database (`vpi_researchers`).

### Soft Deactivation & Restoring Defaults
- **Deactivate:** Click the **✕** button on any researcher card. The agent is soft-deactivated (`is_active = 0`), preserving all historical session logs and citations.
- **Restore Defaults:** Click **🔄 Restore Default Team** to reactivate the canonical 6-agent team.

---

## 4. Projects as Context: Formulating Physics Problems

The institute treats the **Project** as the top-level unit of work. Every view—Launch Console, Spatial Map, Chalkboard, MCTS Tree, Compute Lab, Seminar, Library, Final Publication, Run History, and Header Metrics—is strictly scoped to the active project. (The research team remains global and shared across projects).

```
                      +-----------------------------+
                      |       RESEARCH PROJECT      |
                      |  (Problem, Symmetries, etc.)|
                      +--------------+--------------+
                                     |
               +---------------------+---------------------+
               |                     |                     |
        +------v-------+      +------v-------+      +------v-------+
        | Session 1    |      | Session 2    |      | Session 3    |
        | (Run / Fork) |      | (Run / Fork) |      | (Run / Fork) |
        +--------------+      +--------------+      +--------------+
```

### Best Practices for Problem Formulation
Vague natural-language queries produce vague responses. For deep theoretical physics research, structure your project definition with mathematical precision:

1. **Title:** A concise, specific descriptor (e.g., *Large-Nc QCD Confining k-String Tension & Subleading 1/Nc Structure*).
2. **Core Question:** State the exact target observable, scaling behavior, or generalized extremization condition. Explicitly specify dimensionless ratios or parameter regimes.
3. **Desired Boundary Conditions:** State asymptotic domains, boundary behaviors (e.g., $R \to \infty$, $T \to 0$, $N_c \to \infty$), or horizon conditions.
4. **Symmetries:** Enumerate exact and broken symmetries (e.g., $\mathrm{SU}(N_c)$ gauge invariance, $\mathbb{Z}_{N_c}$ center symmetry, charge conjugation $k \leftrightarrow N_c - k$, Lorentz invariance).
5. **Known Constraints & No-Go Theorems:** Specify known limits, positive-energy theorems, unitarity bounds, or lattice/experimental data points that the derivation must reproduce.
6. **Default Search Strategy:** Choose the default search mode for the project (`UCT MCTS Tree`, `Beam Search`, `Sequential Halving`, or `Linear Multi-Gen`).

### Switching and Creating Projects
- **Default Projects:** Three protected demonstration scenarios are seeded out of the box (`qcd_k_string`, `black_hole_page_curve`, and `qcd_vacuum_dark_energy`).
- **Tier 2 Live-LLM Benchmark Starter Projects:** Two additional deletable starter projects (`qcd_beta_2loop_caswell` and `holographic_rt_interval_cft2`, badged **Live LLM Only**) are pre-seeded with only the problem statement and qualitative constraints—no bundled solutions or simulated blueprints—so you can test live LLM providers from the UI against known exact physics results. Launching them with `provider="benchmark"` is blocked (`HTTP 400`) to prevent simulated blueprint bleed; select a live provider in the Launch Console first.
- **Switch Projects:** Click **📁 Projects** in the top navigation bar and click **Open →** on any project. The UI immediately loads the newest session of that project and syncs the Launch Console's Search Mode to the project's default strategy (you can still override it per run). The selection persists in `localStorage` across page reloads.
- **Create a New Project:** Click **📁 Projects** $\to$ **➕ New Project**, fill in the required fields, select a **Default Search Strategy**, and click **Create Project**. The new project becomes active automatically.
- **Update a Project's Default Strategy:** Admins can change any existing project's default search strategy directly from its card dropdown in the **📁 Projects** modal (`PATCH /api/projects/{project_id}`).
- **Delete Custom Projects:** Admins can permanently delete custom (non-default) projects via the **✕ Delete** button in **📁 Projects** (`DELETE /api/projects/{project_id}?cascade=true|false`). Default seeded projects are protected and cannot be deleted. A confirmation dialog warns that deletion is irrecoverable and lets you choose whether to cascade-delete all dependent artifacts (sessions, event logs, MCTS trees, lemma graphs, pinned references & LaTeX extractions) or preserve them under *Unassigned Sessions*.
- **Pin, Inspect & Remove Reference Papers (with arXiv LaTeX Extraction):** Open **📚 arXiv Library** and paste any arXiv, DOI, or publisher URL into the **Add Reference Paper by URL** bar. The server resolves the title, authors, date, and abstract automatically and pins the paper to the project (and active session). For **arXiv papers**, the backend also fetches the SSRF-guarded LaTeX e-print source in memory and extracts labeled equations, conventions, and tables to ground Phases 0–2:
  - Click **📐 Equations** on any pinned arXiv card to inspect extracted conventions, KaTeX-rendered equations, and tables inline.
  - Click **↻ Extract LaTeX** to trigger on-demand extraction or refresh cached equations.
  - Click **✕ Remove** (with confirmation) to delete a citation and its cached extraction from the project/session.

---

## 5. Deliberation Engine & The Six Phases (Phase 0–5)

Each session runs through six sequential phases (optional Phase 0 `spec_formalization` plus Phases 1–5) governed by an evolutionary state machine. The compact horizontal workflow stepper beneath the top bar tracks progress across all six phases (`0` Constraint Spec through `5` Publish, showing numbered pending nodes, `–` when optional Phase 0 is skipped, an active/pulsing node while a phase is running, `✓` on completed steps, and `!` if a phase fails):

```
[Phase 0 (Optional): Frozen Physics Constraint Spec]
           |
           v
[Phase 1: Isolated Brainstorm / Orthogonal Tracks / Optional Lemma DAG + Compute REPL]
           |
           v
[Phase 2: Formalize, Multi-Prover Verify, Referee Adversarial Check & Triangulation] <---> [Inner Self-Repair Loop]
           |
           v
[Phase 3: Adversarial Debate]
           |
           v
[Phase 4: Referee Gate & Rubric Vote]
           |
           +---> [UCT MCTS / Beam Search / Sequential Halving / Gen g+1 Evolution]
           |
           v (On convergence or final generation)
[Phase 5: Synthesis & Dual Publication]
```

### Phase 0 (Optional): Frozen Physics Constraint Spec
- **Mechanism:** When **Phase 0 Frozen Physics Constraint Spec** (`enable_phase0_spec`) is enabled, the formal theorist compiles a frozen executable specification before any derivations begin—defining physical conventions, target variable (`RESULT_EXPR`), expected SymPy symbols/assumptions, and independent dimensional, symmetry, positivity, and limiting-case checks.
- **Mechanical Scoring & User Approval (`SPEC_VERIFIED`):** Every candidate proposal is evaluated against the frozen spec in the sandbox, producing a `spec_pass_rate` badge and per-check pass/fail strip on Chalkboard proposal cards, plus a full **Phase 0 Frozen Physics Constraint Spec** table at the top of the Chalkboard modal. Click **✓ Approve Spec** (`POST /api/sessions/{session_id}/constraint-spec/approve`) after reviewing an auto-generated spec—or supply a user-authored spec (`approved_by_user: true`)—so passing proposals earn **`✓ Spec Verified`** (`SPEC_VERIFIED`). Self-authored verification scripts that pass without an approved Phase 0 spec display as **`Script Passed`**.

### Phase 1: Isolated Brainstorming, arXiv Grounding & Optional Lemma DAG
- **Mechanism:** Theorists ground against pinned arXiv literature (including extracted LaTeX equations and conventions) and live arXiv search results, then propose initial ansätze concurrently via `asyncio.gather`. If live arXiv retrieval fails, the UI displays an explicit warning banner in the Live Seminar feed and **📚 arXiv Library** and proceeds with user-pinned references only (no silent fallback library is substituted).
- **Isolation Guarantee:** Proposers cannot inspect each other's drafts during Phase 1. This prevents early anchoring and guarantees orthogonal formulations (e.g., Casimir scaling vs. Douglas-Shenker sine scaling).
- **Interactive Compute Lab Scratchpad (REPL):** When `REPL Turns > 0` (`max_scratchpad_turns`, default `3`), agents can run exploratory `SymPy`, `SciPy`, and `mpmath` calculations in the sandbox and inspect stdout/stderr before committing their structured proposal JSON.
- **Orthogonal Methodology Tracks (Triangulation):** When **Cross-Method Triangulation** (`enable_triangulation`) is enabled, Phase 1 assigns distinct methodology tracks (*Track A: Analytical / Perturbative*, *Track B: Orthogonal Formalism*, *Track C: Direct Numerical*) targeting the shared observable contract.
- **Verified Lemma DAG (`derivation_mode="lemma_dag"`):** Instead of a single monolithic proposal, the institute decomposes the problem into a dependency-ordered DAG of verifiable lemmas sharing an immutable `ConventionRegistry`. Each downstream lemma receives only its verified upstream dependencies and prepends their verified SymPy definitions in the sandbox.
- **Wildcard Interjections:** Roaming PhD Scholars may propose unorthodox ansätze or dualities from the Scholars' Commons.

### Phase 2: Formalization, Multi-Prover Verification & Triangulation
- **Mechanism:** Ansätze are expanded into numbered LaTeX derivation steps and compiled with executable verification scripts.
- **Multi-Prover Pipeline & Hardened Guarantees:** The Compute Lab runs verification through `SymPy`/`SciPy`/`mpmath`, `Cadabra2`, and `Lean 4` in isolated sandboxes with AST tautology/reachability checks and formula-coupling provenance.
- **Inner Self-Repair Loop:** If a verification script fails, the author and repair scholars attempt automated patches before the derivation is finalized.
- **Adversarial Referee Audit & Mechanical Downgrades:** Chief Referee inspects all verification scripts and can execute independent adversarial SymPy checks against passing proposals, mechanically downgrading weak or uncoupled self-checks (`SELF_VERIFIED_WEAK`).
- **Cross-Method Triangulation (`enable_triangulation`):** Runs sandboxed pairwise symbolic and numerical agreement checks across surviving passing proposals from different methodology tracks. Corroborated non-spec proposals are promoted to **`★ Script Passed · Triangulated`** (`TRIANGULATED_VERIFIED`, without downgrading `SPEC_VERIFIED`), the agreement matrix renders at the top of Chalkboard Hall, and any discrepancy is automatically injected as a `FATAL` critique for Phase 3 debate.

### Phase 3: Adversarial Debate & Step-Pinned Critiques
- **Mechanism:** Competing derivations are posted to Chalkboard Hall.
- **Exact Step Pinning:** Chief Referee and team members submit critiques linked directly to specific derivation steps (e.g., `Proposal P1 → Step 3: Missing factor of 2 in numerator violating parity`).
- **Mathematical Rebuttals:** Proposal authors submit formal counter-arguments or accept valid critiques.

### Phase 4: Referee Gate & Rubric Vote
- **Referee Gate:** Automatically disqualifies or severely penalizes any proposal with `Verification: FAILED`. Mathematical errors cannot be overridden by popular vote.
- **4-Axis Rubric:** Surviving proposals are scored from `1` to `10` across four equal-weighted criteria (weight `0.25` each):
  1. *Mathematical Consistency*
  2. *Limiting Case Recovery*
  3. *Empirical Compatibility*
  4. *Falsifiability*
- **Anti-Self Voting:** Researchers are strictly barred from voting for their own proposals.
- **Multi-Generation Evolution:** If `Max Gens > 1`, surviving frameworks mutate and merge open critiques into Generation $g+1$.

### Phase 5: Synthesis and Dual-Format Publication
- **Synthesis:** The winning framework is compiled into a unified publication.
- **Dual Deliverable:** Produces an ASD-STE100 plain summary and a full technical LaTeX manuscript with complete verification scripts.

---

## 6. Multi-Prover Verification in the Compute Lab

Open the **Compute Lab** tile to inspect prover toolchain status, raw execution logs, and sandbox telemetry.

```
+-----------------------------------------------------------------------------------+
|                            COMPUTE LAB VERIFIERS                                  |
|                                                                                   |
|  [ SymPy Sandbox ]         [ Cadabra2 Tensor ]          [ Lean 4 / PhysLean ]     |
|  • Dimensional analysis    • Riemann/Weyl tensors       • Axiomatic type-theory   |
|  • Asymptotic expansions   • Bianchi identities         • calc-chain verification |
|  • Differential extremum   • Fierz spinor identities    • Anti-sorry gate         |
+-----------------------------------------------------------------------------------+
```

### Prover Capabilities
1. **`SymPy` / `SciPy` / `mpmath` Symbolic & Numerical Sandbox (`packages/vpi-physics/src/vpi_physics/verifiers/sympy_prover.py`, `packages/agentic-science-sandbox/src/agentic_science_sandbox/sandbox.py`):**
   - Validates natural-unit ($\hbar = c = 1$) dimensional homogeneity, asymptotic series ($1/N_c$, $1/N_c^2$, $z \to \infty$), limits, derivatives, integrals, and zeta-regularized constants.
   - Runs numerical ODE/PDE, quadrature, eigenvalue, and high-precision `mpmath` checks alongside symbolic derivations under configurable per-prover timeouts.
   - Enforces a strict AST whitelist and runtime audit hook blocking OS imports, filesystem access, and file-I/O submodules (`scipy.io`, `scipy.datasets`, `numpy.f2py`, `numpy.ctypeslib`, `numpy.testing`).
2. **`Cadabra2` Field-Theory & Tensor Verifier (`packages/vpi-physics/src/vpi_physics/verifiers/cadabra_prover.py`):**
   - Canonicalizes general relativistic and gauge field tensors (`::RiemannTensor`, `::AntiSymmetric`, `::Indices`).
   - Verifies cyclic Riemann symmetries, Bianchi identities, and Jacobi commutators.
   - Evaluates 4D Dirac spinor Fierz rearrangement identities.
3. **`Lean 4 / PhysLean` Verifier (`packages/vpi-physics/src/vpi_physics/verifiers/lean4_prover.py`):**
   - Executes formal Lean 4 and PhysLean kernel checks.
   - Enforces an **Anti-Metaprogramming Soundness Gate**: strictly rejects proofs containing `sorry`, `admit`, `unsafe`, or unverified axioms.
   - Falls back to an equational symbolic chain verifier when Lean binaries are not installed locally.

### Interactive Compute Lab Scratchpad (REPL) & Verification Trust Tiers
- **Interactive Scratchpad Console:** Open **Compute Lab** to watch live exploratory `SymPy`/`SciPy`/`mpmath` REPL turns streamed as agents compute intermediate integrals, series, or numerical benchmarks before finalizing proposals (`max_scratchpad_turns`, `0–6` turns).
- **Verification Trust Tiers (displayed on Chalkboard proposals):**
  - `✓ Spec Verified` (`SPEC_VERIFIED`): Passed a user-written or user-approved Phase 0 Physics Constraint Spec (the only tier labeled **Verified** in the UI).
  - `★ Script Passed · Triangulated` (`TRIANGULATED_VERIFIED`): Self-authored script passed and was mechanically corroborated across $\ge 2$ orthogonal methodology tracks.
  - `✓ Script Passed · Referee Checked` (`ADVERSARIALLY_VERIFIED`): Self-authored script passed and was corroborated by an independent Referee adversarial SymPy check.
  - `Script Passed (Self-Check)` (`SELF_VERIFIED`): Passed non-trivial, formula-coupled self-authored symbolic/numerical checks.
  - `⚠ Weak Self-Check` (`SELF_VERIFIED_WEAK`): Flagged for weak/uncoupled assertions or downgraded by the Referee.
- **Referee Script-Relevance Verdict & Honest Convergence:**
  - During Phase 2 audit, the Adversarial Referee explicitly evaluates whether each script tests the proposal's core physical claim (`✓ Referee: Tests Claim` vs. `⚠ Referee: Does Not Test Claim`). Flagged irrelevant scripts (e.g., unrelated algebraic identities) are downgraded to `SELF_VERIFIED_WEAK` and heavily penalized in Phase 4.
  - Only `SPEC_VERIFIED` winners with a score $\ge 8.5$ earn **Spec-Verified Convergence ✓** (`converged = true`). High-scoring winners without an approved Phase 0 spec display as **Unconfirmed (No Approved Spec)** (`UNCONFIRMED_CONSENSUS`, `converged = false`).

---

## 7. Search Strategies, Quotas & Advanced Physics Engine

The Launch Console provides four search architectures for exploring mathematical hypotheses (defaulted from the active project's setting, or overridden per run). All four share `BudgetGuard` quotas, tri-prover verification, `MCTSDerivationTree` checkpoints, and crash/restart resumption:

### Search Modes
* **UCT Monte Carlo Tree Search (`mcts` — Default for Open-Ended Exploration):**
  - Maintains a persistent derivation tree where each node holds a complete blackboard checkpoint (`BlackboardSnapshot`).
  - Balances exploitation of high-scoring derivations with exploration of under-explored branches using the Upper Confidence Bound formula:
    $$\mathrm{UCT}(v) = Q(v) + c \cdot P(v) \sqrt{\frac{\ln(N_{\text{parent}} + 1)}{N_v + 1}}$$
  - Configurable **Rollouts** (`1..30`). Automatically prunes branches that fail symbolic verification, prioritizes `spec_pass_rate` and `TRIANGULATED_VERIFIED` bonuses, and performs focused lemma-level repair when `derivation_mode="lemma_dag"` is active.
* **Beam Search (`beam_search` — Verifier-Guided Top-$k$ Refinement):**
  - Keeps only the top-$k$ verified contenders (configured via **Beam Width** `1..6`, default `2`) at each depth, expands sibling refinements across the active beam at each depth, runs full tri-prover verification + referee scoring, and prunes lower-ranked branches (`beam_search_step`, `beam_pruned`).
  - Ideal for tight-to-medium budgets (`B = 5–50`) where deterministic refinement of the strongest verified derivations beats sparse UCT sampling.
* **Sequential Halving (`sequential_halving` — Escalating-Fidelity Elimination):**
  - Treats initial Phase 1–4 survivors as a tournament bracket and runs escalating-fidelity refinement rounds (starting with SymPy dimensional & asymptotic stress-testing, then deep multi-prover formalization), halving the surviving pool (`len(slots) // 2`) each round until one finalist remains (`halving_round_completed`).
  - Ideal when you want broad initial hypothesis diversity while concentrating verification and debate budget on surviving contenders.
* **Linear Multi-Generation (`standard`):**
  - Progresses sequentially through generations ($g = 1 \dots G$).
  - Generation $g+1$ refines and mutates the highest-scoring proposals from Generation $g$.

### Setting Calculation Quotas ($B$) & Budget Policies
`BudgetGuard` enforces strict integer call quotas per agent:
* **Smoke Test ($B = 5$, 30 total calls):** Quick verification that toolchains and models are operational.
* **Deep Seminar Default ($B = 25$, 150 total calls):** Standard 1-to-2 generation deep exploration.
* **Frontier Search ($B = 100$, 600 total calls):** Recommended for multi-generation problems requiring extensive debate and multiple symbolic repair attempts.
* **Overnight MCTS ($B = 200$, 1,200 total calls):** Deep tree exploration across multiple rollout branches.

*Note: `BudgetGuard` reserves a mandatory closing quota ($B_{\text{reserve}} = 1$) to ensure agents always have sufficient compute to complete Phase 5 publication without running out of tokens mid-synthesis.*

### Advanced Physics Engine Controls (Launch Console)
Expand **Advanced Physics Engine** in the Launch Console to enable research-grade verification and compute controls:
* **Budget Policy (`equal` vs. `compute_heavy`):** `Equal Per-Agent` gives every researcher the same quota $B$; `Compute-Heavy (80/20)` concentrates calls on mathematical derivation, compute, and referee roles.
* **Derivation Mode (`monolithic` vs. `lemma_dag`):** Switch from single-shot monolithic proposals to a dependency-ordered **Verified Lemma DAG** with a shared `ConventionRegistry`.
* **REPL Turns (`0–6`, default `3`):** Number of interactive Compute Lab scratchpad turns each agent may execute before committing a proposal.
* **Phase 0 Frozen Physics Constraint Spec:** Compiles frozen executable dimensional/symmetry/limit checks before Phase 1.
* **Cross-Method Triangulation:** Assigns orthogonal Analytical, Formalism, and Numerical tracks and mechanically cross-checks agreement in Phase 2.
* **Skip Part I (ASD-STE100):** Skips plain-English summary generation in Phase 5 to conserve LLM calls for mathematical work.

---

## 8. Interactive Seminar Chairing Playbook

You can actively guide and steer research sessions in real time:

```
+-----------------------------------------------------------------------------------+
|                           SEMINAR CHAIR TOOLBAR                                   |
|                                                                                   |
|  [ 🚀 Launch Deliberation ]  [ Advance Next Phase → ]  [ ⏹ Cancel Run ]           |
|                                                                                   |
|  Inject Mid-Debate Directive:                                                     |
|  [ "Check asymptotic behavior as N_c -> infinity under Casimir scaling" ] [Inject]|
+-----------------------------------------------------------------------------------+
```

### 1. Stepwise Stepping (Manual Mode)
- Uncheck **Auto-run phases continuously after launch** in the Launch Console.
- Click **Advance Next Phase →** to execute one phase at a time.
- Use the pauses to examine the **Chalkboard** LaTeX equations and **Compute Lab** prover logs before researchers proceed to debate or voting.

### 2. Injecting Mid-Debate Directives
If you notice researchers overlooking a physical constraint or pursuing an unphysical branch:
1. Open the **Launch Console**.
2. Type a specific mathematical directive into the **Seminar Chair Directive** input.
   - *Example:* `"Enforce exact charge conjugation symmetry k <-> N_c - k on the tension ratio."`
   - *Example:* `"Check whether the generalized entropy extremum satisfies the island condition after the Page time."`
3. Click **Inject**. The instruction is placed in the global blackboard and incorporated into all agent prompts in the subsequent turn.

### 3. Checkpoint Branch Forking (MCTS Tree)
1. Open the **MCTS Tree** tile.
2. Select any historical node in the derivation tree.
3. Choose a specific author (or let a wildcard scholar lead) and enter an alternative hypothesis in the **Branch hypothesis / constraint** field.
4. Click **⑂ Fork Checkpoint**. The system branches deliberation from that exact checkpoint without resetting the project or burning past history.

---

## 9. Reading and Exporting the Final Publication

When Phase 5 completes, open the **Final Publication** tile. The paper is structured in two complementary sections:

### Part I: Plain Technical Summary (ASD-STE100)
* Written in controlled Simplified Technical English ($\le 25$ words per sentence, active voice).
* Outlines the physical problem, core hypotheses tested, multi-prover verification outcomes, and falsifiable experimental predictions without software jargon.
* *(Optional)* Enable **Skip Part I (ASD-STE100)** (`skip_ste100`) under **Advanced Physics Engine** to skip Part I generation and save calls when you only need the technical LaTeX manuscript.

### Part II: Full Technical Physics Manuscript
* Formatted in publication-ready LaTeX.
* Contains complete derivations, symmetry considerations, boundary limits, and literature citations.
* Includes a verification appendix (**Appendix: Spec-Verified Multi-Prover Verification**, **Appendix: Automated Script Checks — Script Passed**, or **Appendix: Final Automated Multi-Prover Verification**), containing the complete, reproducible `SymPy`, `Cadabra2`, or `Lean 4` code.

### Exporting
* Click **⬇ Download Full .md Report** to export the complete dual-format paper (incomplete reports are clearly prefixed with `[INCOMPLETE]` and a warning banner).
* The downloaded file can be compiled with Pandoc or standard LaTeX toolchains.

---

## 10. Session Persistence, Partial-Work Recovery & Resumption

* **Automatic Persistence:** All world events, budget records, chalkboard snapshots, MCTS checkpoints, verified Lemma DAGs (`vpi_lemma_graphs`/`vpi_lemma_nodes`), and extracted arXiv LaTeX equations (`vpi_reference_extractions`) are written in real time to the database (**SQLite WAL** by default, or **PostgreSQL** in production).
* **Partial-Work Preservation on Abort:** If a live run aborts partway through a phase (e.g. a late Phase 4 ballot failure or provider outage), all completed proposals, verifications, critiques, and partial ballots are preserved and automatically compiled into a downloadable **`[INCOMPLETE]`** report (at zero extra LLM cost; you can also trigger **📄 Partial Report** on demand via `POST /api/sessions/{id}/partial-report`). *(Exception: sessions blocked by a domain fail-closed `SafetyPolicyGate` emit terminal `safety_gate_blocked` and suppress partial-report compilation.)*
* **Crash Resilience & Idempotent Resume:** Click **↻ Resume Run** (available in the Live Ticker, Launch Console, and Incomplete Report banner) or select the session in **Run History** and click **Resume**. Resuming rolls back only the interrupted phase and skips agents that already completed their proposal, critique, or ballot in the current generation—preserving both your derivation tree and paid API calls.

---

## 11. End-to-End Advanced Research Walkthrough

Follow this step-by-step checklist when running a complex physics investigation:

```markdown
1. [ ] Configure Model Decorrelation:
       - Open "Research Team & Models".
       - Select "Role-Tiered Reasoning" or "Frontier Decorrelated" (or configure Custom Per-Agent Matrix).
       - Ensure Chief Referee is on an independent reasoning family.

2. [ ] Formulate Project Context & Ground Literature:
       - Open "📁 Projects" -> "➕ New Project".
       - State target observables and dimensionless parameters in the Core Question.
       - Enumerate exact gauge and spacetime symmetries in Symmetries.
       - Detail boundary conditions and known limits (e.g. large-N, zero-temperature).
       - Choose a Default Search Strategy (or adjust it anytime from the project card).
       - Open "📚 arXiv Library" to pin relevant arXiv papers by URL and inspect extracted LaTeX equations/conventions via "📐 Equations".

3. [ ] Configure Search, Budget & Advanced Physics Engine:
       - Open "Launch Console".
       - Select your new Project (Search Mode syncs to the project default automatically).
       - Set Quota B = 25, 50, or 100 depending on depth.
       - Choose "UCT MCTS Tree" (set Rollouts), "Beam Search" (set Beam Width), "Sequential Halving", or "Linear Multi-Gen" with 2 or 3 Max Generations.
       - Expand "Advanced Physics Engine" to enable Phase 0 Frozen Constraint Spec, Cross-Method Triangulation, Verified Lemma DAG, Compute-Heavy (80/20) budget, REPL turns (0-6), or Skip Part I (STE-100).
       - Click "🔌 Test Connection" to verify live API credentials and model parameters before launching.

4. [ ] Supervise Deliberation:
       - Monitor live movements in the Spatial Map.
       - Inspect the Phase 0 Spec matrix (click "✓ Approve Spec" to promote passing proposals to "✓ Spec Verified"), Triangulation matrix, Lemma DAG, trust-tier badges, and LaTeX derivations on the Chalkboard.
       - Check multi-prover logs and live exploratory REPL steps in the Compute Lab.
       - Inject Chair Directives or fork MCTS checkpoints if agents drift from boundary constraints.

5. [ ] Synthesize & Export:
       - Review Part I STE-100 summary (unless skipped) and Part II mathematical paper in "Final Publication".
       - Verify that all attached scripts in the verification appendix passed symbolic/numerical execution.
       - Click "⬇ Download Full .md Report" for external archival and compilation.
```
