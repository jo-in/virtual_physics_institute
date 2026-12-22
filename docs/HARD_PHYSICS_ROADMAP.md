# Roadmap: Making Virtual Physics Institute Solve Hard Physics Problems

This roadmap outlines the 6 highest-leverage architectural upgrades needed to move Virtual Physics Institute (VPI) from solving stylized textbook/demo problems to making genuine, verifiable progress on **hard, research-grade physics problems**.

Each workstream is designed to be empirically validated using the evaluation and ablation harness ([`backend/evals/`](../backend/evals/__main__.py)) against single-model baselines (`baseline_single`, `baseline_retry`).

---

## Effort Summary

| # | Workstream | Priority | Depends On | Effort (Solo Engineer) | Effort (AI-Assisted in This Repo) | Risk | Status | Primary Unlock |
| :-: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **WS-1** | Numerical Sandbox (`scipy`/`mpmath`) + Interactive Compute REPL | P0 | — | 4–6 days | 1–1.5 days | Low–Med | `[x]` | Agents *compute* while deriving & numerically test formulas |
| **WS-2** | Phase 0 Frozen Physics Constraint Spec | P0 | WS-1 (partial) | 4–5 days | 1 day | Low | `[x]` | Non-gameable physical objective function for open problems |
| **WS-3** | Cross-Method Triangulation (Analytic vs. Formalism vs. Numeric) | P1 | WS-1, WS-2 | 3–4 days | 0.5–1 day | Low | `[x]` | High confidence on problems with no known answer key |
| **WS-4** | Verified Lemma Graph & Convention Registry | P1 | WS-1, WS-2 | 7–10 days | 2–3 days | Med–High | `[x]` | Breaks 6-step / 9k-char ceiling for multi-page derivations |
| **WS-5** | Deep arXiv LaTeX Source & Equation/Convention Extraction | P2 | — | 4–6 days | 1–1.5 days | Med | `[x]` | Grounds agents in actual paper equations & conventions |
| **WS-6** | Native Provers, Compute Rebalancing & Hard Benchmark Ladder | P1 (ongoing) | WS-1, WS-2 | 5–7 days | 1.5–2 days | Med | `[x]` | Real Lean/Cadabra proofs + 80% compute on math + empirical proof |
| | **Total** | | | **27–38 days** | **7–10 days** | | | |

---

## Detailed Workstreams

### WS-1: Numerical Physics Sandbox & Interactive Compute REPL
- **Effort:** 4–6 engineer-days (~1–1.5 days AI-assisted)
- **Goal:** Stop forcing agents to derive entire calculations in their heads in one JSON call, and enable numerical verification of analytical formulas.

#### Scope & Implementation Steps
1. **Expand Sandbox Capabilities Safely:**
   - [`pyproject.toml`](../pyproject.toml): Add `scipy` and `mpmath` to core dependencies and the `sandbox` dependency group.
   - [`backend/provers/sandbox.py`](../backend/provers/sandbox.py):
     - Add `scipy` and `mpmath` to `ALLOWED_MODULES`.
     - **Security invariant:** Explicitly block `scipy.io` and file-I/O helpers (`loadmat`, `savemat`, `mmread`, `mmwrite`, `wavfile`, `netcdf`, `arff`, `fortranfile`) in `FORBIDDEN_NAMES` / submodule checks so `scipy` cannot weaken sandbox file isolation.
     - Replace hard-coded `timeout_seconds=5.0` calls with configurable per-prover/phase timeouts (`VPI_SYMPY_TIMEOUT_SECONDS`, default `15.0`; `VPI_NUMERIC_TIMEOUT_SECONDS`, default `30.0`; `VPI_LEAN_TIMEOUT_SECONDS`, default `45.0`).
2. **Interactive Multi-Turn Compute Scratchpad (REPL Loop):**
   - Create `backend/provers/scratchpad.py`: bounded sandbox execution loop (`run_compute_step`) allowing an agent up to `K` (default `3`, configurable) exploratory Python/SymPy/SciPy calls *during* Phase 1 derivation and MCTS/Beam/Halving refinement, inspecting exact stdout (series expansions, integrals, eigenvalues, numerical ODE residuals) before committing its structured proposal JSON.
   - Wire into [`backend/orchestrator/phases.py`](../backend/orchestrator/phases.py), [`backend/orchestrator/mcts_runner.py`](../backend/orchestrator/mcts_runner.py), and [`backend/orchestrator/search_runners.py`](../backend/orchestrator/search_runners.py), charging every scratchpad turn against [`BudgetGuard`](../backend/budget.py).
3. **Verification & Exit Criteria:**
   - Unit tests confirming `scipy.io` escapes are rejected statically and scratchpad turn caps respect `BudgetGuard`.
   - Integration test solving a nonlinear ODE/eigenvalue physics problem where an agent computes numerical reference points with `scipy.integrate` and validates an asymptotic formula against them.

---

### WS-2: Phase 0 Frozen Physics Constraint Spec
- **Effort:** 4–5 engineer-days (~1 day AI-assisted)
- **Goal:** Separate "who defines the physics tests" from "who proposes the formula," even on open problems with no known closed-form answer.

#### Scope & Implementation Steps
1. **Constraint Spec Schema & Compiler:**
   - Create `backend/orchestrator/constraint_spec.py` defining `PhysicsConstraintSpec`:
     - `conventions`: explicit metric signature (`(+,-,-,-)` vs `(-,+,+,+)`), natural units, Fourier $2\pi$ factors, renormalization scheme.
     - `target_symbol_contract`: `RESULT_EXPR` variable + required SymPy symbols.
     - `checks`: independent executable SymPy/SciPy checks categorized by type (`dimensional`, `symmetry`, `limit`, `positivity_causality`, `empirical_bound`).
   - Add **Phase 0 (`SPEC_FORMALIZATION`)** or a pre-Phase-1 step in [`backend/orchestrator/session.py`](../backend/orchestrator/session.py) and [`backend/orchestrator/phases.py`](../backend/orchestrator/phases.py):
     - `Dr. Emmy Noether` + `Dr. Vera Rubin` draft `PhysicsConstraintSpec` from the problem statement and pinned literature; `Dr. Wolfgang Pauli` audits it; once finalized (or approved by the Seminar Chair), the spec is **frozen** for the entire session.
2. **Mechanical Spec Evaluation Across Search:**
   - Reuse the AST assertion-stripping + symbol-assumption normalization pattern from [`backend/evals/grader.py`](../backend/evals/grader.py) to execute every proposal's `RESULT_EXPR` against the frozen `PhysicsConstraintSpec`.
   - Record `spec_pass_rate` (`passed_checks / total_checks`) on `VerificationArtifact` ([`backend/schemas.py`](../backend/schemas.py)) and make it the **primary reward term** in [`backend/mcts.py`](../backend/mcts.py) (`compute_proposal_reward`) and Beam/Sequential Halving selection ([`backend/orchestrator/search_runners.py`](../backend/orchestrator/search_runners.py)).
3. **UI Surface (Optional):**
   - Expose `constraint_spec` in session snapshots and display the frozen check matrix in [`static/js/chalkboard.js`](../static/js/chalkboard.js) so the Chair can inspect or adjust constraints before launching Phase 1.
4. **Verification & Exit Criteria:**
   - Integration tests proving a proposal that passes its own self-test but violates a Phase 0 limit/symmetry check fails mechanically and ranks below a spec-passing proposal across MCTS, Beam Search, and Sequential Halving.

---

### WS-3: Cross-Method Triangulation
- **Effort:** 3–4 engineer-days (~0.5–1 day AI-assisted)
- **Goal:** Establish genuine physical confidence on open problems by requiring independent derivations via orthogonal formalisms + numerical computation to agree mechanically.

#### Scope & Implementation Steps
1. **Method-Assigned Proposer Tracks:**
   - Extend [`backend/orchestrator/prompts.py`](../backend/orchestrator/prompts.py) and [`backend/orchestrator/roles.py`](../backend/orchestrator/roles.py) so Phase 1 assigns distinct **methodologies** (not just personas):
     - *Track A:* Analytical / Perturbative derivation (e.g., path integral, saddle point, RG flow)
     - *Track B:* Orthogonal Formalism (e.g., canonical quantization, dispersion relation, symmetry bootstrap, holographic dual)
     - *Track C:* Direct Numerical Solver (`scipy`/`mpmath` ODE/PDE/quadrature/exact diagonalization)
   - All tracks target the shared `RESULT_EXPR` / observable contract from WS-2.
2. **Automated Cross-Agreement Engine:**
   - Create `backend/orchestrator/triangulation.py`:
     - Runs sandboxed pairwise equivalence checks across surviving `VERIFIED` proposals from different tracks:
       - **Symbolic agreement:** `simplify(expr_A - expr_B) == 0` (after symbol-assumption normalization).
       - **Numerical agreement:** evaluates `expr_A` against numerical Track C across $N$ valid parameter points (`rel_err < 1e-6`).
     - Add a top trust tier in [`backend/schemas.py`](../backend/schemas.py): `TRIANGULATED_VERIFIED` (passes frozen spec + corroborated across $\ge 2$ orthogonal methods).
     - Emit `"triangulation_completed"` event with the agreement matrix, and automatically inject any discrepancy as a `FATAL` critique into Phase 3 adversarial debate.
3. **Verification & Exit Criteria:**
   - Integration tests covering both agreement (`TRIANGULATED_VERIFIED` upgrade) and disagreement (automatic Phase 3 `FATAL` critique pinpointing the failing parameter point).

---

### WS-4: Verified Lemma Graph & Convention Registry
- **Effort:** 7–10 engineer-days (~2–3 days AI-assisted)
- **Goal:** Break the `BLACKBOARD_MAX_STEPS = 6` / `BLACKBOARD_CHAR_BUDGET = 9000` ceiling so VPI can execute multi-page, multi-stage derivations without losing signs, conventions, or intermediate results.

#### Scope & Implementation Steps
1. **Persistent Lemma DAG & Convention Store:**
   - Create `backend/lemma_graph.py` with schemas:
     - `ConventionRegistry`: immutable key-value conventions (metric signature, units, group constants, symbol definitions).
     - `LemmaNode`: `lemma_id`, `depends_on: list[str]`, `statement`, `latex`, `exported_expr_name`, `sympy_code`, `verification_status`, `trust_level`.
   - Add SQLite/PostgreSQL migration `migrations/012_lemma_graph.sql` and repository methods in [`backend/persistence.py`](../backend/persistence.py).
2. **Decomposition & Dependency-Aware Execution:**
   - Add a **Decomposition Planner** step that breaks complex problems into a 3–8 node Lemma DAG (selectable via `derivation_mode="lemma_dag"`).
   - Downstream lemmas receive **only their direct dependency lemmas + the `ConventionRegistry`** (exact, bounded context) and automatically prepend verified upstream SymPy definitions when running in the sandbox.
3. **Lemma-Level Tree Search:**
   - Adapt [`backend/mcts.py`](../backend/mcts.py) and [`backend/orchestrator/mcts_runner.py`](../backend/orchestrator/mcts_runner.py) so search explores alternative proofs/ansätze for a *failing or low-confidence lemma* instead of rewriting the entire derivation from scratch.
4. **Verification & Exit Criteria:**
   - Unit tests for DAG topological ordering, cycle rejection, and convention injection.
   - Integration test completing a 4-stage chained derivation where each lemma imports verified upstream expressions while staying well within prompt budgets.

---

### WS-5: Deep Literature Grounding (arXiv LaTeX Source & Equation Extraction)
- **Effort:** 4–6 engineer-days (~1–1.5 days AI-assisted)
- **Goal:** Replace 180-character abstract snippets with actual equations, definitions, conventions, and numerical tables from pinned arXiv papers.

#### Scope & Implementation Steps
1. **SSRF-Safe arXiv TeX Source Fetcher & Parser:**
   - Create `backend/latex_extractor.py`:
     - Fetches `https://arxiv.org/e-print/<arxiv_id>` using the SSRF-guarded fetcher in [`backend/paper_resolver.py`](../backend/paper_resolver.py).
     - **Security caps:** Max compressed download size (`5 MB`), in-memory `tarfile`/`gzip` extraction only (never writes untrusted paths to disk), max decompressed TeX size (`2 MB`), `.tex` files only.
     - Extracts:
       - Numbered/display equations (`equation`, `align`, `gather`, `\[...\]`) with surrounding context and `\label{...}`.
       - Section titles and convention/notation paragraphs.
       - Numeric tables (`tabular`) and key empirical bounds.
2. **Indexed On-Demand Paper Lookup:**
   - Persist extracted structured chunks per pinned reference (`migrations/013_reference_extractions.sql`, gracefully falling back to abstract when source is unavailable).
   - Expose `query_reference_equations(query, top_k=6)` for Phase 0 (Constraint Spec), Phase 1 (Brainstorm), and Phase 2 (Referee Audit) so agents cite exact equation numbers and conventions from real papers.
3. **Verification & Exit Criteria:**
   - Unit tests with fixture `.tex` tarballs covering equation/label extraction, convention capture, and malformed/oversized tar-bomb rejection.

---

### WS-6: Native Provers, Compute Rebalancing & Hard Benchmark Ladder
- **Effort:** 5–7 engineer-days (~1.5–2 days AI-assisted)
- **Goal:** Remove prover ceilings, concentrate LLM spend on actual math rather than ceremony, and empirically prove every upgrade raises solve rate.

#### Scope & Implementation Steps
1. **Compute Rebalancing ([`backend/budget.py`](../backend/budget.py), [`backend/orchestrator/session.py`](../backend/orchestrator/session.py)):**
   - Add an optional phase/role-weighted budget policy (`budget_policy="compute_heavy"` alongside `"equal"`) allocating ~75–80% of LLM calls to Phase 0 formalization, Phase 1+REPL derivation, Phase 2 repair/adversarial checks, and search expansions, while keeping Phase 3/4/5 lean (including optional STE-100 skipping during eval/research runs).
   - Support assigning frontier reasoning models (`o3`/`o4-mini`, `gemini-2.5-pro`, `claude-sonnet/opus` extended thinking, `deepseek-reasoner`) to derivation & adversarial verification roles, and faster/cheaper models to formatting/summarization.
2. **Real Native Prover Enablement:**
   - Harden [`scripts/setup_native_provers.sh`](../scripts/setup_native_provers.sh) and [`Dockerfile.sandbox`](../Dockerfile.sandbox) to optionally bundle **native Lean 4 + PhysLean** and **native Cadabra2**, plus add an integration smoke test validating native execution when binaries are installed.
3. **3-Tier Hard Physics Benchmark Ladder (`backend/evals/cases_hard.py`):**
   - Expand [`backend/evals/`](../backend/evals/cases.py) with 12–15 genuinely hard cases across 3 tiers:
     - **Tier 1 (Graduate Quals):** 1-loop QED vacuum polarization, Coleman–Weinberg effective potential, Kerr ISCO radius, 2D Ising Onsager critical temperature.
     - **Tier 2 (Blind arXiv Reproduction):** Hold out the final formula from real published papers (e.g., RG beta functions, holographic entanglement entropy intervals, EFT Wilson coefficients); supply the problem and conventions without the answer and grade against the paper's exact formula.
     - **Tier 3 (Numerical-Oracle Hard Problems):** Problems requiring `scipy`/`mpmath` oracles (e.g., anharmonic oscillator $V(x) = x^2 + \lambda x^4$ eigenvalues, Lane–Emden polytrope roots, black-hole quasinormal mode frequencies).
   - Run `python -m backend.evals` comparing `baseline_single` vs `baseline_retry` vs VPI after **each** workstream; keep only changes that measurably raise solve rate or lower false positives per dollar.

---

## Phased Delivery Milestones

| Milestone | Included Workstreams | Target Outcome | Estimated Effort |
| :--- | :--- | :--- | :---: |
| **Phase A — Compute & Falsification Core** | **WS-1** + **WS-2** + **WS-6 (Tier 1–3 evals)** | Agents compute interactively with SymPy/SciPy/mpmath and are judged against a frozen Phase 0 Physics Constraint Spec; measured on hard benchmarks. | ~10–13 eng-days (~2.5–3.5 days AI-assisted) |
| **Phase B — Open-Problem Confidence & Scale** | **WS-3** + **WS-4** | Orthogonal cross-method triangulation (`TRIANGULATED_VERIFIED`) + Verified Lemma DAG for multi-page derivations. | ~10–14 eng-days (~2.5–4 days AI-assisted) |
| **Phase C — Deep Literature & Formal Provers** | **WS-5** + **WS-6 (Native Lean/Cadabra + Compute Rebalancing)** | Agents extract real equations/conventions from arXiv LaTeX sources, run native Lean 4/Cadabra2, and concentrate spend on math. | ~7–11 eng-days (~2–2.5 days AI-assisted) |

---

## Gating Rule
Every workstream must demonstrate a measurable improvement on [`backend/evals/`](../backend/evals/__main__.py) (higher `ground_truth_pass_rate`, lower `false_positive_rate`, or better `passes_per_usd` relative to `baseline_retry`) before moving to the next phase.
