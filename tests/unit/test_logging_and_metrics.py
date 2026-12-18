"""Unit tests for structured JSON logging, secret redaction, and Prometheus metrics helpers."""

from __future__ import annotations

import json
import logging

import pytest

from backend import metrics
from backend.logging_config import JsonLogFormatter, bind_request_id, bind_session_id


@pytest.mark.unit
def test_json_log_formatter_includes_context_and_redacts_secrets() -> None:
    formatter = JsonLogFormatter()
    with bind_request_id("req-abc-123"), bind_session_id("sess-xyz-999"):
        record = logging.LogRecord(
            name="backend.llm_provider",
            level=logging.WARNING,
            pathname=__file__,
            lineno=1,
            msg="Upstream call failed with Bearer tok_secret_value and key=raw_api_key_999 sk-secretkey12345",
            args=(),
            exc_info=None,
        )
        record.provider = "openai"
        record.api_key = "should-be-stripped"

        rendered = formatter.format(record)

    data = json.loads(rendered)
    assert data["level"] == "WARNING"
    assert data["logger"] == "backend.llm_provider"
    assert data["request_id"] == "req-abc-123"
    assert data["session_id"] == "sess-xyz-999"
    assert data["provider"] == "openai"
    assert "api_key" not in data
    assert "tok_secret_value" not in rendered
    assert "raw_api_key_999" not in rendered
    assert "sk-secretkey12345" not in rendered
    assert "[REDACTED]" in data["message"]


@pytest.mark.unit
def test_metrics_helpers_record_and_render_prometheus_text() -> None:
    metrics.set_active_sessions(3)
    metrics.inc_sse_streams()
    metrics.record_llm_call("openai", "ok", 0.42)
    metrics.record_llm_fallback("openai", "HTTP 503")
    metrics.record_prover_run("sympy", "VERIFIED", 0.15)
    metrics.dec_sse_streams()

    payload, content_type = metrics.render_metrics()
    text = payload.decode("utf-8")
    assert "text/plain" in content_type
    for metric_name in (
        "vpi_active_sessions",
        "vpi_active_sse_streams",
        "vpi_llm_calls_total",
        "vpi_llm_latency_seconds",
        "vpi_llm_fallbacks_total",
        "vpi_prover_runs_total",
        "vpi_prover_duration_seconds",
    ):
        assert metric_name in text
