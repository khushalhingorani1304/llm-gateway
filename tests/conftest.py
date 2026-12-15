import httpx
import pytest

from gateway.config import parse_settings

RAW = {
    "providers": {
        "primary": {"base_url": "http://primary/v1", "api_key": "pk", "prices": {"small": [1.0, 2.0]}},
        "backup": {"base_url": "http://backup/v1", "prices": {"small-b": [0.5, 1.0]}},
    },
    "routes": {
        "fast": [{"provider": "primary", "model": "small"}, {"provider": "backup", "model": "small-b"}],
    },
    "keys": {"sk-test": {"name": "tester", "rate_per_min": 600, "burst": 100, "monthly_budget_usd": 1.0}},
    "settings": {"max_retries": 1, "backoff_base_s": 0, "breaker_failures": 2, "breaker_cooldown_s": 60},
}


def completion(text="hi", model="small", prompt_tokens=100, completion_tokens=50):
    return {
        "id": "cmpl-1",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": prompt_tokens + completion_tokens},
    }


class Upstream:
    """Scriptable fake providers. Each host has a list of responses
    (status, json) consumed in order; the last one repeats."""

    def __init__(self):
        self.script: dict[str, list] = {}
        self.calls: list[tuple[str, dict]] = []

    def on(self, host, *responses):
        self.script[host] = list(responses)

    def handler(self, request: httpx.Request) -> httpx.Response:
        import json

        host = request.url.host
        body = json.loads(request.content)
        self.calls.append((host, body))
        queue = self.script.get(host) or [(200, completion(model=body["model"]))]
        status, payload = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(payload, Exception):
            raise payload
        if isinstance(payload, (bytes, str)):
            return httpx.Response(status, content=payload, headers={"content-type": "text/event-stream"})
        return httpx.Response(status, json=payload)


@pytest.fixture
def settings():
    return parse_settings(RAW, env={})


@pytest.fixture
def upstream():
    return Upstream()


@pytest.fixture
def transport(upstream):
    return httpx.MockTransport(upstream.handler)
