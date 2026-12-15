import httpx
import pytest

from gateway.providers import ProviderClient, ProviderError
from gateway.router import NoProviderAvailable, Router

from .conftest import completion

BODY = {"messages": [{"role": "user", "content": "hi"}]}


async def no_sleep(_):
    return None


def make_router(settings, transport):
    http = httpx.AsyncClient(transport=transport)
    clients = {name: ProviderClient(p, http) for name, p in settings.providers.items()}
    return Router(settings, clients, sleep=no_sleep)


async def test_uses_first_provider_and_rewrites_model(settings, transport, upstream):
    r = await make_router(settings, transport).complete("fast", BODY)
    assert r.target.provider == "primary"
    assert upstream.calls[0][1]["model"] == "small"


async def test_retries_then_falls_back(settings, transport, upstream):
    upstream.on("primary", (503, {"error": "down"}))
    r = await make_router(settings, transport).complete("fast", BODY)
    assert r.target.provider == "backup"
    hosts = [h for h, _ in upstream.calls]
    assert hosts == ["primary", "primary", "backup"]  # 1 try + 1 retry, then fallback
    assert upstream.calls[-1][1]["model"] == "small-b"


async def test_retry_succeeds_on_same_provider(settings, transport, upstream):
    upstream.on("primary", (429, {}), (200, completion()))
    r = await make_router(settings, transport).complete("fast", BODY)
    assert r.target.provider == "primary"
    assert len(upstream.calls) == 2


async def test_client_errors_are_not_retried_or_failed_over(settings, transport, upstream):
    upstream.on("primary", (400, {"error": {"message": "bad request"}}))
    with pytest.raises(ProviderError) as e:
        await make_router(settings, transport).complete("fast", BODY)
    assert e.value.status == 400
    assert len(upstream.calls) == 1


async def test_timeouts_fail_over(settings, transport, upstream):
    upstream.on("primary", (0, httpx.ReadTimeout("slow")))
    r = await make_router(settings, transport).complete("fast", BODY)
    assert r.target.provider == "backup"


async def test_open_circuit_skips_provider(settings, transport, upstream):
    router = make_router(settings, transport)
    upstream.on("primary", (500, {}))
    await router.complete("fast", BODY)  # 2 failures -> primary circuit opens
    upstream.calls.clear()
    r = await router.complete("fast", BODY)
    assert r.target.provider == "backup"
    assert [h for h, _ in upstream.calls] == ["backup"]
    assert "circuit open" in r.attempts[0]


async def test_all_providers_down(settings, transport, upstream):
    upstream.on("primary", (500, {}))
    upstream.on("backup", (502, {}))
    with pytest.raises(NoProviderAvailable) as e:
        await make_router(settings, transport).complete("fast", BODY)
    assert len(e.value.attempts) == 4
