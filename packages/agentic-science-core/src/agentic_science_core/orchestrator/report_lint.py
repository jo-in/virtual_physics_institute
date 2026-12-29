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
            r"|Let\s+(?:us|me)\s+(?:re-?compute|re-?evaluate|re-?calculate)\b"
            r"|Oops[,!]|Sorry,\s+(?:that|I|let))\b",
            re.IGNORECASE,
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
# and inline math ($...$) when checking for duplicated prose words.
_MATH_BLOCK_RE = re.compile(
    r"\$\$.*?\$\$|\\\[.*?\\\]|\\begin\{(?:equation|align|gather|multline)\*?\}.*?"
    r"\\end\{(?:equation|align|gather|multline)\*?\}|\$[^$\n]+\$",
    re.DOTALL,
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
    for code, pattern in _SELF_CORRECTION_PATTERNS:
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
            if len(issues) >= 10:
                break

    # 2. Literal \uXXXX escapes in prose
    for match in _ESCAPED_UNICODE_RE.finditer(prose_with_math):
        issues.append(
            ReportLintIssue(
                code="escaped_unicode",
                message=f"Literal Unicode escape '{match.group(0)}' found in prose.",
                excerpt=_excerpt_around(prose_with_math, match.start(), match.end()),
            )
        )
        if len(issues) >= 15:
            break

    # 3. Consecutive duplicated words in non-math prose
    plain_prose = _MATH_BLOCK_RE.sub(" ", prose_with_math)
    for match in _DUPLICATE_WORD_RE.finditer(plain_prose):
        issues.append(
            ReportLintIssue(
                code="duplicate_word",
                message=f"Consecutive duplicated word '{match.group(1)}' found in prose.",
                excerpt=_excerpt_around(plain_prose, match.start(), match.end()),
            )
        )
        if len(issues) >= 20:
            break

    return issues


def has_blocking_lint_issues(issues: list[ReportLintIssue]) -> bool:
    """Return True if any lint issue indicates unresolved working or self-correction."""
    return any(issue.code.startswith("self_correction_") for issue in issues)


def sanitize_caveat_text(text: str) -> str:
    """Clean minor LLM text hygiene defects in referee caveat strings.

    Decodes literal ``\\uXXXX`` escapes (for printable non-control characters)
    and collapses accidental consecutive duplicated words (e.g. ``asymptotic asymptotic``).
    """
    if not text:
        return ""

    def _decode_unicode(match: re.Match[str]) -> str:
        codepoint = int(match.group(1), 16)
        # Only decode printable Unicode characters outside C0/C1 control ranges.
        if codepoint < 0x20 or (0x7F <= codepoint <= 0x9F):
            return match.group(0)
        return chr(codepoint)

    cleaned = _ESCAPED_UNICODE_RE.sub(_decode_unicode, text)
    cleaned = _DUPLICATE_WORD_RE.sub(r"\1", cleaned)
    return cleaned.strip()
