"""Budget-wrapped heterogeneous multi-model LLM router (Gemini, Claude, OpenAI/o-series, DeepSeek, Ollama, Benchmark)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from itertools import combinations
from typing import Any

import httpx

from .budget import BudgetGuard, BudgetRecord
from .metrics import record_llm_call, record_llm_fallback
from .schemas import (
    DEFAULT_ROSTER,
    DecorrelationPresetName,
    DecorrelationSummary,
    LLMConfig,
)
from .security import assert_endpoint_resolves_safely, server_key_allowed_for, validate_llm_base_url

logger = logging.getLogger(__name__)

DEFAULT_LLM_MAX_RETRIES = 2
DEFAULT_LLM_TIMEOUT_SECONDS = 120.0
_MIN_LLM_TIMEOUT_SECONDS = 5.0
_MAX_LLM_TIMEOUT_SECONDS = 600.0
_RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
_MAX_RETRY_AFTER_SECONDS = 10.0

_SHARED_HTTP_CLIENT: httpx.AsyncClient | None = None
_SHARED_HTTP_CLIENT_LOOP: asyncio.AbstractEventLoop | None = None
_SHARED_HTTP_CLIENT_CLS: Any = None
_CALL_USAGE_VAR: ContextVar[list[tuple[int, int]] | None] = ContextVar(
    "vpi_llm_call_usage", default=None
)


def _record_call_usage(usage: tuple[int, int]) -> None:
    """Record token usage for the active call_agent_json_ex invocation."""
    box = _CALL_USAGE_VAR.get()
    if box is not None:
        box[0] = usage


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
        _SHARED_HTTP_CLIENT = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
            timeout=httpx.Timeout(get_llm_timeout_seconds(), connect=10.0),
        )
        _SHARED_HTTP_CLIENT_LOOP = loop
        _SHARED_HTTP_CLIENT_CLS = httpx.AsyncClient
    return _SHARED_HTTP_CLIENT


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
    """Return configured transient LLM retry count (VPI_LLM_MAX_RETRIES, default 2)."""
    raw = os.environ.get("VPI_LLM_MAX_RETRIES", "")
    if not raw.strip():
        return DEFAULT_LLM_MAX_RETRIES
    try:
        return max(0, int(raw.strip()))
    except ValueError:
        return DEFAULT_LLM_MAX_RETRIES


def get_llm_timeout_seconds() -> float:
    """Return configured per-request LLM HTTP timeout in seconds (VPI_LLM_TIMEOUT_SECONDS, default 120.0, clamped 5..600)."""
    raw = os.environ.get("VPI_LLM_TIMEOUT_SECONDS", "")
    if not raw.strip():
        return DEFAULT_LLM_TIMEOUT_SECONDS
    try:
        val = float(raw.strip())
    except ValueError:
        return DEFAULT_LLM_TIMEOUT_SECONDS
    return max(_MIN_LLM_TIMEOUT_SECONDS, min(_MAX_LLM_TIMEOUT_SECONDS, val))


def _is_retryable_exception(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError)):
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
        "description": "Assigns distinct frontier reasoning families across proposers and isolates Dr. Pauli (Referee) on Anthropic Claude.",
        "assignments": {
            "theorist": LLMConfig(
                provider="gemini", model="gemini-2.5-pro", reasoning_effort="high"
            ),
            "computational": LLMConfig(
                provider="deepseek", model="deepseek-reasoner", reasoning_effort="high"
            ),
            "phenomenologist": LLMConfig(provider="openai", model="gpt-4o"),
            "referee": LLMConfig(
                provider="anthropic",
                model="claude-sonnet-4-20250514",
                reasoning_effort="high",
            ),
            "scholar_1": LLMConfig(
                provider="openai", model="o3-mini", reasoning_effort="high"
            ),
            "scholar_2": LLMConfig(provider="gemini", model="gemini-2.5-flash"),
        },
    },
    "reasoning_tiered": {
        "label": "Role-Tiered Reasoning (High-Effort Math/Referee + Fast Summarizers)",
        "description": "Concentrates frontier high-effort reasoning models on derivation, compute, and adversarial verification while assigning fast/low-cost models to summarization and utility roles.",
        "assignments": {
            "theorist": LLMConfig(
                provider="gemini", model="gemini-2.5-pro", reasoning_effort="high"
            ),
            "computational": LLMConfig(
                provider="deepseek", model="deepseek-reasoner", reasoning_effort="high"
            ),
            "referee": LLMConfig(
                provider="anthropic",
                model="claude-sonnet-4-20250514",
                reasoning_effort="high",
            ),
            "scholar_1": LLMConfig(
                provider="openai", model="o3-mini", reasoning_effort="high"
            ),
            "phenomenologist": LLMConfig(provider="openai", model="gpt-4o-mini"),
            "scholar_2": LLMConfig(provider="gemini", model="gemini-2.5-flash"),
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
    ids = agent_ids or [a.agent_id for a in DEFAULT_ROSTER]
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


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly parse JSON object from an LLM response (stripping <think> tags and code fences)."""
    # Strip DeepSeek-R1 / QwQ `<think>...</think>` blocks first
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw_text, flags=re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        first = cleaned.find("{")
        last = cleaned.rfind("}")
        if first != -1 and last != -1 and last > first:
            cleaned = cleaned[first : last + 1]
    return json.loads(cleaned)


def _is_openai_o_series(model: str) -> bool:
    return bool(re.match(r"^o[134](?:[-_]|$)", model.strip().lower()))


@dataclass(frozen=True)
class LLMCallResult:
    """Outcome of one budgeted call; `fallback_reason` is set when `data` is the canned fallback
    because a LIVE provider call failed (it is None for benchmark runs and successful live calls)."""

    data: dict[str, Any]
    record: BudgetRecord
    fallback_reason: str | None = None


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


def _describe_failure(exc: BaseException) -> str:
    """Short, secret-free description of a provider failure (never includes URLs or messages)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.HTTPError):
        return f"network error ({type(exc).__name__})"
    if isinstance(exc, json.JSONDecodeError):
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
        self.agent_configs = resolve_agent_llm_configs(
            default_config=config,
            decorrelation_preset=decorrelation_preset,
            agent_overrides=agent_overrides,
            agent_ids=agent_ids,
            agent_roles=agent_roles,
        )
        self.decorrelation_summary = compute_decorrelation_summary(
            preset=decorrelation_preset,
            resolved_configs=self.agent_configs,
            agent_roles=agent_roles,
        )
        # Invoked (synchronously) whenever a live call falls back to canned data.
        self.on_fallback: Callable[[dict[str, Any]], None] | None = None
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
    ) -> tuple[dict[str, Any], BudgetRecord]:
        """Consume 1 call from `agent_id`'s equal quota FIRST, then route to that agent's assigned model."""
        result = await self.call_agent_json_ex(
            agent_id=agent_id,
            agent_Role_prompt=agent_Role_prompt,
            phase=phase,
            generation=generation,
            purpose=purpose,
            user_prompt=user_prompt,
            fallback_payload=fallback_payload,
            allow_reserve=allow_reserve,
        )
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
    ) -> LLMCallResult:
        """Like `call_agent_json` but reports whether a live failure forced the canned fallback."""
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
        system_prompt = (
            f"{agent_Role_prompt}\n"
            f"{budget_banner}\n"
            f"[ASSIGNED MODEL BACKEND: {cfg.provider}:{eff_model} ({cfg.model_family()})]\n"
            "Respond STRICTLY with a single valid JSON object matching the requested keys."
        )

        reason = "empty or non-object JSON response"
        usage_box: list[tuple[int, int]] = [(0, 0)]
        tok = _CALL_USAGE_VAR.set(usage_box)
        try:
            raw = await self._dispatch_with_retry(cfg, system_prompt, user_prompt)
            pt, ct = usage_box[0]
            if pt or ct:
                record = self.budget.record_usage(
                    record, prompt_tokens=pt, completion_tokens=ct
                )
                if self.on_usage_updated is not None:
                    self.on_usage_updated(record)
            parsed = _extract_json_object(raw)
            if isinstance(parsed, dict) and parsed:
                record_llm_call(cfg.provider, "ok", time.perf_counter() - t0)
                return LLMCallResult(parsed, record)
        except Exception as exc:  # noqa: BLE001 - any provider failure degrades to the fallback
            reason = _describe_failure(exc)
        finally:
            _CALL_USAGE_VAR.reset(tok)

        record_llm_call(cfg.provider, "fallback", time.perf_counter() - t0)
        record_llm_fallback(cfg.provider, reason)

        # The consumed call stays recorded in BudgetGuard. The canned fallback is still returned so a
        # phase can complete, but the degradation is logged and surfaced (never silent).
        logger.warning(
            "LLM call fell back to canned data",
            extra={
                "agent_id": agent_id,
                "provider": cfg.provider,
                "model": eff_model,
                "purpose": purpose,
                "reason": reason,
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
                    "call_number": record.call_number,
                }
            )
        return LLMCallResult(fallback_payload, record, fallback_reason=reason)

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
        await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        # Key travels in a header, never in the URL (URLs leak into logs and exception messages).
        url = f"{base}/v1beta/models/{model}:generateContent"
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4},
        }
        client = self._client()
        resp = await client.post(
            url,
            json=body,
            headers={"x-goog-api-key": api_key},
            timeout=get_llm_timeout_seconds(),
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("gemini", data))
        parts = data["candidates"][0]["content"]["parts"]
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
        await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": 4096,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        if cfg.reasoning_effort == "high" and any(
            k in model for k in ("3-7-sonnet", "sonnet-4", "opus-4")
        ):
            body["max_tokens"] = 8192
            body["thinking"] = {"type": "enabled", "budget_tokens": 2048}
        else:
            body["temperature"] = 0.4

        client = self._client()
        resp = await client.post(
            f"{base}/v1/messages", headers=headers, json=body, timeout=get_llm_timeout_seconds()
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("anthropic", data))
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
        await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

        is_o = _is_openai_o_series(model)
        sys_role = "developer" if is_o else "system"
        body: dict[str, Any] = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": sys_role, "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if is_o:
            if cfg.reasoning_effort:
                body["reasoning_effort"] = cfg.reasoning_effort
        else:
            body["temperature"] = 0.4

        client = self._client()
        resp = await client.post(
            f"{base}/chat/completions", headers=headers, json=body, timeout=get_llm_timeout_seconds()
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("openai", data))
        return data["choices"][0]["message"]["content"]

    async def _call_deepseek(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        api_key = _resolve_api_key(cfg, "DEEPSEEK_API_KEY")
        base = (cfg.base_url or "https://api.deepseek.com/v1").rstrip("/")
        await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

        is_reasoner = "reasoner" in model.lower()
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if not is_reasoner:
            body["temperature"] = 0.4
            body["response_format"] = {"type": "json_object"}

        client = self._client()
        resp = await client.post(
            f"{base}/chat/completions", headers=headers, json=body, timeout=get_llm_timeout_seconds()
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("deepseek", data))
        return data["choices"][0]["message"]["content"]

    async def _call_ollama(
        self,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        base = (cfg.base_url or "http://localhost:11434").rstrip("/")
        await assert_endpoint_resolves_safely(cfg.provider, cfg.base_url)
        model = cfg.effective_model()
        is_r1 = "deepseek-r1" in model.lower() or "qwq" in model.lower()
        body: dict[str, Any] = {
            "model": model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if not is_r1:
            body["format"] = "json"
        client = self._client()
        resp = await client.post(
            f"{base}/api/chat", json=body, timeout=get_llm_timeout_seconds()
        )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("ollama", data))
        return data["message"]["content"]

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
        await assert_endpoint_resolves_safely(cfg.provider, base)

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
        body: dict[str, Any] = {
            "model": model,
            "response_format": {"type": "json_object"},
            "temperature": 0.4,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if cfg.reasoning_effort:
            body["reasoning_effort"] = cfg.reasoning_effort

        endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        client = self._client()
        resp = await client.post(
            endpoint, headers=headers, json=body, timeout=get_llm_timeout_seconds()
        )
        # Some OpenAI-compatible gateways/models reject response_format=json_object with 400/422.
        if resp.status_code in {400, 422} and "response_format" in body:
            retry_body = {k: v for k, v in body.items() if k != "response_format"}
            resp = await client.post(
                endpoint, headers=headers, json=retry_body, timeout=get_llm_timeout_seconds()
            )
        resp.raise_for_status()
        data = resp.json()
        _record_call_usage(extract_token_usage("openai_compatible", data))
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            parts = [
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") in {"text", "output_text"}
            ]
            return "\n".join(parts)
        return str(content)
