"""Unit tests: `.env` loading never overrides real environment variables and can be disabled."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import backend
from backend import load_env_file


@pytest.fixture(autouse=True)
def _isolated_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    # `load_dotenv` writes straight into os.environ: give each test a throwaway copy.
    monkeypatch.setattr(os, "environ", os.environ.copy())
    for key in (
        "VPI_DISABLE_DOTENV",
        "ASC_DISABLE_DOTENV",
        "VPI_ENV_FILE",
        "ASC_ENV_FILE",
        "ASC_DOTENV_PATH",
    ):
        monkeypatch.delenv(key, raising=False)


def _write(tmp_path: Path, body: str, mode: int = 0o600) -> Path:
    path = tmp_path / ".env"
    path.write_text(body)
    path.chmod(mode)
    return path


@pytest.mark.unit
def test_values_are_loaded_from_the_file(tmp_path: Path) -> None:
    path = _write(tmp_path, "VPI_TEST_SECRET=from-file\nVPI_TEST_QUOTED='a b'\n# comment\n")
    assert load_env_file(path) == path
    assert os.environ["VPI_TEST_SECRET"] == "from-file"
    assert os.environ["VPI_TEST_QUOTED"] == "a b"


@pytest.mark.unit
def test_existing_environment_wins_over_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_TEST_SECRET", "from-environment")
    load_env_file(_write(tmp_path, "VPI_TEST_SECRET=from-file\n"))
    assert os.environ["VPI_TEST_SECRET"] == "from-environment"


@pytest.mark.unit
def test_loading_can_be_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_DISABLE_DOTENV", "1")
    assert load_env_file(_write(tmp_path, "VPI_TEST_SECRET=from-file\n")) is None
    assert "VPI_TEST_SECRET" not in os.environ


@pytest.mark.unit
def test_missing_file_is_not_an_error(tmp_path: Path) -> None:
    assert load_env_file(tmp_path / "absent.env") is None


@pytest.mark.unit
def test_env_file_variable_selects_another_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = tmp_path / "prod.env"
    other.write_text("VPI_TEST_SECRET=from-other\n")
    other.chmod(0o600)
    monkeypatch.setenv("VPI_ENV_FILE", str(other))
    assert load_env_file() == other
    assert os.environ["VPI_TEST_SECRET"] == "from-other"


@pytest.mark.unit
def test_group_or_world_readable_file_is_warned_about(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = _write(tmp_path, "VPI_TEST_SECRET=from-file\n", mode=0o644)
    with caplog.at_level("WARNING", logger="backend"):
        load_env_file(path)
    assert "chmod 600" in caplog.text
    assert "from-file" not in caplog.text


@pytest.mark.unit
def test_default_location_is_the_project_root() -> None:
    assert backend._PROJECT_ROOT == Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_core_load_env_file_prefers_asc_env_file_over_vpi_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agentic_science_core

    asc_file = tmp_path / "asc.env"
    asc_file.write_text("ASC_CORE_TEST_KEY=from-asc\n")
    asc_file.chmod(0o600)
    vpi_file = tmp_path / "vpi.env"
    vpi_file.write_text("ASC_CORE_TEST_KEY=from-vpi\n")
    vpi_file.chmod(0o600)

    monkeypatch.setenv("VPI_ENV_FILE", str(vpi_file))
    assert agentic_science_core.load_env_file() == vpi_file
    assert os.environ["ASC_CORE_TEST_KEY"] == "from-vpi"

    monkeypatch.delenv("ASC_CORE_TEST_KEY", raising=False)
    monkeypatch.setenv("ASC_ENV_FILE", str(asc_file))
    assert agentic_science_core.load_env_file() == asc_file
    assert os.environ["ASC_CORE_TEST_KEY"] == "from-asc"

    monkeypatch.delenv("ASC_CORE_TEST_KEY", raising=False)
    monkeypatch.setenv("ASC_DISABLE_DOTENV", "1")
    assert agentic_science_core.load_env_file() is None
    assert "ASC_CORE_TEST_KEY" not in os.environ
