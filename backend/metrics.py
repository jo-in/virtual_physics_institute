"""Prometheus metrics instrumentation with optional `prometheus_client` backend."""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

from .core.env import get_env

_TEXT_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_DEFAULT_BUCKETS = (0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
_METRICS_NAMESPACE = "vpi"


def configure_metrics_prefix(prefix: str) -> None:
    """Configure the Prometheus metric name prefix (default ``'vpi'``)."""
    global _METRICS_NAMESPACE
    clean = (prefix or "vpi").strip().rstrip("_:")
    _METRICS_NAMESPACE = clean or "vpi"


def get_metrics_prefix() -> str:
    """Return the active Prometheus metric name prefix with trailing underscore."""
    return f"{_METRICS_NAMESPACE}_"


def metrics_enabled() -> bool:
    """Return True unless ASC_ENABLE_METRICS / VPI_ENABLE_METRICS is explicitly disabled."""
    raw = get_env("ENABLE_METRICS", "1").strip().lower()
    return raw not in {"0", "false", "no"}


def _esc_label(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _fmt_labels(names: tuple[str, ...], values: tuple[str, ...], extra: dict[str, str] | None = None) -> str:
    pairs = [f'{n}="{_esc_label(v)}"' for n, v in zip(names, values, strict=True)]
    if extra:
        for k, v in extra.items():
            pairs.append(f'{k}="{_esc_label(v)}"')
    return "{" + ",".join(pairs) + "}" if pairs else ""


class _FallbackRegistry:
    """Thread-safe fallback Prometheus 0.0.4 exposition registry when `prometheus_client` is absent."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._gauges: dict[str, tuple[str, dict[tuple[str, ...], float]]] = {}
        self._gauge_labels: dict[str, tuple[str, ...]] = {}
        self._counters: dict[str, tuple[str, tuple[str, ...], dict[tuple[str, ...], float]]] = {}
        self._histograms: dict[str, tuple[str, tuple[str, ...], dict[tuple[str, ...], list[Any]]]] = {}

    def register_gauge(self, name: str, help_text: str, labelnames: tuple[str, ...] = ()) -> None:
        with self._lock:
            self._gauges[name] = (help_text, {})
            self._gauge_labels[name] = labelnames

    def register_counter(self, name: str, help_text: str, labelnames: tuple[str, ...] = ()) -> None:
        with self._lock:
            self._counters[name] = (help_text, labelnames, defaultdict(float))

    def register_histogram(self, name: str, help_text: str, labelnames: tuple[str, ...] = ()) -> None:
        with self._lock:
            self._histograms[name] = (help_text, labelnames, {})

    def set_gauge(self, name: str, value: float, labels: tuple[str, ...] = ()) -> None:
        with self._lock:
            self._gauges[name][1][labels] = float(value)

    def inc_gauge(self, name: str, delta: float, labels: tuple[str, ...] = ()) -> None:
        with self._lock:
            store = self._gauges[name][1]
            store[labels] = store.get(labels, 0.0) + delta

    def inc_counter(self, name: str, amount: float = 1.0, labels: tuple[str, ...] = ()) -> None:
        with self._lock:
            self._counters[name][2][labels] += amount

    def observe_histogram(self, name: str, value: float, labels: tuple[str, ...] = ()) -> None:
        with self._lock:
            series = self._histograms[name][2]
            entry = series.get(labels)
            if entry is None:
                entry = [[0 for _ in _DEFAULT_BUCKETS], 0, 0.0]
                series[labels] = entry
            counts, total_count, total_sum = entry
            for idx, bound in enumerate(_DEFAULT_BUCKETS):
                if value <= bound:
                    counts[idx] += 1
            entry[1] = total_count + 1
            entry[2] = total_sum + float(value)

    def render(self) -> bytes:
        lines: list[str] = []
        with self._lock:
            for name, (help_text, series) in self._gauges.items():
                lnames = self._gauge_labels[name]
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} gauge")
                if not series and not lnames:
                    lines.append(f"{name} 0.0")
                for lvals, val in series.items():
                    lines.append(f"{name}{_fmt_labels(lnames, lvals)} {val}")

            for name, (help_text, lnames, c_series) in self._counters.items():
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} counter")
                for lvals, val in c_series.items():
                    lines.append(f"{name}{_fmt_labels(lnames, lvals)} {val}")

            for name, (help_text, lnames, h_series) in self._histograms.items():
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} histogram")
                for lvals, entry in h_series.items():
                    counts, total_count, total_sum = entry
                    for idx, bound in enumerate(_DEFAULT_BUCKETS):
                        lines.append(
                            f"{name}_bucket{_fmt_labels(lnames, lvals, {'le': str(bound)})} {counts[idx]}"
                        )
                    lines.append(
                        f"{name}_bucket{_fmt_labels(lnames, lvals, {'le': '+Inf'})} {total_count}"
                    )
                    lines.append(f"{name}_count{_fmt_labels(lnames, lvals)} {total_count}")
                    lines.append(f"{name}_sum{_fmt_labels(lnames, lvals)} {total_sum}")

        return ("\n".join(lines) + "\n").encode("utf-8")


try:
    from prometheus_client import CONTENT_TYPE_LATEST as _PROM_CONTENT_TYPE
    from prometheus_client import (
        CollectorRegistry,
        Counter,
        Gauge,
        Histogram,
        generate_latest,
    )

    _PROM_REGISTRY = CollectorRegistry()
    _G_ACTIVE_SESSIONS = Gauge(
        "vpi_active_sessions",
        "Number of deliberation sessions cached in memory",
        registry=_PROM_REGISTRY,
    )
    _G_ACTIVE_SSE = Gauge(
        "vpi_active_sse_streams",
        "Number of active SSE event streams",
        registry=_PROM_REGISTRY,
    )
    _C_LLM_CALLS = Counter(
        "vpi_llm_calls_total",
        "Total LLM calls dispatched by provider and outcome status",
        ["provider", "status"],
        registry=_PROM_REGISTRY,
    )
    _H_LLM_LATENCY = Histogram(
        "vpi_llm_latency_seconds",
        "End-to-end latency of LLM calls in seconds",
        ["provider"],
        buckets=_DEFAULT_BUCKETS,
        registry=_PROM_REGISTRY,
    )
    _C_LLM_FALLBACKS = Counter(
        "vpi_llm_fallbacks_total",
        "Total LLM fallbacks triggered by provider and reason",
        ["provider", "reason"],
        registry=_PROM_REGISTRY,
    )
    _C_PROVER_RUNS = Counter(
        "vpi_prover_runs_total",
        "Total multi-prover check executions",
        ["prover", "status"],
        registry=_PROM_REGISTRY,
    )
    _H_PROVER_DURATION = Histogram(
        "vpi_prover_duration_seconds",
        "Duration of individual prover executions in seconds",
        ["prover"],
        buckets=_DEFAULT_BUCKETS,
        registry=_PROM_REGISTRY,
    )
    _HAS_PROMETHEUS = True
except ImportError:
    _HAS_PROMETHEUS = False
    _PROM_CONTENT_TYPE = _TEXT_CONTENT_TYPE
    _FB = _FallbackRegistry()
    _FB.register_gauge("vpi_active_sessions", "Number of deliberation sessions cached in memory")
    _FB.register_gauge("vpi_active_sse_streams", "Number of active SSE event streams")
    _FB.register_counter(
        "vpi_llm_calls_total",
        "Total LLM calls dispatched by provider and outcome status",
        ("provider", "status"),
    )
    _FB.register_histogram(
        "vpi_llm_latency_seconds",
        "End-to-end latency of LLM calls in seconds",
        ("provider",),
    )
    _FB.register_counter(
        "vpi_llm_fallbacks_total",
        "Total LLM fallbacks triggered by provider and reason",
        ("provider", "reason"),
    )
    _FB.register_counter(
        "vpi_prover_runs_total",
        "Total multi-prover check executions",
        ("prover", "status"),
    )
    _FB.register_histogram(
        "vpi_prover_duration_seconds",
        "Duration of individual prover executions in seconds",
        ("prover",),
    )


def set_active_sessions(count: int) -> None:
    if _HAS_PROMETHEUS:
        _G_ACTIVE_SESSIONS.set(max(0, count))
    else:
        _FB.set_gauge("vpi_active_sessions", max(0, count))


def inc_sse_streams() -> None:
    if _HAS_PROMETHEUS:
        _G_ACTIVE_SSE.inc()
    else:
        _FB.inc_gauge("vpi_active_sse_streams", 1.0)


def dec_sse_streams() -> None:
    if _HAS_PROMETHEUS:
        _G_ACTIVE_SSE.dec()
    else:
        _FB.inc_gauge("vpi_active_sse_streams", -1.0)


def record_llm_call(provider: str, status: str, duration_seconds: float) -> None:
    dur = max(0.0, float(duration_seconds))
    if _HAS_PROMETHEUS:
        _C_LLM_CALLS.labels(provider=provider, status=status).inc()
        _H_LLM_LATENCY.labels(provider=provider).observe(dur)
    else:
        _FB.inc_counter("vpi_llm_calls_total", 1.0, (provider, status))
        _FB.observe_histogram("vpi_llm_latency_seconds", dur, (provider,))


def _normalize_fallback_reason(reason: str) -> str:
    """Map free-form LLM failure reasons to a bounded low-cardinality Prometheus label enum."""
    low = (reason or "").strip().lower()
    if not low:
        return "other"
    if any(k in low for k in ("401", "403", "unauthorized", "forbidden", "invalid api key", "auth")):
        return "auth_error"
    if "429" in low or "rate" in low or "quota" in low:
        return "rate_limited"
    if "timeout" in low or "timed out" in low:
        return "timeout"
    if any(k in low for k in ("500", "502", "503", "504", "overloaded", "server error")):
        return "server_error"
    if "truncat" in low or "max_tokens" in low or "finish_reason=length" in low:
        return "truncated"
    if "control char" in low or "control-char" in low:
        return "control_char"
    if any(k in low for k in ("json", "parse", "decode", "empty", "null")):
        return "parse_error"
    if "missing" in low and ("key" in low or "base_url" in low):
        return "missing_key"
    if "unsafe" in low or "ssrf" in low or "base_url" in low:
        return "unsafe_endpoint"
    if any(k in low for k in ("connect", "network", "protocol", "readerror", "dns")):
        return "network_error"
    return "other"


def record_llm_fallback(provider: str, reason: str) -> None:
    short_reason = _normalize_fallback_reason(reason)
    if _HAS_PROMETHEUS:
        _C_LLM_FALLBACKS.labels(provider=provider, reason=short_reason).inc()
    else:
        _FB.inc_counter("vpi_llm_fallbacks_total", 1.0, (provider, short_reason))


def record_prover_run(prover: str, status: str, duration_seconds: float) -> None:
    dur = max(0.0, float(duration_seconds))
    if _HAS_PROMETHEUS:
        _C_PROVER_RUNS.labels(prover=prover, status=status).inc()
        _H_PROVER_DURATION.labels(prover=prover).observe(dur)
    else:
        _FB.inc_counter("vpi_prover_runs_total", 1.0, (prover, status))
        _FB.observe_histogram("vpi_prover_duration_seconds", dur, (prover,))


_G_SANDBOX_UP: Any = None
_G_SANDBOX_UP_LOCK = threading.Lock()


def set_sandbox_up(ok: bool) -> None:
    """Set the vpi_sandbox_up gauge (1.0 for healthy, 0.0 for down). Lazily registered on first call."""
    global _G_SANDBOX_UP
    val = 1.0 if ok else 0.0
    with _G_SANDBOX_UP_LOCK:
        if _HAS_PROMETHEUS:
            if _G_SANDBOX_UP is None:
                _G_SANDBOX_UP = Gauge(
                    "vpi_sandbox_up",
                    "Health status of the remote verification sandbox (1=up, 0=down)",
                    registry=_PROM_REGISTRY,
                )
            _G_SANDBOX_UP.set(val)
        else:
            if "vpi_sandbox_up" not in _FB._gauges:
                _FB.register_gauge(
                    "vpi_sandbox_up",
                    "Health status of the remote verification sandbox (1=up, 0=down)",
                )
            _FB.set_gauge("vpi_sandbox_up", val)


def reset_sandbox_metrics_for_test() -> None:
    """Reset vpi_sandbox_up gauge for test isolation."""
    global _G_SANDBOX_UP
    with _G_SANDBOX_UP_LOCK:
        if _HAS_PROMETHEUS and _G_SANDBOX_UP is not None:
            try:
                _PROM_REGISTRY.unregister(_G_SANDBOX_UP)
            except KeyError:
                pass
            _G_SANDBOX_UP = None
        elif not _HAS_PROMETHEUS:
            with _FB._lock:
                _FB._gauges.pop("vpi_sandbox_up", None)
                _FB._gauge_labels.pop("vpi_sandbox_up", None)


def render_metrics() -> tuple[bytes, str]:
    """Serialize all metrics in Prometheus exposition text format under the active namespace prefix."""
    if _HAS_PROMETHEUS:
        raw, content_type = generate_latest(_PROM_REGISTRY), str(_PROM_CONTENT_TYPE)
    else:
        raw, content_type = _FB.render(), _TEXT_CONTENT_TYPE
    if _METRICS_NAMESPACE == "vpi":
        return raw, content_type
    target = f"{_METRICS_NAMESPACE}_"
    lines = raw.decode("utf-8").splitlines()
    rewritten: list[str] = []
    for line in lines:
        if line.startswith("# HELP vpi_"):
            rewritten.append("# HELP " + target + line[len("# HELP vpi_") :])
        elif line.startswith("# TYPE vpi_"):
            rewritten.append("# TYPE " + target + line[len("# TYPE vpi_") :])
        elif line.startswith("vpi_"):
            rewritten.append(target + line[len("vpi_") :])
        else:
            rewritten.append(line)
    return ("\n".join(rewritten) + "\n").encode("utf-8"), content_type
