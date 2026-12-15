"""Prometheus metrics. Each app instance gets its own registry so tests
(and multiple apps in one process) don't collide."""
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


class Metrics:
    def __init__(self):
        self.registry = CollectorRegistry()
        self.requests = Counter("gateway_requests_total", "Requests by route and outcome", ["route", "outcome"], registry=self.registry)
        self.provider_calls = Counter("gateway_provider_calls_total", "Upstream calls by provider and result", ["provider", "result"], registry=self.registry)
        self.latency = Histogram(
            "gateway_upstream_latency_seconds", "Upstream latency by provider", ["provider"],
            buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30), registry=self.registry,
        )
        self.tokens = Counter("gateway_tokens_total", "Tokens by key and direction", ["key", "direction"], registry=self.registry)
        self.cost = Counter("gateway_cost_usd_total", "Spend in USD by key", ["key"], registry=self.registry)
        self.cache = Counter("gateway_cache_total", "Cache lookups", ["result"], registry=self.registry)
        self.circuit_open = Gauge("gateway_circuit_open", "1 if the provider's circuit is open", ["provider"], registry=self.registry)
