"""Lean 4 / PhysLean Verifier (Native `lake env lean` / `lean` + SymPy Equational Kernel)."""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess  # nosec B404
import tempfile
import time
from pathlib import Path

from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import (
    _NATIVE_LEAN_MEMORY_BYTES,
    SandboxOutputLimitError,
    UnsafeVerificationCodeError,
    _execute_python_sandbox,
    _run_native_contained,
    get_verifier_mode,
    resolve_verifier_hook,
)

# Besides unsound tactics, deny Lean metaprogramming / IO entry points: `elab`, `run_cmd`, `#eval`,
# `initialize`, `IO.*`, `System.*`, `Lean.*` can execute arbitrary code at elaboration time.
_LEAN_CHEAT_TOKENS = re.compile(
    r"\b(sorry|sorryAx|admit|axiom|unsafe|implemented_by|extern|native_decide|"
    r"ofReduceBool|ofReduceNat|trustCompiler|set_option|"
    r"include_str|include_bin|register_deriving_handler|"
    r"elab|elab_rules|by_elab|command_elab|term_elab|tactic_elab|"
    r"run_cmd|run_elab|run_meta|run_tac|dbg_trace|dbgTrace|dbgTraceVal|dbgTraceIfShared|dbgSleep|"
    r"initialize|builtin_initialize|"
    r"macro|macro_rules|notation|syntax|declare_syntax_cat)\b"
    r"|#eval|#exec|#guard_msgs|#print\s+axioms\b"
    r"|«|»"
    r"|\b(?:IO|System|Lean)\b"
)
_LEAN_ATTR_START_RE = re.compile(r"(?:@|\battribute)\s*\[")
_LEAN_SCOPE_MODIFIERS = frozenset({"local", "scoped", "global"})
_LEAN_ALLOWED_ATTRIBUTES = frozenset(
    {
        "simp",
        "ext",
        "reducible",
        "irreducible",
        "semireducible",
        "instance",
        "norm_num",
        "ring",
        "aesop",
        "positivity",
        "gcongr",
        "continuity",
        "measurability",
        "fun_prop",
        "coe",
        "inline",
        "specialize",
        "deprecated",
        "nolint",
        "match_pattern",
        "refl",
        "symm",
        "trans",
    }
)


def _split_top_level_attr_entries(raw_block: str) -> list[str]:
    """Split a Lean attribute block on top-level commas outside nested brackets/parens."""
    entries: list[str] = []
    buf: list[str] = []
    bracket_depth = 0
    paren_depth = 0
    for ch in raw_block:
        if ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
        elif ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
        elif ch == "," and bracket_depth == 0 and paren_depth == 0:
            entries.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    entries.append("".join(buf))
    return entries


def _validate_lean_attributes(stripped: str) -> None:
    """Reject Lean 4 metaprogramming/elaboration attributes via a balanced-bracket benign allowlist."""
    n = len(stripped)
    pos = 0
    while pos < n:
        match = _LEAN_ATTR_START_RE.search(stripped, pos)
        if match is None:
            break
        start_idx = match.end()  # index right after '['
        depth = 1
        i = start_idx
        while i < n and depth > 0:
            ch = stripped[i]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            i += 1
        if depth != 0:
            raise UnsafeVerificationCodeError(
                f"Unbalanced Lean 4 attribute block starting at '{match.group(0)}'."
            )
        raw_block = stripped[start_idx : i - 1].strip()
        full_block = stripped[match.start() : i]
        pos = i
        if not raw_block:
            continue
        for entry in _split_top_level_attr_entries(raw_block):
            tokens = [tok for tok in entry.strip().split() if tok and not tok.startswith("-")]
            if not tokens:
                continue
            while tokens and tokens[0].lstrip("+-") in _LEAN_SCOPE_MODIFIERS:
                tokens.pop(0)
            if not tokens:
                raise UnsafeVerificationCodeError(
                    f"Incomplete Lean 4 attribute modifier in '{full_block}'."
                )
            head = tokens[0].lstrip("+-")
            if head not in _LEAN_ALLOWED_ATTRIBUTES:
                raise UnsafeVerificationCodeError(
                    f"Forbidden Lean 4 attribute '{head}' in '{full_block}' "
                    "(only benign proof attributes such as simp/ext/reducible are allowed)."
                )
_LEAN_STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
_LEAN_DECL_NAME_RE = re.compile(r"\b(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_.']*)")
_LEAN_NAMESPACE_RE = re.compile(r"^\s*namespace\s+([A-Za-z_][A-Za-z0-9_.']*)")
_LEAN_SECTION_RE = re.compile(r"^\s*section(?:\s+([A-Za-z_][A-Za-z0-9_.']*))?\s*$")
_LEAN_END_RE = re.compile(r"^\s*end(?:\s+([A-Za-z_][A-Za-z0-9_.']*))?\s*$")


def _extract_qualified_lean_decls(code: str) -> list[str]:
    """Extract declared theorem/lemma names qualified by enclosing `namespace ... end` blocks.

    Tracks both `namespace` and `section` scopes on a unified stack so bare `end` closing a
    `section` inside a `namespace` never pops the enclosing `namespace` prematurely.
    """
    scope_stack: list[tuple[str, str | None]] = []
    decls: list[str] = []
    for line in code.splitlines():
        ns_m = _LEAN_NAMESPACE_RE.match(line)
        if ns_m:
            for part in ns_m.group(1).split("."):
                if part:
                    scope_stack.append(("namespace", part))
            continue
        sec_m = _LEAN_SECTION_RE.match(line)
        if sec_m:
            scope_stack.append(("section", sec_m.group(1)))
            continue
        end_m = _LEAN_END_RE.match(line)
        if end_m and scope_stack:
            target = end_m.group(1)
            if target is None:
                scope_stack.pop()
            else:
                for seg in reversed([p for p in target.split(".") if p]):
                    if not scope_stack:
                        break
                    if scope_stack[-1][1] == seg:
                        scope_stack.pop()
                    else:
                        for idx in range(len(scope_stack) - 1, -1, -1):
                            if scope_stack[idx][1] == seg:
                                del scope_stack[idx:]
                                break
            continue
        for decl_m in _LEAN_DECL_NAME_RE.finditer(line):
            name = decl_m.group(1)
            ns_parts = [s_name for kind, s_name in scope_stack if kind == "namespace" and s_name]
            full_name = ".".join([*ns_parts, name]) if ns_parts else name
            decls.append(full_name)
    return decls


_LEAN_AXIOMS_LINE_RE = re.compile(r"^'([^']+)'\s+depends on axioms:\s*\[([^\]]*)\]\s*$")
_LEAN_NO_AXIOMS_LINE_RE = re.compile(r"^'([^']+)'\s+does not depend on any axioms\s*$")
_LEAN_ALLOWED_IMPORT = re.compile(r"^\s*import\s+(?:PhysLean|Physlib|Mathlib)(?:\.[A-Za-z0-9_.']+)?\s*$")

_GREEK_TO_ASCII = {
    "η": "eta",
    "γ": "gamma",
    "σ": "sigma",
    "Δ": "Delta",
    "α": "alpha",
    "β": "beta",
    "λ": "lam",
    "μ": "mu",
    "ν": "nu",
    "ρ": "rho",
}


def _resolve_lean4_binary() -> tuple[str | None, str | None]:
    """Return (lean_bin, lake_bin) checking PATH and ~/.elan/bin."""
    elan_bin = Path.home() / ".elan" / "bin"
    lean_bin = shutil.which("lean") or (
        str(elan_bin / "lean") if (elan_bin / "lean").exists() else None
    )
    lake_bin = shutil.which("lake") or (
        str(elan_bin / "lake") if (elan_bin / "lake").exists() else None
    )
    return lean_bin, lake_bin


def _strip_lean_comments(lean_code: str) -> str:
    """Strip Lean 4 line comments (--), nested block comments (/- ... -/), preserving string literals."""
    out: list[str] = []
    i = 0
    n = len(lean_code)
    comment_depth = 0

    while i < n:
        if comment_depth > 0:
            if i + 1 < n and lean_code[i : i + 2] == "/-":
                comment_depth += 1
                i += 2
            elif i + 1 < n and lean_code[i : i + 2] == "-/":
                comment_depth -= 1
                i += 2
            else:
                if lean_code[i] == "\n":
                    out.append("\n")
                i += 1
            continue

        # Check for Lean char literal ('a', '\n', '\'') without swallowing primed identifiers like x'
        if lean_code[i] == "'" and (i == 0 or not (lean_code[i - 1].isalnum() or lean_code[i - 1] in "_'")):
            if i + 2 < n and lean_code[i + 1] != "\\" and lean_code[i + 2] == "'":
                out.append(lean_code[i : i + 3])
                i += 3
                continue
            if i + 3 < n and lean_code[i + 1] == "\\" and lean_code[i + 3] == "'":
                out.append(lean_code[i : i + 4])
                i += 4
                continue

        # Check for string literal
        if lean_code[i] == '"':
            out.append('"')
            i += 1
            while i < n:
                ch = lean_code[i]
                out.append(ch)
                if ch == "\\" and i + 1 < n:
                    i += 1
                    out.append(lean_code[i])
                    i += 1
                elif ch == '"':
                    i += 1
                    break
                else:
                    i += 1
            continue

        # Check for block comment start
        if i + 1 < n and lean_code[i : i + 2] == "/-":
            comment_depth = 1
            i += 2
            continue

        # Check for line comment start
        if i + 1 < n and lean_code[i : i + 2] == "--":
            i += 2
            while i < n and lean_code[i] != "\n":
                i += 1
            continue

        out.append(lean_code[i])
        i += 1

    return "".join(out)


def validate_lean4_code(lean_code: str) -> str:
    """Validate Lean 4 / PhysLean code for soundness (no sorry/admit/axiom) and structure."""
    if not lean_code or not lean_code.strip():
        raise UnsafeVerificationCodeError("Lean 4 / PhysLean proof script is empty.")

    stripped = _strip_lean_comments(lean_code)
    cheat = _LEAN_CHEAT_TOKENS.search(stripped)
    if cheat:
        raise UnsafeVerificationCodeError(
            f"Unsound or forbidden Lean 4 token '{cheat.group(0)}' detected "
            "(no sorry/admit/axiom/native_decide and no metaprogramming or IO)."
        )
    _validate_lean_attributes(stripped)
    for line in stripped.splitlines():
        if re.match(r"^\s*import\b", line) and not _LEAN_ALLOWED_IMPORT.match(line):
            raise UnsafeVerificationCodeError(
                f"Lean import '{line.strip()}' is not allowed (only PhysLean.* / Physlib.* / Mathlib.*)."
            )

    if not re.search(r"\b(?:theorem|lemma)\s+[A-Za-z_][A-Za-z0-9_']*", stripped):
        raise UnsafeVerificationCodeError(
            "Lean 4 / PhysLean file must declare at least one formal `theorem` or `lemma`."
        )
    if ":=" not in stripped:
        raise UnsafeVerificationCodeError("Lean 4 theorem declaration is missing proof body `:=`.")

    return stripped


def _lean_expr_to_sympy(expr: str) -> str:
    """Convert a Lean 4 real/algebraic expression into an AST-safe SymPy expression string."""
    s = expr.strip()
    for gk, asc in _GREEK_TO_ASCII.items():
        s = s.replace(gk, asc)
    s = s.replace("Real.pi", "sp.pi").replace("π", "sp.pi")
    s = re.sub(r"\bReal\.sin\b", "sp.sin", s)
    s = re.sub(r"\bReal\.cos\b", "sp.cos", s)
    s = re.sub(r"\bReal\.exp\b", "sp.exp", s)
    s = re.sub(r"\bReal\.log\b", "sp.log", s)
    s = re.sub(r"\bReal\.sqrt\b", "sp.sqrt", s)
    s = s.replace("^", "**")
    s = re.sub(r"(?<![A-Za-z0-9_.])(\d+)(?![A-Za-z0-9_.])", r"sp.Integer(\1)", s)
    try:
        ast.parse(s, mode="eval")
    except SyntaxError as exc:
        raise UnsafeVerificationCodeError(
            f"Invalid Lean 4 expression syntax after transpilation: {exc}"
        ) from exc
    return s


def _transpile_lean4_theorems_to_sympy_kernel(stripped_lean: str) -> str:
    """Extract typed Lean 4 / PhysLean theorems & calc chains and generate exact SymPy decision checks."""
    pattern = re.compile(
        r"\b(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_']*)([\s\S]*?):=\s*([\s\S]*?)(?=\n\s*(?:theorem|lemma|end\b)|\Z)"
    )
    matches = list(pattern.finditer(stripped_lean))
    if not matches:
        raise UnsafeVerificationCodeError("Could not parse Lean 4 theorem signature and proof body.")

    py_lines: list[str] = ["import sympy as sp"]

    for idx, m in enumerate(matches):
        thm_name = m.group(1)
        sig = m.group(2).strip()
        proof_body = m.group(3).strip()

        depth = 0
        goal_colon = -1
        for i, ch in enumerate(sig):
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
            elif ch == ":" and depth == 0:
                goal_colon = i
                break
        if goal_colon == -1:
            raise UnsafeVerificationCodeError(f"Theorem '{thm_name}' is missing top-level goal `:`.")

        binders_part = sig[:goal_colon].strip()
        goal_part = sig[goal_colon + 1 :].strip()

        if "=" not in goal_part:
            raise UnsafeVerificationCodeError(
                f"Theorem '{thm_name}' goal '{goal_part}' must be an equational identity `LHS = RHS`."
            )
        lhs_raw, rhs_raw = goal_part.split("=", 1)

        var_names: list[str] = []
        var_types: dict[str, str] = {}
        positive_vars: set[str] = set()
        substitutions: list[tuple[str, str]] = []

        for grp in re.findall(r"\(([^)]+)\)", binders_part):
            if ":" not in grp:
                continue
            names_str, type_or_hyp = grp.split(":", 1)
            type_clean = type_or_hyp.strip()
            if type_clean in {"ℝ", "Real", "ℚ", "Rat", "ℕ", "Nat", "ℤ", "Int", "ℂ", "Complex"}:
                for raw_v in names_str.split():
                    v = _GREEK_TO_ASCII.get(raw_v.strip(), raw_v.strip())
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v) and v not in var_names:
                        var_names.append(v)
                        var_types[v] = type_clean
            else:
                m_pos = re.match(r"^([A-Za-z_ηγσΔαβλμνρ][A-Za-z0-9_']*)\s*>\s*(\d+)", type_clean)
                if m_pos:
                    hv = _GREEK_TO_ASCII.get(m_pos.group(1), m_pos.group(1))
                    positive_vars.add(hv)
                elif "=" in type_clean and "<" not in type_clean and ">" not in type_clean:
                    h_lhs, h_rhs = type_clean.split("=", 1)
                    hl = _GREEK_TO_ASCII.get(h_lhs.strip(), h_lhs.strip())
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", hl):
                        substitutions.append((hl, _lean_expr_to_sympy(h_rhs)))

        for v in var_names:
            vtype = var_types.get(v, "Real")
            if vtype in {"ℂ", "Complex"}:
                flags = "complex=True"
            elif vtype in {"ℕ", "Nat"}:
                flags = "integer=True, positive=True" if v in positive_vars else "integer=True, nonnegative=True"
            elif vtype in {"ℤ", "Int"}:
                flags = "integer=True, positive=True" if v in positive_vars else "integer=True, real=True"
            else:
                flags = "real=True, positive=True" if v in positive_vars else "real=True"
            py_lines.append(f"{v} = sp.Symbol({v!r}, {flags})")

        for hl, hr in substitutions:
            py_lines.append(f"{hl} = {hr}")

        thm_repr = repr(thm_name)
        if re.search(r"\bcalc\b", proof_body):
            calc_text = re.split(r"\bcalc\b", proof_body, maxsplit=1)[1]
            calc_steps: list[str] = []
            for raw_cl in calc_text.splitlines():
                cl = raw_cl.strip()
                if not cl:
                    continue
                step_eq = cl.split(":=", 1)[0].strip()
                if "=" not in step_eq:
                    continue
                left_s, right_s = step_eq.split("=", 1)
                left_s = left_s.strip()
                right_s = right_s.strip()
                if left_s != "_":
                    calc_steps.append(_lean_expr_to_sympy(left_s))
                calc_steps.append(_lean_expr_to_sympy(right_s))

            if len(calc_steps) >= 2:
                for s_idx in range(len(calc_steps) - 1):
                    e1, e2 = calc_steps[s_idx], calc_steps[s_idx + 1]
                    py_lines.append(
                        f"_c_diff_{idx}_{s_idx} = sp.simplify(sp.trigsimp(({e1}) - ({e2})))\n"
                        f"assert _c_diff_{idx}_{s_idx} == 0, "
                        f"f'Lean 4 calc step {s_idx+1} failed in ' + {thm_repr} + f': {{_c_diff_{idx}_{s_idx}}} != 0'"
                    )

        lhs_py = _lean_expr_to_sympy(lhs_raw)
        rhs_py = _lean_expr_to_sympy(rhs_raw)
        py_lines.append(
            f"_goal_diff_{idx} = sp.simplify(sp.trigsimp(({lhs_py}) - ({rhs_py})))\n"
            f"assert _goal_diff_{idx} == 0, "
            f"f'Lean 4 theorem ' + {thm_repr} + f' goal unprovable/false: residual {{_goal_diff_{idx}}} != 0'\n"
            f"print('Lean 4 / PhysLean theorem ' + {thm_repr} + ': symbolic identity check passed "
            f"(SymPy equational kernel; NOT a Lean proof)')"
        )

    return "\n".join(py_lines)


def run_lean4_verification(
    lean_code: str,
    timeout_seconds: float = 8.0,
) -> ProverCheckResult:
    """Verify formal Lean 4 / PhysLean theorems (native `lake env lean` / `lean` or equational kernel)."""
    started = time.perf_counter()
    try:
        stripped = validate_lean4_code(lean_code)
    except UnsafeVerificationCodeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover="lean4",
            engine_used="lean4-soundness-gate",
            code=lean_code,
            status="FAILED",
            stdout="",
            stderr=f"Lean 4 Soundness Rejection: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )

    try:
        mode = get_verifier_mode()
    except RuntimeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover="lean4",
            engine_used="lean4-soundness-gate",
            code=lean_code,
            status="FAILED",
            stdout="",
            stderr=f"Lean 4 Configuration Error: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )
    if mode == "remote":
        from agentic_science_core.remote_client import run_remote_verification

        return run_remote_verification(
            "lean4",
            lean_code,
            timeout_seconds=timeout_seconds,
            require_assertion=False,
        )

    resolver = resolve_verifier_hook("_resolve_lean4_binary", _resolve_lean4_binary)
    lean_bin, lake_bin = resolver()
    physlean_dir = os.environ.get("PHYSLEAN_PROJECT_DIR", "")
    physlean_path = Path(physlean_dir) if physlean_dir else None
    has_physlean_project = bool(
        physlean_path is not None
        and physlean_path.is_dir()
        and (
            (physlean_path / "lakefile.lean").is_file()
            or (physlean_path / "lakefile.toml").is_file()
        )
        and lake_bin
    )

    if lean_bin:
        code_to_run = stripped
        if not has_physlean_project:
            code_to_run = "\n".join(
                ln
                for ln in stripped.splitlines()
                if not ln.strip().startswith(("import PhysLean", "import Physlib", "import Mathlib"))
            )
        declared_theorems = _extract_qualified_lean_decls(code_to_run)
        axiom_checks = "\n".join(f"#print axioms {thm}" for thm in declared_theorems)
        if axiom_checks:
            code_to_run = f"{code_to_run.rstrip()}\n\n{axiom_checks}\n"
        with tempfile.TemporaryDirectory(prefix="vpi-lean-") as scratch:
            lean_path = Path(scratch) / "Check.lean"
            lean_path.write_text(code_to_run)
            try:
                if has_physlean_project and lake_bin:
                    cmd = [lake_bin, "env", "lean", str(lean_path)]
                    cwd = physlean_dir
                else:
                    cmd = [lean_bin, str(lean_path)]
                    cwd = scratch
                proc = _run_native_contained(
                    cmd,
                    timeout_seconds=timeout_seconds,
                    cwd=cwd,
                    memory_bytes=_NATIVE_LEAN_MEMORY_BYTES,
                    home_dir=scratch,
                    readonly_workdir=has_physlean_project,
                )
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                engine_label = "lean4-lake-physlean" if has_physlean_project else "lean4-native"
                out = (proc.stdout or "").strip()
                err = (proc.stderr or "").strip()
                if proc.returncode == 0:
                    bad_axioms: list[str] = []
                    reported_theorems: set[str] = set()
                    for line in out.splitlines():
                        stripped_line = line.strip()
                        m = _LEAN_AXIOMS_LINE_RE.match(stripped_line)
                        if m:
                            reported_theorems.add(m.group(1))
                            used = [a.strip() for a in m.group(2).split(",") if a.strip()]
                            for ax in used:
                                if ax not in _LEAN_STANDARD_AXIOMS:
                                    bad_axioms.append(f"{m.group(1)} uses disallowed axiom '{ax}'")
                            continue
                        m_no = _LEAN_NO_AXIOMS_LINE_RE.match(stripped_line)
                        if m_no:
                            reported_theorems.add(m_no.group(1))
                    if bad_axioms:
                        return ProverCheckResult(
                            prover="lean4",
                            engine_used=engine_label,
                            code=lean_code,
                            status="FAILED",
                            stdout=out[:3000],
                            stderr="Lean 4 Soundness Rejection: " + "; ".join(bad_axioms),
                            duration_ms=round(elapsed_ms, 2),
                        )
                    missing_reports = [
                        thm for thm in declared_theorems if thm not in reported_theorems
                    ]
                    if missing_reports:
                        return ProverCheckResult(
                            prover="lean4",
                            engine_used=engine_label,
                            code=lean_code,
                            status="FAILED",
                            stdout=out[:3000],
                            stderr=(
                                "Lean 4 Soundness Rejection: missing #print axioms report for "
                                + ", ".join(missing_reports)
                            ),
                            duration_ms=round(elapsed_ms, 2),
                        )
                    return ProverCheckResult(
                        prover="lean4",
                        engine_used=engine_label,
                        code=lean_code,
                        status="VERIFIED",
                        stdout=out or "Lean 4 typechecker exited 0 (all theorems verified, 0 sorry).",
                        stderr=err[:3000],
                        duration_ms=round(elapsed_ms, 2),
                    )
                return ProverCheckResult(
                    prover="lean4",
                    engine_used=engine_label,
                    code=lean_code,
                    status="FAILED",
                    stdout=out[:3000],
                    stderr=(err or out)[:3000],
                    duration_ms=round(elapsed_ms, 2),
                )
            except subprocess.TimeoutExpired:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return ProverCheckResult(
                    prover="lean4",
                    engine_used="lean4-native",
                    code=lean_code,
                    status="FAILED",
                    stdout="",
                    stderr=f"Lean 4 timed out after {timeout_seconds:.1f}s.",
                    duration_ms=round(elapsed_ms, 2),
                )
            except SandboxOutputLimitError:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return ProverCheckResult(
                    prover="lean4",
                    engine_used="lean4-native",
                    code=lean_code,
                    status="FAILED",
                    stdout="",
                    stderr="Lean 4 output exceeded 64 KiB limit.",
                    duration_ms=round(elapsed_ms, 2),
                )
            except RuntimeError as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return ProverCheckResult(
                    prover="lean4",
                    engine_used="lean4-native",
                    code=lean_code,
                    status="FAILED",
                    stdout="",
                    stderr=f"Lean 4 Sandbox Error: {exc}",
                    duration_ms=round(elapsed_ms, 2),
                )

    try:
        kernel_py = _transpile_lean4_theorems_to_sympy_kernel(stripped)
    except UnsafeVerificationCodeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover="lean4",
            engine_used="lean4-equational-kernel",
            code=lean_code,
            status="FAILED",
            stdout="",
            stderr=f"Lean 4 Kernel Parse Error: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )

    res = _execute_python_sandbox(
        code=kernel_py,
        prover="lean4",
        engine_used="lean4-equational-kernel",
        display_code=lean_code,
        timeout_seconds=min(timeout_seconds, 5.0),
    )
    if res.status == "VERIFIED":
        return res.model_copy(update={"status": "WARNING"})
    return res
