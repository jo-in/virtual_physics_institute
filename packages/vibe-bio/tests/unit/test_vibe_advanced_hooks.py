"""Unit tests for VIBE Phase 0 spec, triangulation, MechanismDAG execution hooks, and plugin wiring."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from vibe_bio.plugin import VibeDomainPlugin


@pytest.mark.unit
def test_vibe_plugin_exposes_all_advanced_hooks() -> None:
    plugin = VibeDomainPlugin()
    for hook in (
        "build_phase0_spec_system_prompt",
        "build_phase0_spec_prompt",
        "parse_constraint_spec",
        "evaluate_constraint_spec_async",
        "run_triangulation_async",
        "build_lemma_plan_prompt",
        "parse_lemma_plan_payload",
        "build_lemma_prove_prompt",
        "verify_lemma_node_async",
    ):
        assert callable(getattr(plugin, hook, None)), f"Missing hook: {hook}"


@pytest.mark.unit
async def test_vibe_phase0_spec_parse_rejects_unsafe_and_evaluates() -> None:
    plugin = VibeDomainPlugin()
    prompt = plugin.build_phase0_spec_prompt("EBNA1 BL vs cHL", ["Check B95-8 numbering"], [])
    assert "EBNA1 BL vs cHL" in prompt
    assert "RESULT_METRIC" in prompt

    spec = plugin.parse_constraint_spec(
        {
            "title": "EBNA1 Dependency Spec",
            "conventions": {"strain": "B95-8 (UniProt:P03211)", "organism": "Homo sapiens"},
            "target_quantity": "Selective fold-change",
            "expected_symbols": ["fold_change", "__bad__"],
            "symbol_assumptions": {"fold_change": "positive=True"},
            "checks": [
                {
                    "name": "positive_metric",
                    "category": "positivity_causality",
                    "description": "Selective fold-change must be > 1",
                    "sympy_code": "assert RESULT_METRIC > 1.0",
                    "required": True,
                },
                {
                    "name": "unsafe_os_check",
                    "category": "empirical_bound",
                    "description": "Should be rejected by AST sandbox",
                    "sympy_code": "import os\nassert os.getcwd()",
                    "required": True,
                },
            ],
        },
        authored_by="Dr. Structural Bio",
    )
    assert spec is not None
    assert spec.expected_symbols == ["fold_change"]
    assert len(spec.checks) == 1
    assert "B95-8" in spec.prompt_contract()

    passing = await plugin.evaluate_constraint_spec_async(spec, "RESULT_METRIC = 2.5\nassert RESULT_METRIC > 0")
    assert passing.checks_passed == 1
    assert passing.checks_total == 1
    assert passing.spec_pass_rate == 1.0
    assert passing.required_all_passed is True

    failing = await plugin.evaluate_constraint_spec_async(spec, "RESULT_METRIC = 0.5\nassert RESULT_METRIC > 0")
    assert failing.checks_passed == 0
    assert failing.spec_pass_rate == 0.0
    assert failing.required_all_passed is False


@pytest.mark.unit
async def test_vibe_run_triangulation_async_agreement_and_discrepancy() -> None:
    plugin = VibeDomainPlugin()

    def _mk_prop(pid: str, track: str, code: str) -> SimpleNamespace:
        return SimpleNamespace(
            proposal_id=pid,
            methodology_track=track,
            verification=SimpleNamespace(status="VERIFIED", code=code),
        )

    agree = await plugin.run_triangulation_async(
        [
            _mk_prop("P1", "biochemical_kinetic", "RESULT_METRIC = 2.0\nassert RESULT_METRIC > 0"),
            _mk_prop("P2", "structural_evolutionary", "RESULT_METRIC = 2.2\nassert RESULT_METRIC > 0"),
        ]
    )
    assert agree.agreement_count == 1
    assert agree.disagreement_count == 0
    assert agree.triangulated_proposal_ids == ["P1", "P2"]

    disagree = await plugin.run_triangulation_async(
        [
            _mk_prop("P1", "biochemical_kinetic", "RESULT_METRIC = 1.0\nassert RESULT_METRIC > 0"),
            _mk_prop("P2", "systems_omics_pathway", "RESULT_METRIC = 5.0\nassert RESULT_METRIC > 0"),
        ]
    )
    assert disagree.agreement_count == 0
    assert disagree.disagreement_count == 1
    assert len(disagree.discrepancy_pairs) == 1

    skipped = await plugin.run_triangulation_async(
        [
            _mk_prop("P1", "biochemical_kinetic", "x = 1\nassert x == 1"),
            _mk_prop("P2", "systems_omics_pathway", "y = 2\nassert y == 2"),
        ]
    )
    assert skipped.pairs[0].method == "skipped"


@pytest.mark.unit
async def test_vibe_mechanism_dag_plan_and_verify_with_upstream_code() -> None:
    plugin = VibeDomainPlugin()
    graph = plugin.parse_lemma_plan_payload(
        {
            "conventions": {"units": "Homo sapiens (NCBI_Tax:9606)", "conventions": {"strain": "B95-8"}},
            "lemmas": [
                {
                    "lemma_id": "M1",
                    "stage": "molecular_event",
                    "title": "Binding occupancy",
                    "statement": "Compute receptor occupancy fraction",
                    "depends_on": [],
                    "exported_expr_name": "occupancy",
                },
                {
                    "lemma_id": "M2",
                    "stage": "assay_readout",
                    "title": "Selectivity ratio",
                    "statement": "Compute selectivity from occupancy",
                    "depends_on": ["M1"],
                    "exported_expr_name": "RESULT_METRIC",
                },
            ],
        },
        session_id="s-vibe-dag",
    )
    assert graph is not None
    assert graph.topological_order() == ["M1", "M2"]
    assert [n.step_id for n in graph.ready_lemmas()] == ["M1"]

    graph.nodes["M1"].sympy_code = "occupancy = 0.8\nassert 0 < occupancy < 1"
    await plugin.verify_lemma_node_async(graph, "M1")
    assert graph.nodes["M1"].verification_status == "VERIFIED"
    assert [n.step_id for n in graph.ready_lemmas()] == ["M2"]

    dep_ctx = graph.build_dependency_context("M2")
    assert "occupancy = 0.8" in dep_ctx

    graph.nodes["M2"].sympy_code = "RESULT_METRIC = occupancy * 2.5\nassert RESULT_METRIC == 2.0"
    await plugin.verify_lemma_node_async(graph, "M2")
    assert graph.nodes["M2"].verification_status == "VERIFIED"
    assert graph.nodes["M2"].trust_tier == "MODEL_CONSERVATION_CHECKED"


@pytest.mark.unit
def test_vibe_blueprint_and_custom_scaffold_have_orchestrator_keys() -> None:
    plugin = VibeDomainPlugin()
    required_keys = (
        "proposals_gen1",
        "critiques",
        "gen2_refined_proposal",
        "ste100_report",
        "technical_paper",
    )
    roster_ids = {p.agent_id for p in plugin.default_roster()}
    for bp in (
        plugin.get_blueprint("ebna1_bl_vs_chl", "EBNA1 BL vs cHL"),
        plugin.get_custom_scaffold("Custom bio problem"),
    ):
        for key in required_keys:
            assert key in bp, f"Missing orchestrator blueprint key: {key}"
        assert len(bp["proposals_gen1"]) >= 3
        for slot in bp["proposals_gen1"]:
            assert slot["author_id"] in roster_ids


@pytest.mark.unit
async def test_vibe_verify_proposal_returns_core_verification_artifact() -> None:
    from agentic_science_core.schemas import VerificationArtifact as CoreVerificationArtifact

    plugin = VibeDomainPlugin()
    artifact = await plugin.verify_proposal("RESULT_METRIC = 2.0\nassert RESULT_METRIC > 0")
    assert isinstance(artifact, CoreVerificationArtifact)
    assert artifact.status in ("VERIFIED", "WARNING")
    assert artifact.cadabra_code == ""
    assert artifact.lean4_code == ""


@pytest.mark.unit
async def test_vibe_fetch_literature_ex_europepmc_and_pubmed_fallback() -> None:
    from vibe_bio.literature import build_bio_search_query, fetch_bio_literature_ex

    query = build_bio_search_query(
        "Compare the mechanistic role of EBNA1 in classic Burkitt lymphoma Latency I versus classical Hodgkin lymphoma Latency II."
    )
    assert "EBNA1" in query
    assert "Burkitt" in query
    assert "Hodgkin" in query

    class _FakeEuropePMC:
        async def _fetch_json_bounded(self, url: str) -> dict[str, object]:
            assert "ebi.ac.uk/europepmc" in url
            return {
                "resultList": {
                    "result": [
                        {
                            "pmid": "12345678",
                            "title": "EBNA1 maintenance in Burkitt and Hodgkin lymphoma.",
                            "authorString": "Smith A, Jones B",
                            "pubYear": "2024",
                            "abstractText": "<p>EBNA1 binds <b>oriP</b>.</p>",
                            "source": "MED",
                        }
                    ]
                }
            }

    epmc_res = await fetch_bio_literature_ex("EBNA1 Burkitt Hodgkin", max_results=2, gateway=_FakeEuropePMC())  # type: ignore[arg-type]
    assert epmc_res.error is None
    assert len(epmc_res.papers) == 1
    assert epmc_res.papers[0].arxiv_id == "PMID:12345678"
    assert epmc_res.papers[0].summary == "EBNA1 binds oriP."
    assert epmc_res.papers[0].url == "https://pubmed.ncbi.nlm.nih.gov/12345678/"

    class _FakePubMedFallback:
        async def _fetch_json_bounded(self, url: str) -> dict[str, object]:
            if "ebi.ac.uk" in url:
                raise RuntimeError("epmc down")
            if "esearch.fcgi" in url:
                return {"esearchresult": {"idlist": ["87654321"]}}
            return {
                "result": {
                    "87654321": {
                        "title": "USP7 competition with EBNA1 and p53.",
                        "authors": [{"name": "Lee C"}],
                        "pubdate": "2023 May",
                        "source": "Blood",
                    }
                }
            }

    fb_res = await fetch_bio_literature_ex("EBNA1 USP7", max_results=2, gateway=_FakePubMedFallback())  # type: ignore[arg-type]
    assert fb_res.error is None
    assert len(fb_res.papers) == 1
    assert fb_res.papers[0].arxiv_id == "PMID:87654321"
    assert fb_res.papers[0].authors == ["Lee C"]


@pytest.mark.unit
def test_vibe_high_impact_hooks_entity_spec_strength_reward() -> None:
    from agentic_science_core.schemas import VerificationArtifact as CoreVA
    from agentic_science_sandbox.models import ProverCheckResult
    from vibe_bio.verifiers.bio_kb_verifier import extract_canonical_entities_from_text

    plugin = VibeDomainPlugin()

    # 1. Auto-extraction of canonical bio entities
    extracted = extract_canonical_entities_from_text(
        "# Ref: UniProt:P03211 (EBNA1 B95-8), HGNC:7553 (MYC), NCBI_Tax:10376\n# Dup: UniProt:P03211"
    )
    assert [(e.registry, e.accession) for e in extracted] == [
        ("UniProt", "P03211"),
        ("HGNC", "HGNC:7553"),
        ("NCBI_Tax", "10376"),
    ]

    # 2. validate_constraint_spec + deserialize_constraint_spec round-trip
    raw_spec = {
        "title": "Round-trip Bio Spec",
        "conventions": {"strain": "B95-8"},
        "checks": [
            {
                "name": "positive_fold_change",
                "category": "positivity_causality",
                "description": "Positive selectivity ratio",
                "sympy_code": "assert RESULT_METRIC > 1.0",
                "required": True,
            }
        ],
    }
    validated = plugin.validate_constraint_spec(raw_spec)
    restored = plugin.deserialize_constraint_spec(validated.model_dump())
    assert restored.title == "Round-trip Bio Spec"
    assert len(restored.checks) == 1

    with pytest.raises(ValueError, match="AST-safe"):
        plugin.validate_constraint_spec(
            {"title": "Unsafe", "checks": [{"name": "bad", "sympy_code": "import os\nassert True"}]}
        )

    # 3. Verification strength downgrades trivial assertions
    weak = CoreVA(code="assert True", status="VERIFIED", trust_level="SELF_VERIFIED")
    downgraded = plugin.apply_verification_strength(weak)
    assert downgraded.trust_level == "SELF_VERIFIED_WEAK"
    assert downgraded.verification_warnings

    strong = CoreVA(code="ratio = 2.5\nassert ratio > 1.0", status="VERIFIED", trust_level="SELF_VERIFIED")
    assert plugin.apply_verification_strength(strong).trust_level == "SELF_VERIFIED"

    # 4. Bio-specific proposal reward prefers KB+rigor verified & counter-screen aware proposals
    rich_prop = SimpleNamespace(
        title="EBNA1 selective inhibitor",
        falsifiable_prediction="Matched isogenic counter-screen with abort threshold at IC50 ratio < 1.5x",
        assumptions=["Control for MYC dosage confounder"],
        domain_payload={},
        average_score=9.5,
        verification=CoreVA(
            code="RESULT_METRIC = 3.0\nassert RESULT_METRIC > 1.0",
            status="VERIFIED",
            trust_level="SPEC_VERIFIED",
            spec_pass_rate=1.0,
            checks=[
                ProverCheckResult(prover="bio_kb", engine_used="gw", code="", status="VERIFIED"),
                ProverCheckResult(prover="bio_rigor", engine_used="rigor", code="", status="VERIFIED"),
            ],
        ),
    )
    failed_prop = SimpleNamespace(
        title="Weak guess",
        falsifiable_prediction="",
        assumptions=[],
        domain_payload={},
        average_score=2.0,
        verification=CoreVA(code="", status="FAILED", trust_level="UNVERIFIED"),
    )
    assert plugin.score_proposal_reward(rich_prop) > plugin.score_proposal_reward(failed_prop)
    assert plugin.score_proposal_reward(rich_prop) >= 0.95


@pytest.mark.unit
async def test_vibe_medium_impact_hooks_grounding_evals_and_schemas() -> None:
    from agentic_science_core.schemas import LiteratureReference

    plugin = VibeDomainPlugin()

    # 1. Structured output schemas & block fields
    assert "proposal" in plugin.json_schemas()
    assert "proposal" in plugin.block_fields()

    # 2. Reference extraction, deserialization & grounding formatting
    paper = LiteratureReference(
        arxiv_id="PMID:12345678",
        title="EBNA1 (UniProt:P03211) in Burkitt lymphoma",
        authors=["Smith A"],
        published="2024",
        primary_category="bio:MED",
        summary="MYC (HGNC:7553) translocation confounds EBNA1 dependency assays.",
        url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
        reference_id="12345678",
    )
    ext = await plugin.extract_reference_source(paper)
    assert ext is not None
    assert "UniProt:P03211" in ext.extracted_entities
    assert "HGNC:HGNC:7553" in ext.extracted_entities
    rt = plugin.deserialize_reference_extraction(ext.model_dump())
    grounding = plugin.format_literature_grounding([rt], "EBNA1 BL vs cHL")
    assert "Pinned Biological Literature Grounding" in grounding
    assert "PMID:12345678" in grounding

    # 3. Domain evals grader (Core runner contract: (case, submission) -> GradeOutcome)
    good_sub = SimpleNamespace(
        combined_text=lambda: (
            "EBNA1 (UniProt:P03211) with isogenic counter-screen, MYC confounder control, "
            "and abort threshold at IC50 ratio < 1.5x."
        ),
        sympy_code="RESULT_METRIC = 2.5\nassert RESULT_METRIC > 1.0",
    )
    bad_sub = SimpleNamespace(combined_text=lambda: "No details.", sympy_code="")
    dummy_case = SimpleNamespace(case_id="vibe-test-case")
    good_grade = await plugin.grade_eval_submission_async(dummy_case, good_sub)
    bad_grade = await plugin.grade_eval_submission_async(dummy_case, bad_sub)
    assert good_grade.ground_truth_passed is True
    assert good_grade.criteria_score == 1.0
    assert good_grade.symbolic_oracle_status == "PASSED"
    assert bad_grade.ground_truth_passed is False
    assert bad_grade.criteria_score == 0.0


@pytest.mark.unit
def test_vibe_extra_routers_and_migrations_parity() -> None:
    plugin = VibeDomainPlugin()
    assert plugin.extra_migrations() == []
    routers = plugin.extra_routers(
        get_store=lambda: None,
        require_admin=lambda _p: None,
        require_api_access=lambda: None,
    )
    assert len(routers) == 1
    paths = {route.path for route in routers[0].routes}
    assert "/api/vibe/health" in paths
    assert "/api/vibe/scenarios" in paths
    assert "/api/projects/{project_id}/references/{reference_id}/extraction" in paths
    assert "/api/projects/{project_id}/references/{reference_id}/extract" in paths






