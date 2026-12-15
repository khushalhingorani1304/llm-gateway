"""Routes a request across the targets of a route, in order.

For each target:
  - skip it if its provider's circuit breaker is open
  - try it, retrying retryable errors with exponential backoff
  - on success, return; on retryable failure, move to the next target
A non-retryable error (e.g. 400 bad request) is returned immediately,
because another provider would reject the same request.
"""
from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field

from .circuit import CircuitBreaker
from .config import Settings, Target
from .providers import ProviderClient, ProviderError


class NoProviderAvailable(Exception):
    def __init__(self, attempts: list[str]):
        super().__init__("all providers failed")
        self.attempts = attempts


@dataclass
class RouteResult:
    response: dict
    target: Target
    latency_s: float
    attempts: list[str] = field(default_factory=list)


class Router:
    def __init__(self, settings: Settings, clients: dict[str, ProviderClient], sleep=asyncio.sleep):
        self.settings = settings
        self.clients = clients
        self.sleep = sleep
        self.breakers = {
            name: CircuitBreaker(settings.breaker_failures, settings.breaker_cooldown_s) for name in settings.providers
        }

    def targets(self, route: str) -> list[Target]:
        return self.settings.routes[route]

    async def backoff(self, attempt: int) -> None:
        # full jitter: random delay up to base * 2^attempt
        await self.sleep(random.uniform(0, self.settings.backoff_base_s * 2**attempt))

    async def complete(self, route: str, body: dict) -> RouteResult:
        attempts: list[str] = []
        for target in self.targets(route):
            breaker = self.breakers[target.provider]
            if not breaker.allow():
                attempts.append(f"{target.provider}: circuit open")
                continue

            client = self.clients[target.provider]
            for attempt in range(self.settings.max_retries + 1):
                try:
                    data, latency = await client.chat({**body, "model": target.model})
                    breaker.record_success()
                    return RouteResult(data, target, latency, attempts)
                except ProviderError as e:
                    attempts.append(str(e))
                    if not e.retryable:
                        raise
                    breaker.record_failure()
                    if attempt < self.settings.max_retries and breaker.allow():
                        await self.backoff(attempt)
                    else:
                        break
        raise NoProviderAvailable(attempts)
