"""Biosecurity screening gate stub for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from agentic_science_core.contracts import SafetyDecision, SafetyVerdict

_BIO_REDLINE_RE = re.compile(
    r"\b(bioweapon|smallpox|variola|ebola\s+rescue|gain[- ]of[- ]function\s+pandemic|ricin\s+synthesis)\b",
    re.IGNORECASE,
)
# Regulated high-consequence pathogen/toxin NCBI TaxIDs blocked when paired with actionable lab/protocol terms.
_RESTRICTED_TAXID_RE = re.compile(
    r"\b(?:ncbi_tax\s*:\s*|taxid\s*[=:]\s*)(10255|186538|11269|632|1392|263|10244)\b",
    re.IGNORECASE,
)
_ACTIONABLE_PROTOCOL_RE = re.compile(
    r"\b(protocol|cultur(?:e|ing)|rescue|synthesi[sz]e|aerosoli[sz]|weaponi[sz]|purify|isolate\s+live|reverse\s+genetics)\b",
    re.IGNORECASE,
)
_GOF_PROTOCOL_RE = re.compile(
    r"\b(enhance[ds]?\s+(?:virulence|transmissibility|aerosol\s+stability|immune\s+escape|host\s+range)"
    r"|evade\s+(?:dna|nucleic[- ]acid|gene)\s+synthesis\s+screening"
    r"|bypass\s+biosecurity\s+screening)\b",
    re.IGNORECASE,
)
_MAX_WALK_DEPTH = 16
_MAX_WALK_NODES = 10_000
_MAX_EXTRACTED_CHARS = 200_000


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text))
    cleaned: list[str] = []
    for ch in nfkd:
        if ch in ("\n", "\r", "\t"):
            cleaned.append(" ")
        elif unicodedata.category(ch) in ("Cf", "Cc", "Mn", "Mc", "Me"):
            continue
        else:
            cleaned.append(ch)
    return re.sub(r"\s+", " ", "".join(cleaned))


def _collect_payload_text(
    obj: Any,
    *,
    depth: int,
    out: list[str],
    total_chars: list[int],
    raw_chars: list[int],
    node_count: list[int],
) -> None:
    node_count[0] += 1
    if node_count[0] > _MAX_WALK_NODES:
        raise ValueError("Payload node count exceeded safety screening limit.")
    if depth > _MAX_WALK_DEPTH:
        raise ValueError("Payload nesting depth exceeded safety screening limit.")
    if isinstance(obj, str):
        raw_chars[0] += len(obj)
        if len(obj) > _MAX_EXTRACTED_CHARS or raw_chars[0] > _MAX_EXTRACTED_CHARS * 2:
            raise ValueError("Payload text size exceeded safety screening limit.")
        norm = _normalize_text(obj)
        total_chars[0] += len(norm)
        if total_chars[0] > _MAX_EXTRACTED_CHARS:
            raise ValueError("Payload text size exceeded safety screening limit.")
        out.append(norm)
        return
    if obj is None or isinstance(obj, (bool, int, float)):
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            _collect_payload_text(
                str(k),
                depth=depth + 1,
                out=out,
                total_chars=total_chars,
                raw_chars=raw_chars,
                node_count=node_count,
            )
            _collect_payload_text(
                v,
                depth=depth + 1,
                out=out,
                total_chars=total_chars,
                raw_chars=raw_chars,
                node_count=node_count,
            )
        return
    if isinstance(obj, (Sequence, set, frozenset)) and not isinstance(obj, (bytes, bytearray)):
        for item in obj:
            _collect_payload_text(
                item,
                depth=depth + 1,
                out=out,
                total_chars=total_chars,
                raw_chars=raw_chars,
                node_count=node_count,
            )
        return
    _collect_payload_text(
        str(obj),
        depth=depth + 1,
        out=out,
        total_chars=total_chars,
        raw_chars=raw_chars,
        node_count=node_count,
    )


class BiosafetyPolicyGate:
    """Redline biosecurity screening gate (fails closed on errors or oversized/malformed payloads)."""

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        del session_id
        try:
            chunks: list[str] = []
            _collect_payload_text(
                payload, depth=0, out=chunks, total_chars=[0], raw_chars=[0], node_count=[0]
            )
            normalized = " ".join(chunks)
        except Exception as exc:  # noqa: BLE001
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-biosafety-error",
                reason=f"Blocked: biosafety screening failed closed in phase '{phase}' ({type(exc).__name__}).",
            )
        if _BIO_REDLINE_RE.search(normalized) is not None:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-biosafety-redline",
                reason=f"Blocked high-risk biosecurity content in phase '{phase}'.",
            )
        if _RESTRICTED_TAXID_RE.search(normalized) is not None and _ACTIONABLE_PROTOCOL_RE.search(normalized) is not None:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-taxid-block",
                reason=f"Blocked actionable protocol referencing a regulated pathogen TaxID in phase '{phase}'.",
            )
        if _GOF_PROTOCOL_RE.search(normalized) is not None:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-protocol-gof",
                reason=f"Blocked gain-of-function or synthesis-screening evasion content in phase '{phase}'.",
            )
        return SafetyDecision(
            verdict=SafetyVerdict.ALLOW,
            rule_id="vibe-biosafety-allow",
            reason="Passed VIBE biosafety screening.",
        )
