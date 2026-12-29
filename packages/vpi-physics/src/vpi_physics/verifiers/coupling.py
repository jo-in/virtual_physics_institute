"""Static verification strength and formula-to-code coupling analyzer."""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

from agentic_science_sandbox.sandbox import count_meaningful_assertions
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from agentic_science_core.schemas import VerificationArtifact
else:
    try:
        from agentic_science_core.schemas import VerificationArtifact
    except ImportError:
        from agentic_science_sandbox.models import VerificationArtifact

_SYMBOLIC_PRIMITIVES = frozenset(
    {
        "Symbol",
        "symbols",
        "Function",
        "Matrix",
        "diff",
        "integrate",
        "limit",
        "series",
        "simplify",
        "expand",
        "factor",
        "solve",
        "nsolve",
        "dsolve",
        "Eq",
        "Rational",
        "sqrt",
        "sin",
        "cos",
        "tan",
        "sinh",
        "cosh",
        "tanh",
        "exp",
        "log",
        "zeta",
        "gamma",
        "pi",
        "oo",
        "I",
        "Sum",
        "Product",
        "Derivative",
        "Integral",
        "Poly",
        "nsimplify",
        "trigsimp",
        "cancel",
        "ratsimp",
        "apart",
        "together",
        "canon_bp",
        "mgamma",
        "TensorHead",
        "tensor_indices",
        "quad",
        "dblquad",
        "solve_ivp",
        "solve_bvp",
        "brentq",
        "root_scalar",
        "fsolve",
        "minimize",
        "eigh",
        "eigvalsh",
        "eig",
        "svd",
        "mpf",
        "mpc",
        "findroot",
        "nint",
        "nsum",
        "jv",
        "yv",
        "iv",
        "kv",
        "sph_harm",
        "erf",
    }
)

_IGNORED_CODE_NAMES = frozenset(
    {
        "sp",
        "sympy",
        "np",
        "numpy",
        "scipy",
        "mpmath",
        "math",
        "cmath",
        "fractions",
        "decimal",
        "itertools",
        "functools",
        "RESULT_EXPR",
        "True",
        "False",
        "None",
        "abs",
        "min",
        "max",
        "sum",
        "len",
        "range",
        "float",
        "int",
        "bool",
        "str",
        "list",
        "tuple",
        "dict",
        "set",
        "print",
        "all",
        "any",
        "round",
        "isinstance",
        "enumerate",
        "zip",
        "sorted",
    }
    | _SYMBOLIC_PRIMITIVES
)

_LATEX_GREEK_MAP: dict[str, str] = {
    "alpha": "alpha",
    "beta": "beta",
    "gamma": "gamma",
    "delta": "delta",
    "epsilon": "epsilon",
    "varepsilon": "epsilon",
    "zeta": "zeta",
    "eta": "eta",
    "theta": "theta",
    "kappa": "kappa",
    "lambda": "lambda",
    "mu": "mu",
    "nu": "nu",
    "xi": "xi",
    "rho": "rho",
    "sigma": "sigma",
    "tau": "tau",
    "phi": "phi",
    "varphi": "phi",
    "chi": "chi",
    "psi": "psi",
    "omega": "omega",
    "Gamma": "Gamma",
    "Delta": "Delta",
    "Lambda": "Lambda",
    "Sigma": "Sigma",
    "Omega": "Omega",
    "Phi": "Phi",
    "Psi": "Psi",
}

_LATEX_NON_SYMBOL_CMDS = frozenset(
    {
        "frac",
        "dfrac",
        "tfrac",
        "sqrt",
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "sinh",
        "cosh",
        "tanh",
        "exp",
        "log",
        "ln",
        "det",
        "tr",
        "Tr",
        "min",
        "max",
        "lim",
        "sup",
        "inf",
        "left",
        "right",
        "big",
        "Big",
        "bigg",
        "Bigg",
        "mathcal",
        "mathrm",
        "mathbf",
        "mathbb",
        "mathfrak",
        "text",
        "textbf",
        "textit",
        "operatorname",
        "partial",
        "nabla",
        "int",
        "oint",
        "sum",
        "prod",
        "infty",
        "hbar",
        "pi",
        "cdot",
        "cdots",
        "ldots",
        "dots",
        "times",
        "approx",
        "sim",
        "simeq",
        "equiv",
        "propto",
        "le",
        "leq",
        "ge",
        "geq",
        "neq",
        "pm",
        "mp",
        "to",
        "rightarrow",
        "leftarrow",
        "Rightarrow",
        "quad",
        "qquad",
        "Box",
        "dag",
        "dagger",
        "perp",
        "parallel",
        "hat",
        "bar",
        "tilde",
        "vec",
        "dot",
        "ddot",
        "overline",
        "underline",
    }
)


_DERIVATION_PRIMITIVES = frozenset(
    {
        "Matrix",
        "zeros",
        "eye",
        "diag",
        "SparseMatrix",
        "Function",
        "diff",
        "integrate",
        "limit",
        "series",
        "solve",
        "nsolve",
        "dsolve",
        "Sum",
        "Product",
        "Derivative",
        "Integral",
        "Poly",
        "canon_bp",
        "TensorHead",
        "tensor_indices",
        "quad",
        "dblquad",
        "solve_ivp",
        "solve_bvp",
        "brentq",
        "root_scalar",
        "fsolve",
        "minimize",
        "eigh",
        "eigvalsh",
        "eig",
        "svd",
        "findroot",
        "nint",
        "nsum",
        "hermite",
        "laguerre",
        "legendre",
        "assoc_laguerre",
        "factorial",
        "binomial",
        "linspace",
        "arange",
        "array",
        "matmul",
        "dot",
        "kron",
        "collect",
        "apart",
        "trigsimp",
        "cancel",
        "ratsimp",
        "factor",
        "together",
        "nsimplify",
        "combsimp",
        "gammasimp",
        "powsimp",
    }
)

_LITERAL_CONSTRUCTOR_NAMES = frozenset({"Rational", "Integer", "Float", "S", "sqrt", "cbrt", "Pow", "pi", "E", "I"})


def _is_pure_literal_expr(node: ast.AST) -> bool:
    """Return True if an AST expression is built solely from numeric literals and Rational/sqrt/arithmetic."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (int, float, complex))
    if isinstance(node, ast.UnaryOp):
        return _is_pure_literal_expr(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_pure_literal_expr(node.left) and _is_pure_literal_expr(node.right)
    if isinstance(node, ast.Name):
        return node.id in _LITERAL_CONSTRUCTOR_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in _LITERAL_CONSTRUCTOR_NAMES
    if isinstance(node, ast.Call):
        fn_name = (
            node.func.id
            if isinstance(node.func, ast.Name)
            else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
        )
        if fn_name not in _LITERAL_CONSTRUCTOR_NAMES:
            return False
        return all(_is_pure_literal_expr(arg) for arg in node.args) and all(
            _is_pure_literal_expr(kw.value) for kw in node.keywords
        )
    return False


def detect_hardcoded_intermediates(sympy_code: str) -> tuple[bool, int]:
    """Detect scripts that hardcode >= 4 numeric/rational intermediates with no derivation primitives.

    Returns ``(is_hardcoded_only, literal_assignment_count)``.
    """
    if not sympy_code or not sympy_code.strip():
        return False, 0
    try:
        tree = ast.parse(sympy_code, mode="exec")
    except SyntaxError:
        return False, 0

    uses_derivation = False
    literal_assignments = 0

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn_name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            )
            if fn_name in _DERIVATION_PRIMITIVES:
                uses_derivation = True
        elif isinstance(node, ast.Attribute) and node.attr in _DERIVATION_PRIMITIVES:
            uses_derivation = True
        elif isinstance(node, ast.Name) and node.id in _DERIVATION_PRIMITIVES:
            uses_derivation = True
        elif isinstance(node, ast.Assign):
            if len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name):
                    if not target.id.startswith("_") and _is_pure_literal_expr(node.value):
                        literal_assignments += 1
                elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(
                    node.value, (ast.Tuple, ast.List)
                ):
                    for t_elt, v_elt in zip(target.elts, node.value.elts, strict=False):
                        if (
                            isinstance(t_elt, ast.Name)
                            and not t_elt.id.startswith("_")
                            and _is_pure_literal_expr(v_elt)
                        ):
                            literal_assignments += 1
        elif isinstance(node, ast.AnnAssign):
            if (
                isinstance(node.target, ast.Name)
                and not node.target.id.startswith("_")
                and node.value is not None
                and _is_pure_literal_expr(node.value)
            ):
                literal_assignments += 1

    return (not uses_derivation and literal_assignments >= 4), literal_assignments


class VerificationStrength(BaseModel):
    """Static quality & formula-coupling assessment of a verification script."""

    uses_symbolic_math: bool
    meaningful_assertion_count: int
    latex_symbols: list[str] = Field(default_factory=list)
    code_symbols: list[str] = Field(default_factory=list)
    symbol_overlap: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    weak_self_check: bool = False


def extract_latex_symbols(latex: str) -> set[str]:
    """Extract physics variable identifiers from a LaTeX expression."""
    if not latex or not latex.strip():
        return set()

    found: set[str] = set()
    # 1. Capture Greek letter commands (e.g., \sigma, \eta, \omega)
    for cmd in re.findall(r"\\([A-Za-z]+)", latex):
        if cmd in _LATEX_GREEK_MAP:
            found.add(_LATEX_GREEK_MAP[cmd])

    # 2. Strip LaTeX commands (preserving arguments)
    def _strip_cmd(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in _LATEX_GREEK_MAP:
            return f" {_LATEX_GREEK_MAP[name]} "
        if name in _LATEX_NON_SYMBOL_CMDS:
            return " "
        return " "

    cleaned = re.sub(r"\\([A-Za-z]+)", _strip_cmd, latex)

    # 3. Capture subscripted identifiers like N_c, c_r, T_H, S_{BH}, beta_0
    for base, sub in re.findall(r"\b([A-Za-z]+)_\{?([A-Za-z0-9]+)\}?", cleaned):
        found.add(f"{base}_{sub}")
        found.add(base)

    # 4. Capture standalone single-letter physics variables (skipping pure text words like 'eff', 'max')
    for tok in re.findall(r"\b([A-Za-z])\b", cleaned):
        found.add(tok)

    # Remove common differential/unit noise tokens when present alone
    found.discard("d")
    return found


def extract_code_symbols(sympy_code: str) -> tuple[bool, set[str]]:
    """Inspect AST of `sympy_code` to detect symbolic primitives and extract variable names."""
    if not sympy_code or not sympy_code.strip():
        return False, set()
    try:
        tree = ast.parse(sympy_code, mode="exec")
    except SyntaxError:
        return False, set()

    uses_symbolic = False
    code_syms: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr in _SYMBOLIC_PRIMITIVES:
                uses_symbolic = True
        elif isinstance(node, ast.Name):
            if node.id in _SYMBOLIC_PRIMITIVES:
                uses_symbolic = True
            elif node.id not in _IGNORED_CODE_NAMES and not node.id.startswith("_"):
                code_syms.add(node.id)
        elif isinstance(node, ast.Call):
            fn_name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            )
            if fn_name in _SYMBOLIC_PRIMITIVES:
                uses_symbolic = True
            if fn_name in {"Symbol", "symbols"} and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    for part in re.split(r"[\s,]+", first.value.strip()):
                        cleaned = part.strip()
                        if cleaned and cleaned not in _IGNORED_CODE_NAMES:
                            code_syms.add(cleaned)

    return uses_symbolic, code_syms


def _symbol_stems(names: set[str]) -> dict[str, set[str]]:
    """Map normalized lowercase stems (e.g. 'nc', 'n', 'n_c') back to original names."""
    stems: dict[str, set[str]] = {}
    for name in names:
        low = name.lower()
        candidates = {low, low.replace("_", "")}
        if "_" in low:
            candidates.add(low.split("_", 1)[0])
        for cand in candidates:
            stems.setdefault(cand, set()).add(name)
    return stems


def analyze_verification_strength(
    sympy_code: str,
    core_ansatz_latex: str = "",
) -> VerificationStrength:
    """Assess whether `sympy_code` performs real symbolic math coupled to `core_ansatz_latex`."""
    uses_symbolic, code_syms = extract_code_symbols(sympy_code)
    latex_syms = extract_latex_symbols(core_ansatz_latex)
    assertions = count_meaningful_assertions(sympy_code)

    latex_stems = _symbol_stems(latex_syms)
    code_stems = _symbol_stems(code_syms)
    overlap_stems = set(latex_stems) & set(code_stems)
    overlap = sorted({n for st in overlap_stems for n in latex_stems[st]})

    warnings: list[str] = []
    if sympy_code and sympy_code.strip() and not uses_symbolic:
        warnings.append(
            "Verification script uses only constant arithmetic with no SymPy symbolic primitives."
        )
    if (
        core_ansatz_latex.strip()
        and sympy_code.strip()
        and len(latex_syms) >= 2
        and not overlap
    ):
        warnings.append(
            "SymPy verification script shares no symbolic variables with core_ansatz_latex "
            "(possible uncoupled check)."
        )

    hardcoded_only, literal_assign_count = detect_hardcoded_intermediates(sympy_code)
    if hardcoded_only:
        warnings.append(
            f"Verification script assigns {literal_assign_count} hardcoded numeric/rational intermediates "
            "without calling any symbolic derivation, operator/matrix, calculus, or numerical-solver "
            "primitives (possible hardcoded-intermediate check)."
        )

    return VerificationStrength(
        uses_symbolic_math=uses_symbolic,
        meaningful_assertion_count=assertions,
        latex_symbols=sorted(latex_syms),
        code_symbols=sorted(code_syms),
        symbol_overlap=overlap,
        warnings=warnings,
        weak_self_check=bool(warnings),
    )


def apply_verification_strength(
    artifact: VerificationArtifact,
    core_ansatz_latex: str = "",
) -> VerificationArtifact:
    """Populate `trust_level` and `verification_warnings` on `artifact` in-place and return it."""
    strength = analyze_verification_strength(artifact.code, core_ansatz_latex)
    for w in strength.warnings:
        if w not in artifact.verification_warnings:
            artifact.verification_warnings.append(w)

    if artifact.status == "VERIFIED":
        if artifact.trust_level == "SPEC_VERIFIED":
            artifact.trust_level = "SPEC_VERIFIED"
        elif artifact.trust_level == "TRIANGULATED_VERIFIED":
            artifact.trust_level = "TRIANGULATED_VERIFIED"
        elif (
            artifact.adversarial_check is not None
            and artifact.adversarial_check.status == "VERIFIED"
        ):
            artifact.trust_level = "ADVERSARIALLY_VERIFIED"
        elif strength.weak_self_check:
            artifact.trust_level = "SELF_VERIFIED_WEAK"
        else:
            artifact.trust_level = "SELF_VERIFIED"
    elif artifact.status == "WARNING":
        artifact.trust_level = (
            "SELF_VERIFIED_WEAK" if (strength.weak_self_check or artifact.verification_warnings) else "UNVERIFIED"
        )
    else:
        artifact.trust_level = "UNVERIFIED"

    return artifact
