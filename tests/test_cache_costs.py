from datetime import datetime, timezone

from gateway.cache import TTLCache, cache_key, is_cacheable
from gateway.costs import SpendTracker, request_cost


def test_only_deterministic_requests_are_cacheable():
    assert is_cacheable({"temperature": 0})
    assert not is_cacheable({})  # default temperature is 1
    assert not is_cacheable({"temperature": 0, "stream": True})


def test_cache_key_ignores_field_order_but_not_content():
    a = cache_key("fast", {"messages": [{"role": "user", "content": "x"}], "temperature": 0})
    b = cache_key("fast", {"temperature": 0, "messages": [{"content": "x", "role": "user"}]})
    c = cache_key("fast", {"temperature": 0, "messages": [{"role": "user", "content": "y"}]})
    assert a == b != c
    assert a != cache_key("other-route", {"messages": [{"role": "user", "content": "x"}], "temperature": 0})


def test_ttl_and_lru_eviction():
    t = [0.0]
    c = TTLCache(max_entries=2, ttl_s=10, clock=lambda: t[0])
    c.set("a", 1), c.set("b", 2)
    assert c.get("a") == 1  # a is now most recent
    c.set("c", 3)  # evicts b
    assert c.get("b") is None and c.get("c") == 3
    t[0] = 11
    assert c.get("a") is None
    assert 0 < c.hit_rate < 1


def test_cost_from_usage_and_prices():
    prices = {"m": (1.0, 2.0)}
    assert request_cost(prices, "m", {"prompt_tokens": 1_000_000, "completion_tokens": 500_000}) == 2.0
    assert request_cost(prices, "unknown", {"prompt_tokens": 10}) == 0.0


def test_budget_is_per_month():
    now = [datetime(2026, 1, 31, tzinfo=timezone.utc)]
    s = SpendTracker(now=lambda: now[0])
    s.record("team", {"prompt_tokens": 10}, 5.0)
    assert s.over_budget("team", 5.0)
    assert not s.over_budget("team", None)
    now[0] = datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert not s.over_budget("team", 5.0)
