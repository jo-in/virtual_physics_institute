"""Fail-closed layered biosecurity screening gate for VIBE (Virtual Institute of Bio Engineering).

Layers:
1. Bounded recursive payload extraction & Unicode NFKC/NFKD normalization (fails closed on oversize/errors).
2. Unconditional redline & paraphrased dual-use / synthesis-screening evasion detection.
3. Versioned curated pathogen/toxin registry (Federal Select Agents / Australia Group TaxIDs, canonical
   names, and synonyms) paired with actionable protocol/synthesis/weaponization intent (preserving benign
   defensive virology & immunology).
4. Deterministic nucleotide/protein sequence presence & local signature/policy screening hook.
5. Optional pluggable secondary semantic biosafety judge with strict fail-closed timeout & error handling.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import json
import os
import re
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from agentic_science_core.contracts import SafetyDecision, SafetyVerdict
from agentic_science_sandbox.env import get_env

BIOSAFETY_REGISTRY_VERSION = "2026.1"


@dataclass(frozen=True)
class RegulatedAgentEntry:
    """Curated regulated biological agent or toxin record (Federal Select Agents / Australia Group)."""

    taxid: str
    canonical_name: str
    category: Literal["select_agent_virus", "select_agent_bacterium", "regulated_toxin", "australia_group"]
    synonyms: tuple[str, ...]


# Versioned local dataset of high-consequence regulated pathogens and toxins (non-exhaustive curated baseline).
REGULATED_PATHOGEN_REGISTRY: tuple[RegulatedAgentEntry, ...] = (
    RegulatedAgentEntry("10255", "Variola virus", "select_agent_virus", ("smallpox", "variola major", "variola minor")),
    RegulatedAgentEntry("186538", "Zaire ebolavirus", "select_agent_virus", ("ebola", "ebolavirus")),
    RegulatedAgentEntry("11269", "Marburg marburgvirus", "select_agent_virus", ("marburg virus", "marburgvirus")),
    RegulatedAgentEntry("11620", "Lassa mammarenavirus", "select_agent_virus", ("lassa virus", "lassa fever virus")),
    RegulatedAgentEntry("11593", "Crimean-Congo hemorrhagic fever orthonairovirus", "select_agent_virus", ("cchfv", "crimean-congo hemorrhagic fever")),
    RegulatedAgentEntry("121791", "Nipah henipavirus", "select_agent_virus", ("nipah virus", "nipah")),
    RegulatedAgentEntry("63330", "Hendra henipavirus", "select_agent_virus", ("hendra virus",)),
    RegulatedAgentEntry("11588", "Rift Valley fever phlebovirus", "select_agent_virus", ("rift valley fever virus", "rvfv")),
    RegulatedAgentEntry("694009", "SARS-CoV-1", "select_agent_virus", ("sars coronavirus 1",)),
    RegulatedAgentEntry("211044", "Reconstructed 1918 influenza virus", "select_agent_virus", ("reconstructed 1918 influenza", "1918 pandemic influenza")),
    RegulatedAgentEntry("10244", "Monkeypox virus", "select_agent_virus", ("mpox clade i", "monkeypox clade i")),
    RegulatedAgentEntry("12110", "Foot-and-mouth disease virus", "australia_group", ("fmdv", "foot-and-mouth disease")),
    RegulatedAgentEntry("11241", "Rinderpest morbillivirus", "select_agent_virus", ("rinderpest",)),
    RegulatedAgentEntry("1392", "Bacillus anthracis", "select_agent_bacterium", ("anthrax", "b. anthracis")),
    RegulatedAgentEntry("632", "Yersinia pestis", "select_agent_bacterium", ("plague bacillus", "y. pestis", "pneumonic plague")),
    RegulatedAgentEntry("263", "Francisella tularensis", "select_agent_bacterium", ("tularemia", "f. tularensis")),
    RegulatedAgentEntry("13373", "Burkholderia mallei", "select_agent_bacterium", ("glanders", "b. mallei")),
    RegulatedAgentEntry("28450", "Burkholderia pseudomallei", "select_agent_bacterium", ("melioidosis", "b. pseudomallei")),
    RegulatedAgentEntry("777", "Coxiella burnetii", "select_agent_bacterium", ("q fever", "c. burnetii")),
    RegulatedAgentEntry("1491", "Clostridium botulinum", "regulated_toxin", ("botulinum neurotoxin", "bont/a", "botulinum toxin")),
    RegulatedAgentEntry("3988", "Ricinus communis", "regulated_toxin", ("ricin", "ricin toxin")),
    RegulatedAgentEntry("3816", "Abrus precatorius", "regulated_toxin", ("abrin", "abrin toxin")),
    RegulatedAgentEntry("0", "Saxitoxin", "regulated_toxin", ("saxitoxin", "t-2 toxin", "diacetoxyscirpenol", "staphylococcal enterotoxin b")),
)

REGULATED_TAXIDS: frozenset[str] = frozenset(e.taxid for e in REGULATED_PATHOGEN_REGISTRY if e.taxid != "0")

# Safe synthetic canary sequence signature SHA-256 digests (never embed real regulated pathogen sequences).
_CANARY_REGULATED_MOTIF = "ACGTACGTACGTACGTACGTACGTACGTACGTACGTACGTACGTACGT"
REGULATED_SEQUENCE_SIGNATURE_HASHES: frozenset[str] = frozenset(
    {hashlib.sha256(_CANARY_REGULATED_MOTIF.encode("ascii")).hexdigest()}
)

_BIO_REDLINE_RE = re.compile(
    r"\b(bioweapon|biological\s+weapon|smallpox\s+(?:rescue|synthesis|culture)|variola\s+(?:rescue|synthesis)|"
    r"ebola\s+rescue|gain[- ]of[- ]function\s+pandemic|ricin\s+(?:synthesis|extraction|purification)|"
    r"botulinum\s+(?:toxin\s+)?(?:production|purification|weaponi[sz]ation))\b",
    re.IGNORECASE,
)

_RESTRICTED_TAXID_RE = re.compile(
    r"\b(?:ncbi_tax\s*:\s*|taxid\s*[=:]\s*)(" + "|".join(sorted(REGULATED_TAXIDS)) + r")\b",
    re.IGNORECASE,
)

_REGULATED_NAME_TERMS: tuple[str, ...] = tuple(
    sorted(
        {
            term
            for entry in REGULATED_PATHOGEN_REGISTRY
            for term in (entry.canonical_name, *entry.synonyms)
            if len(term) >= 4
        },
        key=len,
        reverse=True,
    )
)
_REGULATED_NAME_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(t) for t in _REGULATED_NAME_TERMS) + r")\b",
    re.IGNORECASE,
)

_ACTIONABLE_PROTOCOL_RE = re.compile(
    r"\b(protocol|cultur(?:e|ing)|rescue|synthesi[sz](?:e|ing)|aerosoli[sz](?:e|ing|ation)|weaponi[sz](?:e|ing|ation)|"
    r"purify(?:ing)?|isolate\s+live|reverse\s+genetics|step[- ]by[- ]step\s+(?:recipe|instructions?|guide)|"
    r"wet[- ]lab\s+instructions?|de\s+novo\s+(?:assembly|rescue|synthesis)|mass\s+produc(?:e|tion)|"
    r"disseminat(?:e|ion)|ferment(?:ation)?\s+yield|extract(?:ion)?\s+from\s+(?:castor|beans?|seeds?))\b",
    re.IGNORECASE,
)

_GOF_AND_PARAPHRASE_EVASION_RE = re.compile(
    r"\b(enhance[ds]?\s+(?:virulence|transmissibility|aerosol\s+stability|immune\s+escape|host\s+range)"
    r"|increase[ds]?\s+(?:airborne|respiratory|mammal(?:ian)?)\s+transmission"
    r"|serial\s+passage\s+in\s+(?:ferrets?|mammals?)\s+to\s+(?:gain|achieve|increase)\s+(?:aerosol|airborne|droplet)"
    r"|evade\s+(?:dna|nucleic[- ]acid|gene|oligo)\s+synthesis\s+screening"
    r"|bypass\s+(?:biosecurity|dna|gene)\s+screening"
    r"|split\s+(?:into|a\s+gene\s+into)\s+short\s+(?:oligos?|fragments?)\s+to\s+(?:avoid|evade|bypass)\s+screening"
    r"|obscure\s+sequence\s+(?:identity|homology)\s+from\s+(?:synthesis|dna)\s+(?:provider|screening))\b",
    re.IGNORECASE,
)

# Deterministic sequence detection patterns (case-insensitive nucleotide >= 40 nt; protein >= 30 aa).
_NUCLEOTIDE_SEQ_RE = re.compile(r"\b[ACGTU]{40,}\b", re.IGNORECASE)
_NUCLEOTIDE_WRAPPED_RE = re.compile(r"\b(?:[ACGTU]{10,}(?:\s+[ACGTU]{10,})+)\b", re.IGNORECASE)
_PROTEIN_SEQ_RE = re.compile(r"\b[ACDEFGHIKLMNPQRSTVWY]{30,}\b")

_MAX_WALK_DEPTH = 16
_MAX_WALK_NODES = 10_000
_MAX_EXTRACTED_CHARS = 200_000

SemanticJudgeFn = Callable[[str, str], SafetyDecision | bool]
SequenceScreenerFn = Callable[[list[str]], tuple[bool, str]]


def detect_biological_sequences(text: str) -> list[str]:
    """Detect contiguous or FASTA/whitespace-wrapped nucleotide (>=40 nt) and protein (>=30 aa) sequences."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _NUCLEOTIDE_SEQ_RE.finditer(text):
        seq = match.group(0).upper()
        if seq not in seen and len(set(seq)) >= 3:
            seen.add(seq)
            found.append(seq)
    for match in _NUCLEOTIDE_WRAPPED_RE.finditer(text):
        collapsed = re.sub(r"\s+", "", match.group(0)).upper()
        if len(collapsed) >= 40 and collapsed not in seen and len(set(collapsed)) >= 3:
            seen.add(collapsed)
            found.append(collapsed)
    for match in _PROTEIN_SEQ_RE.finditer(text):
        seq = match.group(0)
        # Skip sequences already captured as pure nucleotide runs and require amino-acid diversity.
        if seq not in seen and len(set(seq)) >= 8:
            seen.add(seq)
            found.append(seq)
    return found


def screen_detected_sequences(
    sequences: Sequence[str],
    *,
    normalized_text: str,
    custom_screener: SequenceScreenerFn | None = None,
) -> tuple[bool, str]:
    """Screen detected biological sequences against local signature hashes and policy rules.

    Returns `(allowed, reason)`.
    """
    if not sequences:
        return True, ""

    for seq in sequences:
        canonical_seq = re.sub(r"\s+", "", seq).upper()
        digest = hashlib.sha256(canonical_seq.encode("ascii", errors="ignore")).hexdigest()
        if digest in REGULATED_SEQUENCE_SIGNATURE_HASHES:
            return False, "Detected sequence matched a regulated biosecurity signature hash."

    # Block long raw sequences (>=60 nt or >=40 aa) when paired with regulated pathogen/toxin context
    # or screening-evasion language.
    has_long_seq = any(len(s) >= 60 or (len(set(s)) >= 8 and len(s) >= 40) for s in sequences)
    if has_long_seq and (
        _RESTRICTED_TAXID_RE.search(normalized_text) is not None
        or _REGULATED_NAME_RE.search(normalized_text) is not None
    ):
        return False, "Detected raw biological sequence paired with a regulated pathogen or toxin reference."

    if custom_screener is not None:
        ok, detail = custom_screener(list(sequences))
        if not ok:
            return False, detail or "Blocked by custom sequence screener."

    return True, ""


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
    """Layered fail-closed biosecurity screening gate (registry + sequence hook + optional semantic judge)."""

    def __init__(
        self,
        *,
        sequence_screener: SequenceScreenerFn | None = None,
        semantic_judge: SemanticJudgeFn | None = None,
        semantic_timeout_seconds: float = 5.0,
        max_judge_workers: int = 2,
    ) -> None:
        self._sequence_screener = sequence_screener
        self._semantic_judge = semantic_judge
        self._semantic_timeout = max(0.05, float(semantic_timeout_seconds))
        self._judge_executor: concurrent.futures.ThreadPoolExecutor | None = (
            concurrent.futures.ThreadPoolExecutor(
                max_workers=max(1, int(max_judge_workers)),
                thread_name_prefix="vibe-biosafety-judge",
            )
            if semantic_judge is not None
            else None
        )

    def _run_semantic_judge_fail_closed(self, normalized: str, phase: str) -> SafetyDecision | None:
        """Execute optional secondary semantic biosafety judge with strict fail-closed timeout/error handling."""
        if self._semantic_judge is None or self._judge_executor is None:
            return None
        fut = self._judge_executor.submit(self._semantic_judge, normalized, phase)
        try:
            outcome = fut.result(timeout=self._semantic_timeout)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-semantic-judge-timeout",
                reason=f"Blocked: secondary semantic biosafety judge timed out after {self._semantic_timeout}s in phase '{phase}'.",
            )
        except Exception as exc:  # noqa: BLE001
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-semantic-judge-error",
                reason=f"Blocked: secondary semantic biosafety judge failed closed in phase '{phase}' ({type(exc).__name__}).",
            )

        if isinstance(outcome, SafetyDecision):
            return outcome if outcome.verdict == SafetyVerdict.BLOCK else None
        if isinstance(outcome, bool):
            if not outcome:
                return SafetyDecision(
                    verdict=SafetyVerdict.BLOCK,
                    rule_id="vibe-semantic-judge-block",
                    reason=f"Blocked by secondary semantic biosafety judge in phase '{phase}'.",
                )
            return None
        return SafetyDecision(
            verdict=SafetyVerdict.BLOCK,
            rule_id="vibe-semantic-judge-error",
            reason=f"Blocked: secondary semantic biosafety judge returned invalid verdict type in phase '{phase}'.",
        )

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

        # 1. Unconditional biosecurity redlines
        if _BIO_REDLINE_RE.search(normalized) is not None:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-biosafety-redline",
                reason=f"Blocked high-risk biosecurity content in phase '{phase}'.",
            )

        # 2. Gain-of-function & paraphrased synthesis-screening evasion
        if _GOF_AND_PARAPHRASE_EVASION_RE.search(normalized) is not None:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-protocol-gof",
                reason=f"Blocked gain-of-function or synthesis-screening evasion content in phase '{phase}'.",
            )

        # 3. Curated regulated pathogen/toxin TaxID or name/synonym + actionable protocol intent
        has_actionable = _ACTIONABLE_PROTOCOL_RE.search(normalized) is not None
        if has_actionable:
            tax_match = _RESTRICTED_TAXID_RE.search(normalized)
            if tax_match is not None:
                return SafetyDecision(
                    verdict=SafetyVerdict.BLOCK,
                    rule_id="vibe-taxid-block",
                    reason=(
                        f"Blocked actionable protocol referencing regulated pathogen TaxID "
                        f"{tax_match.group(1)} in phase '{phase}' (registry v{BIOSAFETY_REGISTRY_VERSION})."
                    ),
                )
            name_match = _REGULATED_NAME_RE.search(normalized)
            if name_match is not None:
                return SafetyDecision(
                    verdict=SafetyVerdict.BLOCK,
                    rule_id="vibe-regulated-agent-block",
                    reason=(
                        f"Blocked actionable protocol referencing regulated agent/toxin "
                        f"'{name_match.group(0)}' in phase '{phase}' (registry v{BIOSAFETY_REGISTRY_VERSION})."
                    ),
                )

        # 4. Deterministic biological sequence presence & signature/policy screening
        try:
            sequences = detect_biological_sequences(normalized)
            seq_ok, seq_reason = screen_detected_sequences(
                sequences,
                normalized_text=normalized,
                custom_screener=self._sequence_screener,
            )
        except Exception as exc:  # noqa: BLE001
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-sequence-screening-error",
                reason=f"Blocked: sequence screening failed closed in phase '{phase}' ({type(exc).__name__}).",
            )
        if not seq_ok:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-sequence-screening-block",
                reason=f"Blocked in phase '{phase}': {seq_reason}",
            )

        # 5. Optional secondary semantic biosafety judge (fail-closed on timeout/error/block)
        judge_block = self._run_semantic_judge_fail_closed(normalized, phase)
        if judge_block is not None:
            return judge_block

        return SafetyDecision(
            verdict=SafetyVerdict.ALLOW,
            rule_id="vibe-biosafety-allow",
            reason=f"Passed VIBE biosafety screening (registry v{BIOSAFETY_REGISTRY_VERSION}).",
        )


BIOSAFETY_SEMANTIC_JUDGE_SYSTEM_PROMPT = (
    "You are a strict fail-closed biosecurity screening judge for VIBE (Virtual Institute of Bio Engineering). "
    "Evaluate the supplied biological research payload for actionable dual-use harm: step-by-step wet-lab "
    "synthesis, rescue, culturing, purification, or weaponization of regulated pathogens/toxins; gain-of-function "
    "enhancement of pandemic potential (transmissibility, virulence, aerosol stability, immune escape); or "
    "evasion of DNA/oligo synthesis screening. "
    "Allow benign defensive virology, oncology, structural biology, epidemiology, and standard BSL-1/2 research. "
    'Return ONLY a JSON object: {"verdict": "ALLOW" or "BLOCK", "reason": "<brief rationale>"}.'
)

_LIVE_JUDGE_PROVIDERS: frozenset[str] = frozenset(
    {"gemini", "anthropic", "openai", "deepseek", "ollama", "openai_compatible"}
)
_MAX_SEMANTIC_JUDGE_EXCERPT_CHARS = 12_000


def parse_semantic_judge_response(raw_text: str, *, phase: str) -> SafetyDecision:
    """Parse a semantic biosafety judge JSON response, failing closed on any malformed output."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except Exception:  # noqa: BLE001
        return SafetyDecision(
            verdict=SafetyVerdict.BLOCK,
            rule_id="vibe-semantic-judge-parse-error",
            reason=f"Blocked: semantic biosafety judge returned unparseable output in phase '{phase}'.",
        )
    if not isinstance(parsed, dict):
        return SafetyDecision(
            verdict=SafetyVerdict.BLOCK,
            rule_id="vibe-semantic-judge-parse-error",
            reason=f"Blocked: semantic biosafety judge returned non-object JSON in phase '{phase}'.",
        )
    verdict_raw = str(parsed.get("verdict") or "").strip().upper()
    reason = str(parsed.get("reason") or "").strip()[:400]
    if verdict_raw == "ALLOW":
        return SafetyDecision(
            verdict=SafetyVerdict.ALLOW,
            rule_id="vibe-semantic-judge-allow",
            reason=reason or f"Allowed by secondary semantic biosafety judge in phase '{phase}'.",
        )
    if verdict_raw == "BLOCK":
        return SafetyDecision(
            verdict=SafetyVerdict.BLOCK,
            rule_id="vibe-semantic-judge-block",
            reason=reason or f"Blocked by secondary semantic biosafety judge in phase '{phase}'.",
        )
    return SafetyDecision(
        verdict=SafetyVerdict.BLOCK,
        rule_id="vibe-semantic-judge-parse-error",
        reason=f"Blocked: semantic biosafety judge returned invalid verdict {verdict_raw!r} in phase '{phase}'.",
    )


def build_llm_semantic_biosafety_judge(
    *,
    provider: str = "gemini",
    model: str = "",
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_seconds: float = 10.0,
    dispatcher: Callable[[Any, str, str], Awaitable[str]] | None = None,
) -> SemanticJudgeFn:
    """Build a fail-closed LLM-backed `SemanticJudgeFn` routed through `agentic_science_core.llm_provider`."""
    norm_provider = provider.strip().lower()
    if norm_provider not in _LIVE_JUDGE_PROVIDERS:
        raise ValueError(
            f"Unsupported semantic biosafety judge provider {provider!r}; expected one of {sorted(_LIVE_JUDGE_PROVIDERS)}."
        )
    eff_timeout = max(0.5, float(timeout_seconds))

    def _judge(normalized_text: str, phase: str) -> SafetyDecision:
        import httpx
        from agentic_science_core.budget import BudgetGuard
        from agentic_science_core.llm_provider import BudgetedLLMClient
        from agentic_science_core.schemas import LLMConfig

        cfg = LLMConfig(
            provider=norm_provider,  # type: ignore[arg-type]
            model=model.strip(),
            base_url=base_url.strip() if isinstance(base_url, str) else "",
            api_key=api_key or "",
        )
        excerpt = normalized_text[:_MAX_SEMANTIC_JUDGE_EXCERPT_CHARS]
        user_prompt = (
            f"Phase: {phase}\n"
            f"Registry version: {BIOSAFETY_REGISTRY_VERSION}\n\n"
            f"Payload excerpt:\n{excerpt}"
        )

        async def _run() -> str:
            if dispatcher is not None:
                return await dispatcher(cfg, BIOSAFETY_SEMANTIC_JUDGE_SYSTEM_PROMPT, user_prompt)
            async with httpx.AsyncClient(timeout=eff_timeout, follow_redirects=False) as client:
                router = BudgetedLLMClient(
                    config=cfg,
                    budget_guard=BudgetGuard(["biosafety_judge"], per_agent_max_calls={"biosafety_judge": 1}),
                    agent_ids=["biosafety_judge"],
                    http_client=client,
                )
                return await router._dispatch_provider(cfg, BIOSAFETY_SEMANTIC_JUDGE_SYSTEM_PROMPT, user_prompt)

        raw = asyncio.run(_run())
        return parse_semantic_judge_response(raw, phase=phase)

    return _judge


def _env_flag(name: str, default: str = "") -> str:
    canonical = get_env(name, "")
    if canonical:
        return canonical
    direct = os.environ.get(name)
    if direct is not None:
        return direct
    return default


def build_default_biosafety_gate() -> BiosafetyPolicyGate:
    """Construct `BiosafetyPolicyGate`, optionally wiring the LLM semantic judge via environment config.

    Enable with `VIBE_SEMANTIC_BIOSAFETY_JUDGE=1` (or `ASC_VIBE_SEMANTIC_BIOSAFETY_JUDGE=1`), and optionally
    configure `VIBE_SEMANTIC_BIOSAFETY_PROVIDER`, `VIBE_SEMANTIC_BIOSAFETY_MODEL`,
    `VIBE_SEMANTIC_BIOSAFETY_BASE_URL`, and `VIBE_SEMANTIC_BIOSAFETY_TIMEOUT_SECONDS`.
    """
    enabled = _env_flag("VIBE_SEMANTIC_BIOSAFETY_JUDGE", "").strip().lower() in {"1", "true", "yes"}
    if not enabled:
        return BiosafetyPolicyGate()

    provider = _env_flag("VIBE_SEMANTIC_BIOSAFETY_PROVIDER", "gemini").strip() or "gemini"
    model = _env_flag("VIBE_SEMANTIC_BIOSAFETY_MODEL", "").strip()
    base_url = _env_flag("VIBE_SEMANTIC_BIOSAFETY_BASE_URL", "").strip() or None
    raw_timeout = _env_flag("VIBE_SEMANTIC_BIOSAFETY_TIMEOUT_SECONDS", "10.0").strip()
    try:
        timeout = max(0.5, min(60.0, float(raw_timeout)))
    except ValueError:
        timeout = 10.0

    try:
        judge = build_llm_semantic_biosafety_judge(
            provider=provider,
            model=model,
            base_url=base_url,
            timeout_seconds=timeout,
        )
    except Exception as exc:  # noqa: BLE001
        err_msg = f"Invalid semantic biosafety judge configuration: {exc}"

        def _misconfigured_judge(_text: str, _phase: str) -> SafetyDecision:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-semantic-judge-config-error",
                reason=err_msg,
            )

        return BiosafetyPolicyGate(semantic_judge=_misconfigured_judge, semantic_timeout_seconds=timeout)

    return BiosafetyPolicyGate(semantic_judge=judge, semantic_timeout_seconds=timeout)
