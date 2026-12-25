"""Unit tests for the stdlib-only ASC_* / VPI_* environment compatibility shim."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend.core.env import CANONICAL_PREFIX, LEGACY_PREFIX, env_names, get_env, pop_env

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_get_env_prefers_asc_over_vpi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASC_SAMPLE_KEY", "canonical-val")
    monkeypatch.setenv("VPI_SAMPLE_KEY", "legacy-val")
    assert get_env("SAMPLE_KEY", "default-val") == "canonical-val"


@pytest.mark.unit
def test_get_env_falls_back_to_vpi_when_asc_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASC_SAMPLE_KEY", raising=False)
    monkeypatch.setenv("VPI_SAMPLE_KEY", "legacy-val")
    assert get_env("SAMPLE_KEY", "default-val") == "legacy-val"


@pytest.mark.unit
def test_get_env_falls_back_to_vpi_when_asc_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASC_SAMPLE_KEY", "")
    monkeypatch.setenv("VPI_SAMPLE_KEY", "legacy-val")
    assert get_env("SAMPLE_KEY", "default-val") == "legacy-val"


@pytest.mark.unit
def test_get_env_falsy_non_empty_asc_wins_over_vpi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASC_ENABLE_METRICS", "0")
    monkeypatch.setenv("VPI_ENABLE_METRICS", "1")
    assert get_env("ENABLE_METRICS", "1") == "0"


@pytest.mark.unit
def test_get_env_preserves_explicit_empty_string_over_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASC_SAMPLE_KEY", raising=False)
    monkeypatch.setenv("VPI_SAMPLE_KEY", "")
    assert get_env("SAMPLE_KEY", "default-val") == ""


@pytest.mark.unit
def test_get_env_returns_default_when_both_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASC_SAMPLE_KEY", raising=False)
    monkeypatch.delenv("VPI_SAMPLE_KEY", raising=False)
    assert get_env("SAMPLE_KEY", "default-val") == "default-val"


@pytest.mark.unit
def test_env_names_normalizes_prefixes() -> None:
    assert CANONICAL_PREFIX == "ASC_"
    assert LEGACY_PREFIX == "VPI_"
    assert env_names("API_TOKEN") == ("ASC_API_TOKEN", "VPI_API_TOKEN")
    assert env_names("VPI_API_TOKEN") == ("ASC_API_TOKEN", "VPI_API_TOKEN")
    assert env_names("ASC_API_TOKEN") == ("ASC_API_TOKEN", "VPI_API_TOKEN")
    assert env_names("API_TOKEN", legacy_prefix="") == ("ASC_API_TOKEN",)


@pytest.mark.unit
def test_pop_env_scrubs_both_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASC_SANDBOX_AUTH_TOKEN", "asc-secret")
    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", "vpi-secret")
    assert pop_env("SANDBOX_AUTH_TOKEN") == "asc-secret"
    assert "ASC_SANDBOX_AUTH_TOKEN" not in os.environ
    assert "VPI_SANDBOX_AUTH_TOKEN" not in os.environ


@pytest.mark.unit
def test_pop_env_falls_back_to_legacy_and_scrubs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASC_SANDBOX_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("VPI_SANDBOX_AUTH_TOKEN", "vpi-secret")
    assert pop_env("SANDBOX_AUTH_TOKEN") == "vpi-secret"
    assert "VPI_SANDBOX_AUTH_TOKEN" not in os.environ


@pytest.mark.unit
def test_core_env_module_is_stdlib_only() -> None:
    code = (
        "import sys; "
        "import backend.core.env as m; "
        "assert m.get_env('NONEXISTENT_KEY_XYZ', 'ok') == 'ok'; "
        "assert 'pydantic' not in sys.modules; "
        "assert 'starlette' not in sys.modules; "
        "assert 'fastapi' not in sys.modules"
    )
    env = {**os.environ, "VPI_DISABLE_DOTENV": "1"}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
