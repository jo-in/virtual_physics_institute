"""Virtual Physics Institute backend compatibility package."""

from __future__ import annotations

from pathlib import Path

from agentic_science_core import load_env_file as _core_load_env_file

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path: Path | None = None) -> Path | None:
    """Load `KEY=value` pairs from a `.env` file into the process environment."""
    return _core_load_env_file(path, default_dir=_PROJECT_ROOT, logger_name=__name__)


load_env_file()
