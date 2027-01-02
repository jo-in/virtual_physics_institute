"""Budget-wrapped heterogeneous multi-model LLM router (Gemini, Claude, OpenAI/o-series, DeepSeek, Ollama, Benchmark)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from itertools import combinations
from typing import Any, Literal

import httpcore
import httpx

from .budget import BudgetGuard, BudgetRecord
from .env import get_env
from .metrics import record_llm_call, record_llm_fallback
from .payloads import is_openai_strict_schema
from .schemas import (
    DEFAULT_ROSTER,
    DecorrelationPresetName,
    DecorrelationSummary,
    LLMConfig,
)
from .security import (
    UnsafeEndpointError,
    assert_endpoint_resolves_safely,
    configured_ollama_base_url,
    server_key_allowed_for,
    validate_llm_base_url,
)

logger = logging.getLogger(__name__)

DEFAULT_LLM_MAX_RETRIES = 2
DEFAULT_LLM_TIMEOUT_SECONDS = 120.0
_MIN_LLM_TIMEOUT_SECONDS = 5.0
_MAX_LLM_TIMEOUT_SECONDS = 600.0
DEFAULT_ANTHROPIC_MAX_TOKENS = 16384
_MIN_ANTHROPIC_MAX_TOKENS = 1024
_MAX_ANTHROPIC_MAX_TOKENS = 64000
_RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
_FATAL_HTTP_STATUS = frozenset({400, 401, 403, 404})
_MAX_RETRY_AFTER_SECONDS = 10.0

_SHARED_HTTP_CLIENT: httpx.AsyncClient | None = None
_SHARED_HTTP_CLIENT_LOOP: asyncio.AbstractEventLoop | None = None
_SHARED_HTTP_CLIENT_CLS: Any = None
_CALL_USAGE_VAR: ContextVar[list[tuple[int, int]] | None] = ContextVar(
    "vpi_llm_call_usage", default=None
)


@dataclass(frozen=True)
class _CallOptions:
    json_schema: dict[str, Any] | None = None
    schema_name: str = "vpi_response"
    max_tokens_override: int | None = None
    timeout_override: float | None = None
    use_delimited: bool = False


_CALL_OPTIONS_VAR: ContextVar[_CallOptions | None] = ContextVar(
    "vpi_llm_call_options", default=None
)


class LLMResponseTruncatedError(ValueError):
    """Raised when a provider stops early due to max_tokens / length limit."""


class LLMOutputParseError(ValueError):
    """Raised when a live LLM response cannot be parsed into a valid JSON object."""


class LLMControlCharError(LLMOutputParseError):
    """Raised when parsed JSON strings contain unescaped control characters (e.g. raw LaTeX)."""


class LiveLLMCallError(RuntimeError):
    """Raised by `call_agent_json` when a live provider fails and canned fallback is disallowed."""

    def __init__(self, reason: str, *, is_fatal: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.is_fatal = is_fatal


def _get_call_options() -> _CallOptions:
    return _CALL_OPTIONS_VAR.get() or _CallOptions()


def get_anthropic_max_tokens() -> int:
    """Return configured default max_tokens for Anthropic calls (ASC_ANTHROPIC_MAX_TOKENS / VPI_ANTHROPIC_MAX_TOKENS, default 16384)."""
    raw = get_env("ANTHROPIC_MAX_TOKENS", "")
    if not raw.strip():
        return DEFAULT_ANTHROPIC_MAX_TOKENS
    try:
        val = int(raw.strip())
    except ValueError:
        return DEFAULT_ANTHROPIC_MAX_TOKENS
    return max(_MIN_ANTHROPIC_MAX_TOKENS, min(_MAX_ANTHROPIC_MAX_TOKENS, val))


@dataclass(frozen=True)
class _AnthropicModelProfile:
    supports_sampling: bool
    thinking_mode: Literal["adaptive", "budget", "none"]
    supports_output_config_format: bool
    default_max_tokens: int


_ANTHROPIC_ADAPTIVE_RE = re.compile(
    r"claude-(?:sonnet|opus|haiku|fable|mythos)-(?:[5-9]\d*|4-(?:[7-9]|[1-9]\d))(?:\b|[-._]|$)"
)
_ANTHROPIC_LEGACY_THINKING_RE = re.compile(
    r"claude-(?:3-7-sonnet|(?:sonnet|opus|haiku)-4)(?:\b|[-._]|$)"
)


def _anthropic_model_profile(model: str) -> _AnthropicModelProfile:
    """Classify Anthropic model capabilities for sampling, thinking, and structured outputs."""
    m = (model or "").strip().lower()
    default_max = get_anthropic_max_tokens()
    if _ANTHROPIC_ADAPTIVE_RE.search(m):
        return _AnthropicModelProfile(
            supports_sampling=False,
            thinking_mode="adaptive",
            supports_output_config_format=True,
            default_max_tokens=default_max,
        )
    if _ANTHROPIC_LEGACY_THINKING_RE.search(m):
        return _AnthropicModelProfile(
            supports_sampling=True,
            thinking_mode="budget",
            supports_output_config_format=True,
            default_max_tokens=default_max,
        )
    return _AnthropicModelProfile(
        supports_sampling=True,
        thinking_mode="none",
        supports_output_config_format=False,
        default_max_tokens=min(8192, default_max),
    )


def _max_output_tokens_ceiling(provider: str, model: str) -> int:
    """Return a safe upper bound on output tokens for truncation retries per provider/model."""
    m = (model or "").strip().lower()
    downstream = m.split("/")[-1]
    if provider == "anthropic":
        return 8192 if _anthropic_model_profile(m).thinking_mode == "none" else 32768
    if provider == "openai":
        if _is_openai_o_series(m) or m.startswith(("gpt-5", "gpt-4.1")):
            return 32768
        if "gpt-4o" in m:
            return 16384
        if m.startswith(("gpt-4-turbo", "gpt-3.5")):
            return 4096
        return 16384
    if provider == "deepseek":
        return 32768 if "reasoner" in m else 8192
    if provider == "gemini":
        return 32768 if ("2.5" in m or "3" in m) else 8192
    if provider == "ollama":
        return 16384
    if provider == "openai_compatible":
        if "gpt-4o" in downstream:
            return 16384
        if "deepseek-chat" in downstream or "claude-3-5" in downstream:
            return 8192
        return 16384
    return 16384


def _record_call_usage(usage: tuple[int, int]) -> None:
    """Record token usage for the active call_agent_json_ex invocation."""
    box = _CALL_USAGE_VAR.get()
    if box is not None:
        box[0] = usage


_PINNED_DIAL_TARGET: ContextVar[tuple[str, str] | None] = ContextVar(
    "_vpi_pinned_dial_target", default=None
)


class _PinnedIPNetworkBackend(httpcore.AsyncNetworkBackend):
    """Wrap an httpcore AsyncNetworkBackend to dial a pre-validated IP while keeping original Host/SNI."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        pinned = _PINNED_DIAL_TARGET.get()
        dial_host = host
        if pinned is not None:
            expected_host, pinned_ip = pinned
            if host.lower().rstrip(".") == expected_host:
                dial_host = pinned_ip
        return await self._inner.connect_tcp(
            host=dial_host,
            port=port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        return await self._inner.connect_unix_socket(
            path=path, timeout=timeout, socket_options=socket_options
        )

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _PinnedIPAsyncTransport(httpx.AsyncHTTPTransport):
    """AsyncHTTPTransport that pins TCP dialing to a pre-validated IP while preserving Host, SNI, and pool isolation."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        inner_backend = getattr(self._pool, "_network_backend", None)
        if isinstance(inner_backend, httpcore.AsyncNetworkBackend) and not isinstance(
            inner_backend, _PinnedIPNetworkBackend
        ):
            self._pool._network_backend = _PinnedIPNetworkBackend(inner_backend)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        pinned_ip = request.extensions.get("vpi_pinned_ip")
        token: Any = None
        if isinstance(pinned_ip, str) and pinned_ip:
            orig_host = request.url.host
            if orig_host:
                request.extensions.setdefault("sni_hostname", orig_host)
                token = _PINNED_DIAL_TARGET.set((orig_host.lower().rstrip("."), pinned_ip))
        try:
            return await super().handle_async_request(request)
        finally:
            if token is not None:
                _PINNED_DIAL_TARGET.reset(token)


def get_shared_http_client() -> httpx.AsyncClient:
    """Return a loop-local pooled httpx.AsyncClient reused across LLM and arXiv requests."""
    global _SHARED_HTTP_CLIENT, _SHARED_HTTP_CLIENT_LOOP, _SHARED_HTTP_CLIENT_CLS
    loop = asyncio.get_running_loop()
    if (
        _SHARED_HTTP_CLIENT is None
        or getattr(_SHARED_HTTP_CLIENT, "is_closed", False)
        or _SHARED_HTTP_CLIENT_LOOP is not loop
        or _SHARED_HTTP_CLIENT_CLS is not httpx.AsyncClient
    ):
        limits = httpx.Limits(max_connections=50, max_keepalive_connections=20)
        _SHARED_HTTP_CLIENT = httpx.AsyncClient(
            transport=_PinnedIPAsyncTransport(limits=limits),
            limits=limits,
            timeout=httpx.Timeout(get_llm_timeout_seconds(), connect=10.0),
            follow_redirects=False,
        )
        _SHARED_HTTP_CLIENT_LOOP = loop
        _SHARED_HTTP_CLIENT_CLS = httpx.AsyncClient
    return _SHARED_HTTP_CLIENT


def _post_kwargs(
    client: Any,
    *,
    timeout: float,
    pinned_ips: list[str],
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any],
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "json": json_body,
        "timeout": timeout,
        "follow_redirects": False,
    }
    if headers is not None:
        kwargs["headers"] = headers
    if pinned_ips and isinstance(client, httpx.AsyncClient):
        kwargs["extensions"] = {"vpi_pinned_ip": pinned_ips[0]}
    return kwargs


async def close_shared_http_client() -> None:
    """Close and reset the shared httpx.AsyncClient (invoked on FastAPI shutdown)."""
    global _SHARED_HTTP_CLIENT, _SHARED_HTTP_CLIENT_LOOP, _SHARED_HTTP_CLIENT_CLS
    client = _SHARED_HTTP_CLIENT
    _SHARED_HTTP_CLIENT = None
    _SHARED_HTTP_CLIENT_LOOP = None
    _SHARED_HTTP_CLIENT_CLS = None
    if client is not None and not getattr(client, "is_closed", False):
        try:
            await client.aclose()
        except RuntimeError:
            pass


def get_llm_max_retries() -> int:
    """Return configured transient LLM retry count (ASC_LLM_MAX_RETRIES / VPI_LLM_MAX_RETRIES, default 2)."""
    raw = get_env("LLM_MAX_RETRIES", "")
    if not raw.strip():
        return DEFAULT_LLM_MAX_RETRIES
    try:
        return max(0, int(raw.strip()))
    except ValueError:
        return DEFAULT_LLM_MAX_RETRIES


def get_llm_timeout_seconds() -> float:
    """Return configured per-request LLM HTTP timeout in seconds (ASC_LLM_TIMEOUT_SECONDS / VPI_LLM_TIMEOUT_SECONDS, default 120.0, clamped 5..600)."""
    raw = get_env("LLM_TIMEOUT_SECONDS", "")
    if not raw.strip():
        return DEFAULT_LLM_TIMEOUT_SECONDS
    try:
        val = float(raw.strip())
    except ValueError:
        return DEFAULT_LLM_TIMEOUT_SECONDS
    return max(_MIN_LLM_TIMEOUT_SECONDS, min(_MAX_LLM_TIMEOUT_SECONDS, val))


def _is_retryable_exception(exc: BaseException) -> bool:
    if isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.RemoteProtocolError,
            httpx.ReadError,
        ),
    ):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _RETRYABLE_STATUS
    return False


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        return min(_MAX_RETRY_AFTER_SECONDS, max(0.0, float(raw)))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = (dt - datetime.now(UTC)).total_seconds()
        return min(_MAX_RETRY_AFTER_SECONDS, max(0.0, delta))
    except (TypeError, ValueError):
        return None


def _compute_retry_delay(attempt: int, exc: BaseException) -> float:
    if isinstance(exc, httpx.HTTPStatusError):
        retry_after = _parse_retry_after(exc.response.headers.get("Retry-After"))
        if retry_after is not None:
            return retry_after
    # Non-cryptographic retry backoff jitter.
    jitter = random.uniform(0.0, 0.25)  # nosec B311
    return min(_MAX_RETRY_AFTER_SECONDS, (0.5 * (2**attempt)) + jitter)

PROPOSING_ROLES = {"theorist", "computational", "phenomenologist", "scholar_1"}

DECORRELATION_PRESET_SPECS: dict[str, dict[str, Any]] = {
    "uniform": {
        "label": "Uniform Single-Backend (Baseline)",
        "description": "All 6 agents share the global session LLM backend.",
        "assignments": {},
    },
    "frontier_decorrelated": {
        "label": "Frontier Multi-Lab Decorrelated (Gemini + Claude + o3 + DeepSeek)",
        "description": "Assigns distinct frontier reasoning families across proposers and isolates the Chief Referee on Anthropic Claude.",
        "assignments": {
            "theorist": LLMConfig(
                provider="gemini", model="gemini-3.8-flash", reasoning_effort="high"
            ),
            "computational": LLMConfig(
                provider="deepseek", model="deepseek-reasoner", reasoning_effort="high"
            ),
            "phenomenologist": LLMConfig(provider="openai", model="gpt-4o"),
            "referee": LLMConfig(
                provider="anthropic",
                model="claude-sonnet-5-6",
                reasoning_effort="high",
            ),
            "scholar_1": LLMConfig(
                provider="openai", model="o3-mini", reasoning_effort="high"
            ),
            "scholar_2": LLMConfig(provider="gemini", model="gemini-3.8-flash"),
        },
    },
    "reasoning_tiered": {
        "label": "Role-Tiered Reasoning (High-Effort Math/Referee + Fast Summarizers)",
        "description": "Concentrates frontier high-effort reasoning models on derivation, compute, and adversarial verification while assigning fast/low-cost models to summarization and utility roles.",
        "assignments": {
            "theorist": LLMConfig(
                provider="gemini", model="gemini-3.8-flash", reasoning_effort="high"
            ),
            "computational": LLMConfig(
                provider="deepseek", model="deepseek-reasoner", reasoning_effort="high"
            ),
            "referee": LLMConfig(
                provider="anthropic",
                model="claude-sonnet-5-6",
                reasoning_effort="high",
            ),
            "scholar_1": LLMConfig(
                provider="openai", model="o3-mini", reasoning_effort="high"
            ),
            "phenomenologist": LLMConfig(provider="openai", model="gpt-4o-mini"),
            "scholar_2": LLMConfig(provider="gemini", model="gemini-3.8-flash"),
        },
    },
    "local_ollama_ensemble": {
        "label": "Local Multi-Family Ollama Ensemble (Qwen + DeepSeek-R1 + Llama + Mistral)",
        "description": "Zero-cloud-key ensemble assigning distinct open-weights architectures across roles via local Ollama.",
        "assignments": {
            "theorist": LLMConfig(provider="ollama", model="qwen2.5:14b"),
            "computational": LLMConfig(provider="ollama", model="deepseek-r1:14b"),
            "phenomenologist": LLMConfig(provider="ollama", model="llama3.1:8b"),
            "referee": LLMConfig(provider="ollama", model="mistral:7b"),
            "scholar_1": LLMConfig(provider="ollama", model="deepseek-r1:8b"),
            "scholar_2": LLMConfig(provider="ollama", model="qwen2.5-coder:14b"),
        },
    },
    "custom_per_agent": {
        "label": "Custom Per-Agent Model Matrix",
        "description": "Explicit per-researcher provider and model overrides.",
        "assignments": {},
    },
}


def resolve_agent_llm_configs(
    default_config: LLMConfig,
    decorrelation_preset: DecorrelationPresetName = "uniform",
    agent_overrides: dict[str, LLMConfig] | None = None,
    agent_ids: list[str] | None = None,
    agent_roles: dict[str, str] | None = None,
) -> dict[str, LLMConfig]:
    """Resolve effective LLMConfig per agent.

    Precedence: explicit override > preset assignment > preset pool (for researchers
    the preset does not name, e.g. newly added ones) > session default.
    """
    ids = agent_ids or [a.agent_id for a in DEFAULT_ROSTER] or list((agent_overrides or {}).keys())
    roles = agent_roles or {}
    preset_map: dict[str, LLMConfig] = DECORRELATION_PRESET_SPECS.get(
        decorrelation_preset, {}
    ).get("assignments", {})
    overrides = agent_overrides or {}

    # Researchers not named by the preset cycle through its non-referee configs
    # (referee-role researchers reuse the referee config) so they get a vendor/model.
    pool = [cfg for aid, cfg in preset_map.items() if aid != "referee"]
    referee_cfg = preset_map.get("referee")
    pool_index = 0

    resolved: dict[str, LLMConfig] = {}
    for aid in ids:
        if aid in overrides:
            base = overrides[aid].model_copy(deep=True)
        elif aid in preset_map:
            base = preset_map[aid].model_copy(deep=True)
        elif roles.get(aid) == "referee" and referee_cfg is not None:
            base = referee_cfg.model_copy(deep=True)
        elif pool:
            base = pool[pool_index % len(pool)].model_copy(deep=True)
            pool_index += 1
        else:
            base = default_config.model_copy(deep=True)

        # Inherit shared credentials/base_url if matching the session default provider
        if base.provider == default_config.provider:
            if not base.api_key and default_config.api_key:
                base.api_key = default_config.api_key
            if not base.base_url and default_config.base_url:
                base.base_url = default_config.base_url
        resolved[aid] = base
    return resolved


def compute_decorrelation_summary(
    preset: str,
    resolved_configs: dict[str, LLMConfig],
    agent_roles: dict[str, str] | None = None,
) -> DecorrelationSummary:
    """Compute family diversity index and Adversarial Referee blind-spot independence."""
    families = {aid: cfg.model_family() for aid, cfg in resolved_configs.items()}
    models = {
        aid: f"{cfg.provider}:{cfg.effective_model()}"
        for aid, cfg in resolved_configs.items()
    }

    pairs = list(combinations(list(families.keys()), 2))
    diff_pairs = sum(1 for a, b in pairs if families[a] != families[b])
    diversity_idx = round(diff_pairs / len(pairs), 2) if pairs else 0.0

    if agent_roles is None:
        referee_ids = ["referee"]
        proposer_ids = set(PROPOSING_ROLES)
    else:
        referee_ids = [aid for aid, r in agent_roles.items() if r == "referee"]
        proposer_ids = {
            aid for aid, r in agent_roles.items() if r not in {"referee", "repair_scholar"}
        }
    ref_family = next(
        (families[aid] for aid in referee_ids if aid in families), "benchmark-sim"
    )
    proposer_families = {
        fam for aid, fam in families.items() if aid in proposer_ids
    }
    referee_independent = (
        ref_family != "benchmark-sim" and ref_family not in proposer_families
    ) or (
        ref_family.startswith("benchmark:")
        and ref_family not in proposer_families
    )

    return DecorrelationSummary(
        preset=preset,
        unique_families_count=len(set(families.values())),
        unique_models_count=len(set(models.values())),
        pairwise_diversity_index=diversity_idx,
        referee_decorrelated=referee_independent,
        agent_assignments={
            aid: cfg.redacted_summary() for aid, cfg in resolved_configs.items()
        },
    )


_HARD_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)")
_LATEX_TAB_RE = re.compile(r"\t(?=[A-Za-z])")
_LATEX_NEWLINE_TAIL_RE = re.compile(
    r"(?<!\\)\n(?:"
    r"abla\b|eq\b|oindent\b|ewline\b|approx\b|sim\b|ot\b|"
    r"i\b|leq\b|geq\b|mid\b|eg\b|exists\b|atural\b|parallel\b|subseteq\b|"
    r"u(?=[_^{\\\s)\],;.]|$))"
)
_SINGLE_LINE_LATEX_NL_RE = re.compile(r"(?<!\\)\n(?=[a-zA-Z])")
_MATH_SPAN_RE = re.compile(r"\$\$[\s\S]*?\$\$|\$(?!\$)(?:[^$\n]|\n(?!\n))+?\$")
_FENCE_OPEN_RE = re.compile(r"^```(?:json)?[ \t]*\r?\n", re.IGNORECASE)
_DELIMITED_BLOCK_RE = re.compile(
    r"<<<BLOCK:([A-Za-z0-9_]+)>>>[ \t]*\r?\n?(.*?)\r?\n?[ \t]*<<<END_BLOCK:\1>>>",
    re.DOTALL,
)
_UNCLOSED_BLOCK_MARKER_RE = re.compile(r"<<<(?:END_)?BLOCK:")
_JSON_OBJ_START_RE = re.compile(r'\{\s*"')
_STEP_LATEX_BLOCK_RE = re.compile(r"^step_(\d+)_latex$", re.IGNORECASE)

# Default delimited block field sets for structured LLM outputs (overridable via DomainPlugin.block_fields()).
PROPOSAL_BLOCK_FIELDS: tuple[str, ...] = (
    "core_ansatz_latex",
    "sympy_code",
    "cadabra_code",
    "lean4_code",
)
REPAIR_BLOCK_FIELDS: tuple[str, ...] = (
    "new_ansatz_latex",
    "patched_sympy_code",
    "patched_cadabra_code",
    "patched_lean4_code",
)
CRITIQUE_BLOCK_FIELDS: tuple[str, ...] = ("suggested_fix_latex",)
BRIDGE_BLOCK_FIELDS: tuple[str, ...] = ("suggested_ansatz_latex",)
LEMMA_PROOF_BLOCK_FIELDS: tuple[str, ...] = ("latex", "sympy_code")
STE100_BLOCK_FIELDS: tuple[str, ...] = ("ste100_markdown",)
TECHNICAL_PAPER_BLOCK_FIELDS: tuple[str, ...] = ("technical_paper_markdown",)


def format_delimited_block_instructions(
    block_fields: Sequence[str],
    *,
    include_step_latex: bool = False,
) -> str:
    """Build system-prompt formatting rules for hybrid JSON metadata + raw delimited LaTeX/code blocks."""
    field_list = ", ".join(block_fields)
    step_note = (
        " For derivation step equations, put each step's raw LaTeX in a separate block named "
        "`<<<BLOCK:step_1_latex>>>`, `<<<BLOCK:step_2_latex>>>`, etc. (leaving `latex` empty inside JSON `steps`)."
        if include_step_latex
        else ""
    )
    return (
        "Output a compact JSON metadata object for non-LaTeX/non-code fields, followed by raw delimited blocks "
        f"outside the JSON for these fields: {field_list}.{step_note}\n"
        "Use exact markers:\n"
        "<<<BLOCK:field_name>>>\n"
        "<raw LaTeX, Markdown, or code with normal single backslashes — do NOT JSON-escape>\n"
        "<<<END_BLOCK:field_name>>>\n"
        "Omit or leave empty those block fields inside the JSON object so LaTeX and code never need JSON escaping."
    )


def parse_delimited_response(
    raw_text: str,
    block_fields: Sequence[str],
) -> tuple[dict[str, Any], set[str]]:
    """Parse a hybrid JSON + `<<<BLOCK:name>>>...<<<END_BLOCK:name>>>` LLM response.

    Falls back seamlessly to plain JSON when no delimited blocks are present. Control-character
    validation runs on the JSON metadata only so raw LaTeX/code blocks with single backslashes
    (`\\alpha`, `\\nabla`, `\\ni`, `\\nleq`, `\\nmid`, `\\nu\\alpha`, `\\frac`, etc.) pass cleanly
    without JSON escaping or retries.
    """
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw_text, flags=re.IGNORECASE).strip()
    if not cleaned:
        raise LLMOutputParseError("empty response")

    allowed = set(block_fields) | {"code"}
    extracted: dict[str, str] = {}
    step_latex: dict[int, str] = {}

    def _collect(match: re.Match[str]) -> str:
        raw_name = match.group(1).strip()
        body = match.group(2)
        if _UNCLOSED_BLOCK_MARKER_RE.search(body):
            raise LLMOutputParseError("nested or unclosed delimited block marker inside block body")
        step_m = _STEP_LATEX_BLOCK_RE.match(raw_name)
        if step_m:
            step_latex[int(step_m.group(1))] = body
        elif raw_name in allowed:
            extracted[raw_name] = body
        return ""

    remaining = _DELIMITED_BLOCK_RE.sub(_collect, cleaned).strip()
    if _UNCLOSED_BLOCK_MARKER_RE.search(remaining):
        raise LLMOutputParseError("unclosed or mismatched delimited block marker in response")
    has_blocks = bool(extracted or step_latex)

    if remaining and "{" in remaining:
        parsed = _extract_json_object(remaining)
        validate_no_control_chars(parsed)
    elif has_blocks:
        parsed = {}
    else:
        parsed = _extract_json_object(cleaned)
        validate_no_control_chars(parsed)

    for key, content in extracted.items():
        parsed[key] = content

    if step_latex:
        raw_steps = parsed.get("steps")
        steps_list: list[dict[str, Any]] = (
            [dict(s) for s in raw_steps if isinstance(s, dict)]
            if isinstance(raw_steps, list)
            else []
        )
        by_num: dict[int, dict[str, Any]] = {}
        for idx, st in enumerate(steps_list):
            raw_num = st.get("step_number", idx + 1)
            try:
                num = int(raw_num)
            except (TypeError, ValueError):
                num = idx + 1
            st["step_number"] = num
            by_num[num] = st
        for num in sorted(step_latex):
            if num in by_num:
                by_num[num]["latex"] = step_latex[num]
            else:
                steps_list.append(
                    {"step_number": num, "statement": f"Step {num}", "latex": step_latex[num]}
                )
        parsed["steps"] = steps_list

    if not parsed:
        raise LLMOutputParseError("response did not contain a valid JSON object or delimited blocks")

    extracted_names = set(extracted.keys()) | {f"step_{n}_latex" for n in step_latex}
    return parsed, extracted_names


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly parse a JSON object from an LLM response (stripping <think> tags and outer fences)."""
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw_text, flags=re.IGNORECASE).strip()
    if not cleaned:
        raise LLMOutputParseError("empty response")

    candidates: list[str] = [cleaned]
    if _FENCE_OPEN_RE.match(cleaned):
        body = _FENCE_OPEN_RE.sub("", cleaned, count=1)
        last_fence = body.rfind("```")
        if last_fence != -1:
            candidates.append(body[:last_fence].strip())

    last_err: Exception | None = None
    for cand in candidates:
        try:
            parsed = json.loads(cand)
        except json.JSONDecodeError as exc:
            last_err = exc
            continue
        if isinstance(parsed, dict) and parsed:
            return parsed
        raise LLMOutputParseError("response was not a non-empty JSON object")

    decoder = json.JSONDecoder()
    search_text = candidates[-1]
    starts_with_brace = search_text.lstrip().startswith("{")
    pos = 0
    while True:
        idx = search_text.find("{", pos)
        if idx == -1:
            break
        if idx > 0 and (starts_with_brace or _JSON_OBJ_START_RE.search(search_text[:idx])):
            break
        try:
            parsed, _ = decoder.raw_decode(search_text, idx)
        except json.JSONDecodeError as exc:
            last_err = exc
            pos = idx + 1
            continue
        if isinstance(parsed, dict) and parsed:
            return parsed
        pos = idx + 1

    if last_err is not None:
        raise last_err
    raise LLMOutputParseError("response did not contain a valid JSON object")


def _check_latex_control_corruption(text: str, *, single_line: bool = False) -> str | None:
    if _LATEX_TAB_RE.search(text):
        return "unescaped tab before letter (likely \\tau, \\theta, \\text, \\times, or \\to)"
    if _LATEX_NEWLINE_TAIL_RE.search(text):
        return (
            "unescaped newline before LaTeX command tail "
            "(likely \\nabla, \\neq, \\ni, \\nleq, \\nmid, \\nu, or \\not)"
        )
    if single_line and "\\begin{" not in text and _SINGLE_LINE_LATEX_NL_RE.search(text):
        return "unescaped newline inside single-line LaTeX expression"
    return None


def validate_no_control_chars(data: Any) -> None:
    """Reject ASCII control characters (and corrupted LaTeX escapes) in parsed LLM JSON."""
    violations: list[str] = []

    def _walk(val: Any, path: str, key_lower: str) -> None:
        if isinstance(val, dict):
            for k, v in val.items():
                k_str = str(k)
                child_path = f"{path}.{k_str}" if path else k_str
                _walk(v, child_path, k_str.lower())
        elif isinstance(val, list):
            for idx, item in enumerate(val):
                _walk(item, f"{path}[{idx}]", key_lower)
        elif isinstance(val, str):
            if _HARD_CONTROL_RE.search(val):
                violations.append(
                    f"{path or 'root'}: ASCII control character (likely unescaped \\frac, \\beta, or \\rho)"
                )
                return
            if "latex" in key_lower:
                issue = _check_latex_control_corruption(val, single_line=True)
                if issue:
                    violations.append(f"{path or 'root'}: {issue}")
            elif "markdown" in key_lower:
                for m in _MATH_SPAN_RE.finditer(val):
                    issue = _check_latex_control_corruption(m.group(0))
                    if issue:
                        violations.append(f"{path or 'root'} (math span): {issue}")
                        break

    _walk(data, "", "")
    if violations:
        summary = "; ".join(violations[:3])
        raise LLMControlCharError(f"Unescaped control character(s) in response ({summary})")


def _is_openai_o_series(model: str) -> bool:
    return bool(re.match(r"^o[134](?:[-_]|$)", model.strip().lower()))


@dataclass(frozen=True)
class LLMCallResult:
    """Outcome of one budgeted call; `fallback_reason` is set when a LIVE provider call failed
    (it is None for benchmark runs and successful live calls)."""

    data: dict[str, Any]
    record: BudgetRecord
    fallback_reason: str | None = None
    is_fatal: bool = False


def _parse_int_nonneg(val: Any) -> int:
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def extract_token_usage(provider: str, payload: dict[str, Any]) -> tuple[int, int]:
    """Extract `(prompt_tokens, completion_tokens)` from provider response JSON."""
    if not isinstance(payload, dict):
        return (0, 0)
    if provider == "gemini":
        meta = payload.get("usageMetadata")
        if isinstance(meta, dict):
            return (
                _parse_int_nonneg(meta.get("promptTokenCount")),
                _parse_int_nonneg(meta.get("candidatesTokenCount")),
            )
        return (0, 0)
    if provider == "anthropic":
        usage = payload.get("usage")
        if isinstance(usage, dict):
            return (
                _parse_int_nonneg(usage.get("input_tokens")),
                _parse_int_nonneg(usage.get("output_tokens")),
            )
        return (0, 0)
    if provider in {"openai", "deepseek", "openai_compatible"}:
        usage = payload.get("usage")
        if isinstance(usage, dict):
            return (
                _parse_int_nonneg(usage.get("prompt_tokens")),
                _parse_int_nonneg(usage.get("completion_tokens")),
            )
        return (0, 0)
    if provider == "ollama":
        return (
            _parse_int_nonneg(payload.get("prompt_eval_count")),
            _parse_int_nonneg(payload.get("eval_count")),
        )
    return (0, 0)


def _resolve_api_key(cfg: LLMConfig, env_var: str) -> str:
    """Return the key to send: the client's own, else the server's, but never the server's to a custom host."""
    if cfg.api_key:
        return cfg.api_key
    if not os.environ.get(env_var):
        raise RuntimeError(f"Missing {env_var}")
    if not server_key_allowed_for(cfg.base_url):
        raise RuntimeError(f"Missing client api_key (the server {env_var} is never sent to a custom base_url)")
    return os.environ[env_var]


_SECRET_TOKEN_RE = re.compile(
    r"(?:https?://\S+|Bearer\s+\S+|sk-[A-Za-z0-9_-]{6,}|AIza[A-Za-z0-9_-]{10,})",
    re.IGNORECASE,
)


def _sanitize_error_snippet(raw: str) -> str:
    cleaned = _SECRET_TOKEN_RE.sub("[redacted]", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:140]


def _extract_http_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(payload, dict):
        return ""
    err = payload.get("error")
    if isinstance(err, dict):
        etype = str(err.get("type") or err.get("status") or "").strip()
        emsg = str(err.get("message") or "").strip()
        combined = f"{etype}: {emsg}" if (etype and emsg) else (emsg or etype)
        return _sanitize_error_snippet(combined)
    if isinstance(err, str) and err.strip():
        return _sanitize_error_snippet(err)
    detail = payload.get("detail")
    if isinstance(detail, str) and detail.strip():
        return _sanitize_error_snippet(detail)
    return ""


def _is_fatal_provider_error(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _FATAL_HTTP_STATUS
    if isinstance(exc, UnsafeEndpointError):
        return True
    if isinstance(exc, RuntimeError) and str(exc).startswith("Missing "):
        return True
    return False


def _describe_failure(exc: BaseException) -> str:
    """Short, secret-free description of a provider failure (never includes URLs or keys)."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        detail = _extract_http_error_detail(exc.response)
        return f"HTTP {code} ({detail})" if detail else f"HTTP {code}"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.HTTPError):
        return f"network error ({type(exc).__name__})"
    if isinstance(exc, LLMResponseTruncatedError):
        return "response truncated (max_tokens reached)"
    if isinstance(exc, LLMControlCharError):
        return str(exc)
    if isinstance(exc, (json.JSONDecodeError, LLMOutputParseError)):
        return "response was not valid JSON"
    if isinstance(exc, RuntimeError) and str(exc).startswith("Missing "):
        return str(exc)
    return type(exc).__name__


class BudgetedLLMClient:
    """Routes per-agent LLM calls to heterogeneous reasoning backends behind a unified BudgetGuard."""

    def __init__(
        self,
        config: LLMConfig,
        budget_guard: BudgetGuard,
        decorrelation_preset: DecorrelationPresetName = "uniform",
        agent_overrides: dict[str, LLMConfig] | None = None,
        agent_ids: list[str] | None = None,
        http_client: httpx.AsyncClient | None = None,
        agent_roles: dict[str, str] | None = None,
    ) -> None:
        self.default_config = config
        self.budget = budget_guard
        self.decorrelation_preset = decorrelation_preset
        self._http_client = http_client
        effective_agent_ids = agent_ids or list(budget_guard._agent_max_calls.keys())
        self.agent_configs = resolve_agent_llm_configs(
            default_config=config,
            decorrelation_preset=decorrelation_preset,
            agent_overrides=agent_overrides,
            agent_ids=effective_agent_ids,
            agent_roles=agent_roles,
        )
        self.decorrelation_summary = compute_decorrelation_summary(
            preset=decorrelation_preset,
            resolved_configs=self.agent_configs,
            agent_roles=agent_roles,
        )
        # Invoked (synchronously) whenever a live call fails or succeeds.
        self.on_fallback: Callable[[dict[str, Any]], None] | None = None
        self.on_success: Callable[[dict[str, Any]], None] | None = None
        self.on_usage_updated: Callable[[BudgetRecord], None] | None = None

    def _client(self) -> httpx.AsyncClient:
        return self._http_client if self._http_client is not None else get_shared_http_client()

    def config_for_agent(self, agent_id: str) -> LLMConfig:
        return self.agent_configs.get(agent_id, self.default_config)

    def is_live_for_agent(self, agent_id: str) -> bool:
        return self.config_for_agent(agent_id).provider in {
            "gemini",
            "anthropic",
            "openai",
            "deepseek",
            "ollama",
            "openai_compatible",
        }

    @property
    def is_live_provider(self) -> bool:
        return any(self.is_live_for_agent(aid) for aid in self.agent_configs)

    async def call_agent_json(
        self,
        agent_id: str,
        agent_Role_prompt: str,
        phase: str,
        generation: int,
        purpose: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
        allow_reserve: bool = False,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "vpi_response",
    ) -> tuple[dict[str, Any], BudgetRecord]:
        """Consume 1 call from `agent_id`'s equal quota FIRST, then route to that agent's assigned model.

        For live providers, raises `LiveLLMCallError` on failure instead of returning canned fallback data.
        """
        result = await self.call_agent_json_ex(
            agent_id=agent_id,
            agent_Role_prompt=agent_Role_prompt,
            phase=phase,
            generation=generation,
            purpose=purpose,
            user_prompt=user_prompt,
            fallback_payload=fallback_payload,
            allow_reserve=allow_reserve,
            json_schema=json_schema,
            schema_name=schema_name,
        )
        if result.fallback_reason is not None:
            raise LiveLLMCallError(result.fallback_reason, is_fatal=result.is_fatal)
        return result.data, result.record

    async def call_agent_json_ex(
        self,
        agent_id: str,
        agent_Role_prompt: str,
        phase: str,
        generation: int,
        purpose: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
        allow_reserve: bool = False,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "vpi_response",
        block_fields: Sequence[str] | None = None,
        include_step_latex_blocks: bool = False,
    ) -> LLMCallResult:
        """Consume 1 call and route to `agent_id`'s model.

        For `benchmark` agents, returns `fallback_payload`. For live providers, NEVER returns
        `fallback_payload` on failure; instead returns `LLMCallResult({}, record, fallback_reason=...)`.
        Retries once automatically on JSON parse, control-character, or max_tokens truncation errors.
        """
        cfg = self.config_for_agent(agent_id)
        eff_model = cfg.effective_model()

        # CRITICAL INVARIANT: Budget consumption happens unconditionally before provider execution.
        record = self.budget.consume(
            agent_id=agent_id,
            phase=phase,
            generation=generation,
            purpose=purpose,
            allow_reserve=allow_reserve,
            provider=cfg.provider,
            model=eff_model,
        )

        t0 = time.perf_counter()
        if cfg.provider == "benchmark":
            record_llm_call(cfg.provider, "ok", time.perf_counter() - t0)
            return LLMCallResult(fallback_payload, record)

        budget_banner = self.budget.prompt_header(agent_id, generation)
        use_delimited = bool(block_fields)
        if use_delimited and block_fields is not None:
            format_rules = format_delimited_block_instructions(
                block_fields, include_step_latex=include_step_latex_blocks
            )
        else:
            format_rules = (
                "Respond STRICTLY with a single valid JSON object matching the requested keys.\n"
                "Always double-escape backslashes inside JSON strings (e.g. \\\\alpha, \\\\frac, \\\\beta, \\\\tau) "
                "and never emit raw control characters."
            )
        system_prompt = (
            f"{agent_Role_prompt}\n"
            f"{budget_banner}\n"
            f"[ASSIGNED MODEL BACKEND: {cfg.provider}:{eff_model} ({cfg.model_family()})]\n"
            f"{format_rules}"
        )

        reason = "empty or non-object JSON response"
        is_fatal = False
        total_pt = 0
        total_ct = 0
        attempt_prompt = user_prompt
        max_tokens_override: int | None = None
        effective_schema = None if use_delimited else json_schema

        for parse_attempt in range(2):
            usage_box: list[tuple[int, int]] = [(0, 0)]
            usage_tok = _CALL_USAGE_VAR.set(usage_box)
            opts_tok = _CALL_OPTIONS_VAR.set(
                _CallOptions(
                    json_schema=effective_schema,
                    schema_name=schema_name,
                    max_tokens_override=max_tokens_override,
                    use_delimited=use_delimited,
                )
            )
            try:
                raw = await self._dispatch_with_retry(cfg, system_prompt, attempt_prompt)
                pt, ct = usage_box[0]
                usage_box[0] = (0, 0)
                if pt or ct:
                    total_pt += pt
                    total_ct += ct
                    record = self.budget.record_usage(
                        record, prompt_tokens=total_pt, completion_tokens=total_ct
                    )
                    if self.on_usage_updated is not None:
                        self.on_usage_updated(record)
                if use_delimited and block_fields is not None:
                    parsed, _ = parse_delimited_response(raw, block_fields)
                else:
                    parsed = _extract_json_object(raw)
                    validate_no_control_chars(parsed)
                record_llm_call(cfg.provider, "ok", time.perf_counter() - t0)
                if self.on_success is not None:
                    self.on_success(
                        {
                            "agent_id": agent_id,
                            "provider": cfg.provider,
                            "model": eff_model,
                            "purpose": purpose,
                            "call_number": record.call_number,
                        }
                    )
                return LLMCallResult(parsed, record)
            except (
                json.JSONDecodeError,
                LLMOutputParseError,
                LLMResponseTruncatedError,
            ) as exc:
                pt, ct = usage_box[0]
                if pt or ct:
                    total_pt += pt
                    total_ct += ct
                    record = self.budget.record_usage(
                        record, prompt_tokens=total_pt, completion_tokens=total_ct
                    )
                    if self.on_usage_updated is not None:
                        self.on_usage_updated(record)
                reason = _describe_failure(exc)
                if parse_attempt == 0:
                    logger.warning(
                        "LLM response failed validation (%s); retrying once with format guidance",
                        reason,
                        extra={
                            "agent_id": agent_id,
                            "provider": cfg.provider,
                            "model": eff_model,
                            "purpose": purpose,
                        },
                    )
                    if isinstance(exc, LLMResponseTruncatedError):
                        ceiling = _max_output_tokens_ceiling(cfg.provider, eff_model)
                        if cfg.provider == "anthropic":
                            prof = _anthropic_model_profile(eff_model)
                            prof_base = prof.default_max_tokens
                            if prof.thinking_mode == "none":
                                max_tokens_override = min(
                                    ceiling, max(prof_base, prof_base * 2)
                                )
                            else:
                                env_base = get_anthropic_max_tokens()
                                base_max = max(env_base, prof_base)
                                max_tokens_override = min(
                                    _MAX_ANTHROPIC_MAX_TOKENS, max(ceiling, base_max * 2)
                                )
                        else:
                            base_max = min(DEFAULT_ANTHROPIC_MAX_TOKENS, ceiling)
                            max_tokens_override = min(ceiling, max(base_max, base_max * 2))
                        if use_delimited and block_fields is not None:
                            retry_hint = (
                                "Your previous response was truncated at the token limit before finishing "
                                "all delimited blocks. Return a concise JSON metadata object followed by "
                                "complete, closed <<<BLOCK:name>>>...<<<END_BLOCK:name>>> blocks for: "
                                f"{', '.join(block_fields)}."
                            )
                        else:
                            retry_hint = (
                                "Your previous response was truncated at the token limit before completing "
                                "the JSON object. Return a complete, concise, valid JSON object."
                            )
                    elif use_delimited and block_fields is not None:
                        retry_hint = (
                            f"Your previous response could not be parsed ({reason}). "
                            "Return a valid JSON metadata object followed by raw delimited blocks "
                            f"<<<BLOCK:name>>>...<<<END_BLOCK:name>>> for: {', '.join(block_fields)}."
                        )
                    else:
                        retry_hint = (
                            f"Your previous response could not be parsed ({reason}). "
                            "Return a single complete, valid JSON object with every LaTeX backslash "
                            "properly double-escaped (e.g. \\\\alpha, \\\\frac, \\\\beta, \\\\tau) "
                            "and no raw control characters."
                        )
                    attempt_prompt = f"{user_prompt}\n\n[FORMAT REPAIR RETRY: {retry_hint}]"
                    continue
                break
            except UnsafeEndpointError:
                raise
            except Exception as exc:  # noqa: BLE001 - provider failure recorded without canned substitution
                pt, ct = usage_box[0]
                if pt or ct:
                    total_pt += pt
                    total_ct += ct
                    record = self.budget.record_usage(
                        record, prompt_tokens=total_pt, completion_tokens=total_ct
                    )
                    if self.on_usage_updated is not None:
                        self.on_usage_updated(record)
                reason = _describe_failure(exc)
                is_fatal = _is_fatal_provider_error(exc)
                break
            finally:
                _CALL_OPTIONS_VAR.reset(opts_tok)
                _CALL_USAGE_VAR.reset(usage_tok)

        record_llm_call(cfg.provider, "fallback", time.perf_counter() - t0)
        record_llm_fallback(cfg.provider, reason)

        logger.warning(
            "Live LLM call failed (no canned data substituted)",
            extra={
                "agent_id": agent_id,
                "provider": cfg.provider,
                "model": eff_model,
                "purpose": purpose,
                "reason": reason,
                "is_fatal": is_fatal,
            },
        )
        if self.on_fallback is not None:
            self.on_fallback(
                {
                    "agent_id": agent_id,
                    "provider": cfg.provider,
                    "model": eff_model,
                    "purpose": purpose,
                    "reason": reason,
                    "is_fatal": is_fatal,
                    "call_number": record.call_number,
                }
            )
        return LLMCallResult({}, record, fallback_reason=reason, is_fatal=is_fatal)

    async def _dispatch_with_retry(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        """Retry transient provider failures with bounded exponential backoff (1 budget charge)."""
        max_retries = get_llm_max_retries()
        for attempt in range(max_retries + 1):
            try:
                return await self._dispatch_provider(cfg, system_prompt, user_prompt)
            except Exception as exc:
                if attempt >= max_retries or not _is_retryable_exception(exc):
                    raise
                delay = _compute_retry_delay(attempt, exc)
                logger.warning(
                    "Transient LLM failure (%s); retrying attempt %d/%d in %.2fs",
                    _describe_failure(exc),
                    attempt + 1,
                    max_retries,
                    delay,
                    extra={"provider": cfg.provider, "model": cfg.effective_model()},
                )
                await asyncio.sleep(delay)
        raise RuntimeError("Unreachable retry loop exit")

    async def _dispatch_provider(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        if cfg.provider == "gemini":
            return await self._call_gemini(cfg, system_prompt, user_prompt)
        if cfg.provider == "anthropic":
            return await self._call_anthropic(cfg, system_prompt, user_prompt)
        if cfg.provider == "openai":
            return await self._call_openai(cfg, system_prompt, user_prompt)
        if cfg.provider == "deepseek":
            return await self._call_deepseek(cfg, system_prompt, user_prompt)
        if cfg.provider == "ollama":
            return await self._call_ollama(cfg, system_prompt, user_prompt)
        if cfg.provider == "openai_compatible":
            return await self._call_openai_compatible(cfg, system_prompt, user_prompt)
        raise ValueError(f"Unsupported live provider: {cfg.provider}")

    async def _call_gemini(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        api_key = _resolve_api_key(cfg, "GEMINI_API_KEY")
        base = (cfg.base_url or "https://generativelanguage.googleapis.com").rstrip("/")
        pinned_ips = await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        opts = _get_call_options()
        # Key travels in a header, never in the URL (URLs leak into logs and exception messages).
        url = f"{base}/v1beta/models/{model}:generateContent"
        gen_cfg: dict[str, Any] = {
            "temperature": 0.4,
        }
        if cfg.reasoning_effort in {"low", "medium", "high"}:
            lowered_model = model.lower()
            if re.search(r"gemini-(?:[3-9]|\d{2,})(?:[.-]|$)", lowered_model):
                gen_cfg["thinkingConfig"] = {"thinkingLevel": cfg.reasoning_effort.upper()}
            elif "gemini-2.5" in lowered_model:
                budget_map = {"low": 1024, "medium": 4096, "high": 8192}
                gen_cfg["thinkingConfig"] = {"thinkingBudget": budget_map[cfg.reasoning_effort]}
        if not opts.use_delimited:
            gen_cfg["responseMimeType"] = "application/json"
            if opts.json_schema is not None:
                gen_cfg["responseJsonSchema"] = opts.json_schema
        if opts.max_tokens_override is not None:
            gen_cfg["maxOutputTokens"] = opts.max_tokens_override
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        client = self._client()
        timeout = opts.timeout_override if opts.timeout_override is not None else get_llm_timeout_seconds()
        resp = await client.post(
            url,
            **_post_kwargs(
                client,
                timeout=timeout,
                pinned_ips=pinned_ips,
                headers={"x-goog-api-key": api_key},
                json_body=body,
            ),
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("gemini", data))
        cand = data["candidates"][0]
        if cand.get("finishReason") == "MAX_TOKENS":
            raise LLMResponseTruncatedError("Gemini response truncated (finishReason=MAX_TOKENS)")
        parts = cand["content"]["parts"]
        non_thought = [
            p["text"]
            for p in parts
            if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text"), str)
        ]
        if non_thought:
            return "\n".join(non_thought)
        all_text = [
            p["text"]
            for p in parts
            if isinstance(p, dict) and isinstance(p.get("text"), str)
        ]
        if all_text:
            return "\n".join(all_text)
        raise ValueError("Gemini response contained no text parts")

    async def _call_anthropic(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        api_key = _resolve_api_key(cfg, "ANTHROPIC_API_KEY")
        base = (cfg.base_url or "https://api.anthropic.com").rstrip("/")
        pinned_ips = await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        opts = _get_call_options()
        profile = _anthropic_model_profile(model)
        max_tokens = opts.max_tokens_override or profile.default_max_tokens

        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        output_config: dict[str, Any] = {}
        if profile.thinking_mode == "adaptive":
            if cfg.reasoning_effort in {"low", "medium", "high"}:
                output_config["effort"] = cfg.reasoning_effort
        elif profile.thinking_mode == "budget":
            if cfg.reasoning_effort == "high" and max_tokens > 2048:
                body["thinking"] = {
                    "type": "enabled",
                    "budget_tokens": min(4096, max_tokens // 2),
                }
            else:
                body["temperature"] = 0.4
        else:
            body["temperature"] = 0.4

        if opts.json_schema is not None and not opts.use_delimited and profile.supports_output_config_format:
            output_config["format"] = {
                "type": "json_schema",
                "schema": opts.json_schema,
            }
        if output_config:
            body["output_config"] = output_config

        client = self._client()
        timeout = opts.timeout_override if opts.timeout_override is not None else get_llm_timeout_seconds()
        resp = await client.post(
            f"{base}/v1/messages",
            **_post_kwargs(
                client,
                timeout=timeout,
                pinned_ips=pinned_ips,
                headers=headers,
                json_body=body,
            ),
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("anthropic", data))
        stop_reason = data.get("stop_reason")
        if stop_reason == "max_tokens":
            raise LLMResponseTruncatedError(
                f"Anthropic response truncated (stop_reason=max_tokens, max_tokens={max_tokens})"
            )
        if stop_reason == "refusal":
            raise RuntimeError("Anthropic model refused request (stop_reason=refusal)")
        blocks = data.get("content", [])
        text_parts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
        return "\n".join(text_parts)

    async def _call_openai(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        api_key = _resolve_api_key(cfg, "OPENAI_API_KEY")
        base = (cfg.base_url or "https://api.openai.com/v1").rstrip("/")
        pinned_ips = await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        opts = _get_call_options()
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

        is_o = _is_openai_o_series(model) or bool(re.match(r"^gpt-5(?:$|[.-])", model.lower()))
        sys_role = "developer" if is_o else "system"
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": sys_role, "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if not opts.use_delimited:
            if opts.json_schema is not None and is_openai_strict_schema(opts.json_schema):
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": opts.schema_name,
                        "strict": True,
                        "schema": opts.json_schema,
                    },
                }
            else:
                body["response_format"] = {"type": "json_object"}
        if opts.max_tokens_override is not None:
            body["max_completion_tokens" if is_o else "max_tokens"] = opts.max_tokens_override
        if is_o:
            if cfg.reasoning_effort:
                body["reasoning_effort"] = cfg.reasoning_effort
        else:
            body["temperature"] = 0.4

        client = self._client()
        timeout = opts.timeout_override if opts.timeout_override is not None else get_llm_timeout_seconds()
        resp = await client.post(
            f"{base}/chat/completions",
            **_post_kwargs(
                client,
                timeout=timeout,
                pinned_ips=pinned_ips,
                headers=headers,
                json_body=body,
            ),
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("openai", data))
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise LLMResponseTruncatedError("openai response truncated (finish_reason=length)")
        content = choice["message"].get("content")
        if content is None:
            raise ValueError("openai returned null message content")
        return str(content)

    async def _call_deepseek(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        api_key = _resolve_api_key(cfg, "DEEPSEEK_API_KEY")
        base = (cfg.base_url or "https://api.deepseek.com/v1").rstrip("/")
        pinned_ips = await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        opts = _get_call_options()
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

        is_reasoner = "reasoner" in model.lower()
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if opts.max_tokens_override is not None:
            body["max_tokens"] = opts.max_tokens_override
        if not is_reasoner:
            body["temperature"] = 0.4
            if not opts.use_delimited:
                body["response_format"] = {"type": "json_object"}

        client = self._client()
        timeout = opts.timeout_override if opts.timeout_override is not None else get_llm_timeout_seconds()
        resp = await client.post(
            f"{base}/chat/completions",
            **_post_kwargs(
                client,
                timeout=timeout,
                pinned_ips=pinned_ips,
                headers=headers,
                json_body=body,
            ),
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("deepseek", data))
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise LLMResponseTruncatedError("deepseek response truncated (finish_reason=length)")
        content = choice["message"].get("content")
        if content is None:
            raise ValueError("deepseek returned null message content")
        return str(content)

    async def _call_ollama(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        raw_base = cfg.base_url or configured_ollama_base_url() or "http://localhost:11434"
        base = validate_llm_base_url(cfg.provider, raw_base).rstrip("/")
        pinned_ips = await assert_endpoint_resolves_safely(cfg.provider, base)
        model = cfg.effective_model()
        opts = _get_call_options()
        is_r1 = "deepseek-r1" in model.lower() or "qwq" in model.lower()
        body: dict[str, Any] = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if not is_r1 and not opts.use_delimited:
            body["format"] = opts.json_schema if opts.json_schema is not None else "json"
        if opts.max_tokens_override is not None:
            body["options"] = {"num_predict": opts.max_tokens_override}
        client = self._client()
        timeout = opts.timeout_override if opts.timeout_override is not None else get_llm_timeout_seconds()
        resp = await client.post(
            f"{base}/api/chat",
            **_post_kwargs(client, timeout=timeout, pinned_ips=pinned_ips, json_body=body),
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("ollama", data))
        if data.get("done_reason") == "length":
            raise LLMResponseTruncatedError("Ollama response truncated (done_reason=length)")
        content = data.get("message", {}).get("content")
        if content is None:
            raise ValueError("ollama returned null message content")
        return str(content)

    async def _call_openai_compatible(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        raw_base = cfg.base_url or os.environ.get("OPENAI_COMPATIBLE_BASE_URL", "").strip()
        if not raw_base:
            raise RuntimeError(
                "Missing base_url for openai_compatible (set Base URL or OPENAI_COMPATIBLE_BASE_URL)"
            )
        base = validate_llm_base_url(cfg.provider, raw_base).rstrip("/")
        pinned_ips = await assert_endpoint_resolves_safely(cfg.provider, base)
        opts = _get_call_options()

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
        elif os.environ.get("OPENAI_COMPATIBLE_API_KEY"):
            if cfg.base_url and not server_key_allowed_for(cfg.base_url):
                raise RuntimeError(
                    "Missing client api_key (the server OPENAI_COMPATIBLE_API_KEY is never sent to a custom base_url)"
                )
            headers["Authorization"] = f"Bearer {os.environ['OPENAI_COMPATIBLE_API_KEY']}"

        model = cfg.model or os.environ.get("OPENAI_COMPATIBLE_MODEL", "").strip() or cfg.effective_model()
        downstream = model.split("/")[-1]
        is_o_or_gpt5 = _is_openai_o_series(downstream) or bool(
            re.match(r"^gpt-5(?:$|[.-])", downstream.lower())
        )
        skip_temperature = is_o_or_gpt5 or not _anthropic_model_profile(
            downstream
        ).supports_sampling
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if not opts.use_delimited:
            if opts.json_schema is not None and is_openai_strict_schema(opts.json_schema):
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": opts.schema_name,
                        "strict": True,
                        "schema": opts.json_schema,
                    },
                }
            else:
                body["response_format"] = {"type": "json_object"}
        if not skip_temperature:
            body["temperature"] = 0.4
        if opts.max_tokens_override is not None:
            body["max_completion_tokens" if is_o_or_gpt5 else "max_tokens"] = opts.max_tokens_override
        if cfg.reasoning_effort:
            body["reasoning_effort"] = cfg.reasoning_effort

        endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        client = self._client()
        timeout = opts.timeout_override if opts.timeout_override is not None else get_llm_timeout_seconds()
        resp = await client.post(
            endpoint,
            **_post_kwargs(
                client,
                timeout=timeout,
                pinned_ips=pinned_ips,
                headers=headers,
                json_body=body,
            ),
        )
        # Some OpenAI-compatible gateways/models reject response_format with 400/422.
        if resp.status_code in {400, 422} and "response_format" in body:
            retry_body = {k: v for k, v in body.items() if k != "response_format"}
            resp = await client.post(
                endpoint,
                **_post_kwargs(
                    client,
                    timeout=timeout,
                    pinned_ips=pinned_ips,
                    headers=headers,
                    json_body=retry_body,
                ),
            )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("openai_compatible", data))
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise LLMResponseTruncatedError(
                "openai_compatible response truncated (finish_reason=length)"
            )
        content = choice["message"].get("content")
        if content is None:
            raise ValueError("openai_compatible returned null message content")
        if isinstance(content, list):
            parts = [
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
            ]
            return "\n".join(parts)
        return str(content)


_PING_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


async def test_llm_connection(
    cfg: LLMConfig,
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout_seconds: float = 20.0,
) -> dict[str, Any]:
    """Run a fast, secret-free pre-flight connectivity probe against `cfg`."""
    eff_model = cfg.effective_model()
    if cfg.provider == "benchmark":
        return {
            "ok": True,
            "provider": "benchmark",
            "model": eff_model,
            "latency_ms": 0.0,
            "status_code": None,
            "detail": "Benchmark mode uses local fixtures (no external API call).",
        }

    guard = BudgetGuard(agent_ids=["probe"], max_calls_per_agent=4, closing_reserve=0)
    client = BudgetedLLMClient(
        config=cfg,
        budget_guard=guard,
        agent_ids=["probe"],
        http_client=http_client,
    )
    t0 = time.perf_counter()
    opts_tok = _CALL_OPTIONS_VAR.set(
        _CallOptions(
            json_schema=_PING_JSON_SCHEMA,
            schema_name="vpi_connection_probe",
            max_tokens_override=256,
            timeout_override=min(timeout_seconds, get_llm_timeout_seconds()),
        )
    )
    try:
        raw = await client._dispatch_provider(
            cfg,
            "Respond strictly with valid JSON.",
            'Reply with {"ok": true}.',
        )
        _extract_json_object(raw)
        return {
            "ok": True,
            "provider": cfg.provider,
            "model": eff_model,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "status_code": 200,
            "detail": "Connected",
        }
    except Exception as exc:  # noqa: BLE001
        status_code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        return {
            "ok": False,
            "provider": cfg.provider,
            "model": eff_model,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "status_code": status_code,
            "detail": _describe_failure(exc),
        }
    finally:
        _CALL_OPTIONS_VAR.reset(opts_tok)
