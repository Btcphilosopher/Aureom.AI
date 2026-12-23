"""HTTP to an inference server: connection reuse, retries for what is worth retrying, and readable errors."""

from __future__ import annotations

import asyncio
import os
import random
from typing import Any

import httpx

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class ModelUnavailable(RuntimeError):
    """The model cannot be reached or refused the request. The message is meant for a person."""


class InferenceClient:
    def __init__(self, base_url: str, api_key_env: str | None, timeout: float, retries: int) -> None:
        self.base_url = base_url.rstrip("/")
        self.retries = retries
        self.timeout = timeout
        self.api_key_env = api_key_env
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _connection(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        # A connection pool belongs to the loop it was made in.
        if self._client is None or self._loop is not loop:
            headers = {}
            if self.api_key_env:
                key = os.environ.get(self.api_key_env)
                if not key:
                    raise ModelUnavailable(f"The environment variable {self.api_key_env} holds no key for the model")
                headers["Authorization"] = f"Bearer {key}"
            timeout = httpx.Timeout(self.timeout, connect=10)
            limits = httpx.Limits(max_connections=64)
            self._client = httpx.AsyncClient(timeout=timeout, headers=headers, limits=limits)
            self._loop = loop
        return self._client

    async def get(self, path: str) -> dict[str, Any]:
        return await self._send("GET", path, None, retries=0)

    async def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._send("POST", path, body, self.retries)

    async def _send(self, method: str, path: str, body: dict | None, retries: int) -> dict[str, Any]:
        client = self._connection()
        for attempt in range(retries + 1):
            wait = min(20.0, 0.5 * 2**attempt) * random.uniform(0.7, 1.3)
            try:
                response = await client.request(method, self.base_url + path, json=body)
            except httpx.TimeoutException as error:
                # The server may still be working on it: a second request would double the load.
                raise ModelUnavailable(f"The model at {self.base_url} did not answer in {self.timeout:g} s") from error
            except httpx.TransportError as error:
                if attempt < retries:
                    await asyncio.sleep(wait)
                    continue
                raise ModelUnavailable(f"There is no model server at {self.base_url} ({error})") from error
            if response.status_code in RETRY_STATUS and attempt < retries:
                header = response.headers.get("retry-after", "")
                await asyncio.sleep(min(60.0, float(header)) if header.isdigit() else wait)
                continue
            if response.is_error:
                raise ModelUnavailable(f"The model at {self.base_url} answered {response.status_code}: {response.text[:300]}")
            try:
                return response.json()
            except ValueError as error:
                raise ModelUnavailable(f"The model at {self.base_url} sent something that is not JSON") from error
        raise AssertionError("unreachable")

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
