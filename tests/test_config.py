import pytest

from gateway.config import ConfigError, parse_settings

RAW = {
    "providers": {
        "openai": {"base_url": "https://api.openai.com/v1/", "api_key_env": "OPENAI_API_KEY", "prices": {"gpt-4o-mini": [0.15, 0.6]}},
        "local": {"base_url": "http://localhost:11434/v1"},
    },
    "routes": {"fast": [{"provider": "local", "model": "llama3.1"}, {"provider": "openai", "model": "gpt-4o-mini"}]},
    "keys": {"sk-a": {"name": "team-a", "rate_per_min": 30, "burst": 5, "monthly_budget_usd": 10}},
}


def test_parses_providers_routes_and_keys():
    s = parse_settings(RAW, env={"OPENAI_API_KEY": "secret"})
    assert s.providers["openai"].base_url == "https://api.openai.com/v1"
    assert s.providers["openai"].api_key == "secret"
    assert s.providers["openai"].prices["gpt-4o-mini"] == (0.15, 0.6)
    assert [t.provider for t in s.routes["fast"]] == ["local", "openai"]
    assert s.keys["sk-a"].monthly_budget_usd == 10


def test_unknown_provider_in_route_is_rejected():
    raw = {**RAW, "routes": {"x": [{"provider": "nope", "model": "m"}]}}
    with pytest.raises(ConfigError, match="unknown provider"):
        parse_settings(raw, env={})


def test_requires_at_least_one_key():
    with pytest.raises(ConfigError, match="API key"):
        parse_settings({**RAW, "keys": {}}, env={})
