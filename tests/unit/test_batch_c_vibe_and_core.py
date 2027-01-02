"""Targeted unit regression tests for Batch C VIBE & core follow-ups (#71, #72, #73, #74, #76)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from agentic_science_core.budget import BudgetGuard, BudgetRecord
from agentic_science_core.evals.runner import run_evaluation
from agentic_science_core.evals.schemas import EvalArm, EvalCase
from agentic_science_core.llm_provider import BudgetedLLMClient, LLMCallResult
from agentic_science_core.orchestrator import DeliberationSession
from agentic_science_core.orchestrator.phases import run_next_generation_evolution
from agentic_science_core.orchestrator.prompts import (
    build_beam_expansion_prompt,
    build_halving_refinement_prompt,
    build_mcts_expansion_prompt,
    build_mcts_fork_prompt,
)
from agentic_science_core.schemas import (
    DerivationStep,
    LLMConfig,
    Proposal,
    ProverCheckResult,
    VerificationArtifact,
)
from vibe_bio import constraint_spec as vibe_cs
from vibe_bio import literature as vibe_lit
from vibe_bio.bio_gateway import BioGatewayCache, BioGatewayClient, build_ebna1_offline_fixtures
from vibe_bio.evals import __main__ as vibe_evals_main
from vibe_bio.evals.arms import VIBE_EVAL_ARMS
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.scenarios import EBNA1_BL_CHL_SPEC, ECOLI_TYR_SPEC, KRAS_G12C_SPEC
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan


def _valid_plan() -> dict[str, Any]:
    return ExperimentalValidationPlan(
        assay_type="HPLC + LC-MS/MS tyrosine titer",
        model_system="E. coli K-12 MG1655 in M9 minimal glucose",
        perturbation="AroG D146N + TyrA M53I/A354V co-expression",
        positive_control="Wild-type MG1655 + exogenous L-tyrosine",
        negative_control="Empty vector in MG1655",
        dominant_confounder="Growth-rate arrest from shikimate intermediate toxicity",
        disambiguating_control="OD600 growth curves + intracellular shikimate/prephenate LC-MS",
        quantitative_readout="g/L L-tyrosine per OD600 at 24h",
        falsification_criterion="Fold-increase < 2x over wild-type control",
        abort_threshold="Halt if OD600 drops > 50% or shikimate > 5 mM",
    ).model_dump()


# ---------------------------------------------------------------------------
# Issue #71: VIBE evals CLI --list-cases / --list-arms & baseline domain verifier wiring
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue71_vibe_evals_cli_list_cases_and_list_arms(capsys: pytest.CaptureFixture[str]) -> None:
    rc_cases = vibe_evals_main.main(["--list-cases"])
    assert rc_cases == 0
    out_cases = capsys.readouterr().out
    assert "vibe_" in out_cases or "\t" in out_cases

    rc_arms = vibe_evals_main.main(["--list-arms"])
    assert rc_arms == 0
    out_arms = capsys.readouterr().out
    assert "baseline_single" in out_arms
    assert "baseline_retry" in out_arms
    assert any(arm_name in out_arms for arm_name in VIBE_EVAL_ARMS)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue71_run_evaluation_wires_domain_plugin_verifier_into_baseline_arms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = VibeDomainPlugin()
    verifier_calls: list[str] = []
    strength_calls: list[str] = []

    async def _spy_verify(
        code: str,
        *,
        cadabra_code: str = "",
        lean4_code: str = "",
        **_kwargs: Any,
    ) -> VerificationArtifact:
        del cadabra_code, lean4_code
        verifier_calls.append(code)
        return VerificationArtifact(code=code, status="VERIFIED", trust_level="SELF_VERIFIED")

    def _spy_strength(art: VerificationArtifact, latex: str = "") -> VerificationArtifact:
        strength_calls.append(latex)
        return art

    monkeypatch.setattr(plugin, "verify_proposal", _spy_verify)
    monkeypatch.setattr(plugin, "apply_verification_strength", _spy_strength)

    case = EvalCase(
        case_id="vibe_baseline_wire_test",
        title="Baseline verifier wiring check",
        domain="bioengineering",
        difficulty="foundational",
        problem="Compute fold-change metric.",
        target_quantity="Fold-change ratio",
        expected_symbols=["R"],
        oracle_sympy_code="assert RESULT_METRIC > 1.0\n",
        smoke_payload={
            "title": "Test bio baseline",
            "physical_regime": "E. coli K-12",
            "assumptions": ["steady state"],
            "core_ansatz_latex": "R = 2.5",
            "steps": [{"step_number": 1, "statement": "Compute", "latex": "R = 2.5"}],
            "limiting_cases": ["wild type = 1.0"],
            "falsifiable_prediction": "2.5x fold change",
            "sympy_code": "RESULT_METRIC = 2.5\nassert RESULT_METRIC > 1.0\n",
        },
    )
    arm = EvalArm(
        name="baseline_single",
        description="1-shot baseline",
        mode="baseline",
        max_repair_retries=0,
    )

    report = await run_evaluation(
        cases=[case],
        arms=[arm],
        llm_config=LLMConfig(provider="benchmark"),
        domain_plugin=plugin,
    )
    assert len(verifier_calls) == 1
    assert "RESULT_METRIC = 2.5" in verifier_calls[0]
    assert len(strength_calls) == 1
    assert report.runs[0].internal_verified is True


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue71_baseline_initial_and_repair_loops_invoke_real_vibe_verify_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = VibeDomainPlugin()
    compute_calls: list[str] = []

    def _fake_bio_compute(code: str, **_kw: Any) -> ProverCheckResult:
        compute_calls.append(code)
        if "assert False" in code:
            return ProverCheckResult(
                prover="bio_compute",
                engine_used="mock",
                code=code,
                status="FAILED",
                stderr="AssertionError",
                duration_ms=1.0,
            )
        return ProverCheckResult(
            prover="bio_compute",
            engine_used="mock",
            code=code,
            status="VERIFIED",
            stdout="ok\n",
            duration_ms=1.0,
        )

    monkeypatch.setattr("vibe_bio.verifiers.suite.run_bio_compute", _fake_bio_compute)
    monkeypatch.setattr("vibe_bio.verifiers.suite._default_gateway_allow_network", lambda: False)

    call_idx = 0

    async def _fake_dispatch(
        self: BudgetedLLMClient,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        del self, cfg, system_prompt, user_prompt
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return (
                '{"title": "Initial bio attempt", "physical_regime": "B cell", "assumptions": ["a"], '
                '"steps": [{"step_number": 1, "statement": "s", "latex": ""}], '
                '"limiting_cases": ["l"], "falsifiable_prediction": "p"}\n'
                "<<<BLOCK:core_ansatz_latex>>>\nR = 0\n<<<END_BLOCK:core_ansatz_latex>>>\n"
                "<<<BLOCK:sympy_code>>>\n# HGNC:7553\nRESULT_METRIC = 0.0\nassert False\n<<<END_BLOCK:sympy_code>>>"
            )
        return (
            '{"explanation": "fixed assertion"}\n'
            "<<<BLOCK:new_ansatz_latex>>>\nR = 2.5\n<<<END_BLOCK:new_ansatz_latex>>>\n"
            "<<<BLOCK:patched_sympy_code>>>\n# HGNC:7553\nRESULT_METRIC = 2.5\nassert RESULT_METRIC > 1.0\n"
            "<<<END_BLOCK:patched_sympy_code>>>"
        )

    monkeypatch.setattr(BudgetedLLMClient, "_dispatch_provider", _fake_dispatch)

    case = EvalCase(
        case_id="vibe_baseline_real_verify",
        title="Baseline real verify_proposal check",
        domain="bioengineering",
        difficulty="foundational",
        problem="Compute fold-change metric.",
        target_quantity="Fold-change ratio",
        expected_symbols=["R"],
        oracle_sympy_code="assert RESULT_METRIC > 1.0\n",
        smoke_payload={},
    )
    arm = EvalArm(
        name="baseline_retry",
        description="Verify-and-repair baseline",
        mode="baseline",
        max_repair_retries=1,
    )

    report = await run_evaluation(
        cases=[case],
        arms=[arm],
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        domain_plugin=plugin,
    )
    assert len(compute_calls) == 2
    assert report.runs[0].status == "COMPLETED"
    assert report.runs[0].internal_verified is True


# ---------------------------------------------------------------------------
# Issue #72: Domain proposal instructions in MCTS/Beam/Halving/Gen-2 + require_validation_plan
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue72_downstream_prompts_include_domain_instructions() -> None:
    plugin = VibeDomainPlugin()
    instr = plugin.proposal_prompt_instructions()
    assert "RESULT_METRIC" in instr

    mcts_p = build_mcts_expansion_prompt("N-P1", "P1", "{}", domain_instructions=instr)
    fork_p = build_mcts_fork_prompt("N-P1", "{}", "test fork", domain_instructions=instr)
    beam_p = build_beam_expansion_prompt("P1", "T", 1, 2, "{}", [], domain_instructions=instr)
    halv_p = build_halving_refinement_prompt("P1", "T", 1, 2, "{}", domain_instructions=instr)

    for prompt in (mcts_p, fork_p, beam_p, halv_p):
        assert "RESULT_METRIC" in prompt
        assert "validation_plan" in prompt
        assert "canonical_entities" in prompt
    assert "physics derivation" not in mcts_p.lower()
    assert "Cadabra2" not in halv_p


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue72_gen2_evolution_threads_vibe_domain_instructions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = VibeDomainPlugin()
    session = DeliberationSession(
        problem="Relieve feedback inhibition in E. coli tyrosine pathway",
        scenario_key="custom",
        budget_per_agent=10,
        max_generations=2,
        search_mode="standard",
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    session.generation = 2
    captured_prompts: list[str] = []

    async def _fake_llm(*_args: Any, **kwargs: Any) -> LLMCallResult:
        purpose = str(kwargs.get("purpose") or "")
        prompt = str(kwargs.get("user_prompt") or "")
        if "Unified Proposal Synthesis" in purpose:
            captured_prompts.append(prompt)
            data: dict[str, Any] = {
                "title": "Upgraded Bio Proposal",
                "physical_regime": "E. coli K-12",
                "assumptions": ["M9 glucose"],
                "core_ansatz_latex": "R = 3.0",
                "steps": [{"step_number": 1, "statement": "Model", "latex": "R = 3.0"}],
                "limiting_cases": ["WT = 1"],
                "falsifiable_prediction": "3x titer",
                "sympy_code": "RESULT_METRIC = 3.0\nassert RESULT_METRIC > 1.0\n",
            }
        else:
            data = {"bridge_idea": "Combine AroG + TyrA", "suggested_ansatz_latex": "R = 3.0"}
        return LLMCallResult(
            data=data,
            record=BudgetRecord(
                agent_id=str(kwargs.get("agent_id", "theorist")),
                call_number=1,
                max_calls=10,
                remaining_calls=9,
                generation=2,
                phase="grounding_brainstorm",
                purpose=purpose,
                provider="openai",
                model="gpt-4o",
            ),
        )

    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_llm)
    await run_next_generation_evolution(session)

    assert len(captured_prompts) == 1
    assert "RESULT_METRIC" in captured_prompts[0]
    assert "validation_plan" in captured_prompts[0]
    assert "canonical_entities" in captured_prompts[0]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue72_vibe_verify_proposal_enforces_validation_plan_when_proposal_supplied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = VibeDomainPlugin()
    gw = BioGatewayClient(
        cache=BioGatewayCache(":memory:"),
        offline_fixtures=build_ebna1_offline_fixtures(),
        allow_network=False,
    )

    monkeypatch.setattr(
        "vibe_bio.verifiers.suite.run_bio_compute",
        lambda code, **_kw: ProverCheckResult(
            prover="bio_compute",
            engine_used="mock",
            code=code,
            status="VERIFIED",
            stdout="ok\n",
            duration_ms=1.0,
        ),
    )

    prop_missing_plan = Proposal(
        proposal_id="P1",
        title="EBNA1 study without validation plan",
        author_id="theorist",
        author_name="Dr. Theorist",
        physical_regime="B cell",
        assumptions=["Latency I"],
        core_ansatz_latex="R = 4.0",
        steps=[DerivationStep(step_number=1, statement="Compute", latex="R = 4.0")],
        limiting_cases=["EBV-"],
        falsifiable_prediction="4x selectivity",
        domain_payload={
            "canonical_entities": [
                {"entity_type": "gene", "symbol_or_name": "MYC", "registry": "HGNC", "accession": "HGNC:7553"}
            ],
            "citations": ["PMID:30190596"],
        },
        verification=VerificationArtifact(code="RESULT_METRIC = 4.0\nassert RESULT_METRIC > 1.0\n"),
    )

    # Proposal with omitted validation_plan MUST fail Pillar 3 (never pass as VERIFIED)
    art_missing = await plugin.verify_proposal(
        prop_missing_plan.verification.code,
        proposal=prop_missing_plan,
        gateway=gw,
        run_sensitivity_sweep=False,
    )
    assert art_missing.status == "FAILED"

    # Bare code-only snippet (proposal=None) without explicit validation_plan still passes Pillar 1
    art_bare = await plugin.verify_proposal(
        "RESULT_METRIC = 4.0\nassert RESULT_METRIC > 1.0\n",
        entities=[
            CanonicalBioEntity(entity_type="gene", symbol_or_name="MYC", registry="HGNC", accession="HGNC:7553")
        ],
        citations=["PMID:30190596"],
        gateway=gw,
        run_sensitivity_sweep=False,
    )
    assert art_bare.status == "VERIFIED"


# ---------------------------------------------------------------------------
# Issue #74: Non-human expected_taxid inference (no hard default to 9606)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue74_ecoli_proposal_without_domain_payload_taxid_passes_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = VibeDomainPlugin()
    gw = BioGatewayClient(
        cache=BioGatewayCache(":memory:"),
        offline_fixtures=build_ebna1_offline_fixtures(),
        allow_network=False,
    )
    monkeypatch.setattr(
        "vibe_bio.verifiers.suite.run_bio_compute",
        lambda code, **_kw: ProverCheckResult(
            prover="bio_compute",
            engine_used="mock",
            code=code,
            status="VERIFIED",
            stdout="ok\n",
            duration_ms=1.0,
        ),
    )

    ecoli_prop = Proposal(
        proposal_id="P-ECOLI-LIVE",
        title="E. coli K-12 AroG D146N feedback relief",
        author_id="theorist",
        author_name="Dr. Theorist",
        physical_regime="E. coli K-12 MG1655",
        assumptions=["M9 minimal medium"],
        core_ansatz_latex="Y = 3.5",
        steps=[DerivationStep(step_number=1, statement="Flux balance", latex="Y = 3.5")],
        limiting_cases=["WT = 1.0"],
        falsifiable_prediction="3.5x tyrosine titer",
        domain_payload={
            "canonical_entities": [
                {
                    "entity_type": "cell_type",
                    "symbol_or_name": "Escherichia coli K-12",
                    "registry": "NCBI_Tax",
                    "accession": "562",
                },
                {
                    "entity_type": "protein",
                    "symbol_or_name": "AroG",
                    "registry": "UniProt",
                    "accession": "P0AB91",
                },
            ],
            "citations": ["PMID:30190596"],
            "validation_plan": _valid_plan(),
        },
        verification=VerificationArtifact(code="RESULT_METRIC = 3.5\nassert RESULT_METRIC > 1.0\n"),
    )

    art = await plugin.verify_proposal(
        ecoli_prop.verification.code,
        proposal=ecoli_prop,
        gateway=gw,
        run_sensitivity_sweep=False,
    )
    assert art.status == "VERIFIED", f"Unexpected E. coli verification failure: {art.stderr}"

    # Also verify inference from constraint_spec, edge cases, and None default when unspecified
    assert plugin._infer_expected_taxid({}, {}, []) is None
    ecoli_vibe_spec = ECOLI_TYR_SPEC.to_vibe_constraint_spec()
    assert plugin._infer_expected_taxid({"constraint_spec": ecoli_vibe_spec}, {}, []) == 562

    # Non-positive taxid in conventions is rejected
    zero_conv_spec = vibe_cs.VibeConstraintSpec(
        title="Zero taxid convention",
        conventions={"host": "Invalid (NCBI_Tax:0)"},
    )
    assert plugin._infer_expected_taxid({"constraint_spec": zero_conv_spec}, {}, []) is None

    # Viral convention entries are skipped when ncbi_taxid is unset
    viral_only_spec = vibe_cs.VibeConstraintSpec(
        title="Viral convention only",
        conventions={"ebv_strain": "EBV B95-8 (NCBI_Tax:10376)"},
    )
    assert plugin._infer_expected_taxid({"constraint_spec": viral_only_spec}, {}, []) is None

    viral_plus_host_spec = vibe_cs.VibeConstraintSpec(
        title="Viral + mouse host",
        conventions={
            "ebv_strain": "EBV B95-8 (NCBI_Tax:10376)",
            "host_organism": "Mus musculus (NCBI_Tax:10090)",
        },
    )
    assert plugin._infer_expected_taxid({"constraint_spec": viral_plus_host_spec}, {}, []) == 10090

    # Prefixed NCBI_Tax:<id> accessions in canonical_entities are accepted
    prefixed_entity = CanonicalBioEntity(
        entity_type="cell_type",
        symbol_or_name="Escherichia coli K-12",
        registry="NCBI_Tax",
        accession="NCBI_Tax:562",
    )
    assert plugin._infer_expected_taxid({}, {}, [prefixed_entity]) == 562


# ---------------------------------------------------------------------------
# Issue #76: BioConstraintSpec unification, bool rejection, URL resolvers, Gemini thinkingConfig
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("preset_spec", [EBNA1_BL_CHL_SPEC, KRAS_G12C_SPEC, ECOLI_TYR_SPEC])
def test_issue76_preset_bio_constraint_specs_validate_cleanly_as_vibe_constraint_spec(
    preset_spec: Any,
) -> None:
    plugin = VibeDomainPlugin()
    validated = plugin.validate_constraint_spec(preset_spec.model_dump())
    assert validated.title == preset_spec.title
    assert validated.ncbi_taxid == preset_spec.ncbi_taxid
    assert len(validated.frozen_checks) == len(preset_spec.frozen_checks)
    assert len(validated.canonical_entities) == len(preset_spec.canonical_entities)
    contract = validated.prompt_contract()
    assert preset_spec.title in contract
    assert f"NCBI_Tax:{preset_spec.ncbi_taxid}" in contract


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue76_extract_candidate_metric_rejects_bool_in_script(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_scripts: list[str] = []

    def _fake_compute(script: str, **_kw: Any) -> ProverCheckResult:
        seen_scripts.append(script)
        return ProverCheckResult(
            prover="bio_compute",
            engine_used="mock",
            code=script,
            status="FAILED",
            stderr="ValueError: RESULT_METRIC cannot be bool",
            duration_ms=1.0,
        )

    monkeypatch.setattr(vibe_cs, "run_bio_compute", _fake_compute)
    ok, _lit, err = await vibe_cs._extract_candidate_metric_isolated(
        "CUSTOM_TITER = True\n", "CUSTOM_TITER", timeout_seconds=5.0
    )
    assert ok is False
    assert "bool" in err.lower()
    assert seen_scripts and "isinstance(_vibe_val, bool)" in seen_scripts[0]
    assert "CUSTOM_TITER cannot be bool" in seen_scripts[0]
    assert "RESULT_METRIC cannot be bool" not in seen_scripts[0]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue76_europepmc_and_biorxiv_url_resolvers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert vibe_lit.extract_europepmc_id("https://europepmc.org/article/PMC/PMC7654321") == "PMC7654321"
    assert vibe_lit.extract_europepmc_id("https://pmc.ncbi.nlm.nih.gov/articles/PMC7654321/") == "PMC7654321"
    assert vibe_lit.extract_europepmc_id("https://europepmc.org/article/MED/30190596") == "MED:30190596"
    assert (
        vibe_lit.extract_biorxiv_doi("https://www.biorxiv.org/content/10.1101/2024.01.15.575123v2.full")
        == "10.1101/2024.01.15.575123"
    )
    assert (
        vibe_lit.extract_biorxiv_doi("https://www.biorxiv.org/content/10.1101/2024.01.15.575123v2.full.pdf")
        == "10.1101/2024.01.15.575123"
    )
    assert (
        vibe_lit.extract_biorxiv_doi("https://www.medrxiv.org/content/10.1101/2024.02.10.24302500.full.pdf")
        == "10.1101/2024.02.10.24302500"
    )
    assert (
        vibe_lit.extract_biorxiv_doi("https://www.medrxiv.org/content/10.1101/2024.02.10.24302500v1")
        == "10.1101/2024.02.10.24302500"
    )

    async def _fake_fetch(self: Any, url: str) -> dict[str, Any]:
        if "PMCID:PMC7654321" in url:
            return {
                "resultList": {
                    "result": [
                        {
                            "title": "EBNA1 full text paper",
                            "pmid": "30190596",
                            "pmcid": "PMC7654321",
                            "authorString": "A. Author, B. Coauthor",
                            "pubYear": "2024",
                            "abstractText": "Abstract text.",
                            "source": "PMC",
                        }
                    ]
                }
            }
        return {
            "resultList": {
                "result": [
                    {
                        "title": "Preprint bioRxiv paper",
                        "doi": "10.1101/2024.01.15.575123",
                        "authorString": "C. Preprint",
                        "pubYear": "2024",
                        "abstractText": "Preprint abstract.",
                        "source": "PPR",
                    }
                ]
            }
        }

    monkeypatch.setattr(vibe_lit.BioGatewayClient, "_fetch_json_bounded", _fake_fetch)

    epmc_ref = await vibe_lit.resolve_from_europepmc("PMC7654321")
    assert epmc_ref.user_added is True
    assert "PMC7654321" in epmc_ref.url
    assert epmc_ref.reference_id == "PMC7654321"

    biorxiv_ref = await vibe_lit.resolve_from_biorxiv("10.1101/2024.01.15.575123")
    assert biorxiv_ref.user_added is True
    assert biorxiv_ref.title == "Preprint bioRxiv paper"

    registered: list[str] = []
    monkeypatch.setattr(
        "agentic_science_core.paper_resolver.register_url_resolver",
        lambda name, _ext, _res: registered.append(name),
    )
    vibe_lit.register_bio_url_resolvers()
    assert registered == ["pubmed", "europepmc", "biorxiv"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue76_call_gemini_wires_thinking_config_for_reasoning_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_bodies: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": '{"ok": true}'}]},
                    }
                ]
            },
        )

    async def _allow_host(*_args: Any, **_kwargs: Any) -> list[str]:
        return []

    monkeypatch.setattr("agentic_science_core.llm_provider.assert_endpoint_resolves_safely", _allow_host)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        guard = BudgetGuard(agent_ids=["theorist"], max_calls_per_agent=8)
        llm = BudgetedLLMClient(
            config=LLMConfig(provider="gemini", model="gemini-3.8-flash", api_key="gem-key"),
            budget_guard=guard,
            http_client=http_client,
        )

        # Gemini 3 with reasoning_effort="high" -> thinkingLevel="HIGH"
        await llm._call_gemini(
            LLMConfig(provider="gemini", model="gemini-3.8-flash", api_key="gem-key", reasoning_effort="high"),
            "sys",
            "usr",
        )
        assert captured_bodies[-1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "HIGH"}

        # Gemini 2.5 with reasoning_effort="medium" -> thinkingBudget=4096
        await llm._call_gemini(
            LLMConfig(provider="gemini", model="gemini-2.5-flash", api_key="gem-key", reasoning_effort="medium"),
            "sys",
            "usr",
        )
        assert captured_bodies[-1]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 4096}

        # No reasoning_effort -> thinkingConfig omitted
        await llm._call_gemini(
            LLMConfig(provider="gemini", model="gemini-3.8-flash", api_key="gem-key", reasoning_effort=""),
            "sys",
            "usr",
        )
        assert "thinkingConfig" not in captured_bodies[-1]["generationConfig"]
