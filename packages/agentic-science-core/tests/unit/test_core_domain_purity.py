"""Automated Core & Sandbox Domain-Purity CI guardrails (T7-1).

Enforces three strict invariants across ``packages/agentic-science-core/src/`` and
``packages/agentic-science-sandbox/src/``:
1. Zero forbidden imports (physics/bio/chem compute libs, domain plugins, or legacy ``backend``/``sandbox_service``).
2. Zero forbidden runtime dependencies in ``pyproject.toml`` (and zero HTTP client/API deps in Sandbox).
3. Zero hard-forbidden domain identifiers (``qcd``, ``black_hole``, ``physlean``, ``uniprot``, bio/chem libs)
   plus a closed, ratcheted allowlist for legacy VPI wire-compatibility identifiers so no new domain leaks
   can enter Core or Sandbox.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCAN_ROOTS = (
    ROOT / "packages" / "agentic-science-sandbox" / "src",
    ROOT / "packages" / "agentic-science-core" / "src",
)

FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "sympy",
        "scipy",
        "mpmath",
        "numpy",
        "vpi_physics",
        "vibe_bio",
        "vci_chemistry",
        "Bio",
        "biopython",
        "rdkit",
        "cobra",
        "backend",
        "sandbox_service",
    }
)

FORBIDDEN_CORE_DEPS: frozenset[str] = frozenset(
    {
        "sympy",
        "scipy",
        "mpmath",
        "numpy",
        "vpi-physics",
        "vibe-bio",
        "vci-chemistry",
        "biopython",
        "rdkit",
        "cobra",
    }
)

FORBIDDEN_SANDBOX_EXTRA_DEPS: frozenset[str] = frozenset(
    {
        "fastapi",
        "httpx",
        "python-dotenv",
        "pyjwt",
        "agentic-science-core",
    }
)

HARD_FORBIDDEN_IDENTIFIERS: tuple[str, ...] = (
    "qcd",
    "black_hole",
    "physlean",
    "uniprot",
    "biopython",
    "rdkit",
    "cobra",
    "vpi_physics",
    "vibe_bio",
    "vci_chemistry",
)

RATCHETED_LEGACY_KEYWORDS: tuple[str, ...] = (
    "sympy",
    "cadabra",
    "lean4",
    "arxiv",
    "ansatz",
    "ste100",
)

# Closed allowlist of existing backward-compatible VPI wire-contract identifiers.
# Any new file or new identifier matching RATCHETED_LEGACY_KEYWORDS fails CI.
ALLOWED_LEGACY_PY_IDENTIFIERS: dict[str, frozenset[str]] = {
    "packages/agentic-science-sandbox/src/agentic_science_sandbox/sandbox.py": frozenset(
        {"DEFAULT_SYMPY_TIMEOUT_SECONDS", "get_sympy_python", "get_sympy_timeout_seconds"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/app.py": frozenset(
        {"arxiv_id", "skip_ste100"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/evals/baseline.py": frozenset(
        {"ansatz_latex", "cadabra_code", "lean4_code", "sympy_code"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/evals/report.py": frozenset(
        {"allow_arxiv"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/evals/runner.py": frozenset(
        {"ArxivPaper", "_empty_arxiv_fetcher", "allow_arxiv", "core_ansatz_latex", "skip_ste100", "sympy_code"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/evals/schemas.py": frozenset(
        {"allow_arxiv", "core_ansatz_latex", "extracted_ansatz", "oracle_sympy_code", "skip_ste100", "sympy_code"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/llm_provider.py": frozenset(
        {"STE100_BLOCK_FIELDS"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/orchestrator/__init__.py": frozenset(
        {"fetch_arxiv_papers"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/orchestrator/mcts_runner.py": frozenset(
        {"cadabra_code", "core_ansatz_latex", "lean4_code", "sympy_code"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/orchestrator/phases.py": frozenset(
        {
            "STE100_BLOCK_FIELDS",
            "STE100_JSON_SCHEMA",
            "_arxiv_fetcher",
            "arxiv_fetch_error",
            "arxiv_id",
            "build_custom_ste100_fallback",
            "cadabra_code",
            "core_ansatz_latex",
            "fetch_arxiv_papers",
            "lean4_code",
            "skip_ste100",
            "ste100_md",
            "sympy_code",
        }
    ),
    "packages/agentic-science-core/src/agentic_science_core/orchestrator/prompts.py": frozenset(
        {"ArxivPaper", "arxiv_constraints", "arxiv_id", "cadabra_code", "lean4_code"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/orchestrator/report_fallback.py": frozenset(
        {"ansatz_block", "arxiv_id", "build_custom_ste100_fallback", "build_ste100_fallback", "core_ansatz_latex"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/orchestrator/search_runners.py": frozenset(
        {"cadabra_code", "core_ansatz_latex", "lean4_code"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/orchestrator/session.py": frozenset(
        {
            "ArxivPaper",
            "_arxiv_fetcher",
            "_build_custom_ste100_fallback",
            "arxiv_fetch_error",
            "arxiv_fetcher",
            "arxiv_id",
            "build_custom_ste100_fallback",
            "cadabra_code",
            "lean4_code",
            "skip_ste100",
            "sympy_code",
        }
    ),
    "packages/agentic-science-core/src/agentic_science_core/paper_resolver.py": frozenset(
        {"ArxivPaper", "_resolve_from_arxiv", "arxiv_id", "discovered_arxiv", "extract_arxiv_id", "html_arxiv"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/payloads.py": frozenset(
        {
            "STE100_JSON_SCHEMA",
            "cadabra_code",
            "core_ansatz_latex",
            "lean4_code",
            "new_ansatz_latex",
            "patched_cadabra_code",
            "patched_lean4_code",
            "patched_sympy_code",
            "suggested_ansatz_latex",
            "sympy_code",
        }
    ),
    "packages/agentic-science-core/src/agentic_science_core/persistence.py": frozenset(
        {"ArxivPaper", "arxiv_id"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/schemas.py": frozenset(
        {"ArxivPaper", "arxiv_id", "cadabra_code", "core_ansatz_latex", "lean4_code", "skip_ste100", "ste100_plain_english_markdown"}
    ),
}

ALLOWED_LEGACY_JS_TOKENS: dict[str, frozenset[str]] = {
    "packages/agentic-science-core/src/agentic_science_core/static/js/chalkboard.js": frozenset(
        {
            "Cadabra2",
            "SymPy",
            "ansatz",
            "arXiv",
            "arxiv",
            "arxivFetchError",
            "arxiv_id",
            "cadabra2",
            "core_ansatz_latex",
            "isArxivReference",
            "lean4",
            "renderArxivList",
            "renderSympyConsole",
            "sympy",
            "sympy_status",
        }
    ),
    "packages/agentic-science-core/src/agentic_science_core/static/js/main.js": frozenset(
        {
            "arXiv",
            "arxiv",
            "arxivFetchError",
            "arxivId",
            "arxivListEl",
            "arxiv_fetch_error",
            "arxiv_id",
            "renderArxivList",
            "renderSympyConsole",
            "skipSte100",
            "skip_ste100",
            "ste100",
            "sympy",
            "sympy_status",
        }
    ),
    "packages/agentic-science-core/src/agentic_science_core/static/js/report.js": frozenset(
        {"STE100", "ste100", "ste100_plain_english_markdown"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/static/js/sse.js": frozenset(
        {"STE100", "arXiv", "arxivFetchError", "arxiv_fetch_failed", "arxiv_loaded", "renderArxivList", "renderSympyConsole"}
    ),
    "packages/agentic-science-core/src/agentic_science_core/static/js/state.js": frozenset(
        {"ansatz", "arxivFetchError"}
    ),
}

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DEP_NAME_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)")


def _iter_source_files(suffix: str) -> list[Path]:
    files: list[Path] = []
    for base in SCAN_ROOTS:
        assert base.is_dir(), f"Expected source root {base}"
        for path in sorted(base.rglob(f"*{suffix}")):
            if "vendor/katex" in path.as_posix():
                continue
            files.append(path)
    return files


def _iter_py_identifiers(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        ident: str | None = None
        if isinstance(node, ast.Name):
            ident = node.id
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            ident = node.name
        elif isinstance(node, ast.arg):
            ident = node.arg
        elif isinstance(node, ast.Attribute):
            ident = node.attr
        if ident:
            found.append((int(getattr(node, "lineno", 0)), ident))
    return found


def _iter_js_tokens(text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        for tok in _IDENT_RE.findall(line):
            found.append((lineno, tok))
    return found


def _normalize_dep(spec: str) -> str:
    match = _DEP_NAME_RE.match(spec)
    return match.group(1).lower().replace("_", "-") if match else spec.lower()


@pytest.mark.static
def test_core_and_sandbox_have_zero_forbidden_imports() -> None:
    violations: list[str] = []
    for path in _iter_source_files(".py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in FORBIDDEN_IMPORTS:
                        violations.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in FORBIDDEN_IMPORTS:
                    violations.append(f"{rel}:{node.lineno}: from {node.module} import ...")
    assert not violations, "Forbidden imports in Core/Sandbox:\n" + "\n".join(violations)


@pytest.mark.static
def test_core_and_sandbox_pyproject_declare_no_domain_deps() -> None:
    core_data = tomllib.loads((ROOT / "packages" / "agentic-science-core" / "pyproject.toml").read_text("utf-8"))
    sandbox_data = tomllib.loads((ROOT / "packages" / "agentic-science-sandbox" / "pyproject.toml").read_text("utf-8"))

    core_deps = {_normalize_dep(d) for d in core_data["project"].get("dependencies", [])}
    for group_deps in core_data["project"].get("optional-dependencies", {}).values():
        core_deps.update(_normalize_dep(d) for d in group_deps)

    sandbox_deps = {_normalize_dep(d) for d in sandbox_data["project"].get("dependencies", [])}
    for group_deps in sandbox_data["project"].get("optional-dependencies", {}).values():
        sandbox_deps.update(_normalize_dep(d) for d in group_deps)

    assert not (core_deps & FORBIDDEN_CORE_DEPS), f"Core declares domain deps: {core_deps & FORBIDDEN_CORE_DEPS}"
    assert not (sandbox_deps & FORBIDDEN_CORE_DEPS), f"Sandbox declares domain deps: {sandbox_deps & FORBIDDEN_CORE_DEPS}"
    assert not (sandbox_deps & FORBIDDEN_SANDBOX_EXTRA_DEPS), (
        f"Sandbox declares forbidden server/client deps: {sandbox_deps & FORBIDDEN_SANDBOX_EXTRA_DEPS}"
    )


@pytest.mark.static
def test_core_and_sandbox_zero_hard_forbidden_identifiers() -> None:
    violations: list[str] = []
    for path in _iter_source_files(".py"):
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno, ident in _iter_py_identifiers(tree):
            low = ident.lower()
            for kw in HARD_FORBIDDEN_IDENTIFIERS:
                if kw in low:
                    violations.append(f"{rel}:{lineno}: {ident} (matched {kw!r})")

    for path in _iter_source_files(".js"):
        rel = path.relative_to(ROOT).as_posix()
        for lineno, tok in _iter_js_tokens(path.read_text(encoding="utf-8")):
            low = tok.lower()
            for kw in HARD_FORBIDDEN_IDENTIFIERS:
                if kw in low:
                    violations.append(f"{rel}:{lineno}: {tok} (matched {kw!r})")

    assert not violations, "Hard-forbidden domain identifiers found in Core/Sandbox:\n" + "\n".join(violations)


@pytest.mark.static
def test_core_and_sandbox_ratcheted_compat_identifiers() -> None:
    for rel in (*ALLOWED_LEGACY_PY_IDENTIFIERS, *ALLOWED_LEGACY_JS_TOKENS):
        assert (ROOT / rel).is_file(), f"Stale allowlist entry: {rel}"

    violations: list[str] = []
    for path in _iter_source_files(".py"):
        rel = path.relative_to(ROOT).as_posix()
        allowed = ALLOWED_LEGACY_PY_IDENTIFIERS.get(rel, frozenset())
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno, ident in _iter_py_identifiers(tree):
            low = ident.lower()
            if any(kw in low for kw in RATCHETED_LEGACY_KEYWORDS) and ident not in allowed:
                violations.append(f"{rel}:{lineno}: unexpected legacy domain identifier {ident!r}")

    for path in _iter_source_files(".js"):
        rel = path.relative_to(ROOT).as_posix()
        allowed = ALLOWED_LEGACY_JS_TOKENS.get(rel, frozenset())
        for lineno, tok in _iter_js_tokens(path.read_text(encoding="utf-8")):
            low = tok.lower()
            if any(kw in low for kw in RATCHETED_LEGACY_KEYWORDS) and tok not in allowed:
                violations.append(f"{rel}:{lineno}: unexpected legacy domain JS token {tok!r}")

    assert not violations, "Unallowlisted domain identifiers leaked into Core/Sandbox:\n" + "\n".join(violations)
