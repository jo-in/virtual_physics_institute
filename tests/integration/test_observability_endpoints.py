"""Integration tests for X-Request-ID correlation header and GET /metrics exposition."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from backend.app import app
from backend.budget import BudgetRecord
from backend.metrics import record_llm_call, record_prover_run
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore


def _client(host: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_request_id_header_generated_and_propagated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    async with _client() as c:
        r_gen = await c.get("/healthz")
        assert r_gen.status_code == 200
        assert r_gen.headers.get("x-request-id")

        r_prop = await c.get("/healthz", headers={"X-Request-ID": "trace-req-007"})
        assert r_prop.status_code == 200
        assert r_prop.headers.get("x-request-id") == "trace-req-007"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_metrics_endpoint_exposes_prometheus_text_and_respects_toggle_and_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.setenv("VPI_ENABLE_METRICS", "1")
    record_llm_call("benchmark", "ok", 0.01)
    record_prover_run("sympy", "VERIFIED", 0.05)

    async with _client() as c:
        r_ok = await c.get("/metrics")
        assert r_ok.status_code == 200
        assert "text/plain" in r_ok.headers["content-type"]
        body = r_ok.text
        assert "vpi_active_sessions" in body
        assert "vpi_llm_calls_total" in body
        assert "vpi_prover_runs_total" in body

    monkeypatch.setenv("VPI_API_TOKEN", "metrics-secret-token")
    async with _client("203.0.113.5") as c:
        assert (await c.get("/metrics")).status_code == 401
        r_auth = await c.get(
            "/metrics", headers={"Authorization": "Bearer metrics-secret-token"}
        )
        assert r_auth.status_code == 200

    monkeypatch.setenv("VPI_ENABLE_METRICS", "0")
    async with _client("203.0.113.5") as c:
        r_off = await c.get(
            "/metrics", headers={"Authorization": "Bearer metrics-secret-token"}
        )
        assert r_off.status_code == 404


@pytest.mark.integration
def test_budget_usage_columns_persist_and_restore_max_usd_budget(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'cost_persist.db'}")
    try:
        session = DeliberationSession(
            problem="Cost round-trip check",
            scenario_key="qcd_k_string",
            budget_per_agent=6,
            max_generations=1,
            max_usd_budget=2.5,
            store=store,
            pace_seconds=0.0,
        )
        rec = BudgetRecord(
            agent_id="theorist",
            call_number=1,
            max_calls=6,
            remaining_calls=5,
            generation=1,
            phase="p1",
            purpose="usage",
            provider="openai",
            model="gpt-4o",
            prompt_tokens=1000,
            completion_tokens=500,
            estimated_cost_usd=0.0075,
        )
        store.append_budget_record(session.session_id, 1, rec)
        loaded = store.load_budget_ledger(session.session_id)
        assert len(loaded) == 1
        assert loaded[0].prompt_tokens == 1000
        assert loaded[0].completion_tokens == 500
        assert loaded[0].estimated_cost_usd == pytest.approx(0.0075)

        restored = DeliberationSession.restore_from_store(session.session_id, store)
        assert restored is not None
        assert restored.budget.max_usd_budget == pytest.approx(2.5)
        assert restored.snapshot()["cost_summary"]["total_tokens"] == 1500
    finally:
        store.close()
