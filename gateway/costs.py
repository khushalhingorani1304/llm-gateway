"""Cost calculation and per-key monthly budgets.

Cost is computed from the token counts the provider reports and the
per-model prices in config. Spend is tracked per API key per calendar
month (UTC); a key over its budget is refused before any provider call.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Callable


def request_cost(prices: dict[str, tuple[float, float]], model: str, usage: dict | None) -> float:
    if not usage or model not in prices:
        return 0.0
    price_in, price_out = prices[model]
    return (usage.get("prompt_tokens", 0) * price_in + usage.get("completion_tokens", 0) * price_out) / 1_000_000


def _month(now: datetime) -> str:
    return now.strftime("%Y-%m")


class SpendTracker:
    def __init__(self, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.now = now
        # (key name, month) -> totals
        self.totals: dict[tuple[str, str], dict[str, float]] = defaultdict(
            lambda: {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
        )

    def record(self, key_name: str, usage: dict | None, cost: float) -> None:
        t = self.totals[(key_name, _month(self.now()))]
        t["requests"] += 1
        t["prompt_tokens"] += (usage or {}).get("prompt_tokens", 0)
        t["completion_tokens"] += (usage or {}).get("completion_tokens", 0)
        t["cost_usd"] += cost

    def spent(self, key_name: str) -> float:
        return self.totals[(key_name, _month(self.now()))]["cost_usd"]

    def over_budget(self, key_name: str, budget: float | None) -> bool:
        return budget is not None and self.spent(key_name) >= budget

    def summary(self, key_name: str) -> dict:
        month = _month(self.now())
        return {"month": month, **self.totals[(key_name, month)]}
