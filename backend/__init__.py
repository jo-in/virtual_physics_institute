"""Virtual Physics Institute backend package."""

from __future__ import annotations

import logging
import stat
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path: Path | None = None) -> Path | None:
    """Load `KEY=value` pairs from a `.env` file into the process environment.

    Variables that are already set always win, so real environment configuration (containers, CI,
    systemd) is never overridden. The file is `<project root>/.env` unless `VPI_ENV_FILE` names another
    one. `VPI_DISABLE_DOTENV=1` turns loading off (the test suite sets it). Returns the file that was
    loaded, or `None`.
    """
    from .core.env import get_env

    if get_env("DISABLE_DOTENV", "").strip() == "1":
        return None
    from dotenv import load_dotenv

    if path is None:
        configured = get_env("ENV_FILE", "").strip()
        path = Path(configured) if configured else _PROJECT_ROOT / ".env"
    if not path.is_file():
        return None
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        logging.getLogger(__name__).warning(
            "Env file %s is readable by group/others; restrict it with `chmod 600`", path.name
        )
    load_dotenv(path, override=False)
    return path


load_env_file()
