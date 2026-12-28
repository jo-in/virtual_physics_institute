# Virtual Institute of Bio Engineering (VIBE) — Architecture & Implementation Plan

This plan details how to build out the **Virtual Institute of Bio Engineering (VIBE)** spanning **molecular biology, biochemistry, cellular biology, virology, and immunology** inside the existing `packages/vibe-bio/` domain plugin of the `virtual_physics_institute` 5-package `uv` workspace.

> [!WARNING]
> **Epistemic Scope — DBTL Co-Pilot, Not a Researcher Replacement:** Passing computational, database, and citation checks proves a hypothesis is *internally consistent and grounded in public records* — **not** that it holds in a living cell. Public databases carry strong positive-result bias and lack private lab context, hidden quantitative state (PTMs, local concentrations, crowding, cell-line drift), and negative experiments. VIBE is designed as a **skeptical Design–Build–Test–Learn (DBTL) co-pilot** that surfaces contradictions, parameter fragility, confounders, and compact validation decisions for human researchers.

> [!NOTE]
> **Updated for the 5-Package Workspace Architecture:** Earlier drafts of this plan proposed forking `virtual_physics_institute` and introducing a new `backend/domain/adapter.py` (`DomainAdapter`). That architectural split is **already implemented**. VIBE is built directly in `packages/vibe-bio/` on top of `agentic-science-core` and `agentic-science-sandbox`.

---

## 1. Executive Summary & Current Repo Baseline

The repository is already organized as a 5-package `uv` workspace (`packages/*`):
- **`packages/agentic-science-sandbox/`** (`asc-sandbox`): Zero-egress AST/subprocess/container verification runtime, `SandboxProfile`, and `SandboxVerifierRegistry` (PEP 621 `agentic_science.sandbox_verifiers` entry points).
- **`packages/agentic-science-core/`** (`asc-server`): Domain-agnostic FastAPI app, `DomainPlugin` / `DomainManifest` / `SafetyPolicyGate` contracts (`contracts.py`), 6-phase + UCT MCTS / Beam / Sequential Halving orchestrator, LLM routing, budget guards, SQLite/PostgreSQL persistence with `table_prefix`, migrations `001`–`017` (including `<prefix>safety_audit`), and bundled zero-build `static/` UI.
- **`packages/vpi-physics/`** (`vpi-server`): Reference `DomainPlugin` implementation (`PhysicsDomainPlugin`).
- **`packages/vibe-bio/`** (`vibe-server`): Installable VIBE domain plugin **scaffold already in place**.
- **`packages/vci-chemistry/`** (`vci-server`): Chemistry scaffold.

### What Already Exists in `packages/vibe-bio/`

| File | Current Status |
| :--- | :--- |
| [pyproject.toml](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/pyproject.toml) | Entry points registered for `agentic_science.domains` (`vibe`) and `agentic_science.sandbox_verifiers` (`vibe`); CLI script `vibe-server`. |
| [plugin.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/plugin.py) | Minimal v0 `VibeDomainPlugin` with `manifest`, `safety_gate`, `sandbox_profile`, 3-agent `default_roster()`, `role_fallbacks()`, and empty `preset_scenarios()`. |
| [safety.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/safety.py) | Fail-closed `BiosafetyPolicyGate` with NFKC normalization, depth/character caps, and a minimal 6-term regex redline stub. |
| [sandbox_plugin.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/sandbox_plugin.py) | Registers `vibe_stub` returning `UNAVAILABLE`. |
| [Dockerfile.sandbox](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/Dockerfile.sandbox) | Layers `vibe-bio` onto `asc-sandbox-base` with non-root `65532:65532` and zero-core/zero-HTTP assertions; does not yet install `biopython`, `rdkit`, or `cobra`. |

### What Is Reused As-Is (Core & Sandbox)

Do **not** re-implement or fork these components; consume them via `DomainPlugin`:
- **LLM routing & decorrelation:** `agentic_science_core/llm_provider.py`
- **Budgets & run limits:** `agentic_science_core/budget.py`, `run_limits.py`
- **Persistence, workers & pub/sub:** `agentic_science_core/persistence.py`, `worker.py`, `pubsub.py`, migrations `001`–`017` (audit table `<prefix>safety_audit` already exists for `vibe_safety_audit`)
- **Auth, security & observability:** `agentic_science_core/security.py`, `oidc.py`, `auth_sessions.py`, `metrics.py`, `logging_config.py`
- **Search & checkpointing:** `agentic_science_core/mcts.py`, `orchestrator/mcts_runner.py`, `orchestrator/search_runners.py`
- **Sandbox transport & REPL:** `agentic_science_sandbox/sandbox.py`, `server.py`, `scratchpad.py`, `agentic_science_core/remote_client.py`
- **Core UI shell & SSE:** `agentic_science_core/app.py`, `static/js/{api,chalkboard,main,map,mcts,report,sse,state}.js`

---

## 2. Target System Topology

```mermaid
flowchart TB
    subgraph Client["Browser Client (Core Zero-Build Shell + Plugin JS)"]
        UI_Core["Core UI Shell (api, sse, state, mcts, map, chalkboard, report)"]
        UI_Bio["Plugin UI: packages/vibe-bio/src/vibe_bio/static/domain_bio.js (/static/domain/domain_bio.js)"]
    end

    subgraph Server["FastAPI Backend (agentic-science-core + VibeDomainPlugin)"]
        API["REST + SSE Endpoints (app.py)"]
        Core["Reused Core: Auth/OIDC, BudgetGuard, Persistence (vibe_*), MCTS/Beam/Halving, Safety Audit"]
        Plugin["VibeDomainPlugin (Roster, Prompts, BioConstraintSpec, MechanismDAG, Triangulation, Verifiers)"]
        Safety["BiosafetyPolicyGate (Phase 0 / Phase 2 / Phase 5 -> vibe_safety_audit)"]
        LLM["Pooled & Decorrelated LLM Gateway (llm_provider.py)"]
    end

    subgraph IsolatedExec["Zero-Egress Code Execution (internal: true)"]
        Sandbox["vibe-sandbox Container (asc-sandbox + ASC_SANDBOX_PLUGIN=vibe, non-root 65532:65532, AST-filtered)"]
    end

    subgraph Knowledge["Read-Only Bio Knowledge & Literature Gateway (SSRF-Hardened + Local Cache)"]
        LitGW["Literature Client: PubMed / Europe PMC / bioRxiv / medRxiv / OpenAlex / ClinicalTrials.gov"]
        KBGW["Entity, Omics & ML Oracle Gateway: UniProt / HGNC / Ensembl / PDB / AlphaFold / GTEx / HPA / gnomAD / ClinVar / PubChem / ChEMBL / Reactome / STRING"]
        Cache["Local SQLite / Redis Response Cache + Offline CI Fixtures"]
    end

    UI_Core & UI_Bio -->|"REST + SSE (Last-Event-ID)"| API
    API --> Core
    Core --> Plugin
    Core --> Safety
    Core --> LLM
    Plugin -->|"X-Sandbox-Token (No Egress)"| Sandbox
    Plugin -->|"Structured Entity & Citation Queries"| LitGW & KBGW
    LitGW & KBGW --> Cache
```

> [!IMPORTANT]
> **Strict Isolation Boundary:** `vibe-sandbox` MUST remain completely network-isolated (`internal: true`, read-only filesystem, non-root `65532:65532`, zero `httpx`/`fastapi`/`dotenv`/`agentic_science_core` imports), matching `asc-sandbox-base` and [Dockerfile.sandbox](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/Dockerfile.sandbox). Route all external database and literature lookups through a separate, SSRF-hardened, read-only **Bio Knowledge & Literature Gateway** with local caching and offline CI fixtures.

---

## 3. Contract & Scaffold Gap Inventory

Before VIBE can execute Phase 0–5 end-to-end like [PhysicsDomainPlugin](file:///Users/work/Antigravity/virtual_physics_institute/packages/vpi-physics/src/vpi_physics/plugin.py), the following gaps in `packages/vibe-bio/` must be closed:

### A. Missing `DomainPlugin` Runtime Hooks
`VibeDomainPlugin` currently implements only the minimal v0 properties (`manifest`, `safety_gate`, `sandbox_profile`, `default_roster`, `role_fallbacks`, `preset_scenarios`). It still needs:
- **Verification & Toolchains:** `verify_proposal(...)`, `detect_toolchains()`, `apply_verification_strength(...)`
- **Literature & Extraction:** `fetch_literature(...)`, `fetch_literature_ex(...)`, `extract_reference_source(...)`, `format_literature_grounding(...)`, `deserialize_reference_extraction(...)`
- **Payloads & Scoring:** `block_fields()`, `json_schemas()`, `score_proposal_reward(...)`
- **Phase 0 Constraint Spec:** `validate_constraint_spec(...)`, `deserialize_constraint_spec(...)`, `build_phase0_spec_system_prompt(...)`, `build_phase0_spec_prompt(...)`, `parse_constraint_spec(...)`, `evaluate_constraint_spec_async(...)`
- **Triangulation:** `assign_methodology_tracks(...)`, `methodology_track_instruction(...)`, `run_triangulation_async(...)`
- **Evidence / Mechanism DAG:** `deserialize_evidence_dag(...)`, `build_lemma_plan_prompt(...)`, `parse_lemma_plan_payload(...)`, `build_lemma_prove_prompt(...)`, `verify_lemma_node_async(...)`
- **Reports, Scenarios, Seeds & UI:** `is_preset_scenario(...)`, `get_blueprint(...)`, `get_custom_scaffold(...)`, `build_ste100_fallback(...)`, `build_paper_fallback(...)`, `seed_defaults(...)`, `static_dir()`, `extra_routers(...)`, `extra_migrations()`

> [!NOTE]
> **Physics-Named Core Parameters:** `verify_proposal(...)` in `PhysicsDomainPlugin` currently receives physics-named kwargs (`sympy_code`, `cadabra_code`, `lean4_code`). Map those cleanly inside `VibeDomainPlugin.verify_proposal(...)` for v1, or generalize the orchestrator signature in a small follow-up refactor.

### B. Sandbox Security & Dependency Gaps
- **Over-broad `SandboxProfile`:** [plugin.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/plugin.py#L64-L69) currently sets `allowed_modules={"math", "statistics", "json", "numpy", "scipy", "Bio", "cobra"}` with **empty `forbidden_submodules` and `forbidden_names`**, and omits `sympy`, `mpmath`, and `rdkit`. Because [sandbox.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/agentic-science-sandbox/src/agentic_science_sandbox/sandbox.py#L347) enforces per-domain `SandboxProfile` overrides directly, populate:
  - **`allowed_modules`:** `math`, `statistics`, `json`, `numpy`, `scipy`, `sympy`, `mpmath`, `Bio.Seq`, `Bio.SeqUtils`, `Bio.Data`, `rdkit`, `rdkit.Chem`, `rdkit.Chem.Descriptors`, `rdkit.Chem.rdMolDescriptors`, `cobra` (restrict top-level `Bio` unless needed).
  - **`forbidden_submodules`:** `Bio.Entrez`, `Bio.Blast`, `Bio.ExPASy`, `Bio.PDB.PDBList`, `Bio.SeqIO`, `cobra.io`, `rdkit.Chem.rdmolfiles`, plus existing core blocks (`scipy.io`, `scipy.datasets`, `numpy.f2py`, `numpy.ctypeslib`, `numpy.testing`, `sympy.printing.preview`, `sympy.utilities.runtests`, `sympy.interactive`).
  - **`forbidden_names`:** `MolFromMolFile`, `MolFromPDBFile`, `MolToMolFile`, `SDMolSupplier`, `SDWriter`, `read_sbml_model`, `write_sbml_model`, `load_json_model`, `save_json_model`.
  - **Runtime env locks:** Keep `OPENBLAS_MAIN_FREE=1`, `VECLIB_MAXIMUM_THREADS=1`, single-thread BLAS/OMP caps, and `prctl(PR_SET_DUMPABLE, 0)`.
- **Stub verifier:** Replace `vibe_stub` in [sandbox_plugin.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/sandbox_plugin.py) with real registered verifier handlers (keeping `vibe_bio.sandbox_plugin` free of `agentic_science_core`, `fastapi`, `httpx`, and `dotenv`).
- **Docker image dependencies:** Extend [Dockerfile.sandbox](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/Dockerfile.sandbox) to install `scipy`, `sympy`, `numpy`, `mpmath`, `biopython`, `rdkit`, and (if included in v1) `cobra`. Note that `rdkit` is a large C++ wheel and `cobra` pulls in LP solvers (`optlang`/`swiglpk`), so verify image size, build time, and cold-start latency early.

### C. Spec Mismatches to Reconcile (Plan vs. Current Scaffold)

| Area | Plan Target | Current `vibe-bio/plugin.py` Scaffold | Action Needed |
| :--- | :--- | :--- | :--- |
| **Zones** | `bio_library`, `pathway_board`, `insilico_lab`, `scholars_commons`, `podium` | `lit_vault`, `seq_design`, `sim_bench`, `bio_commons`, `ibc_review` | Pick one canonical set (see Section 8). |
| **Rubric axes** | `mechanistic_plausibility`, `quantitative_thermodynamic_rigor`, `empirical_kb_grounding`, `experimental_falsifiability` | `biological_viability`, `experimental_feasibility`, `biosafety_compliance`, `novelty` | Pick one canonical set; note biosafety is primarily a **hard gate**, not just a weighted score. |
| **Default roster** | 6 agents (4 specialists + 2 roaming scholars) | 3 agents (`protein_engineer`, `comp_biologist`, `biosafety_officer`) | Expand to 6 agents if desired (or keep 3 for initial pilot). |
| **Frontend module** | Edit `static/js/{map,chalkboard,report}.js` directly | `frontend_module_url=None` | Add `packages/vibe-bio/src/vibe_bio/static/domain_bio.js` (`frontend_module_url="/static/domain/domain_bio.js"`). Do **not** alter `EXPECTED_JS_MODULES` in core tests. |
| **Audit table** | New `vibe_biosafety_audit` table | Migration `017_domain_id_and_safety_audit.sql` already creates `<prefix>safety_audit` | Reuse `vibe_safety_audit` — no duplicate migration needed. |

---

## 4. The Epistemic Shift: 3-Pillar Bio-Verification Suite

To preserve VPI's anti-hallucination guarantee, replace the physics Tri-Prover Suite with a **3-Pillar Bio-Verification Suite** inside `packages/vibe-bio/src/vibe_bio/verifiers/`:

### Pillar 1 — Quantitative Bio-Modeling & Sensitivity Sandbox (`bio_compute_verifier.py`)
Runs inside `vibe-sandbox` via `agentic_science_sandbox`:
- Enzyme kinetics (Michaelis–Menten, Hill cooperativity, competitive/allosteric inhibition), host–pathogen and immune-response ODEs (`scipy.integrate.solve_ivp`), stoichiometric & flux balance analysis (`cobra`), reaction thermodynamics ($\Delta G^\circ$, mass/charge conservation), sequence/ORF/motif/primer properties (`Bio.Seq`, `Bio.SeqUtils`), molecular validity and physicochemical descriptors (`rdkit.Chem`, `Descriptors`), and statistical power assertions.
- **Parameter Sensitivity & Identifiability (Required):** Point-estimate ODEs alone are insufficient. Scripts must run parameter sweeps or Monte Carlo / Sobol sensitivity checks over plausible literature ranges (e.g., ±5–10× on unmeasured rate/binding constants). Hypotheses whose conclusions flip under plausible uncertainty are flagged `FRAGILE_TO_UNKNOWNS` to identify *which constant the lab should measure first*.

### Pillar 2 — Deterministic Entity, Sequence, Pathway & Omics Grounding (`bio_kb_verifier.py`)
Executes outside the code-execution sandbox via the cached, read-only **Bio Knowledge & Oracle Gateway** (with offline fixtures for CI):
1. **Protein & Residue Verification (UniProt / Ensembl / HGNC):** Confirm accession exists for the declared `ncbi_taxid`, and for any point mutation (e.g., `P01116:G12D`), assert `sequence[pos - 1] == ref_aa`.
2. **Taxonomy & Anatomy Verification (NCBI Taxonomy / Uberon / Cell Ontology):** Confirm organism, tissue, and cell type resolve to valid ontology IDs and flag cross-species incompatibilities.
3. **Small-Molecule Grounding (PubChem / ChEMBL + RDKit):** Canonicalize SMILES, verify formula/valence, check PAINS/Brenk alerts, and confirm cited ChEMBL/PubChem IDs match the claimed compound.
4. **Structure, Pathway & Multi-Omics Priors (PDB / AlphaFold DB / Reactome / STRING / GTEx / HPA / gnomAD / ClinVar):** Verify PDB/AlphaFold IDs match the target UniProt entry; confirm tissue/cell-type expression and known variant/disease context; confirm established pathway edges or require explicit `evidence_grade="HYPOTHESIZED"` tags for novel edges. Where available, expose pinned read-only ML/structural priors (e.g., AlphaFold confidence/pLDDT, conservation/MSA) via the gateway rather than running heavy models inside the CPU sandbox.

### Pillar 3 — Citation, Confounder-Rigor & Biosafety Gate (`bio_rigor_gate.py`)
1. **Citation & Contradiction Check:** Verify every cited PMID, PMCID, or DOI resolves via PubMed / Europe PMC / OpenAlex; optionally verify attributed claims against abstract/full-text XML and explicitly surface conflicting literature (`CONTESTED_IN_LITERATURE`).
2. **Confounder & Experimental Falsification Gate:** Beyond checking for named controls, require the Referee to identify the **#1 non-mechanistic artifact** that could produce the exact expected readout (e.g., cytotoxicity confounding a reporter, antibody cross-reactivity, promoter silencing, media evaporation) and pair it with a specific **disambiguating control**, realistic replicate/power plan, and explicit **go/no-go abort threshold**.
3. **Biosafety Policy Gate:** Hard fail-closed screening via `BiosafetyPolicyGate` (Section 6).

### Honest Provenance Tiers & MCTS Reward Shaping
Labels describe *what was actually checked* — never implying experimental biological truth:
- `UNVERIFIED` — No executable quantitative or KB checks passed.
- `SELF_VERIFIED_WEAK` — Trivial assertions or uncoupled script variables.
- `MODEL_CONSERVATION_CHECKED` — Quantitative bio-modeling script ran and passed mass/charge/unit checks, but KB grounding or sensitivity analysis is incomplete.
- `FRAGILE_TO_UNKNOWNS` — Model runs, but qualitative conclusion flips under plausible uncertainty on unmeasured parameters.
- `CONSISTENT_WITH_PUBLIC_KB` — Passed Pillar 1 (quantitative model) **and** Pillar 2 (100% canonical entity/residue/SMILES/expression grounding) **and** Pillar 3 (citations + confounder controls + biosafety).
- `UNCERTAINTY_QUANTIFIED` — Survived parameter-sensitivity sweeps and Referee confounder stress-testing without flipping its core prediction.
- `CONTESTED_IN_LITERATURE` — Validly grounded, but cited or retrieved evidence conflicts across papers, cell lines, or species.
- `TRACKS_CONVERGED_IN_SILICO` — Two or more distinct in-silico methodology tracks converged on `RESULT_METRIC` (treated as *hypothesis prioritization*, **not** independent experimental corroboration, because LLM tracks share correlated training priors).

Any `FAILED` pillar (fabricated residue, invalid SMILES, broken mass balance, missing disambiguating control, or biosafety violation) applies a hard gate penalty and prunes the branch before rubric voting.

---

## 5. Domain Data Schemas & `frozen_checks` Contract

Keep domain-specific models inside `packages/vibe-bio/src/vibe_bio/schemas.py` (or dedicated submodules matching `vpi-physics`):
- `CanonicalBioEntity`: `entity_type`, `symbol_or_name`, `registry` (`UniProt`, `HGNC`, `Ensembl`, `PubChem`, `ChEMBL`, `PDB`, `NCBI_Tax`, `Uberon`, `CL`, `Reactome`), `accession`, `mutations`, `smiles`.
- `BioConstraintSpec`: Frozen Phase 0 contract with `title`, `ncbi_taxid`, `organism_name`, `tissue_uberon_id`, `cell_type_cl_id`, `compartment`, `canonical_entities`, `physiological_bounds`, `target_observable`, `target_variable="RESULT_METRIC"`, `frozen_checks: list[BioFrozenCheck]`, `frozen=True`, `authored_by`.
- **Typed `BioFrozenCheck` (closing the untyped-dict gap):** Each check should declare:
  - `check_id: str`
  - `category`: `"stoichiometry_mass_balance" | "thermodynamics_kinetics" | "sequence_residue_grounding" | "entity_ontology_grounding" | "assay_control_rigor" | "biosafety"`
  - `code_or_rule: str` (Python assertion expression for Pillar 1 or structured matcher spec for Pillar 2/3)
  - `comparison`: `"exact" | "sign" | "relative_tol" | "range"` with `tolerance: float | None` (used consistently for both Phase 0 spec checks and cross-track triangulation agreement on `RESULT_METRIC`)
  - `severity`: `"ERROR" | "WARNING"`
- `MechanismStepNode` (`MechanismDAG` implementing `EvidenceDAGProtocol`): `step_id`, `stage` (`molecular_event` | `cellular_pathway` | `physiological_phenotype` | `assay_readout`), `title`, `statement`, `depends_on`, `entities_involved`, `evidence_grade` (`ESTABLISHED` | `INFERRED` | `HYPOTHESIZED`), `supporting_citations`, `quantitative_code`, `verification_status`, `trust_level`.
- `ExperimentalValidationPlan`: `assay_type`, `model_system`, `perturbation`, `positive_control`, `negative_control`, `dominant_confounder`, `disambiguating_control`, `quantitative_readout`, `falsification_criterion`, `abort_threshold`, `replicates_and_power`, `estimated_cost_time_note`.
- **DBTL Decision Card & Private Lab Data (High-Value Deliverable Upgrade):** Rather than ending only in a polished paper narrative, surface:
  1. **Contradictions & Open Unknowns** (conflicting literature/cell-line data and `FRAGILE_TO_UNKNOWNS` parameters),
  2. **Top 3 Failure Modes** (expression, toxicity, isoform mismatch, steric clash, feedback compensation),
  3. **Next Smallest Decisive Experiment** ranked by expected information gain ÷ cost/time,
  4. **Private Lab Data Attachment** (future/incremental CSV schema for EC50/IC50 tables, pass/fail construct logs, and *negative results*) to update priors across DBTL rounds.

---

## 6. Biosafety & Biosecurity Architecture

> [!CAUTION]
> Because VIBE explicitly covers **virology and immunology**, biosafety MUST remain a **deterministic, fail-closed programmatic gate** persisted to `vibe_safety_audit` (already created by core migration `017_domain_id_and_safety_audit.sql`).

### Existing Foundation in [safety.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/safety.py)
Already provides NFKC Unicode normalization, control/format char stripping, recursion/character limits, and fail-closed `SafetyVerdict.BLOCK` on errors across Phases 0, 2, and 5.

### Planned Upgrades Beyond the Regex Stub
1. **NCBI TaxID & Regulated Pathogen/Toxin Blocklist:** Reject sessions or proposals referencing restricted taxa/toxins with actionable protocol requests.
2. **Structured `ExperimentalValidationPlan` Screening:** Inspect protocol fields for gain-of-function optimization (enhanced virulence, transmissibility, host range, stability, or immune/vaccine escape), reverse-genetics rescue, culturing, or aerosolization instructions, and nucleic-acid screening evasion.
3. **Rule Versioning & Auditability:** Record specific `rule_id`s (e.g., `vibe-taxid-block`, `vibe-protocol-gof`, `vibe-screening-evasion`) into `vibe_safety_audit`.
4. **Optional Secondary Safety-Model Pass:** If enabled, fail closed (`BLOCK` / `UNAVAILABLE`) when unreachable.

---

## 7. Phased Implementation Roadmap (Vertical Slices in `packages/vibe-bio/`)

### Phase 1 — Align Plugin Contracts & Harden Sandbox (Pillar 1)
1. Reconcile canonical zones, rubric axes, and roster in [plugin.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/plugin.py).
2. Lock down `SandboxProfile` (`allowed_modules`, `forbidden_submodules`, `forbidden_names`) and add AST security unit tests proving `Bio.Entrez`, `Bio.Blast`, `cobra.io`, `SDMolSupplier`, etc. are rejected.
3. Replace `vibe_stub` in [sandbox_plugin.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/sandbox_plugin.py) with real Python bio-compute verifier handlers and update [Dockerfile.sandbox](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/Dockerfile.sandbox).
4. **Exit Criteria:** Sandbox plugin unit tests and `vibe-sandbox` image build pass with zero core/HTTP dependencies.

### Phase 2 — Bio Gateway, KB/Rigor Verifiers (Pillars 2–3) & Upgraded Biosafety Gate
1. Create `packages/vibe-bio/src/vibe_bio/bio_gateway/` (SSRF-hardened async HTTP clients + SQLite cache + offline CI fixtures), starting with **PubMed/Europe PMC** and **UniProt + PubChem/ChEMBL + RDKit**.
2. Implement `bio_kb_verifier.py` (Pillar 2) and `bio_rigor_gate.py` (Pillar 3).
3. Upgrade [safety.py](file:///Users/work/Antigravity/virtual_physics_institute/packages/vibe-bio/src/vibe_bio/safety.py) with the TaxID/toxin blocklist and structured protocol screening.
4. **Exit Criteria:** Deterministic rejection of shifted UniProt residues, invalid/PAINS SMILES, missing assay controls, fabricated PMIDs, and red-team biosafety inputs using offline CI fixtures.

### Phase 3 — End-to-End Orchestration Hooks for Pilot Scenario
1. Implement `constraint_spec.py` (with typed `BioFrozenCheck`), `mechanism_dag.py`, `triangulation.py` (4 orthogonal tracks: `biochemical_kinetic`, `structural_evolutionary`, `systems_omics_pathway`, `wildcard_translational`), `payloads.py`, `report_fallback.py`, and `scenarios.py`.
2. Wire all remaining `DomainPlugin` runtime hooks on `VibeDomainPlugin`.
3. Validate **1 pilot scenario** end-to-end (Phases 0–5) in `benchmark` mode before authoring the remaining 4 scenarios (Molecular Biology, Biochemistry, Cellular Biology, Defensive Virology, Immunology).
4. **Exit Criteria:** Pilot scenario completes multi-generation MCTS/beam search with `CONSISTENT_WITH_PUBLIC_KB`, `UNCERTAINTY_QUANTIFIED`, or `TRACKS_CONVERGED_IN_SILICO` winner, a complete Decision Card (top failure modes + contradictions), and a confounder-hardened Wet-Lab Validation Matrix.

### Phase 4 — Plugin Frontend (`domain_bio.js`) & Adversarial Bio-Evals
1. Add `packages/vibe-bio/src/vibe_bio/static/domain_bio.js` (importing `/static/js/state.js`, setting `frontend_module_url="/static/domain/domain_bio.js"`, zero CDN assets, no inline `<script>`/`on*=`, `escapeHtml` + `safeHttpUrl` everywhere) with inline SVG Mechanism DAGs, RDKit 2D SVGs, and entity verification badges.
2. Add adversarial bio-hallucination and biosafety red-team evals under `packages/vibe-bio/tests/` (and `packages/vibe-bio/src/vibe_bio/evals/`).
3. **Exit Criteria:** `ruff check .`, `mypy`, `bandit`, frontend CSP/security tests, and full `pytest` suite pass cleanly.

---

## 8. Open Decisions to Confirm Before Coding Phase 1

1. **Pilot subfield for Slice 1:** Biochemistry (enzyme kinetics + `COBRApy`/`RDKit`), Molecular Biology (kinase mutations + UniProt), or another subfield?
2. **Zones / Rubric / Roster:** Adopt the plan's versions (6-agent roster, `mechanistic_plausibility` / `empirical_kb_grounding` axes), or keep the current `vibe-bio` scaffold's names?
3. **Sandbox deps for v1:** Start with `biopython` + `rdkit` + `scipy` + `sympy` and add `cobra` next, or install all three in `Dockerfile.sandbox` right away?
4. **Biosafety gate scope for v1:** Rule/ontology-based (TaxID blocklist + expanded regex/protocol rules) only, or also add a secondary LLM safety-reviewer pass?
