"""Hard deterministic per-agent LLM call budget and USD cost enforcement (BudgetGuard)."""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from .env import get_env

logger = logging.getLogger(__name__)

# Approximate USD rates per 1M tokens: (input_per_1m, output_per_1m).
# Override or extend via VPI_MODEL_PRICING_JSON.
DEFAULT_MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "benchmark": (0.0, 0.0),
    "ollama": (0.0, 0.0),
    "gemini-3.8-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.0-flash": (0.10, 0.40),
    "claude-opus": (15.0, 75.0),
    "claude-sonnet": (3.0, 15.0),
    "claude-haiku": (1.0, 5.0),
    "claude-3-7-sonnet": (3.0, 15.0),
    "gpt-4o": (2.50, 10.0),
    "gpt-4o-mini": (0.15, 0.60),
    "o3": (10.0, 40.0),
    "o3-mini": (1.10, 4.40),
    "o4-mini": (1.10, 4.40),
    "deepseek-reasoner": (0.55, 2.19),
    "deepseek-chat": (0.27, 1.10),
}
_DEFAULT_PAID_PRICING = (2.0, 8.0)


def _custom_pricing_table() -> dict[str, tuple[float, float]]:
    raw = get_env("MODEL_PRICING_JSON", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Invalid VPI_MODEL_PRICING_JSON; ignoring custom pricing overrides")
        return {}
    if not isinstance(parsed, dict):
        return {}
    out: dict[str, tuple[float, float]] = {}
    for k, v in parsed.items():
        key = str(k).lower().strip()
        if isinstance(v, (list, tuple)) and len(v) >= 2:
            try:
                out[key] = (max(0.0, float(v[0])), max(0.0, float(v[1])))
            except (TypeError, ValueError):
                continue
        elif isinstance(v, dict):
            try:
                out[key] = (
                    max(0.0, float(v.get("input", 0.0))),
                    max(0.0, float(v.get("output", 0.0))),
                )
            except (TypeError, ValueError):
                continue
    return out


def _lookup_pricing(provider: str, model: str) -> tuple[float, float]:
    custom = _custom_pricing_table()
    m = (model or "").lower().strip()
    p = (provider or "").lower().strip()
    if m in custom:
        return custom[m]
    for prefix, rates in sorted(custom.items(), key=lambda kv: len(kv[0]), reverse=True):
        if m.startswith(prefix):
            return rates
    if p in custom:
        return custom[p]
    if p in {"benchmark", "ollama"}:
        return (0.0, 0.0)
    if m in DEFAULT_MODEL_PRICING_USD_PER_1M:
        return DEFAULT_MODEL_PRICING_USD_PER_1M[m]
    for prefix, rates in sorted(
        DEFAULT_MODEL_PRICING_USD_PER_1M.items(), key=lambda kv: len(kv[0]), reverse=True
    ):
        if m.startswith(prefix):
            return rates
    return _DEFAULT_PAID_PRICING


def estimate_cost_usd(
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> float:
    """Estimate USD spend from token counts using configured or default pricing."""
    pt = max(0, int(prompt_tokens))
    ct = max(0, int(completion_tokens))
    if pt == 0 and ct == 0:
        return 0.0
    in_rate, out_rate = _lookup_pricing(provider, model)
    return round(((pt * in_rate) + (ct * out_rate)) / 1_000_000.0, 8)


class QuotaExhaustedError(RuntimeError):
    """Raised when an agent attempts to exceed its equal LLM call quota B or USD cap."""


class ReserveProtectedError(QuotaExhaustedError):
    """Raised when an exploratory turn tries to dip into an agent's closing reserve."""


@dataclass(frozen=True)
class BudgetRecord:
    agent_id: str
    call_number: int
    max_calls: int
    remaining_calls: int
    generation: int
    phase: str
    purpose: str
    provider: str = "benchmark"
    model: str = "benchmark-sim"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: float = 0.0


class BudgetGuard:
    """Enforces hard per-agent LLM call caps (equal or compute-rebalanced) and optional USD cap."""

    def __init__(
        self,
        agent_ids: list[str],
        max_calls_per_agent: int = 25,
        closing_reserve: int = 1,
        on_consume: Callable[[BudgetRecord], None] | None = None,
        max_usd_budget: float | None = None,
        per_agent_max_calls: dict[str, int] | None = None,
    ) -> None:
        if max_calls_per_agent < 4:
            raise ValueError("max_calls_per_agent must be at least 4.")
        if closing_reserve < 0 or closing_reserve >= max_calls_per_agent:
            raise ValueError("closing_reserve must satisfy 0 <= reserve < max_calls_per_agent.")
        if max_usd_budget is not None and (
            not math.isfinite(float(max_usd_budget)) or float(max_usd_budget) <= 0
        ):
            raise ValueError("max_usd_budget must be a finite positive number when set.")

        self._max_calls = max_calls_per_agent
        self._agent_max_calls: dict[str, int] = {}
        for aid in agent_ids:
            cap = int(per_agent_max_calls.get(aid, max_calls_per_agent)) if per_agent_max_calls else max_calls_per_agent
            if cap < 4:
                raise ValueError(f"max_calls for '{aid}' must be at least 4.")
            if closing_reserve >= cap:
                raise ValueError(f"closing_reserve must be less than max_calls ({cap}) for '{aid}'.")
            self._agent_max_calls[aid] = cap

        self._closing_reserve = closing_reserve
        self._max_usd_budget = float(max_usd_budget) if max_usd_budget is not None else None
        self._used: dict[str, int] = {aid: 0 for aid in agent_ids}
        self._ledger: list[BudgetRecord] = []
        self._on_consume = on_consume
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._total_cost_usd = 0.0

    def max_calls_for(self, agent_id: str) -> int:
        self._validate_agent(agent_id)
        return self._agent_max_calls[agent_id]

    @property
    def max_calls_per_agent(self) -> int:
        return self._max_calls

    @property
    def closing_reserve(self) -> int:
        return self._closing_reserve

    @property
    def max_usd_budget(self) -> float | None:
        return self._max_usd_budget

    @property
    def total_prompt_tokens(self) -> int:
        return self._prompt_tokens

    @property
    def total_completion_tokens(self) -> int:
        return self._completion_tokens

    @property
    def total_cost_usd(self) -> float:
        return round(self._total_cost_usd, 8)

    @property
    def total_calls_used(self) -> int:
        return sum(self._used.values())

    @property
    def total_session_capacity(self) -> int:
        return sum(self._agent_max_calls.values())

    @property
    def ledger(self) -> list[BudgetRecord]:
        return list(self._ledger)

    def cost_summary(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self._prompt_tokens,
            "completion_tokens": self._completion_tokens,
            "total_tokens": self._prompt_tokens + self._completion_tokens,
            "estimated_cost_usd": round(self._total_cost_usd, 6),
            "max_usd_budget": self._max_usd_budget,
        }

    def used(self, agent_id: str) -> int:
        self._validate_agent(agent_id)
        return self._used[agent_id]

    def remaining(self, agent_id: str) -> int:
        self._validate_agent(agent_id)
        return self._agent_max_calls[agent_id] - self._used[agent_id]

    def can_spend(self, agent_id: str, allow_reserve: bool = False) -> bool:
        self._validate_agent(agent_id)
        if self._max_usd_budget is not None and (
            not math.isfinite(self._total_cost_usd)
            or not math.isfinite(self._max_usd_budget)
            or self._total_cost_usd >= self._max_usd_budget
        ):
            return False
        agent_max = self._agent_max_calls[agent_id]
        cap = agent_max if allow_reserve else (agent_max - self._closing_reserve)
        return self._used[agent_id] < cap

    def prompt_header(self, agent_id: str, generation: int) -> str:
        rem = self.remaining(agent_id)
        used = self.used(agent_id)
        agent_max = self._agent_max_calls[agent_id]
        return (
            f"[LLM CALL BUDGET: {used}/{agent_max} used | {rem} remaining | "
            f"Generation {generation}]"
        )

    def snapshot(self) -> dict[str, dict[str, int]]:
        return {
            aid: {
                "used": used,
                "max": self._agent_max_calls[aid],
                "remaining": self._agent_max_calls[aid] - used,
            }
            for aid, used in self._used.items()
        }

    def consume(
        self,
        agent_id: str,
        phase: str,
        generation: int,
        purpose: str,
        allow_reserve: bool = False,
        provider: str = "benchmark",
        model: str = "benchmark-sim",
    ) -> BudgetRecord:
        """Atomically consume 1 LLM call for `agent_id` or raise QuotaExhaustedError."""
        self._validate_agent(agent_id)
        if self._max_usd_budget is not None and (
            not math.isfinite(self._total_cost_usd)
            or not math.isfinite(self._max_usd_budget)
            or self._total_cost_usd >= self._max_usd_budget
        ):
            raise QuotaExhaustedError(
                f"Session reached hard USD cost budget (${self._total_cost_usd:.4f} >= "
                f"${self._max_usd_budget:.4f})."
            )
        current = self._used[agent_id]
        agent_max = self._agent_max_calls[agent_id]

        if current >= agent_max:
            raise QuotaExhaustedError(
                f"Agent '{agent_id}' has exhausted its hard quota of {agent_max} LLM calls."
            )

        exploratory_cap = agent_max - self._closing_reserve
        if not allow_reserve and current >= exploratory_cap:
            raise ReserveProtectedError(
                f"Agent '{agent_id}' reached closing reserve ({current}/{agent_max} used; "
                f"{self._closing_reserve} reserved for final voting/publication)."
            )

        new_count = current + 1
        self._used[agent_id] = new_count
        record = BudgetRecord(
            agent_id=agent_id,
            call_number=new_count,
            max_calls=agent_max,
            remaining_calls=agent_max - new_count,
            generation=generation,
            phase=phase,
            purpose=purpose,
            provider=provider,
            model=model,
        )
        self._ledger.append(record)
        if self._on_consume is not None:
            self._on_consume(record)
        return record

    def record_usage(
        self,
        record: BudgetRecord,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> BudgetRecord:
        """Attach measured token usage & USD cost to a consumed `BudgetRecord`."""
        pt = max(0, int(prompt_tokens))
        ct = max(0, int(completion_tokens))
        cost = estimate_cost_usd(record.provider, record.model, pt, ct)
        updated = replace(
            record,
            prompt_tokens=pt,
            completion_tokens=ct,
            estimated_cost_usd=cost,
        )
        for idx in range(len(self._ledger) - 1, -1, -1):
            cur = self._ledger[idx]
            if cur.agent_id == record.agent_id and cur.call_number == record.call_number:
                self._prompt_tokens += pt - cur.prompt_tokens
                self._completion_tokens += ct - cur.completion_tokens
                self._total_cost_usd += cost - cur.estimated_cost_usd
                self._ledger[idx] = updated
                break
        return updated

    def restore_from_ledger(self, records: list[BudgetRecord]) -> None:
        """Rehydrate exact per-agent quota usage and token/USD totals from persisted ledger."""
        for aid in self._used:
            self._used[aid] = 0
        self._ledger.clear()
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._total_cost_usd = 0.0

        for rec in records:
            self._validate_agent(rec.agent_id)
            agent_max = self._agent_max_calls[rec.agent_id]
            if self._used[rec.agent_id] + 1 > agent_max:
                raise QuotaExhaustedError(
                    f"Persisted ledger for '{rec.agent_id}' exceeds hard quota {agent_max}."
                )
            self._used[rec.agent_id] = rec.call_number
            self._prompt_tokens += max(0, rec.prompt_tokens)
            self._completion_tokens += max(0, rec.completion_tokens)
            self._total_cost_usd += max(0.0, rec.estimated_cost_usd)
            self._ledger.append(rec)

    def _validate_agent(self, agent_id: str) -> None:
        if agent_id not in self._used:
            raise KeyError(f"Unknown agent_id '{agent_id}'.")


_COMPUTE_HEAVY_ROLE_WEIGHTS: dict[str, float] = {
    "formal_theorist": 1.45,
    "computational": 1.45,
    "referee": 1.30,
    "repair_scholar": 1.15,
    "scholar": 1.00,
    "proposer": 1.00,
    "phenomenologist": 0.55,
}


def compute_budget_allocation(
    agent_roles: Mapping[str, str],
    base_budget_per_agent: int,
    policy: str = "equal",
) -> dict[str, int]:
    """Compute per-agent LLM call caps preserving total session capacity `B * N`."""
    if not agent_roles:
        return {}
    if policy != "compute_heavy" or base_budget_per_agent <= 4:
        return {aid: base_budget_per_agent for aid in agent_roles}

    total_capacity = base_budget_per_agent * len(agent_roles)
    min_floor = 4
    distributable = total_capacity - (min_floor * len(agent_roles))
    weights = {
        aid: _COMPUTE_HEAVY_ROLE_WEIGHTS.get(role, 1.0)
        for aid, role in agent_roles.items()
    }
    weight_sum = sum(weights.values()) or 1.0

    alloc: dict[str, int] = {}
    remainders: list[tuple[float, float, str]] = []
    used = 0
    for aid, w in weights.items():
        exact = distributable * (w / weight_sum)
        whole = int(exact)
        alloc[aid] = min_floor + whole
        used += whole
        remainders.append((exact - whole, w, aid))

    leftover = distributable - used
    remainders.sort(key=lambda item: (item[0], item[1]), reverse=True)
    for idx in range(leftover):
        _, _, aid = remainders[idx % len(remainders)]
        alloc[aid] += 1

    return alloc
