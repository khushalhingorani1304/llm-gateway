# LLM Gateway

> **Status: in progress.** Design is below; implementation is landing in stages.

A self-hosted HTTP gateway that sits between applications and LLM providers. Apps call one OpenAI-compatible endpoint; the gateway handles provider failures, rate limits, caching and cost tracking.

## Planned scope

- **One API, many providers:** OpenAI-compatible `/v1/chat/completions` in front of OpenAI, Groq and local Ollama
- **Fallback and retries:** retry on 429/5xx with backoff; circuit breaker per provider; fall back to the next provider in a route
- **Rate limits and budgets:** token-bucket limits and monthly spend caps per API key
- **Caching:** exact-match response cache, then semantic cache (embedding similarity) with measured hit rate
- **Streaming:** server-sent events passed through without buffering
- **Observability:** request logs with latency, tokens and cost; Prometheus metrics
- **Load testing:** k6 scripts, with p50/p99 latency overhead reported in this README

## Stack

Python · FastAPI · httpx · Redis · Docker
