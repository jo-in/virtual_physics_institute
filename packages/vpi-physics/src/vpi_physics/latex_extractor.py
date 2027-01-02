"""Deep arXiv LaTeX source fetcher and equation/convention/table extractor."""

from __future__ import annotations

import asyncio
import bz2
import gzip
import io
import lzma
import re
import tarfile
import zlib
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import quote, urljoin, urlsplit

import httpx
from agentic_science_core.llm_provider import get_shared_http_client
from agentic_science_core.paper_resolver import (
    _MAX_REDIRECTS,
    _USER_AGENT,
    PaperResolutionError,
    _assert_public_host,
    _read_response_bounded,
    validate_public_reference_url,
)
from pydantic import BaseModel, Field

MAX_ARCHIVE_BYTES = 5 * 1024 * 1024
MAX_DECOMPRESSED_TEX_BYTES = 2 * 1024 * 1024
MAX_TEX_FILES = 64
MAX_TAR_MEMBERS = 1000

_READ_CHUNK_BYTES = 64 * 1024
_MAX_EQUATIONS = 60
_MAX_CONVENTIONS = 12
_MAX_TABLES = 12
_MAX_CONTEXT_CHARS = 280
_MAX_CONVENTION_CHARS = 360
_MAX_TABLE_CHARS = 600

_PLAIN_TEX_MARKERS = (r"\documentclass", r"\begin{", r"\section", r"\[")

_COMMENT_RE = re.compile(r"(?<!\\)((?:\\\\)*)%[^\n]*")
_SECTION_CMD_RE = re.compile(r"\\(sub)?section\*?\s*(?:\[[^\]]*\]\s*)?\{")
_DISPLAY_MATH_RE = re.compile(
    r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?)\}(.*?)\\end\{\1\}|\\\[(.*?)\\\]",
    re.DOTALL,
)
_LABEL_RE = re.compile(r"\\label\{([^{}]+)\}")
_TABLE_ENV_RE = re.compile(r"\\begin\{(table\*?)\}(.*?)\\end\{\1\}", re.DOTALL)
_TABULAR_ENV_RE = re.compile(r"\\begin\{(tabular\*?)\}(.*?)\\end\{\1\}", re.DOTALL)
_CAPTION_CMD_RE = re.compile(r"\\caption\*?\s*(?:\[[^\]]*\]\s*)?\{")
_TOKEN_RE = re.compile(r"\\[a-zA-Z]+|[a-zA-Z0-9_]+")

_CONVENTION_CUES = (
    "convention",
    "signature",
    "metric",
    "natural units",
    r"\hbar",
    "normalization",
    "renormalization",
    "ms-bar",
    r"\overline",
    "notation",
    "we work in",
    "we set",
    "we adopt",
)

_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "can",
        "all",
        "any",
        "its",
        "our",
        "their",
        "into",
        "than",
        "then",
        "when",
        "where",
        "which",
        "while",
        "been",
        "also",
        "such",
    }
)


class LatexExtractionError(ValueError):
    """Raised when an arXiv LaTeX source cannot be safely fetched, decompressed, or parsed."""


class ExtractedEquation(BaseModel):
    equation_id: str
    label: str = ""
    environment: str = "equation"
    latex: str
    context: str = ""
    section: str = ""


class ExtractedTable(BaseModel):
    table_id: str
    label: str = ""
    caption: str = ""
    content: str
    section: str = ""


class PaperExtraction(BaseModel):
    arxiv_id: str
    reference_id: str = ""
    sections: list[str] = Field(default_factory=list)
    conventions: list[str] = Field(default_factory=list)
    equations: list[ExtractedEquation] = Field(default_factory=list)
    tables: list[ExtractedTable] = Field(default_factory=list)
    source_format: Literal["tar_gz", "gzip_tex", "plain_tex", "abstract_fallback"] = "plain_tex"


def _is_unsafe_member_path(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return True
    if ".." in Path(name).parts:
        return True
    if ".." in PurePosixPath(name.replace("\\", "/")).parts:
        return True
    return False


class _BoundedReadStream:
    """Streaming reader wrapper that aborts decompression once cumulative bytes exceed `max_bytes`."""

    def __init__(self, inner: Any, max_bytes: int) -> None:
        self._inner = inner
        self._max_bytes = max_bytes
        self._read_bytes = 0

    def read(self, size: int = -1) -> bytes:
        data = self._inner.read(size)
        if data:
            self._read_bytes += len(data)
            if self._read_bytes > self._max_bytes:
                raise LatexExtractionError("Archive exceeds maximum decompressed TeX size.")
        return bytes(data)


def _open_decompressed_stream(raw: bytes) -> Any:
    """Return a lazy decompressor stream matching `raw`'s compression magic bytes."""
    if raw[:2] == b"\x1f\x8b":
        return gzip.GzipFile(fileobj=io.BytesIO(raw))
    if raw[:3] == b"BZh":
        return bz2.BZ2File(io.BytesIO(raw))
    if raw[:6] == b"\xfd7zXZ\x00":
        return lzma.LZMAFile(io.BytesIO(raw))
    return io.BytesIO(raw)


def _read_stream_bounded(stream: Any, remaining_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > remaining_bytes:
            raise LatexExtractionError("Archive exceeds maximum decompressed TeX size.")
        chunks.append(chunk)
    return b"".join(chunks)


def extract_tex_from_archive_bytes(
    raw: bytes,
    *,
    max_archive_bytes: int = MAX_ARCHIVE_BYTES,
    max_decompressed_bytes: int = MAX_DECOMPRESSED_TEX_BYTES,
) -> tuple[str, Literal["tar_gz", "gzip_tex", "plain_tex"]]:
    """Safely extract LaTeX text in-memory from a tar/tar.gz archive, single gzipped .tex, or plain .tex."""
    if not raw:
        raise LatexExtractionError("Source payload is empty.")
    if len(raw) > max_archive_bytes:
        raise LatexExtractionError("Archive exceeds maximum allowed size.")

    # 1. Try tar / tar.gz / tar.bz2 / tar.xz strictly in-memory via streaming mode ("r|") and extractfile().
    tar_opened = False
    tex_entries: list[tuple[str, str]] = []
    max_tar_stream_bytes = max(max_decompressed_bytes * 4, 32_768)
    try:
        with _open_decompressed_stream(raw) as decomp:
            bounded: Any = _BoundedReadStream(decomp, max_tar_stream_bytes)
            with tarfile.open(fileobj=bounded, mode="r|") as tar:
                tar_opened = True
                total_decompressed = 0
                member_count = 0
                for member in tar:
                    member_count += 1
                    if member_count > MAX_TAR_MEMBERS:
                        raise LatexExtractionError("Archive exceeds maximum entry count.")
                    if not member.isfile():
                        continue
                    if _is_unsafe_member_path(member.name):
                        continue
                    if not member.name.lower().endswith(".tex"):
                        continue
                    if len(tex_entries) >= MAX_TEX_FILES:
                        break
                    extracted = tar.extractfile(member)
                    if extracted is None:
                        continue
                    remaining = max_decompressed_bytes - total_decompressed
                    data = _read_stream_bounded(extracted, remaining)
                    total_decompressed += len(data)
                    tex_entries.append((member.name, data.decode("utf-8", errors="replace")))
    except LatexExtractionError:
        raise
    except (tarfile.TarError, EOFError, OSError, lzma.LZMAError, zlib.error):
        tar_opened = False

    if tar_opened:
        if not tex_entries:
            raise LatexExtractionError("Archive does not contain any readable .tex files.")
        main_files = sorted(
            (entry for entry in tex_entries if r"\begin{document}" in entry[1]),
            key=lambda item: item[0],
        )
        other_files = sorted(
            (entry for entry in tex_entries if r"\begin{document}" not in entry[1]),
            key=lambda item: item[0],
        )
        combined = "\n\n".join(text for _, text in (main_files + other_files))
        return combined, "tar_gz"

    # 2. Try single-file gzipped .tex with bounded streaming decompression.
    if raw[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                decompressed = _read_stream_bounded(gz, max_decompressed_bytes)
        except LatexExtractionError:
            raise
        except (OSError, EOFError, zlib.error) as exc:
            raise LatexExtractionError("Failed to decompress gzip TeX payload.") from exc
        text = decompressed.decode("utf-8", errors="replace")
        if not text.strip():
            raise LatexExtractionError("Decompressed gzip TeX payload is empty.")
        return text, "gzip_tex"

    # 3. Fallback: plain UTF-8 .tex source.
    if len(raw) > max_decompressed_bytes:
        raise LatexExtractionError("Archive exceeds maximum decompressed TeX size.")
    text = raw.decode("utf-8", errors="replace")
    if any(marker in text for marker in _PLAIN_TEX_MARKERS):
        return text, "plain_tex"

    raise LatexExtractionError("Payload is not a recognized tar, gzip, or LaTeX source file.")


def _strip_latex_comments(tex: str) -> str:
    return _COMMENT_RE.sub(r"\1", tex)


def _extract_braced_content(text: str, open_brace_idx: int) -> tuple[str, int]:
    """Return `(inner_text, end_index_exclusive)` for `{...}` starting at `open_brace_idx`."""
    if open_brace_idx >= len(text) or text[open_brace_idx] != "{":
        return "", open_brace_idx
    depth = 0
    i = open_brace_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace_idx + 1 : i], i + 1
        i += 1
    return text[open_brace_idx + 1 :], n


def _collapse_ws(text: str) -> str:
    return " ".join(text.split())


def _clip(text: str, limit: int) -> str:
    collapsed = _collapse_ws(text)
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: max(1, limit - 1)].rstrip() + "…"


def _extract_sections(tex: str) -> list[tuple[int, str]]:
    spans: list[tuple[int, str]] = []
    for match in _SECTION_CMD_RE.finditer(tex):
        open_idx = match.end() - 1
        raw_title, _ = _extract_braced_content(tex, open_idx)
        title = _collapse_ws(raw_title)
        if title:
            spans.append((match.start(), title))
    return spans


def _section_for_offset(offset: int, section_spans: list[tuple[int, str]]) -> str:
    current = ""
    for sec_offset, title in section_spans:
        if sec_offset <= offset:
            current = title
        else:
            break
    return current


def _extract_surrounding_context(tex: str, start: int, end: int) -> str:
    before_raw = tex[max(0, start - 400) : start]
    after_raw = tex[end : min(len(tex), end + 260)]

    before_clean = _collapse_ws(_DISPLAY_MATH_RE.sub(" ", before_raw))
    after_clean = _collapse_ws(_DISPLAY_MATH_RE.sub(" ", after_raw))

    parts: list[str] = []
    if before_clean:
        before_sentences = re.split(r"(?<=[.!?])\s+", before_clean)
        tail = " ".join(before_sentences[-2:]).strip()
        if tail:
            parts.append(tail)
    if after_clean:
        after_sentences = re.split(r"(?<=[.!?])\s+", after_clean)
        head = after_sentences[0].strip()
        if head:
            parts.append(head)
    return _clip(" ".join(parts), _MAX_CONTEXT_CHARS)


def _extract_conventions(tex: str) -> list[str]:
    doc_start = tex.find(r"\begin{document}")
    body = tex[doc_start + len(r"\begin{document}") :] if doc_start != -1 else tex
    doc_end = body.find(r"\end{document}")
    if doc_end != -1:
        body = body[:doc_end]

    conventions: list[str] = []
    seen: set[str] = set()
    for para in re.split(r"\n\s*\n", body):
        cleaned = _collapse_ws(_DISPLAY_MATH_RE.sub(" ", para))
        if len(cleaned) < 20:
            continue
        lowered = cleaned.lower()
        if any(cue in lowered for cue in _CONVENTION_CUES):
            excerpt = _clip(cleaned, _MAX_CONVENTION_CHARS)
            if excerpt not in seen:
                seen.add(excerpt)
                conventions.append(excerpt)
                if len(conventions) >= _MAX_CONVENTIONS:
                    break
    return conventions


def _extract_tables(tex: str, section_spans: list[tuple[int, str]]) -> list[ExtractedTable]:
    tables: list[ExtractedTable] = []
    table_ranges: list[tuple[int, int]] = []

    for match in _TABLE_ENV_RE.finditer(tex):
        if len(tables) >= _MAX_TABLES:
            break
        table_ranges.append((match.start(), match.end()))
        body = match.group(2)
        label_match = _LABEL_RE.search(body)
        label = label_match.group(1).strip() if label_match else ""

        caption = ""
        cap_match = _CAPTION_CMD_RE.search(body)
        if cap_match is not None:
            raw_caption, _ = _extract_braced_content(body, cap_match.end() - 1)
            caption = _clip(raw_caption, 240)

        tab_match = _TABULAR_ENV_RE.search(body)
        content_raw = tab_match.group(0) if tab_match is not None else body
        content = _clip(content_raw, _MAX_TABLE_CHARS)
        if not content:
            continue
        tables.append(
            ExtractedTable(
                table_id=f"tab-{len(tables) + 1}",
                label=label,
                caption=caption,
                content=content,
                section=_section_for_offset(match.start(), section_spans),
            )
        )

    if len(tables) < _MAX_TABLES:
        for match in _TABULAR_ENV_RE.finditer(tex):
            if len(tables) >= _MAX_TABLES:
                break
            if any(start <= match.start() and match.end() <= end for start, end in table_ranges):
                continue
            content = _clip(match.group(0), _MAX_TABLE_CHARS)
            if not content:
                continue
            tables.append(
                ExtractedTable(
                    table_id=f"tab-{len(tables) + 1}",
                    label="",
                    caption="",
                    content=content,
                    section=_section_for_offset(match.start(), section_spans),
                )
            )

    return tables


def parse_latex_source(
    tex: str,
    *,
    arxiv_id: str = "",
    reference_id: str = "",
    source_format: Literal["tar_gz", "gzip_tex", "plain_tex", "abstract_fallback"] = "plain_tex",
) -> PaperExtraction:
    """Parse stripped LaTeX source into sections, equations, conventions, and tables."""
    stripped = _strip_latex_comments(tex or "")
    section_spans = _extract_sections(stripped)
    sections = [title for _, title in section_spans]

    equations: list[ExtractedEquation] = []
    for match in _DISPLAY_MATH_RE.finditer(stripped):
        if len(equations) >= _MAX_EQUATIONS:
            break
        env_name = match.group(1)
        if env_name is not None:
            environment = env_name
            raw_body = match.group(2)
        else:
            environment = "displaymath"
            raw_body = match.group(3)

        label_match = _LABEL_RE.search(raw_body)
        label = label_match.group(1).strip() if label_match else ""
        cleaned_latex = _collapse_ws(_LABEL_RE.sub("", raw_body))
        if not cleaned_latex:
            continue

        equations.append(
            ExtractedEquation(
                equation_id=f"eq-{len(equations) + 1}",
                label=label,
                environment=environment,
                latex=cleaned_latex,
                context=_extract_surrounding_context(stripped, match.start(), match.end()),
                section=_section_for_offset(match.start(), section_spans),
            )
        )

    conventions = _extract_conventions(stripped)
    tables = _extract_tables(stripped, section_spans)

    return PaperExtraction(
        arxiv_id=arxiv_id,
        reference_id=reference_id,
        sections=sections,
        conventions=conventions,
        equations=equations,
        tables=tables,
        source_format=source_format,
    )


async def _safe_fetch_bytes(
    url: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 12.0,
    max_bytes: int = MAX_ARCHIVE_BYTES,
) -> bytes:
    """Fetch raw bytes from `url` while validating every redirect hop against SSRF rules."""
    client = http_client if http_client is not None else get_shared_http_client()
    try:
        current = validate_public_reference_url(url)
    except PaperResolutionError as exc:
        raise LatexExtractionError(str(exc)) from exc

    try:
        async with asyncio.timeout(timeout):
            for _ in range(_MAX_REDIRECTS + 1):
                host = (urlsplit(current).hostname or "").lower().rstrip(".")
                try:
                    pinned_ips = await _assert_public_host(host)
                except PaperResolutionError as exc:
                    raise LatexExtractionError(str(exc)) from exc

                req_kwargs: dict[str, Any] = {
                    "headers": {
                        "User-Agent": _USER_AGENT,
                        "Accept": "application/x-eprint-tar, application/gzip, application/x-tex, */*",
                        "Accept-Encoding": "identity",
                    },
                    "timeout": timeout,
                    "follow_redirects": False,
                }
                if pinned_ips and isinstance(client, httpx.AsyncClient):
                    req_kwargs["extensions"] = {"vpi_pinned_ip": pinned_ips[0]}

                async with client.stream("GET", current, **req_kwargs) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308}:
                        location = resp.headers.get("location", "").strip()
                        if not location:
                            raise LatexExtractionError("Redirect response lacked a Location header.")
                        try:
                            current = validate_public_reference_url(urljoin(current, location))
                        except PaperResolutionError as exc:
                            raise LatexExtractionError(str(exc)) from exc
                        continue

                    if resp.status_code >= 400:
                        raise LatexExtractionError(
                            f"arXiv source server returned HTTP {resp.status_code}."
                        )

                    content_length = resp.headers.get("content-length", "").strip()
                    if content_length.isdigit() and int(content_length) > max_bytes:
                        raise LatexExtractionError("Archive exceeds maximum allowed size.")

                    try:
                        return await _read_response_bounded(resp, max_bytes, truncate=False)
                    except PaperResolutionError as exc:
                        raise LatexExtractionError("Archive exceeds maximum allowed size.") from exc
    except LatexExtractionError:
        raise
    except TimeoutError as exc:
        raise LatexExtractionError("Timed out while fetching arXiv source.") from exc
    except httpx.HTTPError as exc:
        raise LatexExtractionError(f"Failed to fetch arXiv source: {type(exc).__name__}.") from exc

    raise LatexExtractionError("Too many redirects while fetching arXiv source.")


_ARXIV_ID_RE = re.compile(
    r"^(?:\d{4}\.\d{4,5}|[a-z]+(?:-[a-z]+)*(?:\.[A-Za-z]+(?:-[A-Za-z]+)*)?/\d{7})(?:v\d+)?$",
    re.ASCII,
)


def _validate_arxiv_id(arxiv_id: str) -> str:
    """Validate and return a normalized modern or legacy arXiv identifier."""
    cleaned_id = (arxiv_id or "").strip()
    if not cleaned_id:
        raise LatexExtractionError("arXiv ID is required.")
    if ".." in cleaned_id or not _ARXIV_ID_RE.fullmatch(cleaned_id):
        raise LatexExtractionError(f"Invalid arXiv ID format: {cleaned_id!r}.")
    return cleaned_id


async def fetch_and_extract_arxiv_source(
    arxiv_id: str,
    *,
    reference_id: str = "",
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 12.0,
) -> PaperExtraction:
    """Fetch an arXiv e-print source archive and extract equations, conventions, and tables."""
    cleaned_id = _validate_arxiv_id(arxiv_id)
    url = f"https://arxiv.org/e-print/{quote(cleaned_id, safe='/')}"
    raw = await _safe_fetch_bytes(
        url,
        http_client=http_client,
        timeout=timeout,
        max_bytes=MAX_ARCHIVE_BYTES,
    )
    tex, source_format = extract_tex_from_archive_bytes(raw)
    return parse_latex_source(
        tex,
        arxiv_id=cleaned_id,
        reference_id=reference_id,
        source_format=source_format,
    )


def _tokenize_physics_text(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw_tok in _TOKEN_RE.findall(text or ""):
        tok = raw_tok.lower()
        if tok.startswith("\\"):
            tokens.add(tok)
            if len(tok) > 2:
                tokens.add(tok[1:])
        elif len(tok) >= 2 and tok not in _STOP_WORDS:
            tokens.add(tok)
    return tokens


def _score_tokens(query_tokens: set[str], primary_text: str, secondary_text: str = "") -> float:
    if not query_tokens:
        return 0.0
    primary_tokens = _tokenize_physics_text(primary_text)
    secondary_tokens = _tokenize_physics_text(secondary_text)
    primary_hits = len(query_tokens & primary_tokens)
    secondary_hits = len((query_tokens & secondary_tokens) - primary_tokens)
    if primary_hits == 0 and secondary_hits == 0:
        return 0.0
    return (2.0 * primary_hits + 1.0 * secondary_hits) / float(len(query_tokens))


def query_reference_equations(
    extractions: Sequence[PaperExtraction],
    query: str,
    *,
    top_k: int = 6,
) -> list[dict[str, Any]]:
    """Rank extracted equations, conventions, and tables across papers against `query`."""
    if top_k <= 0 or not extractions:
        return []
    query_tokens = _tokenize_physics_text(query)
    candidates: list[dict[str, Any]] = []

    for ext in extractions:
        for eq in ext.equations:
            score = _score_tokens(
                query_tokens,
                f"{eq.label} {eq.section} {eq.latex}",
                eq.context,
            )
            if eq.label and score > 0.0:
                score += 0.05
            candidates.append(
                {
                    "arxiv_id": ext.arxiv_id,
                    "kind": "equation",
                    "label": eq.label or eq.equation_id,
                    "section": eq.section,
                    "latex": eq.latex,
                    "content": eq.latex,
                    "context": eq.context,
                    "score": round(score, 4),
                }
            )

        for idx, conv in enumerate(ext.conventions, start=1):
            score = _score_tokens(query_tokens, conv)
            candidates.append(
                {
                    "arxiv_id": ext.arxiv_id,
                    "kind": "convention",
                    "label": f"conv-{idx}",
                    "section": "",
                    "latex": "",
                    "content": conv,
                    "context": conv,
                    "score": round(score, 4),
                }
            )

        for tbl in ext.tables:
            score = _score_tokens(
                query_tokens,
                f"{tbl.label} {tbl.section} {tbl.caption}",
                tbl.content,
            )
            candidates.append(
                {
                    "arxiv_id": ext.arxiv_id,
                    "kind": "table",
                    "label": tbl.label or tbl.table_id,
                    "section": tbl.section,
                    "latex": "",
                    "content": tbl.content,
                    "context": tbl.caption,
                    "score": round(score, 4),
                }
            )

    if query_tokens:
        candidates.sort(key=lambda item: float(item["score"]), reverse=True)
    return candidates[:top_k]


def format_literature_grounding_block(
    extractions: Sequence[PaperExtraction],
    query: str,
    *,
    top_k: int = 6,
) -> str:
    """Format a concise LLM grounding block of conventions and top-k relevant equations/tables."""
    if not extractions:
        return ""
    has_any = any(ext.equations or ext.conventions or ext.tables for ext in extractions)
    if not has_any:
        return ""

    lines: list[str] = ["Extracted Literature Equations & Conventions (from pinned arXiv LaTeX sources):"]

    # Include concise conventions first (up to 4 across extractions).
    shown_conventions: set[str] = set()
    for ext in extractions:
        for conv in ext.conventions:
            if len(shown_conventions) >= 4:
                break
            if conv not in shown_conventions:
                shown_conventions.add(conv)
                lines.append(f"- [arXiv:{ext.arxiv_id} Convention] {conv}")
        if len(shown_conventions) >= 4:
            break

    ranked = query_reference_equations(extractions, query, top_k=top_k)
    for item in ranked:
        arxiv_id = str(item["arxiv_id"])
        kind = str(item["kind"])
        label = str(item["label"])
        section = str(item["section"])
        sec_suffix = f" ({section})" if section else ""

        if kind == "equation":
            latex = str(item["latex"])
            context = str(item["context"])
            entry = f"- [arXiv:{arxiv_id} Eq.({label})]{sec_suffix}: $${latex}$$"
            if context:
                entry += f" — {context}"
            lines.append(entry)
        elif kind == "table":
            caption = str(item["context"])
            content = _clip(str(item["content"]), 240)
            cap_part = f" {caption}:" if caption else ""
            lines.append(f"- [arXiv:{arxiv_id} Table({label})]{sec_suffix}:{cap_part} {content}")
        elif kind == "convention":
            content = str(item["content"])
            if content not in shown_conventions:
                shown_conventions.add(content)
                lines.append(f"- [arXiv:{arxiv_id} Convention] {content}")

    return "\n".join(lines)
