"""HTTP layer: one shared httpx.AsyncClient, rate limiting, signing and error mapping."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal
from typing import Any

import httpx

from btcturk_global.auth import Signer
from btcturk_global.errors import ApiError, ConfigError, TransportError, error_from_response
from btcturk_global.ratelimit import RateLimiter

DEFAULT_BASE_URL = "https://api.global.btcturk.com"
DEFAULT_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
# httpx closes idle connections after 5 s by default; a new TLS handshake costs
# roughly half of a request, so keep connections around longer.
DEFAULT_KEEPALIVE_EXPIRY = 30.0

QueryParams = Mapping[str, str | int | list[str] | None]


class Transport:
    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        signer: Signer | None = None,
        limiter: RateLimiter | None = None,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        keepalive_expiry: float = DEFAULT_KEEPALIVE_EXPIRY,
        http2: bool = True,
        max_429_retries: int = 2,
        max_retry_after: float = 5.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._signer = signer
        self._limiter = limiter if limiter is not None else RateLimiter()
        self._max_429_retries = max_429_retries
        self._max_retry_after = max_retry_after
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            base_url=base_url,
            http2=http2,
            timeout=timeout,
            limits=httpx.Limits(keepalive_expiry=keepalive_expiry),
            headers={"Accept": "application/json"},
        )

    @property
    def has_credentials(self) -> bool:
        return self._signer is not None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: QueryParams | None = None,
        body: Any = None,
        auth: bool = False,
        envelope: bool = True,
        client_id: str | None = None,
    ) -> Any:
        """Send a request and return the parsed JSON (`data` for enveloped endpoints).

        Numbers are parsed as Decimal so no precision is lost.
        """
        if auth and self._signer is None:
            raise ConfigError("this endpoint needs an API key and secret")
        query = {key: value for key, value in (params or {}).items() if value is not None}
        content = json.dumps(body, separators=(",", ":")).encode() if body is not None else None

        retries = 0
        while True:
            response = await self._send(method, path, query, content, auth, client_id)
            if response.status_code == 429 and retries < self._max_429_retries:
                error = error_from_response(429, response.headers, response.content)
                retry_after = getattr(error, "retry_after", None)
                if retry_after is not None and retry_after <= self._max_retry_after:
                    retries += 1
                    await self._sleep(retry_after)
                    continue
                raise error
            break

        if response.status_code >= 400:
            raise error_from_response(response.status_code, response.headers, response.content)
        if not response.content.strip():
            return None
        parsed = json.loads(response.content, parse_float=Decimal)
        if not envelope:
            return parsed
        if not isinstance(parsed, dict) or "success" not in parsed:
            raise ApiError(response.status_code, message="expected a success/code/data envelope", data=parsed)
        if not parsed["success"]:
            raise ApiError(
                response.status_code,
                code=parsed.get("code"),
                message=parsed.get("message"),
                data=parsed.get("data"),
            )
        return parsed.get("data")

    async def _send(
        self,
        method: str,
        path: str,
        query: Mapping[str, Any],
        content: bytes | None,
        auth: bool,
        client_id: str | None,
    ) -> httpx.Response:
        await self._limiter.acquire()
        headers: dict[str, str] = {}
        if content is not None:
            headers["Content-Type"] = "application/json"
        if auth:
            # Signed after the limiter wait so the stamp is fresh when it reaches the server.
            assert self._signer is not None
            headers.update(self._signer.headers())
        try:
            return await self._client.request(method, path, params=query, content=content, headers=headers)
        except httpx.TimeoutException as exc:
            raise TransportError(f"{method} {path} timed out", client_id=client_id) from exc
        except httpx.TransportError as exc:
            raise TransportError(f"{method} {path} failed: {exc}", client_id=client_id) from exc
