"""Agentic Science Core — domain-agnostic multi-agent scientific deliberation engine."""

from __future__ import annotations

import os
from pathlib import Path

from agentic_science_sandbox.env import get_env


def _load_dotenv_if_enabled() -> None:
    if get_env("DISABLE_DOTENV", "").strip().lower() in {"1", "true", "yes"}:
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    env_path = Path.cwd() / ".env"
    if env_path.is_file():
        load_dotenv(env_path, override=False)
    elif os.environ.get("ASC_DOTENV_PATH"):
        load_dotenv(os.environ["ASC_DOTENV_PATH"], override=False)


_load_dotenv_if_enabled()

__version__ = "0.1.0"
