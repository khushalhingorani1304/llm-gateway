"""HTTP API. OpenAI-compatible, so existing SDKs work by changing base_url.

    POST /v1/chat/completions   "model" is a route name from the config
    GET  /v1/models             available routes
    GET  /v1/usage              this key's spend for the current month
    GET  /health                provider circuit states
    GET  /metrics               Prometheus metrics
"""
from __future__ import annotations

import json
import os
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from prometheus_client import generate_latest

from .cache import TTLCache, cache_key, is_cacheable
from .circuit import OPEN
from .config import ApiKey, Settings, load_settings
from .costs import SpendTracker, request_cost
from .metrics import Metrics
from .providers import ProviderClient, ProviderError
from .ratelimit import RateLimiter
from .router import NoProviderAvailable, Router


def error(status: int, message: str, kind: str, headers: dict | None = None) -> JSONResponse:
    # Same error shape as the OpenAI API, so client SDKs surface it properly
    return JSONResponse({"error": {"message": message, "type": kind}}, status_code=status, headers=headers)


class GatewayError(Exception):
    def __init__(self, response: JSONResponse):
        self.response = response


def create_app(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    http = httpx.AsyncClient(transport=transport, limits=httpx.Limits(max_connections=200, max_keepalive_connections=50))
    clients = {name: ProviderClient(p, http) for name, p in settings.providers.items()}
    router = Router(settings, clients)
    limiter = RateLimiter()
    spend = SpendTracker()
    cache = TTLCache(settings.cache_max_entries, settings.cache_ttl_s)
    metrics = Metrics()

    @asynccontextmanager
    async def lifespan(_app):
        yield
        await http.aclose()

    app = FastAPI(title="LLM Gateway", lifespan=lifespan)
    app.state.router, app.state.cache, app.state.spend = router, cache, spend

    @app.exception_handler(GatewayError)
    async def _gateway_error(_req, exc: GatewayError):
        return exc.response

    def authenticate(authorization: str | None = Header(default=None)) -> ApiKey:
        token = (authorization or "").removeprefix("Bearer ").strip()
        key = settings.keys.get(token)
        if key is None:
            raise GatewayError(error(401, "Invalid API key", "authentication_error"))
        return key

    def record_usage(key: ApiKey, provider: str, model: str, usage: dict | None) -> None:
        cost = request_cost(settings.providers[provider].prices, model, usage)
        spend.record(key.name, usage, cost)
        metrics.tokens.labels(key.name, "prompt").inc((usage or {}).get("prompt_tokens", 0))
        metrics.tokens.labels(key.name, "completion").inc((usage or {}).get("completion_tokens", 0))
        metrics.cost.labels(key.name).inc(cost)

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request, key: ApiKey = Depends(authenticate)):
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return error(400, "Body must be JSON", "invalid_request_error")

        route = body.get("model")
        if route not in settings.routes:
            return error(404, f"Unknown model '{route}'. Available: {', '.join(settings.routes)}", "invalid_request_error")
        if not isinstance(body.get("messages"), list) or not body["messages"]:
            return error(400, "'messages' must be a non-empty list", "invalid_request_error")

        decision = limiter.take(key.key, key.rate_per_min, key.burst)
        if not decision.allowed:
            metrics.requests.labels(route, "rate_limited").inc()
            return error(429, f"Rate limit exceeded. Retry in {decision.retry_after_s}s", "rate_limit_error",
                         {"Retry-After": str(decision.retry_after_s)})
        if spend.over_budget(key.name, key.monthly_budget_usd):
            metrics.requests.labels(route, "over_budget").inc()
            return error(402, "Monthly budget for this key is used up", "budget_exceeded")

        if body.get("stream"):
            return await stream_completion(route, body, key)

        ckey = cache_key(route, body) if is_cacheable(body) else None
        if ckey and (cached := cache.get(ckey)) is not None:
            metrics.cache.labels("hit").inc()
            metrics.requests.labels(route, "cache_hit").inc()
            return JSONResponse(cached, headers={"X-Cache": "HIT"})
        if ckey:
            metrics.cache.labels("miss").inc()

        try:
            result = await router.complete(route, body)
        except ProviderError as e:
            metrics.requests.labels(route, "client_error").inc()
            return JSONResponse(e.body or {"error": {"message": str(e), "type": "upstream_error"}}, status_code=e.status or 502)
        except NoProviderAvailable as e:
            metrics.requests.labels(route, "unavailable").inc()
            return error(503, "All providers for this route are unavailable: " + "; ".join(e.attempts), "upstream_unavailable")
        finally:
            for name, b in router.breakers.items():
                metrics.circuit_open.labels(name).set(1 if b.state == OPEN else 0)

        provider = result.target.provider
        metrics.provider_calls.labels(provider, "ok").inc()
        metrics.latency.labels(provider).observe(result.latency_s)
        metrics.requests.labels(route, "ok").inc()
        record_usage(key, provider, result.target.model, result.response.get("usage"))

        if ckey:
            cache.set(ckey, result.response)
        return JSONResponse(
            result.response,
            headers={"X-Cache": "MISS" if ckey else "BYPASS", "X-Provider": provider, "X-Fallbacks": str(len(result.attempts))},
        )

    async def stream_completion(route: str, body: dict, key: ApiKey):
        """Falls back between providers until one starts streaming, then
        passes server-sent events through unchanged. Usage is requested
        from the provider so streamed calls are still billed."""
        attempts: list[str] = []
        stack = AsyncExitStack()
        for target in router.targets(route):
            breaker = router.breakers[target.provider]
            if not breaker.allow():
                attempts.append(f"{target.provider}: circuit open")
                continue
            upstream_body = {**body, "model": target.model, "stream_options": {"include_usage": True}}
            try:
                res = await stack.enter_async_context(clients[target.provider].stream(upstream_body))
            except ProviderError as e:
                attempts.append(str(e))
                if not e.retryable:
                    return JSONResponse(e.body or {"error": {"message": str(e)}}, status_code=e.status or 502)
                breaker.record_failure()
                continue
            breaker.record_success()
            metrics.requests.labels(route, "ok").inc()
            return StreamingResponse(
                relay(res, stack, key, target),
                media_type="text/event-stream",
                headers={"X-Provider": target.provider, "X-Fallbacks": str(len(attempts))},
            )
        await stack.aclose()
        metrics.requests.labels(route, "unavailable").inc()
        return error(503, "All providers for this route are unavailable: " + "; ".join(attempts), "upstream_unavailable")

    async def relay(res: httpx.Response, stack: AsyncExitStack, key: ApiKey, target):
        usage = None
        try:
            async for line in res.aiter_lines():
                if line.startswith("data: {"):
                    try:
                        usage = json.loads(line[6:]).get("usage") or usage
                    except json.JSONDecodeError:
                        pass
                yield line + "\n"
        finally:
            await stack.aclose()
            record_usage(key, target.provider, target.model, usage)

    @app.get("/v1/models")
    async def models(_key: ApiKey = Depends(authenticate)):
        return {"object": "list", "data": [{"id": r, "object": "model", "owned_by": "gateway"} for r in settings.routes]}

    @app.get("/v1/usage")
    async def usage(key: ApiKey = Depends(authenticate)):
        return {"key": key.name, **spend.summary(key.name), "budget_usd": key.monthly_budget_usd}

    @app.get("/health")
    async def health():
        return {"status": "ok", "providers": {n: b.state for n, b in router.breakers.items()}, "cache_hit_rate": round(cache.hit_rate, 3)}

    @app.get("/metrics")
    async def prometheus():
        return PlainTextResponse(generate_latest(metrics.registry).decode(), media_type="text/plain; version=0.0.4")

    return app


def app_from_env() -> FastAPI:
    """Entry point for uvicorn: `uvicorn gateway.app:app_from_env --factory`."""
    return create_app(load_settings(os.environ.get("GATEWAY_CONFIG", "gateway.yaml")))
