"""Gateway configuration, loaded from a YAML file.

Example (see gateway.example.yaml):

    providers:
      openai:
        base_url: https://api.openai.com/v1
        api_key_env: OPENAI_API_KEY
        prices: {gpt-4o-mini: [0.15, 0.60]}   # USD per 1M input / output tokens
    routes:
      fast: [{provider: groq, model: llama-3.1-8b-instant}, {provider: openai, model: gpt-4o-mini}]
    keys:
      sk-team-a: {name: team-a, rate_per_min: 60, burst: 20, monthly_budget_usd: 50}
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key: str | None = None
    timeout_s: float = 60.0
    # model -> (input price, output price) in USD per 1M tokens
    prices: dict[str, tuple[float, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class Target:
    provider: str
    model: str


@dataclass(frozen=True)
class ApiKey:
    key: str
    name: str
    rate_per_min: float = 60
    burst: int = 20
    monthly_budget_usd: float | None = None


@dataclass(frozen=True)
class Settings:
    providers: dict[str, Provider]
    routes: dict[str, list[Target]]
    keys: dict[str, ApiKey]
    max_retries: int = 2
    backoff_base_s: float = 0.25
    breaker_failures: int = 5
    breaker_cooldown_s: float = 30.0
    cache_ttl_s: float = 600.0
    cache_max_entries: int = 5000


class ConfigError(ValueError):
    pass


def parse_settings(raw: dict, env: dict[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env

    providers = {}
    for name, p in (raw.get("providers") or {}).items():
        if "base_url" not in p:
            raise ConfigError(f"provider '{name}' needs a base_url")
        providers[name] = Provider(
            name=name,
            base_url=p["base_url"].rstrip("/"),
            api_key=env.get(p["api_key_env"]) if p.get("api_key_env") else p.get("api_key"),
            timeout_s=float(p.get("timeout_s", 60)),
            prices={m: (float(v[0]), float(v[1])) for m, v in (p.get("prices") or {}).items()},
        )

    routes = {}
    for alias, targets in (raw.get("routes") or {}).items():
        if not targets:
            raise ConfigError(f"route '{alias}' has no targets")
        routes[alias] = []
        for t in targets:
            if t["provider"] not in providers:
                raise ConfigError(f"route '{alias}' uses unknown provider '{t['provider']}'")
            routes[alias].append(Target(provider=t["provider"], model=t["model"]))

    keys = {}
    for key, k in (raw.get("keys") or {}).items():
        keys[key] = ApiKey(
            key=key,
            name=k.get("name", key[:8]),
            rate_per_min=float(k.get("rate_per_min", 60)),
            burst=int(k.get("burst", 20)),
            monthly_budget_usd=k.get("monthly_budget_usd"),
        )
    if not keys:
        raise ConfigError("at least one API key must be configured")

    opts = raw.get("settings") or {}
    return Settings(providers=providers, routes=routes, keys=keys, **opts)


def load_settings(path: str | Path) -> Settings:
    with open(path, encoding="utf-8") as f:
        return parse_settings(yaml.safe_load(f) or {})
