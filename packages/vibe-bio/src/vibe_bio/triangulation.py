"""Orthogonal biological methodology tracks for in-silico hypothesis prioritization."""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from agentic_science_core.schemas import TriangulationPairResult, TriangulationSummary
from agentic_science_sandbox.sandbox import get_verification_semaphore

from .sandbox_plugin import run_bio_compute

BioMethodologyTrack = Literal[
    "biochemical_kinetic",
    "structural_evolutionary",
    "systems_omics_pathway",
    "wildcard_translational",
]

_ROLE_TO_TRACK: dict[str, BioMethodologyTrack] = {
    "computational": "biochemical_kinetic",
    "formal_theorist": "structural_evolutionary",
    "phenomenologist": "systems_omics_pathway",
    "scholar": "wildcard_translational",
    "repair_scholar": "biochemical_kinetic",
}

_TRACK_INSTRUCTIONS: dict[str, str] = {
    "biochemical_kinetic": (
        "Track A (Biochemical & Kinetic): Evaluate rate laws, thermodynamic feasibility, binding occupancy, "
        "and parameter sensitivity ranges. Flag conclusions that flip under plausible uncertainty."
    ),
    "structural_evolutionary": (
        "Track B (Structural & Evolutionary): Check canonical protein isoform/strain numbering, binding "
        "interfaces, conservation, and latency-program constraints."
    ),
    "systems_omics_pathway": (
        "Track C (Systems, Omics & Pathway): Ground claims in signaling topology, cell-type/tissue expression, "
        "and single-cell vs. bulk transcriptomic dilution caveats."
    ),
    "wildcard_translational": (
        "Track D (Wildcard & Translational): Surface non-canonical hypotheses, cross-species analogies, "
        "and dominant experimental confounders requiring counter-screens."
    ),
}


def assign_bio_methodology_tracks(role_map: Mapping[str, str]) -> dict[str, BioMethodologyTrack]:
    """Map agent_id -> role into one of four biological methodology tracks."""
    assigned: dict[str, BioMethodologyTrack] = {}
    for agent_id, role in role_map.items():
        if role == "referee":
            continue
        assigned[agent_id] = _ROLE_TO_TRACK.get(role, "wildcard_translational")
    return assigned


def bio_methodology_track_instruction(track: str) -> str:
    """Return prompt instruction for a biological methodology track."""
    return _TRACK_INSTRUCTIONS.get(track, _TRACK_INSTRUCTIONS["wildcard_translational"])


def evaluate_track_convergence(
    track_results: Mapping[str, float],
    *,
    relative_tolerance: float = 0.25,
) -> dict[str, object]:
    """Check whether >=2 distinct biological tracks agree on RESULT_METRIC (in-silico prioritization only)."""
    if len(track_results) < 2:
        return {
            "converged_in_silico": False,
            "trust_tier": "UNVERIFIED",
            "note": "Need at least 2 distinct in-silico tracks to evaluate convergence.",
        }
    values = list(track_results.values())
    same_sign = all(v > 0 for v in values) or all(v < 0 for v in values) or all(v == 0 for v in values)
    max_abs = max(abs(v) for v in values)
    spread = max(values) - min(values)
    rel_spread = 0.0 if max_abs == 0 else spread / max_abs
    converged = same_sign and rel_spread <= relative_tolerance
    return {
        "converged_in_silico": converged,
        "same_sign": same_sign,
        "relative_spread": round(rel_spread, 4),
        "trust_tier": "TRACKS_CONVERGED_IN_SILICO" if converged else "CONTESTED_IN_LITERATURE",
        "note": (
            "In-silico convergence prioritizes experiments; it is NOT independent wet-lab corroboration."
        ),
    }


_METRIC_MARKER = "__VIBE_RESULT_METRIC__="


async def _extract_numeric_metric_async(
    code: str,
    *,
    timeout_seconds: float,
) -> float | None:
    """Safely evaluate `code` in the VIBE sandbox and extract numeric `RESULT_METRIC` if defined."""
    if not code or not code.strip() or "RESULT_METRIC" not in code:
        return None
    snippet = (
        f"{code.strip()}\n\n"
        f"print('{_METRIC_MARKER}' + str(float(RESULT_METRIC)))\n"
    )
    sem = get_verification_semaphore()
    async with sem:
        res = await asyncio.to_thread(
            run_bio_compute,
            snippet,
            timeout_seconds=timeout_seconds,
            require_assertion=False,
        )
    if res.status != "VERIFIED" or not res.stdout:
        return None
    for line in reversed(res.stdout.splitlines()):
        if line.startswith(_METRIC_MARKER):
            raw = line[len(_METRIC_MARKER) :].strip()
            try:
                val = json.loads(raw)
                fval = float(val)
                return fval if math.isfinite(fval) else None
            except (ValueError, TypeError):
                return None
    return None


async def run_bio_triangulation_async(
    proposals: Sequence[Any],
    *,
    expected_symbols: list[str] | None = None,
    symbol_assumptions: dict[str, str] | None = None,
    timeout_seconds: float | None = None,
    relative_tolerance: float = 0.25,
) -> TriangulationSummary:
    """Compare surviving VERIFIED proposals from distinct biological tracks on `RESULT_METRIC`.

    In-silico convergence prioritizes experiments; it is NOT independent wet-lab corroboration.
    """
    del expected_symbols, symbol_assumptions
    timeout = float(timeout_seconds) if timeout_seconds is not None else 15.0

    candidates = [
        p
        for p in proposals
        if getattr(getattr(p, "verification", None), "status", None) == "VERIFIED"
    ]
    if len(candidates) < 2:
        return TriangulationSummary()

    metric_map: dict[str, float | None] = {}
    for prop in candidates:
        code = str(getattr(getattr(prop, "verification", None), "code", "") or "")
        metric_map[prop.proposal_id] = await _extract_numeric_metric_async(
            code, timeout_seconds=timeout
        )

    pairs: list[TriangulationPairResult] = []
    discrepancies: list[TriangulationPairResult] = []
    triangulated: set[str] = set()
    agreements = 0
    disagreements = 0

    for i in range(len(candidates)):
        pa = candidates[i]
        ta = str(getattr(pa, "methodology_track", "") or "")
        for j in range(i + 1, len(candidates)):
            pb = candidates[j]
            tb = str(getattr(pb, "methodology_track", "") or "")
            if ta and tb and ta == tb:
                continue
            started = time.perf_counter()
            va = metric_map.get(pa.proposal_id)
            vb = metric_map.get(pb.proposal_id)
            if va is None or vb is None:
                pairs.append(
                    TriangulationPairResult(
                        proposal_a_id=pa.proposal_id,
                        proposal_b_id=pb.proposal_id,
                        track_a=ta,
                        track_b=tb,
                        method="skipped",
                        agreed=False,
                        detail="Missing finite numeric RESULT_METRIC in one or both proposals.",
                        duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
                    )
                )
                continue

            outcome = evaluate_track_convergence(
                {pa.proposal_id: va, pb.proposal_id: vb},
                relative_tolerance=relative_tolerance,
            )
            agreed = bool(outcome["converged_in_silico"])
            rel_err = float(outcome["relative_spread"])  # type: ignore[arg-type]
            pair_res = TriangulationPairResult(
                proposal_a_id=pa.proposal_id,
                proposal_b_id=pb.proposal_id,
                track_a=ta,
                track_b=tb,
                method="numeric",
                agreed=agreed,
                max_rel_error=rel_err,
                detail=(
                    f"In-silico numeric check: {pa.proposal_id}={va:.4g} vs "
                    f"{pb.proposal_id}={vb:.4g} (rel_spread={rel_err:.4g}). "
                    "Not independent wet-lab corroboration."
                ),
                duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
            )
            pairs.append(pair_res)
            if agreed:
                agreements += 1
                triangulated.add(pa.proposal_id)
                triangulated.add(pb.proposal_id)
            else:
                disagreements += 1
                discrepancies.append(pair_res)

    return TriangulationSummary(
        triangulated_proposal_ids=sorted(triangulated),
        discrepancy_pairs=discrepancies,
        pairs=pairs,
        agreement_count=agreements,
        disagreement_count=disagreements,
    )
