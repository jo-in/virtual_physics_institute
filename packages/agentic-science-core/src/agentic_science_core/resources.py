"""Package resource loaders using ``importlib.resources`` for bundled SQL migrations and static assets."""

from __future__ import annotations

from contextlib import ExitStack
from importlib import resources
from pathlib import Path


def load_bundled_migrations(package: str = "agentic_science_core") -> list[tuple[str, str]]:
    """Read all ``*.sql`` files bundled under ``<package>/migrations`` in sorted order."""
    try:
        mig_root = resources.files(package).joinpath("migrations")
    except (ModuleNotFoundError, FileNotFoundError):
        return []
    if not mig_root.is_dir():
        return []
    entries = sorted(
        (entry for entry in mig_root.iterdir() if entry.name.endswith(".sql")),
        key=lambda e: e.name,
    )
    return [(Path(entry.name).stem, entry.read_text(encoding="utf-8")) for entry in entries]


def resolve_bundled_static_dir(
    stack: ExitStack,
    package: str = "agentic_science_core",
    subpath: str = "static",
) -> Path | None:
    """Resolve a package's bundled static directory onto the filesystem using ``ExitStack``."""
    try:
        traversable = resources.files(package).joinpath(subpath)
    except (ModuleNotFoundError, FileNotFoundError):
        return None
    if not traversable.is_dir():
        return None
    return Path(stack.enter_context(resources.as_file(traversable)))
