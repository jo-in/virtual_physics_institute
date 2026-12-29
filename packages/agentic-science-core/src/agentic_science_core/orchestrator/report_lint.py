"""Deterministic quality lint and text hygiene for compiled Phase-5 manuscripts."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ReportLintIssue:
    """A single deterministic quality or hygiene issue detected in a compiled report."""

    code: str
    message: str
    excerpt: str


# Strip fenced code blocks (```...```) and inline code spans (`...`) before prose checks.
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

# Inline chain-of-thought / self-correction markers that must not appear in a final paper.
_SELF_CORRECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "self_correction_wait",
        re.compile(
            r"(?:^|[\s(\[.,;:\?!{])"
            r"(?:Wait[!,\?]|\\text\{\s*Wait\b|Wait,\s+let\s+(?:us|me)\b|Hold\s+on[!,\?])",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    (
        "self_correction_recompute",
        re.compile(
            r"\b(?:Actually,\s+let\s+(?:us|me)\s+(?:re-?compute|re-?evaluate|re-?calculate|check)"
            r"|Let\s+(?:us|me)\s+(?:re-?compute|re-?evaluate|re-?calculate|double-?check)\b"
            r"|(?:Re-?evaluating|Re-?computing|Re-?calculating|Double-?checking)\s+(?:carefully|this|that|now|again)\b"
            r"|^(?:Re-?evaluating|Re-?computing|Re-?calculating)\s*:"
            r"|Oops[,!]|Sorry,\s+(?:that|I|let))\b",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    (
        "self_correction_question_wait",
        re.compile(r"\?\s*Wait[!,\.\s]", re.IGNORECASE),
    ),
)

# Literal JSON-style \uXXXX unicode escapes leaked into prose (e.g. Schr\u00f6dinger).
_ESCAPED_UNICODE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")

# Consecutive duplicated alphabetic words (e.g. "asymptotic asymptotic").
# Requires length >= 3 to avoid legitimate short math/text tokens like "a a" or "i i".
_DUPLICATE_WORD_RE = re.compile(r"\b([A-Za-z]{3,})\s+\1\b", re.IGNORECASE)

# Strip display math ($$...$$, \[...\], \begin{equation}...\end{equation}, \begin{align}...\end{align})
# and inline math ($...$, allowing single-line wraps within a paragraph without crossing blank lines).
_MATH_BLOCK_RE = re.compile(
    r"\$\$.*?\$\$|\\\[.*?\\\]|\\begin\{(?:equation|align|gather|multline)\*?\}.*?"
    r"\\end\{(?:equation|align|gather|multline)\*?\}|\$(?!\s)(?:[^$\n]|\n(?!\n))+(?<!\s)\$",
    re.DOTALL,
)

# Split markdown into protected code/math segments and plain prose segments for safe deterministic hygiene.
_PROTECTED_SEGMENT_RE = re.compile(
    r"(```.*?```|`[^`\n]+`|\$\$.*?\$\$|\\\[.*?\\\]|"
    r"\\begin\{(?:equation|align|gather|multline)\*?\}.*?"
    r"\\end\{(?:equation|align|gather|multline)\*?\}|"
    r"\$(?!\s)(?:[^$\n]|\n(?!\n))+(?<!\s)\$)",
    re.DOTALL,
)

_MAX_ISSUES_PER_CATEGORY = 10


# Bare LaTeX math commands leaked outside $...$ / $$...$$ / \[...\] / \begin{...} blocks.
_BARE_LATEX_CMD_RE = re.compile(
    r"\\(?:ll|gg|approx|simeq|equiv|neq|leq|geq|times|cdot|frac|sqrt|langle|rangle|hbar|infty|pm|mp)\b"
)

# In-text author-year citation (e.g. "Bender and Wu (1969)", "Einstein (1905)").
_AUTHOR_YEAR_CITATION_RE = re.compile(
    r"\b([A-Z][a-z]{2,}(?:\s+(?:and|&)\s+[A-Z][a-z]+|\s+et\s+al\.)?)\s*\((1[89]\d{2}|20[0-2]\d)\)"
)
_REFERENCES_HEADING_RE = re.compile(
    r"^#{1,6}\s*(?:\d+\.?\s*)?(?:References|Bibliography|Works\s+Cited)\b",
    re.IGNORECASE | re.MULTILINE,
)


def _strip_code(text: str) -> str:
    """Remove fenced and inline code blocks from Markdown text."""
    stripped = _FENCED_CODE_RE.sub(" ", text)
    return _INLINE_CODE_RE.sub(" ", stripped)


def _excerpt_around(text: str, start: int, end: int, radius: int = 40) -> str:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    return " ".join(text[lo:hi].split())


def lint_report_markdown(markdown: str) -> list[ReportLintIssue]:
    """Run deterministic quality checks on a compiled report manuscript.

    Detects:
    - Inline self-corrections or unresolved chain-of-thought working (e.g. ``Wait, let us check``).
    - Literal ``\\uXXXX`` Unicode escape sequences leaked into prose.
    - Consecutive duplicated words in prose (e.g. ``asymptotic asymptotic``).
    """
    if not markdown or not markdown.strip():
        return []

    issues: list[ReportLintIssue] = []
    prose_with_math = _strip_code(markdown)

    # 1. Self-correction / unresolved working (check across both prose and math text blocks)
    seen_spans: set[tuple[int, int]] = set()
    self_corr_count = 0
    for code, pattern in _SELF_CORRECTION_PATTERNS:
        if self_corr_count >= _MAX_ISSUES_PER_CATEGORY:
            break
        for match in pattern.finditer(prose_with_math):
            span = (match.start(), match.end())
            if any(not (span[1] <= s[0] or span[0] >= s[1]) for s in seen_spans):
                continue
            seen_spans.add(span)
            issues.append(
                ReportLintIssue(
                    code=code,
                    message="Inline self-correction or unresolved working detected in final manuscript.",
                    excerpt=_excerpt_around(prose_with_math, match.start(), match.end()),
                )
            )
            self_corr_count += 1
            if self_corr_count >= _MAX_ISSUES_PER_CATEGORY:
                break

    # 2. Literal \uXXXX escapes in prose
    unicode_count = 0
    for match in _ESCAPED_UNICODE_RE.finditer(prose_with_math):
        issues.append(
            ReportLintIssue(
                code="escaped_unicode",
                message=f"Literal Unicode escape '{match.group(0)}' found in prose.",
                excerpt=_excerpt_around(prose_with_math, match.start(), match.end()),
            )
        )
        unicode_count += 1
        if unicode_count >= _MAX_ISSUES_PER_CATEGORY:
            break

    # 3. Consecutive duplicated words in non-math prose
    plain_prose = _MATH_BLOCK_RE.sub(" ", prose_with_math)
    dup_count = 0
    for match in _DUPLICATE_WORD_RE.finditer(plain_prose):
        issues.append(
            ReportLintIssue(
                code="duplicate_word",
                message=f"Consecutive duplicated word '{match.group(1)}' found in prose.",
                excerpt=_excerpt_around(plain_prose, match.start(), match.end()),
            )
        )
        dup_count += 1
        if dup_count >= _MAX_ISSUES_PER_CATEGORY:
            break

    # 4. Bare LaTeX math commands outside math delimiters
    latex_count = 0
    for match in _BARE_LATEX_CMD_RE.finditer(plain_prose):
        issues.append(
            ReportLintIssue(
                code="bare_latex_command",
                message=f"Bare LaTeX command '{match.group(0)}' found outside math delimiters.",
                excerpt=_excerpt_around(plain_prose, match.start(), match.end()),
            )
        )
        latex_count += 1
        if latex_count >= _MAX_ISSUES_PER_CATEGORY:
            break

    # 5. In-text Author (YYYY) citations without a References/Bibliography section
    if not _REFERENCES_HEADING_RE.search(markdown):
        cite_count = 0
        for match in _AUTHOR_YEAR_CITATION_RE.finditer(plain_prose):
            issues.append(
                ReportLintIssue(
                    code="orphan_citation",
                    message=(
                        f"In-text citation '{match.group(1)} ({match.group(2)})' has no "
                        "matching References/Bibliography section."
                    ),
                    excerpt=_excerpt_around(plain_prose, match.start(), match.end()),
                )
            )
            cite_count += 1
            if cite_count >= _MAX_ISSUES_PER_CATEGORY:
                break

    return issues


def has_blocking_lint_issues(issues: list[ReportLintIssue]) -> bool:
    """Return True if any lint issue indicates unresolved working or bare LaTeX outside math."""
    return any(
        issue.code.startswith("self_correction_") or issue.code == "bare_latex_command"
        for issue in issues
    )


def _decode_printable_unicode(match: re.Match[str]) -> str:
    codepoint = int(match.group(1), 16)
    # Only decode printable Unicode characters outside C0/C1 control ranges.
    if codepoint < 0x20 or (0x7F <= codepoint <= 0x9F):
        return match.group(0)
    return chr(codepoint)


def sanitize_caveat_text(text: str) -> str:
    """Clean minor LLM text hygiene defects in referee caveat strings.

    Decodes literal ``\\uXXXX`` escapes (for printable non-control characters)
    and collapses accidental consecutive duplicated words (e.g. ``asymptotic asymptotic``).
    """
    if not text:
        return ""

    cleaned = _ESCAPED_UNICODE_RE.sub(_decode_printable_unicode, text)
    cleaned = _DUPLICATE_WORD_RE.sub(r"\1", cleaned)
    return cleaned.strip()


def sanitize_markdown_hygiene(markdown: str) -> str:
    """Deterministically clean literal ``\\uXXXX`` escapes and duplicate words outside code/math."""
    if not markdown:
        return ""
    parts = _PROTECTED_SEGMENT_RE.split(markdown)
    for idx in range(0, len(parts), 2):
        segment = parts[idx]
        if segment:
            segment = _ESCAPED_UNICODE_RE.sub(_decode_printable_unicode, segment)
            segment = _DUPLICATE_WORD_RE.sub(r"\1", segment)
            parts[idx] = segment
    return "".join(parts)
