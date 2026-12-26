"""Agentic Science Core — domain-agnostic multi-agent scientific deliberation engine."""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path

from agentic_science_sandbox.env import get_env


def load_env_file(
    path: Path | None = None,
    *,
    default_dir: Path | None = None,
    logger_name: str = __name__,
) -> Path | None:
    """Load `KEY=value` pairs from a `.env` file into the process environment.

    Variables already set in the process environment always win (`override=False`).
    Reads `ASC_ENV_FILE` (with `VPI_ENV_FILE` fallback, plus legacy `ASC_DOTENV_PATH`),
    defaulting to `<default_dir or cwd>/.env`. Disabled when `ASC_DISABLE_DOTENV` /
    `VPI_DISABLE_DOTENV` is truthy (`1`, `true`, `yes`).
    """
    if get_env("DISABLE_DOTENV", "").strip().lower() in {"1", "true", "yes"}:
        return None
    try:
        from dotenv import load_dotenv
    except ImportError:
        return None

    if path is None:
        configured = (
            get_env("ENV_FILE", "").strip()
            or os.environ.get("ASC_DOTENV_PATH", "").strip()
        )
        resolved = Path(configured) if configured else (default_dir or Path.cwd()) / ".env"
    else:
        resolved = path

    if not resolved.is_file():
        return None
    if resolved.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        logging.getLogger(logger_name).warning(
            "Env file %s is readable by group/others; restrict it with `chmod 600`",
            resolved.name,
        )
    load_dotenv(resolved, override=False)
    return resolved


load_env_file()

__version__ = "0.1.0"
