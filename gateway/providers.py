"""HTTP client for one OpenAI-compatible provider."""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx

from .config import Provider


class ProviderError(Exception):
    """A failed provider call. `retryable` errors may succeed on another try
    or another provider (timeouts, 429, 5xx); the rest are the caller's
    fault (bad request, unknown model) and are returned as-is."""

    def __init__(self, provider: str, message: str, status: int | None = None, retryable: bool = True, body: dict | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status
        self.retryable = retryable
        self.body = body


def _is_retryable(status: int) -> bool:
    return status == 429 or status >= 500


class ProviderClient:
    def __init__(self, provider: Provider, http: httpx.AsyncClient):
        self.provider = provider
        self.http = http

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.provider.api_key:
            h["Authorization"] = f"Bearer {self.provider.api_key}"
        return h

    def _url(self) -> str:
        return f"{self.provider.base_url}/chat/completions"

    async def chat(self, body: dict) -> tuple[dict, float]:
        """Returns (response json, latency in seconds)."""
        started = time.perf_counter()
        try:
            res = await self.http.post(self._url(), json=body, headers=self._headers(), timeout=self.provider.timeout_s)
        except httpx.TimeoutException:
            raise ProviderError(self.provider.name, "timed out")
        except httpx.HTTPError as e:
            raise ProviderError(self.provider.name, f"connection failed: {e.__class__.__name__}")

        latency = time.perf_counter() - started
        if res.status_code >= 400:
            raise ProviderError(
                self.provider.name,
                f"HTTP {res.status_code}",
                status=res.status_code,
                retryable=_is_retryable(res.status_code),
                body=_safe_json(res),
            )
        return res.json(), latency

    @asynccontextmanager
    async def stream(self, body: dict) -> AsyncIterator[httpx.Response]:
        """Opens a streaming request. Raises ProviderError before yielding if
        the provider refuses, so the router can still fall back; once this
        yields, bytes are flowing to the client and fallback is no longer
        possible."""
        req = self.http.build_request("POST", self._url(), json=body, headers=self._headers(), timeout=self.provider.timeout_s)
        try:
            res = await self.http.send(req, stream=True)
        except httpx.TimeoutException:
            raise ProviderError(self.provider.name, "timed out")
        except httpx.HTTPError as e:
            raise ProviderError(self.provider.name, f"connection failed: {e.__class__.__name__}")
        try:
            if res.status_code >= 400:
                await res.aread()
                raise ProviderError(self.provider.name, f"HTTP {res.status_code}", status=res.status_code,
                                    retryable=_is_retryable(res.status_code), body=_safe_json(res))
            yield res
        finally:
            await res.aclose()


def _safe_json(res: httpx.Response) -> dict | None:
    try:
        return res.json()
    except ValueError:
        return None
