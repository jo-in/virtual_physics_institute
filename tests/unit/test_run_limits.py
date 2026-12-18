"""Unit tests for the environment-driven cost limits."""

from __future__ import annotations

import pytest

from backend import run_limits


@pytest.mark.unit
def test_defaults_apply_when_nothing_is_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "VPI_MAX_ACTIVE_RUNS_PER_USER",
        "VPI_MAX_ACTIVE_RUNS_GLOBAL",
        "VPI_DEFAULT_MAX_USD_BUDGET",
        "VPI_MAX_USD_BUDGET",
    ):
        monkeypatch.delenv(name, raising=False)
    assert run_limits.get_max_active_runs_per_user() == run_limits.DEFAULT_MAX_ACTIVE_RUNS_PER_USER
    assert run_limits.get_max_active_runs_global() == run_limits.DEFAULT_MAX_ACTIVE_RUNS_GLOBAL
    assert run_limits.effective_usd_budget(None) == run_limits.DEFAULT_USD_BUDGET
    assert run_limits.effective_usd_budget(1e9) == run_limits.DEFAULT_MAX_USD_BUDGET
    assert run_limits.effective_usd_budget(2.5) == 2.5


@pytest.mark.unit
@pytest.mark.parametrize("raw", ["0", "-3", "abc", "nan", "inf", ""])
def test_invalid_values_never_remove_a_limit(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_PER_USER", raw)
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_GLOBAL", raw)
    monkeypatch.setenv("VPI_DEFAULT_MAX_USD_BUDGET", raw)
    monkeypatch.setenv("VPI_MAX_USD_BUDGET", raw)
    assert run_limits.get_max_active_runs_per_user() == run_limits.DEFAULT_MAX_ACTIVE_RUNS_PER_USER
    assert run_limits.get_max_active_runs_global() == run_limits.DEFAULT_MAX_ACTIVE_RUNS_GLOBAL
    assert run_limits.get_max_usd_budget() == run_limits.DEFAULT_MAX_USD_BUDGET
    assert run_limits.effective_usd_budget(None) == run_limits.DEFAULT_USD_BUDGET


@pytest.mark.unit
def test_default_budget_is_never_above_the_maximum(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_DEFAULT_MAX_USD_BUDGET", "50")
    monkeypatch.setenv("VPI_MAX_USD_BUDGET", "5")
    assert run_limits.effective_usd_budget(None) == 5.0
