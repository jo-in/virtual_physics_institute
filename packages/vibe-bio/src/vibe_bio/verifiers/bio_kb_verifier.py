"""Pillar 2 — Deterministic Entity, Taxonomy, AlphaFold Structural, Expression & Pathway Verifier."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence

from agentic_science_sandbox.models import ProverCheckResult
from vibe_sandbox_helpers import check_molecule_assay_sanity

from vibe_bio.bio_gateway import (
    BioGatewayClient,
    KBProvenance,
    assess_alphafold_residue_confidence,
    record_kb_provenance,
)
from vibe_bio.schemas import CanonicalBioEntity

_POINT_MUTATION_RE = re.compile(r"^(?:[A-Za-z0-9_]+:)?([ACDEFGHIKLMNPQRSTVWY])(\d+)([ACDEFGHIKLMNPQRSTVWY*])$")
_ENTITY_ACCESSION_RE = re.compile(
    r"\b(UniProt|HGNC|NCBI_Tax|PDB|AlphaFold|AFDB|ChEMBL|Reactome):([A-Za-z0-9][A-Za-z0-9_.\-]{1,35})\b",
    re.IGNORECASE,
)
_STRUCTURAL_CLAIM_RE = re.compile(
    r"\b(pocket|binding\s*site|binding\s*pocket|docking|allosteric|active\s*site|interface|structured|covalent|switch[-\s]?ii)\b",
    re.IGNORECASE,
)
_REGISTRY_CANON: dict[str, tuple[str, str]] = {
    "uniprot": ("UniProt", "protein"),
    "hgnc": ("HGNC", "gene"),
    "ncbi_tax": ("NCBI_Tax", "virus_strain"),
    "pdb": ("PDB", "protein"),
    "alphafold": ("AlphaFold", "protein"),
    "afdb": ("AlphaFold", "protein"),
    "chembl": ("ChEMBL", "small_molecule"),
    "reactome": ("Reactome", "pathway"),
}


def _aggregate_provenance(tags: Sequence[KBProvenance]) -> str:
    """Summarize per-record provenance into a single canonical badge string."""
    unique = sorted(set(tags))
    if not unique:
        return "UNRESOLVED"
    if len(unique) == 1:
        return unique[0]
    return "MIXED(" + "+".join(unique) + ")"


def extract_canonical_entities_from_text(*texts: str) -> list[CanonicalBioEntity]:
    """Extract deduplicated canonical registry accessions (e.g. `UniProt:P03211`) from free text/code."""
    seen: set[tuple[str, str]] = set()
    entities: list[CanonicalBioEntity] = []
    for text in texts:
        if not text:
            continue
        for match in _ENTITY_ACCESSION_RE.finditer(text):
            raw_reg = match.group(1).lower()
            acc = match.group(2)
            canon_reg, ent_type = _REGISTRY_CANON[raw_reg]
            norm_acc = f"HGNC:{acc}" if canon_reg == "HGNC" and not acc.upper().startswith("HGNC:") else acc
            key = (canon_reg.lower(), norm_acc.upper())
            if key in seen:
                continue
            seen.add(key)
            entities.append(
                CanonicalBioEntity(
                    entity_type=ent_type,  # type: ignore[arg-type]
                    symbol_or_name=f"{canon_reg}:{acc}",
                    registry=canon_reg,  # type: ignore[arg-type]
                    accession=norm_acc,
                )
            )
    return entities


def parse_point_mutation(mutation: str) -> tuple[str, int, str] | None:
    """Parse mutations like 'G12D' or 'S:N501Y' into (ref_aa, 1_based_pos, alt_aa)."""
    match = _POINT_MUTATION_RE.match(mutation.strip())
    if match is None:
        return None
    return match.group(1), int(match.group(2)), match.group(3)


def validate_smiles_with_rdkit(smiles: str) -> tuple[bool, str, list[str]]:
    """Validate chemical SMILES/valence, physicochemical bounds, PAINS/Brenk, and covalent warheads."""
    res = check_molecule_assay_sanity(smiles)
    if not res.ok:
        return False, "; ".join(res.errors) or f"Invalid SMILES: {smiles!r}.", []
    alerts = list(res.warnings)
    if res.covalent_warheads:
        wh_msg = f"Covalent warhead(s) detected: {', '.join(res.covalent_warheads)}."
        if wh_msg not in alerts:
            alerts.append(wh_msg)
    return True, res.canonical_smiles, alerts


async def verify_entities_against_kb(
    entities: Sequence[CanonicalBioEntity],
    gateway: BioGatewayClient,
    *,
    expected_taxid: int | None = None,
) -> ProverCheckResult:
    """Verify declared biological entities, mutations, AlphaFold residue confidence, and KB provenance."""
    started = time.perf_counter()
    if not entities:
        return ProverCheckResult(
            prover="bio_kb",
            engine_used="vibe-bio-gateway",
            code="entities=0;provenance=UNRESOLVED",
            status="WARNING",
            stdout="",
            stderr="No canonical bio entities declared for KB verification.",
            duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )

    verified_notes: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []
    provenance_tags: list[KBProvenance] = []

    for entity in entities:
        smiles_to_check = entity.smiles.strip()
        if smiles_to_check:
            ok_smiles, canon_or_err, smi_alerts = validate_smiles_with_rdkit(smiles_to_check)
            if not ok_smiles:
                errors.append(f"SMILES validation failed for {entity.symbol_or_name}: {canon_or_err}")
                continue
            verified_notes.append(f"{entity.symbol_or_name} canonical SMILES validated ({canon_or_err}).")
            for alert in smi_alerts:
                warnings.append(f"Structural alert on {entity.symbol_or_name}: {alert}")

        record = await gateway.get_entity_record(entity.registry, entity.accession)
        if record is None:
            if smiles_to_check and entity.entity_type == "small_molecule":
                warnings.append(
                    f"Small molecule {entity.symbol_or_name} SMILES validated locally; "
                    f"{entity.registry}:{entity.accession} not resolved in KB."
                )
                continue
            errors.append(f"Unresolved {entity.registry} accession: {entity.accession} ({entity.symbol_or_name}).")
            continue

        prov = record_kb_provenance(record)
        provenance_tags.append(prov)

        if not smiles_to_check and record.get("smiles"):
            ok_smiles, canon_or_err, smi_alerts = validate_smiles_with_rdkit(str(record["smiles"]))
            if not ok_smiles:
                errors.append(f"KB SMILES validation failed for {entity.symbol_or_name}: {canon_or_err}")
                continue
            for alert in smi_alerts:
                warnings.append(f"Structural alert on {entity.symbol_or_name}: {alert}")

        rec_taxid = record.get("ncbi_taxid")
        if (
            expected_taxid is not None
            and entity.registry.lower() != "ncbi_tax"
            and entity.entity_type != "virus_strain"
            and isinstance(rec_taxid, int)
            and rec_taxid > 0
            and rec_taxid != expected_taxid
        ):
            org_name = str(record.get("organism", "")).lower()
            if "virus" in org_name or "phage" in org_name:
                verified_notes.append(f"[{prov}] {entity.registry}:{entity.accession} viral protein (taxid={rec_taxid}).")
            else:
                errors.append(
                    f"Taxon mismatch for {entity.registry}:{entity.accession}: expected {expected_taxid}, got {rec_taxid}."
                )
                continue

        if entity.mutations and entity.registry.lower() in {"uniprot", "alphafold"}:
            sequence = str(record.get("sequence", ""))
            raw_start = record.get("sequence_start")
            seq_start = (
                raw_start
                if isinstance(raw_start, int) and not isinstance(raw_start, bool) and raw_start >= 1
                else 1
            )
            seq_end = seq_start + len(sequence) - 1

            # Cross-check AlphaFold DB structural confidence at mutated/binding-site positions.
            af_record: dict[str, object] | None = (
                record
                if entity.registry.lower() == "alphafold"
                else await gateway.get_alphafold_entry(entity.accession)
            )
            claims_structured_pocket = bool(
                _STRUCTURAL_CLAIM_RE.search(f"{entity.symbol_or_name} {entity.notes}")
            )

            for mut in entity.mutations:
                parsed = parse_point_mutation(mut)
                if parsed is None:
                    errors.append(f"Malformed mutation '{mut}' on {entity.registry}:{entity.accession}.")
                    continue
                ref_aa, pos, _alt_aa = parsed
                idx = pos - seq_start
                if idx < 0 or idx >= len(sequence):
                    errors.append(
                        f"Mutation {mut} out of range for {entity.registry}:{entity.accession} "
                        f"(span={seq_start}..{seq_end}, seq_len={len(sequence)})."
                    )
                    continue
                actual_aa = sequence[idx]
                if actual_aa != ref_aa:
                    errors.append(
                        f"Residue mismatch for {entity.registry}:{entity.accession} mutation {mut}: "
                        f"canonical position {pos} is '{actual_aa}', not '{ref_aa}'."
                    )
                    continue
                verified_notes.append(
                    f"[{prov}] {entity.registry}:{entity.accession}:{mut} ref residue confirmed ({actual_aa})."
                )
                if af_record is not None:
                    af_prov = record_kb_provenance(af_record)
                    if entity.registry.lower() != "alphafold":
                        provenance_tags.append(af_prov)
                    conf = assess_alphafold_residue_confidence(af_record, pos)
                    plddt_val = conf["plddt"]
                    band = conf["confidence_band"]
                    plddt_str = f"{plddt_val:.1f}" if isinstance(plddt_val, (int, float)) else "n/a"
                    af_acc = af_record.get("accession", entity.accession)
                    if conf["source"] == "global_fallback":
                        verified_notes.append(
                            f"[{af_prov}] AlphaFold:{af_acc} pos {pos} ({mut}) "
                            f"global_pLDDT={plddt_str} (residue-level unavailable; {band})."
                        )
                        if claims_structured_pocket:
                            warnings.append(
                                f"AlphaFold:{af_acc} residue {mut} (pos {pos}) only has protein-wide "
                                f"global_pLDDT={plddt_str} (residue-level pLDDT unavailable) — "
                                "verify local pocket order before treating as a rigid binding site."
                            )
                    else:
                        verified_notes.append(
                            f"[{af_prov}] AlphaFold:{af_acc} pos {pos} ({mut}) pLDDT={plddt_str} ({band})."
                        )
                    if conf["is_disordered"] and (entity.registry.lower() == "alphafold" or claims_structured_pocket):
                        warnings.append(
                            f"AlphaFold:{af_acc} residue {mut} (pos {pos}) "
                            f"lies in a low-confidence/disordered region (pLDDT={plddt_str}, {band}) — "
                            "do not treat as a rigid structured pocket without experimental structural validation."
                        )
        else:
            verified_notes.append(f"[{prov}] {entity.registry}:{entity.accession} resolved ({entity.symbol_or_name}).")

        if entity.registry.lower() == "alphafold":
            raw_plddt = record.get("global_plddt")
            raw_vlow = record.get("fraction_plddt_very_low")
            global_plddt = float(raw_plddt) if isinstance(raw_plddt, (int, float)) else 0.0
            frac_vlow = float(raw_vlow) if isinstance(raw_vlow, (int, float)) else 0.0
            if global_plddt > 0.0:
                verified_notes.append(
                    f"[{prov}] AlphaFold:{record.get('accession', entity.accession)} global pLDDT={global_plddt:.1f} "
                    f"(very_low_frac={frac_vlow:.2f})."
                )
            if record.get("is_isoform_fallback"):
                warnings.append(
                    f"AlphaFold:{entity.accession} resolved via isoform fallback "
                    f"({record.get('uniprot_accession', 'unknown')}); canonical full-length model unavailable."
                )
            if record.get("is_fragment"):
                warnings.append(
                    f"AlphaFold:{entity.accession} exceeds 2700 aa and is fragmented in AFDB; "
                    "verify residue coordinates against the matching fragment."
                )
            if frac_vlow >= 0.5 or (0.0 < global_plddt < 50.0):
                warnings.append(
                    f"AlphaFold:{record.get('accession', entity.accession)} has low structural confidence "
                    f"(global pLDDT={global_plddt:.1f}, fraction_very_low={frac_vlow:.2f}); "
                    "likely highly intrinsically disordered — restrict structural claims to ordered domains."
                )

    overall_prov = _aggregate_provenance(provenance_tags)
    stdout_lines = [f"[KB_PROVENANCE={overall_prov}]", *verified_notes] if verified_notes else []
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    status = "FAILED" if errors else ("WARNING" if warnings else "VERIFIED")
    return ProverCheckResult(
        prover="bio_kb",
        engine_used="vibe-bio-gateway",
        code=f"entities={len(entities)};provenance={overall_prov}",
        status=status,  # type: ignore[arg-type]
        stdout="\n".join(stdout_lines),
        stderr="\n".join(errors or warnings),
        duration_ms=elapsed_ms,
    )


async def verify_expression_context_against_kb(
    gene_symbols: Sequence[str],
    gateway: BioGatewayClient,
    *,
    tissue_uberon_id: str = "",
    cell_type_cl_id: str = "",
    min_tpm: float = 1.0,
) -> ProverCheckResult:
    """Verify gene expression claims against GTEx/HPA for the declared UBERON tissue and CL cell type."""
    started = time.perf_counter()
    cleaned = [g.strip().upper() for g in gene_symbols if g and g.strip()]
    if not cleaned:
        return ProverCheckResult(
            prover="bio_expression",
            engine_used="vibe-bio-gateway",
            code="genes=0;provenance=UNRESOLVED",
            status="WARNING",
            stderr="No gene symbols supplied for expression-context verification.",
            duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )

    notes: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []
    prov_tags: list[KBProvenance] = []
    ctx_label = "/".join(x for x in (tissue_uberon_id, cell_type_cl_id) if x) or "unspecified_context"

    for gene in cleaned:
        rec = await gateway.get_tissue_expression(
            gene,
            tissue_uberon_id=tissue_uberon_id,
            cell_type_cl_id=cell_type_cl_id,
        )
        if rec is None:
            warnings.append(f"Expression record for {gene} in {ctx_label} unavailable in GTEx/HPA.")
            continue
        prov = record_kb_provenance(rec)
        prov_tags.append(prov)
        if rec.get("context_matched") is False:
            warnings.append(
                f"Expression context {ctx_label} could not be mapped in {rec.get('source', 'KB')} for {gene}; "
                "refusing to infer expression from unrelated tissues."
            )
            continue
        tpm = float(rec.get("median_tpm", 0.0) or 0.0)
        expressed = bool(rec.get("expressed", tpm >= min_tpm)) and tpm >= min_tpm
        if expressed:
            notes.append(f"[{prov}] {gene} expressed in {ctx_label} (median_tpm={tpm:.2f}, source={rec.get('source', 'KB')}).")
        else:
            errors.append(
                f"Expression mismatch: {gene} is not appreciably expressed in {ctx_label} "
                f"(median_tpm={tpm:.2f} < {min_tpm:.2f}, source={rec.get('source', 'KB')})."
            )

    overall_prov = _aggregate_provenance(prov_tags)
    stdout_lines = [f"[KB_PROVENANCE={overall_prov}]", *notes] if notes else []
    status = "FAILED" if errors else ("WARNING" if warnings else "VERIFIED")
    return ProverCheckResult(
        prover="bio_expression",
        engine_used="vibe-bio-gateway",
        code=f"genes={len(cleaned)};provenance={overall_prov}",
        status=status,  # type: ignore[arg-type]
        stdout="\n".join(stdout_lines),
        stderr="\n".join(errors or warnings),
        duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )


async def verify_pathway_edges_against_kb(
    edges: Sequence[tuple[str, str]],
    gateway: BioGatewayClient,
    *,
    species_taxid: int = 9606,
    min_combined_score: float = 0.4,
) -> ProverCheckResult:
    """Verify protein-protein interaction edges (e.g. MechanismDAG links) against STRING."""
    started = time.perf_counter()
    if not edges:
        return ProverCheckResult(
            prover="bio_pathway_edges",
            engine_used="vibe-bio-gateway",
            code="edges=0;provenance=UNRESOLVED",
            status="WARNING",
            stderr="No pathway interaction edges supplied for STRING verification.",
            duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )

    notes: list[str] = []
    warnings: list[str] = []
    prov_tags: list[KBProvenance] = []

    for protein_a, protein_b in edges:
        rec = await gateway.get_string_interaction(protein_a, protein_b, species_taxid=species_taxid)
        if rec is None:
            warnings.append(f"No STRING interaction found for {protein_a}--{protein_b} (taxid={species_taxid}).")
            continue
        prov = record_kb_provenance(rec)
        prov_tags.append(prov)
        score = float(rec.get("combined_score", 0.0) or 0.0)
        if score >= min_combined_score:
            notes.append(f"[{prov}] STRING edge {protein_a}--{protein_b} supported (combined_score={score:.3f}).")
        else:
            warnings.append(
                f"Weak STRING interaction for {protein_a}--{protein_b} "
                f"(combined_score={score:.3f} < {min_combined_score:.2f})."
            )

    overall_prov = _aggregate_provenance(prov_tags)
    stdout_lines = [f"[KB_PROVENANCE={overall_prov}]", *notes] if notes else []
    status = "WARNING" if warnings else "VERIFIED"
    return ProverCheckResult(
        prover="bio_pathway_edges",
        engine_used="vibe-bio-gateway",
        code=f"edges={len(edges)};provenance={overall_prov}",
        status=status,  # type: ignore[arg-type]
        stdout="\n".join(stdout_lines),
        stderr="\n".join(warnings),
        duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )
