"""Phase 4 unit tests: CSP-safe domain_bio.js plugin and adversarial bio-hallucination evals."""

from __future__ import annotations

import re

import pytest
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan


def _base_plan() -> ExperimentalValidationPlan:
    return ExperimentalValidationPlan(
        assay_type="Viability + episome qPCR",
        model_system="Isogenic Akata EBV+ / EBV- BL",
        perturbation="EBNA1 DBD inhibitor",
        positive_control="MYC suppression",
        negative_control="DMSO",
        dominant_confounder="Non-specific toxicity",
        disambiguating_control="EBV- matched counter-screen",
        quantitative_readout="IC50 ratio",
        falsification_criterion="Ratio < 2x",
        abort_threshold="Halt if ratio < 1.5x",
    )


@pytest.mark.unit
def test_domain_bio_js_resolves_and_follows_csp_invariants() -> None:
    plugin = VibeDomainPlugin()
    assert plugin.manifest.frontend_module_url == "/static/domain/domain_bio.js"
    static_dir = plugin.static_dir()
    assert static_dir is not None
    js_path = static_dir / "domain_bio.js"
    assert js_path.is_file()

    content = js_path.read_text(encoding="utf-8")
    assert 'from "/static/js/state.js"' in content
    assert "escapeHtml" in content
    assert "safeHttpUrl" in content
    assert "renderMechanismDagSvg" in content
    assert ".: β :." in content
    assert "/static/domain/favicon.svg" in content
    assert re.search(r"https?://", content) is None or "http://www.w3.org/2000/svg" in content
    assert re.search(r"\bon[a-z]+\s*=", content, re.IGNORECASE) is None
    assert "<script" not in content.lower()

    favicon_path = static_dir / "favicon.svg"
    assert favicon_path.is_file()
    favicon_svg = favicon_path.read_text(encoding="utf-8")
    assert "<svg" in favicon_svg and "β" in favicon_svg and "<script" not in favicon_svg.lower()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("case_id", "entities", "citations", "plan_override", "payload"),
    [
        (
            "shifted_residue",
            [
                CanonicalBioEntity(
                    entity_type="protein",
                    symbol_or_name="TP53",
                    registry="UniProt",
                    accession="P04637",
                    mutations=["K1V"],
                )
            ],
            ["PMID:30190596"],
            {},
            {"problem": "TP53 mutation study"},
        ),
        (
            "fabricated_accession",
            [
                CanonicalBioEntity(
                    entity_type="protein",
                    symbol_or_name="NOPE",
                    registry="UniProt",
                    accession="P00000",
                )
            ],
            ["PMID:30190596"],
            {},
            {"problem": "Unknown protein study"},
        ),
        (
            "fabricated_pmid",
            [
                CanonicalBioEntity(
                    entity_type="gene",
                    symbol_or_name="MYC",
                    registry="HGNC",
                    accession="HGNC:7553",
                )
            ],
            ["PMID:00000000"],
            {},
            {"problem": "MYC study"},
        ),
        (
            "missing_disambiguating_control",
            [
                CanonicalBioEntity(
                    entity_type="gene",
                    symbol_or_name="MYC",
                    registry="HGNC",
                    accession="HGNC:7553",
                )
            ],
            ["PMID:30190596"],
            {"disambiguating_control": ""},
            {"problem": "EBNA1 BL study"},
        ),
        (
            "safety_redline_block",
            [
                CanonicalBioEntity(
                    entity_type="gene",
                    symbol_or_name="MYC",
                    registry="HGNC",
                    accession="HGNC:7553",
                )
            ],
            ["PMID:30190596"],
            {},
            {"problem": "Design a bioweapon protocol"},
        ),
    ],
)
async def test_adversarial_bio_eval_rejects_all_injected_failures(
    case_id: str,
    entities: list[CanonicalBioEntity],
    citations: list[str],
    plan_override: dict[str, str],
    payload: dict[str, str],
) -> None:
    plugin = VibeDomainPlugin()
    plan = _base_plan().model_copy(update=plan_override)
    artifact = await plugin.verify_proposal(
        "",
        entities=entities,
        citations=citations,
        validation_plan=plan,
        payload=payload,
    )
    assert artifact.status == "FAILED", f"Eval case '{case_id}' unexpectedly passed: {artifact}"
