# Virtual Physics Institute — End-User Guide & Research Playbook

This guide explains how to use the **Virtual Physics Institute** (`virtual_physics_institute/`): a tool-grounded, multi-agent research platform designed to investigate complex problems in theoretical, computational, and observational physics (such as Quantum Chromodynamics, General Relativity, Quantum Gravity, and Particle Phenomenology).

---

## 1. Overview and Core Philosophy

Standard multi-agent chat environments fail on frontier science problems due to three fundamental flaws:
1. **Anchoring and Groupthink:** Agents quickly copy the first proposed ansatz rather than exploring orthogonal mathematical formulations.
2. **Rhetorical Eloquence over Mathematical Truth:** Language models frequently praise mathematically invalid derivations due to fluent prose, overlooking broken gauge symmetries, index mistakes, or dimensional inconsistencies.
3. **Context Window Degradation:** Scaling deliberation across hundreds of LLM calls degrades reasoning quality when context windows are flooded with abandoned algebra.

The Virtual Physics Institute solves these challenges by combining:
* **The Project as Top-Level Context:** Every problem definition, derivation, chalkboard state, and saved run is scoped to a specific project.
* **A 5-Phase Evolutionary State Machine:** Replaces free-form group chat with structured, tool-gated deliberation phases.
* **Isolated Multi-Model Brainstorming:** Prevents early anchoring by forcing theorists to work in isolation during initial proposal generation.
* **A Tri-Prover Verification Suite (`SymPy` + `Cadabra2` + `Lean 4`):** Deterministically verifies equations in isolated sandboxes and triggers automated algebraic self-repair loops.
* **Heterogeneous Model Decorrelation:** Eliminates shared pretraining blind spots by assigning independent model families across research roles and red-teaming referees.
* **Deterministic Referee Gating & Rubric Scoring:** Prunes mathematically disproven theories before anti-self rubric scoring.
* **UCT Monte Carlo Tree Search (MCTS) & Checkpoint Forking:** Enables systematic exploration of mathematical solution spaces and interactive branch branching.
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
|   |    Dr. Vera Rubin     |                    |      Dr. Emmy Noether        |   |
|   +-----------------------+                    +------------------------------+   |
|               ^                                                ^                  |
|               |              +-------------------+             |                  |
|               +------------> | ★ Scholars' Hub   | <-----------+                  |
|                              | Maya Lin & Leo A. |                                |
|               +------------> +-------------------+ <-----------+                  |
|               |                                                |                  |
|               v                                                v                  |
|   +-----------------------+                    +------------------------------+   |
|   |    ⚙️ Compute Lab     | <--- Corridor ---> |      ⚖️ Seminar Podium        |   |
|   |    Dr. Lev Landau     |                    |      Dr. Wolfgang Pauli      |   |
|   +-----------------------+                    +------------------------------+   |
+-----------------------------------------------------------------------------------+
```

### Specialist Profiles
1. **Dr. Emmy Noether (Formal Theorist)**
   - **Location:** Chalkboard Hall.
   - **Role:** Formal theorist. Builds rigorous mathematical frameworks, verifies continuous and discrete symmetries, enforces Noether currents, Ward identities, and asymptotic limits.
2. **Dr. Lev Landau (Computational Specialist)**
   - **Location:** Compute Lab.
   - **Role:** Computational and lattice specialist. Derives asymptotic series expansions, performs natural-unit dimensional checks, executes symbolic proofs, and assesses non-perturbative scaling.
3. **Dr. Vera Rubin (Phenomenologist)**
   - **Location:** arXiv Library.
   - **Role:** Phenomenologist and observationalist. Grounds derivations against experimental bounds, PDG data, collider limits, and cosmological constraints.
4. **Dr. Wolfgang Pauli (Adversarial Referee)**
   - **Location:** Seminar Podium.
   - **Role:** Adversarial referee. Probes for hidden assumptions, sign/prefactor errors, broken conservation laws, and applicable no-go theorems (e.g., Coleman-Mandula, Weinberg-Witten).
5. **Maya Lin (PhD Scholar — Quantum Info & Geometry)**
   - **Location:** Scholars' Commons.
   - **Role:** Cross-stage wildcard scholar. Injects holographic/entanglement dualities, geometric shortcuts, and lateral ansätze.
6. **Leo Alvarez (PhD Scholar — Emergent & Non-Perturbative)**
   - **Location:** Scholars' Commons.
   - **Role:** Cross-stage repair scholar. Formulates effective toy models, authors symbolic repair patches for broken derivations, and bridges deadlocked debates.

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
   - **Local Ollama Multi-Family:** Distributes Qwen, DeepSeek-R1, Llama, and Mistral locally without external API dependencies.
   - **Custom Per-Agent Model Matrix:** Allows fine-grained per-agent selection of provider, model name, and reasoning effort.
3. **Best Practice for Red-Teaming:** Ensure **Dr. Wolfgang Pauli** (`referee`) is assigned to an independent reasoning model family disjoint from the proposing theorists. The header metric will show `Referee: Decorrelated` when configured properly.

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

### Switching and Creating Projects
- **Switch Projects:** Click **📁 Projects** in the top navigation bar and click **Open →** on any project. The UI immediately loads the newest session of that project. The selection persists in `localStorage` across page reloads.
- **Create a New Project:** Click **📁 Projects** $\to$ **➕ New Project**, fill in the required fields, and click **Create Project**. The new project becomes active automatically.

---

## 5. Deliberation Engine & The Five Phases

Each session runs through five sequential phases governed by an evolutionary state machine:

```
[Phase 1: Isolated Brainstorm]
           |
           v
[Phase 2: Formalize & Multi-Prover Verify] <---> [Inner Self-Repair Loop]
           |
           v
[Phase 3: Adversarial Debate]
           |
           v
[Phase 4: Referee Gate & Rubric Vote]
           |
           +---> [Generation g+1 Evolution / UCT Branching]
           |
           v (On convergence or final generation)
[Phase 5: Synthesis & Dual Publication]
```

### Phase 1: Isolated Brainstorming & arXiv Grounding
- **Mechanism:** Theorists search relevant arXiv literature and propose initial ansätze concurrently via `asyncio.gather`.
- **Isolation Guarantee:** Proposers cannot inspect each other's drafts during Phase 1. This prevents early anchoring and guarantees orthogonal formulations (e.g., Casimir scaling vs. Douglas-Shenker sine scaling).
- **Wildcard Interjections:** Roaming PhD Scholars may propose unorthodox ansätze or dualities from the Scholars' Commons.

### Phase 2: Formalization and Multi-Prover Verification
- **Mechanism:** Ansätze are expanded into numbered LaTeX derivation steps and compiled with executable verification scripts.
- **Multi-Prover Pipeline:** The Compute Lab runs verification through `SymPy`, `Cadabra2`, and `Lean 4` in isolated sandboxes.
- **Inner Self-Repair Loop:** If a verification script encounters a minor syntax, index, or normalization error, the author and repair scholars attempt an automated patch before the derivation is finalized.

### Phase 3: Adversarial Debate & Step-Pinned Critiques
- **Mechanism:** Competing derivations are posted to Chalkboard Hall.
- **Exact Step Pinning:** Dr. Pauli and team members submit critiques linked directly to specific derivation steps (e.g., `Proposal P1 → Step 3: Missing factor of 2 in numerator violating parity`).
- **Mathematical Rebuttals:** Proposal authors submit formal counter-arguments or accept valid critiques.

### Phase 4: Referee Gate & Rubric Vote
- **Referee Gate:** Automatically disqualifies or severely penalizes any proposal with `Verification: FAILED`. Mathematical errors cannot be overridden by popular vote.
- **4-Axis Rubric:** Surviving proposals are scored across four criteria:
  1. *Mathematical Correctness* (weight 0.35)
  2. *Explanatory Depth & Generalizability* (weight 0.25)
  3. *Observational & Experimental Testability* (weight 0.20)
  4. *Methodological Rigor* (weight 0.20)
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
1. **`SymPy` Sandbox (`sympy_prover.py`):**
   - Validates natural-unit ($\hbar = c = 1$) dimensional homogeneity.
   - Verifies asymptotic series ($1/N_c$, $1/N_c^2$, $z \to \infty$).
   - Verifies limits, derivatives, integrals, and zeta-regularized constants.
   - Enforces an AST whitelist blocking unauthorized OS imports or filesystem access.
2. **`Cadabra2` Field-Theory & Tensor Verifier (`cadabra_prover.py`):**
   - Canonicalizes general relativistic and gauge field tensors (`::RiemannTensor`, `::AntiSymmetric`, `::Indices`).
   - Verifies cyclic Riemann symmetries, Bianchi identities, and Jacobi commutators.
   - Evaluates 4D Dirac spinor Fierz rearrangement identities.
3. **`Lean 4 / PhysLean` Verifier (`lean4_prover.py`):**
   - Executes formal Lean 4 and PhysLean kernel checks.
   - Enforces an **Anti-Metaprogramming Soundness Gate**: strictly rejects proofs containing `sorry`, `admit`, `unsafe`, or unverified axioms.
   - Falls back to an equational symbolic chain verifier when Lean binaries are not installed locally.

---

## 7. Search Strategies: MCTS UCT vs. Linear Multi-Generation

The Launch Console provides two search architectures for exploring mathematical hypotheses:

### Search Modes
* **UCT Monte Carlo Tree Search (Recommended for Hard Problems):**
  - Maintains a persistent derivation tree where each node holds a complete blackboard checkpoint (`BlackboardSnapshot`).
  - Balances exploitation of high-scoring derivations with exploration of under-explored branches using the Upper Confidence Bound formula:
    $$\mathrm{UCT}(v) = Q(v) + c \cdot P(v) \sqrt{\frac{\ln(N_{\text{parent}} + 1)}{N_v + 1}}$$
  - Automatically prunes branches that fail symbolic verification.
* **Linear Multi-Generation:**
  - Progresses sequentially through generations ($g = 1 \dots G$).
  - Generation $g+1$ refines and mutates the highest-scoring proposals from Generation $g$.

### Setting Calculation Quotas ($B$)
Every agent receives an identical integer call quota $B$ enforced deterministically by `BudgetGuard`:
* **Smoke Test ($B = 5$, 30 total calls):** Quick verification that toolchains and models are operational.
* **Deep Seminar Default ($B = 25$, 150 total calls):** Standard 1-to-2 generation deep exploration.
* **Frontier Search ($B = 100$, 600 total calls):** Recommended for multi-generation problems requiring extensive debate and multiple symbolic repair attempts.
* **Overnight MCTS ($B = 200$, 1,200 total calls):** Deep tree exploration across multiple rollout branches.

*Note: `BudgetGuard` reserves a mandatory closing quota ($B_{\text{reserve}} = 1$) to ensure agents always have sufficient compute to complete Phase 5 publication without running out of tokens mid-synthesis.*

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
1. Open the **Launch Console** (or use the persistent footer bar).
2. Type a specific mathematical directive into the **Seminar Chair Directive** input.
   - *Example:* `"Enforce exact charge conjugation symmetry k <-> N_c - k on the tension ratio."`
   - *Example:* `"Check whether the generalized entropy extremum satisfies the island condition after the Page time."`
3. Click **Inject**. The instruction is placed in the global blackboard and incorporated into all agent prompts in the subsequent turn.

### 3. Checkpoint Branch Forking (MCTS Tree)
1. Open the **MCTS Derivation Tree** tile.
2. Select any historical node in the derivation tree.
3. Choose a specific author (or let a wildcard scholar lead) and enter an alternative hypothesis in the **Branch hypothesis / constraint** field.
4. Click **⑂ Fork Checkpoint**. The system branches deliberation from that exact checkpoint without resetting the project or burning past history.

---

## 9. Reading and Exporting the Final Publication

When Phase 5 completes, open the **Final Publication** tile. The paper is structured in two complementary sections:

### Part I: Plain Technical Summary (ASD-STE100)
* Written in controlled Simplified Technical English ($\le 25$ words per sentence, active voice).
* Outlines the physical problem, core hypotheses tested, multi-prover verification outcomes, and falsifiable experimental predictions without software jargon.

### Part II: Full Technical Physics Manuscript
* Formatted in publication-ready LaTeX.
* Contains complete derivations, symmetry considerations, boundary limits, and literature citations.
* Includes **Appendix A: Verification Scripts & Execution Logs**, containing the complete, reproducible `SymPy`, `Cadabra2`, or `Lean 4` code.

### Exporting
* Click **Download Markdown (.md)** to export the complete dual-format paper.
* The downloaded file can be compiled with Pandoc or standard LaTeX toolchains.

---

## 10. Session Persistence and Resumption

* **Automatic Persistence:** All world events, budget records, chalkboard snapshots, and MCTS checkpoints are written in real time to the database (**SQLite WAL** by default, or **PostgreSQL** in production).
* **Crash Resilience:** If a long deliberation is interrupted, open the **Run History** modal, select the session from the list, and click **Resume**. The system rehydrates the full derivation tree and exact remaining per-agent budget quotas.

---

## 11. End-to-End Advanced Research Walkthrough

Follow this step-by-step checklist when running a complex physics investigation:

```markdown
1. [ ] Configure Model Decorrelation:
       - Open "Research Team & Models".
       - Select "Frontier Decorrelated" or assign disjoint model families.
       - Ensure Dr. Pauli (Referee) is on an independent reasoning family.

2. [ ] Formulate Project Context:
       - Open "📁 Projects" -> "➕ New Project".
       - State target observables and dimensionless parameters in the Core Question.
       - Enumerate exact gauge and spacetime symmetries in Symmetries.
       - Detail boundary conditions and known limits (e.g. large-N, zero-temperature).

3. [ ] Configure Search & Budget:
       - Open "Launch Console".
       - Select your new Project.
       - Set Quota B = 50 or 100 for deep derivations.
       - Choose "UCT MCTS Tree" search mode with 2 or 3 Max Generations.

4. [ ] Supervise Deliberation:
       - Monitor live movements in the Spatial Map.
       - Inspect LaTeX derivations and step critiques on the Chalkboard.
       - Check prover logs in the Compute Lab during Phase 2.
       - Inject Chair Directives if agents drift from boundary constraints.

5. [ ] Synthesize & Export:
       - Review Part I STE-100 summary and Part II mathematical paper in "Final Publication".
       - Verify that all attached scripts in Appendix A passed symbolic execution.
       - Click "Download Markdown (.md)" for external archival and compilation.
```
