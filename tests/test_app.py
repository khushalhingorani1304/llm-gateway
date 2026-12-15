import httpx
import pytest

from gateway.app import create_app

from .conftest import completion

AUTH = {"Authorization": "Bearer sk-test"}
BODY = {"model": "fast", "messages": [{"role": "user", "content": "hello"}]}


@pytest.fixture
async def client(settings, transport):
    app = create_app(settings, transport=transport)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
        yield c


async def test_rejects_bad_api_key(client):
    r = await client.post("/v1/chat/completions", json=BODY, headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    assert r.json()["error"]["type"] == "authentication_error"


async def test_unknown_route_and_bad_body(client):
    assert (await client.post("/v1/chat/completions", json={**BODY, "model": "nope"}, headers=AUTH)).status_code == 404
    assert (await client.post("/v1/chat/completions", json={"model": "fast"}, headers=AUTH)).status_code == 400


async def test_completion_is_proxied_and_billed(client, upstream):
    r = await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.status_code == 200
    assert r.json()["choices"][0]["message"]["content"] == "hi"
    assert r.headers["x-provider"] == "primary"
    usage = (await client.get("/v1/usage", headers=AUTH)).json()
    # 100 prompt tokens at $1/M + 50 completion at $2/M
    assert usage["requests"] == 1
    assert usage["cost_usd"] == pytest.approx(0.0002)


async def test_fallback_is_reported_in_headers(client, upstream):
    upstream.on("primary", (500, {}))
    r = await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["x-provider"] == "backup"
    assert r.headers["x-fallbacks"] == "2"


async def test_deterministic_requests_are_cached(client, upstream):
    body = {**BODY, "temperature": 0}
    first = await client.post("/v1/chat/completions", json=body, headers=AUTH)
    second = await client.post("/v1/chat/completions", json=body, headers=AUTH)
    assert first.headers["x-cache"] == "MISS" and second.headers["x-cache"] == "HIT"
    assert second.json() == first.json()
    assert len(upstream.calls) == 1


async def test_sampled_requests_bypass_cache(client, upstream):
    await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    r = await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.headers["x-cache"] == "BYPASS"
    assert len(upstream.calls) == 2


async def test_upstream_client_error_is_passed_through(client, upstream):
    upstream.on("primary", (400, {"error": {"message": "context too long"}}))
    r = await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.status_code == 400
    assert r.json()["error"]["message"] == "context too long"


async def test_all_down_returns_503(client, upstream):
    upstream.on("primary", (500, {}))
    upstream.on("backup", (500, {}))
    r = await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.status_code == 503


async def test_budget_is_enforced(client, upstream):
    upstream.on("primary", (200, completion(prompt_tokens=1_000_000, completion_tokens=0)))  # $1.00
    assert (await client.post("/v1/chat/completions", json=BODY, headers=AUTH)).status_code == 200
    r = await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert r.status_code == 402


async def test_rate_limit(settings, transport):
    from dataclasses import replace

    tight = replace(settings, keys={"sk-test": replace(settings.keys["sk-test"], burst=2, rate_per_min=1)})
    app = create_app(tight, transport=transport)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
        codes = [(await c.post("/v1/chat/completions", json=BODY, headers=AUTH)).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_streaming_passes_events_through_and_bills(client, upstream):
    sse = (
        'data: {"choices":[{"delta":{"content":"He"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"llo"}}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":2}}\n\n'
        "data: [DONE]\n\n"
    )
    upstream.on("primary", (200, sse))
    r = await client.post("/v1/chat/completions", json={**BODY, "stream": True}, headers=AUTH)
    assert r.status_code == 200
    assert '"He"' in r.text and "[DONE]" in r.text
    assert upstream.calls[0][1]["stream_options"] == {"include_usage": True}
    usage = (await client.get("/v1/usage", headers=AUTH)).json()
    assert usage["prompt_tokens"] == 10 and usage["completion_tokens"] == 2


async def test_streaming_falls_back_before_first_byte(client, upstream):
    upstream.on("primary", (503, {}))
    upstream.on("backup", (200, "data: [DONE]\n\n"))
    r = await client.post("/v1/chat/completions", json={**BODY, "stream": True}, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["x-provider"] == "backup"


async def test_health_models_and_metrics(client):
    await client.post("/v1/chat/completions", json=BODY, headers=AUTH)
    assert (await client.get("/health")).json()["providers"] == {"primary": "closed", "backup": "closed"}
    assert (await client.get("/v1/models", headers=AUTH)).json()["data"][0]["id"] == "fast"
    m = (await client.get("/metrics")).text
    assert 'gateway_requests_total{outcome="ok",route="fast"} 1.0' in m
