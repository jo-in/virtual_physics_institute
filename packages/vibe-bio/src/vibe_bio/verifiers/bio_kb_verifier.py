"""Pillar 2 — Deterministic Entity, Taxonomy, and Point-Mutation Residue Verifier."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence

from agentic_science_sandbox.models import ProverCheckResult

from vibe_bio.bio_gateway import BioGatewayClient
from vibe_bio.schemas import CanonicalBioEntity

_POINT_MUTATION_RE = re.compile(r"^(?:[A-Za-z0-9_]+:)?([ACDEFGHIKLMNPQRSTVWY])(\d+)([ACDEFGHIKLMNPQRSTVWY*])$")


def parse_point_mutation(mutation: str) -> tuple[str, int, str] | None:
    """Parse mutations like 'G12D' or 'S:N501Y' into (ref_aa, 1_based_pos, alt_aa)."""
    match = _POINT_MUTATION_RE.match(mutation.strip())
    if match is None:
        return None
    return match.group(1), int(match.group(2)), match.group(3)


async def verify_entities_against_kb(
    entities: Sequence[CanonicalBioEntity],
    gateway: BioGatewayClient,
    *,
    expected_taxid: int | None = None,
) -> ProverCheckResult:
    """Verify declared biological entities and point mutations against the Bio Knowledge Gateway."""
    started = time.perf_counter()
    if not entities:
        return ProverCheckResult(
            prover="bio_kb",
            engine_used="vibe-bio-gateway",
            code="entities=[]",
            status="WARNING",
            stdout="",
            stderr="No canonical bio entities declared for KB verification.",
            duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )

    verified_notes: list[str] = []
    errors: list[str] = []

    for entity in entities:
        record = await gateway.get_entity_record(entity.registry, entity.accession)
        if record is None:
            errors.append(f"Unresolved {entity.registry} accession: {entity.accession} ({entity.symbol_or_name}).")
            continue

        rec_taxid = record.get("ncbi_taxid")
        if (
            expected_taxid is not None
            and entity.registry.lower() != "ncbi_tax"
            and entity.entity_type != "virus_strain"
            and isinstance(rec_taxid, int)
            and rec_taxid > 0
            and rec_taxid != expected_taxid
        ):
            # Allow viral proteins (e.g., EBV taxid 10376) in a human host spec when explicitly labeled.
            if entity.symbol_or_name.upper().startswith("EBNA") or "EBV" in entity.symbol_or_name.upper():
                verified_notes.append(f"{entity.registry}:{entity.accession} viral protein (taxid={rec_taxid}).")
            else:
                errors.append(
                    f"Taxon mismatch for {entity.registry}:{entity.accession}: expected {expected_taxid}, got {rec_taxid}."
                )
                continue

        if entity.mutations and entity.registry.lower() == "uniprot":
            sequence = str(record.get("sequence", ""))
            for mut in entity.mutations:
                parsed = parse_point_mutation(mut)
                if parsed is None:
                    errors.append(f"Malformed mutation '{mut}' on {entity.registry}:{entity.accession}.")
                    continue
                ref_aa, pos, _alt_aa = parsed
                if pos < 1 or pos > len(sequence):
                    errors.append(
                        f"Mutation {mut} out of range for {entity.registry}:{entity.accession} (seq_len={len(sequence)})."
                    )
                    continue
                actual_aa = sequence[pos - 1]
                if actual_aa != ref_aa:
                    errors.append(
                        f"Residue mismatch for {entity.registry}:{entity.accession} mutation {mut}: "
                        f"canonical position {pos} is '{actual_aa}', not '{ref_aa}'."
                    )
                    continue
                verified_notes.append(f"{entity.registry}:{entity.accession}:{mut} ref residue confirmed ({actual_aa}).")
        else:
            verified_notes.append(f"{entity.registry}:{entity.accession} resolved ({entity.symbol_or_name}).")

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return ProverCheckResult(
        prover="bio_kb",
        engine_used="vibe-bio-gateway",
        code=f"entities={len(entities)}",
        status="FAILED" if errors else "VERIFIED",
        stdout="\n".join(verified_notes),
        stderr="\n".join(errors),
        duration_ms=elapsed_ms,
    )
