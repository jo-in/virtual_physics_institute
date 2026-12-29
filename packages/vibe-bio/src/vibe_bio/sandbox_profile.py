"""Hardened zero-core-dependency SandboxProfile for VIBE bio-engineering computation."""

from __future__ import annotations

from agentic_science_sandbox.models import SandboxProfile

VIBE_ALLOWED_MODULES: frozenset[str] = frozenset(
    {
        "math",
        "cmath",
        "statistics",
        "fractions",
        "decimal",
        "itertools",
        "functools",
        "collections",
        "typing",
        "json",
        "numpy",
        "scipy",
        "sympy",
        "mpmath",
        "Bio",
        "rdkit",
        "vibe_sandbox_helpers",
    }
)

# Disk I/O and network-capable bio submodules must stay blocked inside the zero-egress sandbox.
VIBE_FORBIDDEN_SUBMODULES: frozenset[str] = frozenset(
    {
        "Bio.Entrez",
        "Bio.Blast",
        "Bio.ExPASy",
        "Bio.KEGG",
        "Bio.TogoWS",
        "Bio.Medline",
        "Bio.PDB.PDBList",
        "Bio.PDB.PDBParser",
        "Bio.PDB.MMCIFParser",
        "Bio.PDB.FastMMCIFParser",
        "Bio.PDB.MMCIF2Dict",
        "Bio.PDB.PDBIO",
        "Bio.SeqIO",
        "Bio.AlignIO",
        "Bio.Phylo",
        "Bio.SearchIO",
        "cobra.io",
        "rdkit.Chem.rdmolfiles",
        "rdkit.Chem.PandasTools",
        "scipy.io",
        "scipy.datasets",
        "numpy.f2py",
        "numpy.ctypeslib",
        "numpy.testing",
        "sympy.printing.preview",
        "sympy.utilities.runtests",
        "sympy.interactive",
    }
)

# Block file-backed constructors/writers while allowing pure in-memory constructors (MolFromSmiles, Seq, cobra.Model).
VIBE_FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "MolFromMolFile",
        "MolFromMol2File",
        "MolFromPDBFile",
        "MolToMolFile",
        "MolToPDBFile",
        "SDMolSupplier",
        "ForwardSDMolSupplier",
        "SmilesMolSupplier",
        "SDWriter",
        "read_sbml_model",
        "write_sbml_model",
        "load_json_model",
        "save_json_model",
    }
)

VIBE_ALLOWED_ENGINES: frozenset[str] = frozenset({"vibe-python-sandbox"})
VIBE_DEFAULT_TIMEOUT_SECONDS: float = 15.0


def build_vibe_sandbox_profile() -> SandboxProfile:
    """Return the locked-down SandboxProfile used by VIBE and its sandbox plugin."""
    return SandboxProfile(
        domain_id="vibe",
        allowed_modules=VIBE_ALLOWED_MODULES,
        forbidden_submodules=VIBE_FORBIDDEN_SUBMODULES,
        forbidden_names=VIBE_FORBIDDEN_NAMES,
        allowed_engines=VIBE_ALLOWED_ENGINES,
        probe_modules=("numpy", "scipy", "sympy"),
        default_timeout_seconds=VIBE_DEFAULT_TIMEOUT_SECONDS,
    )
