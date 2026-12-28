# Virtual Institute of Bio Engineering (VIBE)

`vibe-bio` is a standalone multi-agent bioengineering **Design–Build–Test–Learn (DBTL) co-pilot** built on `agentic-science-core` and `agentic-science-sandbox`. It has **zero runtime or package dependency on `vpi-physics`**.

> **Epistemic Scope:** Passing computational, database, and citation checks confirms a hypothesis is internally consistent and grounded in public records — **not** that it holds in a living cell. Public databases carry positive-result bias and lack private lab context, unmeasured quantitative state, and negative results. VIBE is designed to surface contradictions, parameter fragility, dominant confounders, and compact validation decisions for human researchers.

---

## Launching VIBE Without VPI

### 1. Fastest Local Launch (PostgreSQL, No VPI Loaded)

> Core `agentic-science-core` defaults to SQLite when `DATABASE_URL` is unset — there is **no embedded PostgreSQL server**. To use PostgreSQL (matching `docker/docker-compose.yml`), install the `postgres` extra and point `DATABASE_URL` at a running PostgreSQL instance:

```bash
uv sync --all-packages --extra dev --extra postgres
DATABASE_URL=postgresql://vibe:${POSTGRES_PASSWORD}@127.0.0.1:5432/vibe \
  .venv/bin/vibe-server --host 127.0.0.1 --port 8092
```

- `vibe-server` (`src/vibe_bio/cli.py`) sets `ASC_DOMAIN=vibe` and boots `agentic_science_core.app:create_app`.
- All persistence, cookies, metrics, and pub/sub channels are isolated under the `vibe` namespace (`vibe_*` tables, `vibe_session` cookie, `vibe:` worker prefix). You can even share a PostgreSQL database with VPI without table collisions, though a dedicated `vibe` database is recommended.
- Using `--port 8092` avoids colliding with VPI's default port `8090` if both run on the same machine.
- For zero-setup offline dev without PostgreSQL, you can fall back to `DATABASE_URL=sqlite:///./data/vibe.db`.

### 2. Clean Standalone Install (No `vpi-physics` Installed)

```bash
uv venv .venv-vibe
uv pip install --python .venv-vibe/bin/python \
  ./packages/agentic-science-sandbox \
  "./packages/agentic-science-core[postgres]" \
  ./packages/vibe-bio
DATABASE_URL=postgresql://vibe:${POSTGRES_PASSWORD}@127.0.0.1:5432/vibe \
  .venv-vibe/bin/vibe-server --host 127.0.0.1 --port 8092
```

This installs only `agentic-science-sandbox`, `agentic-science-core` (with `psycopg`), and `vibe-bio`, and writes fresh PEP 621 entry-point metadata so both `agentic_science.domains` and `agentic_science.sandbox_verifiers` register `vibe` cleanly.

### 3. Standalone Sandbox Container (`vibe-sandbox`)

Build VIBE's isolated execution container from `docker/Dockerfile.vibe-sandbox` on top of `asc-sandbox-base`:
- Runs `asc-sandbox` with `ASC_SANDBOX_PLUGIN=vibe` on port `8091`.
- Runs as non-root `65532:65532` with zero network egress and zero `vpi-physics`, `agentic_science_core`, `fastapi`, or `httpx` dependencies.

### 4. Separate Production Deployment (Docker Compose & Kubernetes)

Deploy VIBE out of the box with the included Compose override (`docker/docker-compose.vibe.yml`) or Kubernetes sandbox manifest (`deploy/k8s/vibe-sandbox.yaml`):

```bash
# Docker Compose (nginx + vibe-app + vibe-sandbox + postgres)
docker build -f docker/Dockerfile.sandbox-base -t asc-sandbox-base:latest .
docker compose --env-file .env -f docker/docker-compose.yml -f docker/docker-compose.vibe.yml up --build
```

- **Docker Compose (`docker/docker-compose.vibe.yml`)**: Switches the app service to `ASC_DOMAIN=vibe` (booting `agentic_science_core.app:create_app` directly) and replaces the sandbox image with `docker/Dockerfile.vibe-sandbox` (`ASC_SANDBOX_PLUGIN=vibe`) on the `internal: true` network.
- **Kubernetes (`deploy/k8s/vibe-sandbox.yaml`)**: Deploys `vibe-sandbox` in namespace `vibe` with non-root `65532:65532`, `readOnlyRootFilesystem: true`, `RuntimeDefault` seccomp, TLS by default, `NetworkPolicy` (`egress: []`, ingress restricted to `vibe-app`/`vibe-worker` on TCP `8091`), and a `PodDisruptionBudget`.
- For a separate Git repository later, publish `agentic-science-core` and `agentic-science-sandbox` as versioned wheels/packages and move `packages/vibe-bio/` into its own repository consuming them.

---

## Package Layout & What Is Implemented

| Module | Purpose |
| :--- | :--- |
| `src/vibe_bio/plugin.py` | `VibeDomainPlugin` (`vibe` namespace, 5 canonical zones with 6 slots each, 4 rubric axes, 6-agent roster, locked-down `SandboxProfile`, `static_dir()`, `verify_proposal()`, schema/prompt/compute/DAG/triangulation/fallback hooks). |
| `src/vibe_bio/cli.py` | `vibe-server` CLI entrypoint (`ASC_DOMAIN=vibe`). |
| `src/vibe_bio/router.py` | Domain API routes (`/api/projects/{project_id}/references/{ref_id}/extract[ion]`) for pinned bio-literature extraction. |
| `src/vibe_bio/safety.py` | Fail-closed `BiosafetyPolicyGate` (select-agent / TaxID + GoF/screening-evasion rules) invoked in Phases 0, 2, and 5 (audited to `vibe_safety_audit` via core migration `017`). |
| `src/vibe_bio/sandbox_profile.py` | Hardened `SandboxProfile` blocking network/disk bio APIs (`Bio.Entrez`, `Bio.Blast`, `Bio.ExPASy`, `Bio.PDB.PDBList`, `Bio.SeqIO`, `rdkit.Chem.rdmolfiles`, `MolFromMolFile`, `SDMolSupplier`, `read_sbml_model`, etc.). |
| `src/vibe_bio/sandbox_plugin.py` | Registers the `bio_compute` sandbox verifier (zero core/HTTP imports; routes through remote `vibe-sandbox` when `VPI_VERIFIER_MODE=remote`) with optional package probing (`numpy`, `scipy`, `sympy`, `mpmath`, `Bio`, `rdkit`). |
| `src/vibe_bio/schemas.py`, `payloads.py`, `scoring.py` | `CanonicalBioEntity`, typed `BioFrozenCheck`, `BioConstraintSpec`, `MechanismStepNode`, confounder-hardened `ExperimentalValidationPlan`, `BioDecisionCard`, honest `BioTrustTier` labels, domain JSON schemas, and bio-specific rubric scoring. |
| `src/vibe_bio/scenarios.py`, `seeds.py` | 3 preset bioengineering scenarios (`ebna1_bl_vs_chl`, `kras_g12c_covalent_escape`, `ecoli_tyrosine_feedback_relief`) seeded idempotently via `seed:vibe:v2`. |
| `src/vibe_bio/constraint_spec.py` | Phase 0 `BioConstraintSpec` builder and two-process isolated frozen-check evaluator (`required_all_passed`). |
| `src/vibe_bio/bio_gateway/` | Thread-safe SQLite TTL cache (`cache.py`), DNS-pinned HTTPS/allowlist SSRF-hardened async client (`client.py` — UniProt, HGNC, NCBI Taxonomy, PDB, PubChem, PubMed, Europe PMC), and offline CI fixtures (`fixtures.py`). |
| `src/vibe_bio/literature.py` | PubMed, Europe PMC, and bioRxiv reference resolvers plus XXE-safe Europe PMC JATS full-text XML entity/strain/cell-line extraction. |
| `src/vibe_bio/verifiers/` | 3-Pillar Bio-Verification Suite: Pillar 1 (`bio_compute` + `sensitivity.py` parameter-sensitivity sweeps emitting `FRAGILE_TO_UNKNOWNS` / `UNCERTAINTY_QUANTIFIED`), Pillar 2 (`bio_kb_verifier.py` — entity, taxon, residue, and RDKit SMILES/PAINS/Brenk checks), Pillar 3 (`bio_rigor_gate.py` — citations, cross-paper contradiction detection `CONTESTED_IN_LITERATURE`, confounder/abort-threshold gate, biosafety), and `suite.py`. |
| `src/vibe_bio/mechanism_dag.py` | `MechanismDAG` implementing `EvidenceDAGProtocol` with cycle detection, dependency checks, `compose_final_proposal_code`, and DB round-trip persistence. |
| `src/vibe_bio/triangulation.py` | 4 biological methodology tracks and honest in-silico convergence check (`TRACKS_CONVERGED_IN_SILICO`). |
| `src/vibe_bio/evals/` | Ground-truth bioengineering eval & ablation suite (`arms.py`, `cases.py`, `cases_hard.py`, `grader.py`, `__main__.py`): 14 `VIBE_EVAL_ARMS`, 6 foundational + 6 hard/adversarial cases, two-process isolated grader (`python -m vibe_bio.evals`). |
| `src/vibe_bio/report_fallback.py` | Zero-LLM-cost DBTL Decision Card (Part I) and validation summary (Part II) fallback builders. |
| `src/vibe_bio/static/domain_bio.js` | CSP-safe plugin ES module loaded from `/static/domain/domain_bio.js` (inline SVG `MechanismDAG`, entity badges, `escapeHtml`, `safeHttpUrl`). |

---

## Preset Scenarios

1. **`ebna1_bl_vs_chl`** — Compares the mechanistic role and selective targetability of **EBNA1** (`UniProt:P03211`, B95-8) in classic Burkitt lymphoma (Latency I; noting *Wp-restricted BL* variants) vs. classical Hodgkin lymphoma (Latency II; rare HRS cells diluted in bulk RNA-seq), with a matched EBV-negative lymphoma counter-screen.
2. **`kras_g12c_covalent_escape`** — Models adaptive resistance to covalent KRAS G12C(GDP) Switch-II pocket inhibitors (sotorasib/adagrasib) via RTK-driven nucleotide-exchange rebound and *de novo* KRAS synthesis, enforcing GDP-state binding selectivity and wild-type KRAS counter-screens.
3. **`ecoli_tyrosine_feedback_relief`** — Designs feedback-resistant L-tyrosine overproduction in *E. coli* K-12 via `aroG` (DAHP synthase) and `tyrA` (chorismate mutase/prephenate dehydrogenase) deregulation while bounding PEP/E4P carbon flux and growth-burden tradeoffs.

---

## Eval & Ablation Suite

```bash
.venv/bin/python -m vibe_bio.evals --list-cases
.venv/bin/python -m vibe_bio.evals --list-arms
```

---

## Verification Commands

```bash
.venv/bin/pytest packages/vibe-bio/tests
.venv/bin/ruff check packages/vibe-bio
.venv/bin/mypy
.venv/bin/bandit -q -r packages/vibe-bio -c pyproject.toml
```

### Environment Notes
- If `importlib.metadata.entry_points(group="agentic_science.sandbox_verifiers")` does not list `vibe` in an existing `.venv`, refresh editable metadata with `uv sync --all-packages --extra dev` (or use the standalone `.venv-vibe` install above).
- Optional bio libraries (`biopython`, `rdkit`) can be installed into `docker/Dockerfile.vibe-sandbox` when enabling full container-backed sequence and SMILES verification.

See also [docs/vibe_plan.md](../../docs/vibe_plan.md) for the full architecture plan.
