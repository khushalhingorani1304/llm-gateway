"""Token bucket rate limiter, one bucket per API key.

A bucket holds up to `burst` tokens and refills at `rate_per_min / 60`
tokens per second. Each request takes one token. This allows short bursts
while capping the sustained rate.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class Decision:
    allowed: bool
    remaining: int
    retry_after_s: int


class TokenBucket:
    def __init__(self, rate_per_min: float, burst: int, clock: Callable[[], float] = time.monotonic):
        self.rate = rate_per_min / 60.0
        self.capacity = burst
        self.tokens = float(burst)
        self.clock = clock
        self.updated = clock()

    def take(self, cost: float = 1.0) -> Decision:
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= cost:
            self.tokens -= cost
            return Decision(True, int(self.tokens), 0)
        wait = (cost - self.tokens) / self.rate if self.rate > 0 else 3600
        return Decision(False, 0, max(1, math.ceil(wait)))


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.buckets: dict[str, TokenBucket] = {}

    def take(self, key: str, rate_per_min: float, burst: int) -> Decision:
        bucket = self.buckets.get(key)
        if bucket is None:
            bucket = self.buckets[key] = TokenBucket(rate_per_min, burst, self.clock)
        return bucket.take()
