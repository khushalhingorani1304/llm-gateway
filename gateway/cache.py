"""Exact-match response cache with TTL and LRU eviction.

Only deterministic requests are cached (temperature 0, no streaming), since
caching a sampled answer would silently remove the randomness the caller
asked for. The key is a hash of the fields that affect the output, with
JSON keys sorted so field order doesn't matter.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import OrderedDict
from typing import Any, Callable

# Fields that change what the model returns
KEY_FIELDS = ("messages", "temperature", "top_p", "max_tokens", "stop", "response_format", "tools", "tool_choice", "seed")


def is_cacheable(body: dict) -> bool:
    return not body.get("stream") and body.get("temperature", 1) == 0 and body.get("n", 1) == 1


def cache_key(route: str, body: dict) -> str:
    material = {"route": route, **{k: body.get(k) for k in KEY_FIELDS}}
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class TTLCache:
    def __init__(self, max_entries: int = 5000, ttl_s: float = 600, clock: Callable[[], float] = time.monotonic):
        self.max_entries = max_entries
        self.ttl_s = ttl_s
        self.clock = clock
        self.items: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:
        entry = self.items.get(key)
        if entry is None or entry[0] < self.clock():
            if entry is not None:
                del self.items[key]
            self.misses += 1
            return None
        self.items.move_to_end(key)
        self.hits += 1
        return entry[1]

    def set(self, key: str, value: Any) -> None:
        self.items[key] = (self.clock() + self.ttl_s, value)
        self.items.move_to_end(key)
        while len(self.items) > self.max_entries:
            self.items.popitem(last=False)

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0
