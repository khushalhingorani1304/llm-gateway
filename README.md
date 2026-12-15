# LLM Gateway

A self-hosted HTTP gateway between your apps and LLM providers. Apps call one **OpenAI-compatible** endpoint; the gateway handles provider outages, rate limits, budgets, caching and metrics. Existing OpenAI SDKs work by changing `base_url`.

```
 app ──► /v1/chat/completions ──► auth ─► rate limit ─► budget ─► cache ─┐
                                                                         ▼
                                     route "fast": [groq, openai, ...]  router
                                                                         │
                         ┌───────────── circuit open? skip ◄─────────────┤
                         ▼                                               │
                    try provider ── 429/5xx/timeout ─► retry w/ backoff ─┘
                         │                    └─ still failing ─► next provider
                         ▼
               response + X-Provider / X-Fallbacks / X-Cache headers,
               tokens + cost recorded per key, Prometheus metrics
```

## Features

- **One API, many providers.** Any OpenAI-compatible provider (OpenAI, Groq, OpenRouter, local Ollama). Clients ask for a *route* name; each route is an ordered list of provider + model targets.
- **Retries and fallback.** Timeouts, 429s and 5xx are retried with jittered exponential backoff, then the next provider in the route is tried. Client errors (400, unknown model) are returned immediately, because another provider would reject them too.
- **Circuit breaker per provider.** After N consecutive failures a provider is skipped for a cooldown period, then a single trial request decides whether it is back (closed → open → half-open).
- **Streaming with fallback.** SSE is passed through unbuffered. Fallback works up until the first byte is sent; after that the stream belongs to that provider. Usage is requested from the provider so streamed calls are still billed.
- **Rate limits and budgets per API key.** Token bucket (bursts allowed, sustained rate capped) and a monthly USD budget computed from reported token usage × configured prices. Over-budget keys get `402` before any provider is called.
- **Response cache.** Exact-match TTL/LRU cache for deterministic requests only (`temperature: 0`, not streaming); sampled requests are never served from cache.
- **Observability.** `/metrics` (Prometheus): requests by outcome, upstream latency histogram per provider, tokens and cost per key, cache hits, circuit state. `/health` shows each provider's circuit.
- **OpenAI-shaped errors**, so SDKs raise the right exception types.

## Performance

`bench/run.py` starts a mock provider that answers in a fixed 50 ms, then sends the same load directly to it and through the gateway (unique prompts, so no cache hits). Measured on a Windows laptop, single uvicorn worker, 1,000 requests:

| Concurrency | | p50 (ms) | p95 (ms) | p99 (ms) | req/s |
| --- | --- | --- | --- | --- | --- |
| 1 | Direct | 61.8 | 78.1 | 79.8 | 17 |
| 1 | Through gateway | 62.1 | 78.6 | 79.8 | 16 |
| 10 | Direct | 70.3 | 93.2 | 105.9 | 137 |
| 10 | Through gateway | 75.0 | 93.0 | 99.5 | 130 |

The gateway adds **under 5 ms at p50** and nothing measurable at p99, which is small next to real model latency (hundreds of ms to seconds). At higher concurrency on this machine the single-worker mock provider becomes the bottleneck, so those numbers measure the mock rather than the gateway. Windows timer resolution (~15 ms) also explains why the 50 ms mock measures ~62 ms.

```bash
python bench/run.py --requests 1000 --concurrency 10
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp gateway.example.yaml gateway.yaml                # add routes, keys, prices
export GROQ_API_KEY=...                             # whichever providers you use
uvicorn gateway.app:app_from_env --factory --port 8080
```

Or with Docker: `docker compose up --build`.

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8080/v1", api_key="sk-gw-dev-change-me")
reply = client.chat.completions.create(model="fast", messages=[{"role": "user", "content": "Hello"}])
```

## API

| Method | Path | |
| --- | --- | --- |
| POST | `/v1/chat/completions` | `model` is a route name. Supports `stream: true` |
| GET | `/v1/models` | Routes available to the key |
| GET | `/v1/usage` | This key's requests, tokens and spend for the month |
| GET | `/health` | Circuit state per provider, cache hit rate |
| GET | `/metrics` | Prometheus metrics |

Response headers: `X-Provider` (who answered), `X-Fallbacks` (failed attempts before that), `X-Cache` (`HIT` / `MISS` / `BYPASS`).

## Design notes

- **Why fail fast on 4xx:** a malformed request fails everywhere; retrying it burns latency and money, and failing over would hide the bug from the caller.
- **Why jittered backoff:** if a provider hiccups, many clients retrying on the same schedule hit it again at the same moment. Random delays spread them out.
- **Why only cache `temperature: 0`:** a cached answer to a sampled request would quietly remove the variety the caller asked for.
- **State is in-process** (rate buckets, spend, cache, breakers). That keeps one instance simple and fast; running several instances would move these to Redis behind the same interfaces.

## Tests

```bash
pytest
```

35 tests, with providers faked by `httpx.MockTransport`: config validation, token bucket, circuit breaker transitions, cache TTL/LRU, cost and monthly budgets, retry-then-fallback ordering, no retry on 4xx, timeouts, skipping open circuits, all-providers-down, auth, rate limiting, caching, streaming pass-through, streaming fallback, billing of streamed calls, and metrics.
