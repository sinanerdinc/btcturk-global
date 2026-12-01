from collections.abc import AsyncIterator
from decimal import Decimal

import httpx
import pytest
import respx

from btcturk_global.auth import Signer, StampGenerator
from btcturk_global.errors import (
    ApiError,
    AuthenticationError,
    ConfigError,
    RateLimitError,
    TransportError,
)
from btcturk_global.ratelimit import RateLimiter
from btcturk_global.transport import Transport

from .conftest import API_KEY, API_SECRET


class Sleeper:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def sleeper() -> Sleeper:
    return Sleeper()


@pytest.fixture
async def transport(sleeper: Sleeper) -> AsyncIterator[Transport]:
    signer = Signer(API_KEY, API_SECRET, stamps=StampGenerator())
    t = Transport(signer=signer, limiter=RateLimiter(enabled=False), sleep=sleeper)
    yield t
    await t.aclose()


async def test_envelope_returns_data(api: respx.MockRouter, transport: Transport) -> None:
    api.get("/x").respond(200, json={"success": True, "message": None, "code": 0, "data": {"a": 1}})

    assert await transport.request("GET", "/x") == {"a": 1}


async def test_unsuccessful_envelope_with_200_raises(api: respx.MockRouter, transport: Transport) -> None:
    api.get("/x").respond(200, json={"success": False, "message": "SOMETHING", "code": 1234})

    with pytest.raises(ApiError) as info:
        await transport.request("GET", "/x")

    assert info.value.code == 1234


async def test_raw_response_without_envelope(api: respx.MockRouter, transport: Transport) -> None:
    api.get("/x").respond(200, json=[{"id": 1}])

    assert await transport.request("GET", "/x", envelope=False) == [{"id": 1}]


async def test_numbers_parsed_as_decimal(api: respx.MockRouter, transport: Transport) -> None:
    api.get("/x").respond(200, content=b'{"success":true,"code":0,"data":{"v":-0.839331321105177617831437200}}')

    data = await transport.request("GET", "/x")

    assert data["v"] == Decimal("-0.839331321105177617831437200")


async def test_400_envelope_error(api: respx.MockRouter, transport: Transport) -> None:
    api.get("/x").respond(400, json={"data": None, "success": False, "message": "PAIR_NOT_FOUND_ERROR", "code": 1027})

    with pytest.raises(ApiError) as info:
        await transport.request("GET", "/x")

    assert (info.value.status_code, info.value.code) == (400, 1027)


async def test_401_without_body(api: respx.MockRouter, transport: Transport) -> None:
    api.get("/x").respond(401)

    with pytest.raises(AuthenticationError):
        await transport.request("GET", "/x", auth=True)


async def test_502_html_body(api: respx.MockRouter, transport: Transport) -> None:
    api.get("/x").respond(502, text="<html>Bad Gateway</html>")

    with pytest.raises(ApiError) as info:
        await transport.request("GET", "/x")

    assert info.value.status_code == 502


async def test_429_short_retry_after_is_retried_and_resigned(
    api: respx.MockRouter, transport: Transport, sleeper: Sleeper
) -> None:
    route = api.get("/x")
    route.side_effect = [
        httpx.Response(429, headers={"Retry-After": "1"}, json={"success": False, "message": "TOO_MANY_REQUESTS", "code": 8018}),
        httpx.Response(200, json={"success": True, "code": 0, "data": "ok"}),
    ]

    assert await transport.request("GET", "/x", auth=True) == "ok"

    assert sleeper.calls == [1.0]
    stamps = [call.request.headers["X-Stamp"] for call in route.calls]
    signatures = [call.request.headers["X-Signature"] for call in route.calls]
    assert stamps[0] != stamps[1]
    assert signatures[0] != signatures[1]


async def test_429_long_retry_after_raises_immediately(
    api: respx.MockRouter, transport: Transport, sleeper: Sleeper
) -> None:
    route = api.get("/x").respond(429, headers={"Retry-After": "52"})

    with pytest.raises(RateLimitError) as info:
        await transport.request("GET", "/x")

    assert info.value.retry_after == 52.0
    assert sleeper.calls == []
    assert route.call_count == 1


async def test_429_gives_up_after_two_retries(api: respx.MockRouter, transport: Transport, sleeper: Sleeper) -> None:
    route = api.get("/x").respond(429, headers={"Retry-After": "0"})

    with pytest.raises(RateLimitError):
        await transport.request("GET", "/x")

    assert route.call_count == 3
    assert sleeper.calls == [0.0, 0.0]


async def test_429_without_retry_after_raises(api: respx.MockRouter, transport: Transport, sleeper: Sleeper) -> None:
    route = api.get("/x").respond(429)

    with pytest.raises(RateLimitError):
        await transport.request("GET", "/x")

    assert route.call_count == 1


async def test_5xx_not_retried(api: respx.MockRouter, transport: Transport) -> None:
    route = api.get("/x").respond(503, json={"data": None, "success": False, "message": "INTERNAL_ERROR", "code": 500})

    with pytest.raises(ApiError):
        await transport.request("GET", "/x")

    assert route.call_count == 1


async def test_timeout_carries_client_id(api: respx.MockRouter, transport: Transport) -> None:
    api.post("/x").mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(TransportError) as info:
        await transport.request("POST", "/x", body={"a": 1}, auth=True, client_id="cid-1")

    assert info.value.client_id == "cid-1"


async def test_connection_error_wrapped(api: respx.MockRouter, transport: Transport) -> None:
    route = api.get("/x").mock(side_effect=httpx.ConnectError("refused"))

    with pytest.raises(TransportError):
        await transport.request("GET", "/x")

    assert route.call_count == 1


async def test_auth_without_signer_rejected() -> None:
    t = Transport()
    try:
        with pytest.raises(ConfigError):
            await t.request("GET", "/x", auth=True)
    finally:
        await t.aclose()


async def test_public_request_has_no_auth_headers(api: respx.MockRouter, transport: Transport) -> None:
    route = api.get("/x").respond(200, json={"success": True, "code": 0, "data": None})

    await transport.request("GET", "/x")

    assert "X-PCK" not in route.calls.last.request.headers


async def test_repeated_query_keys_and_none_dropped(api: respx.MockRouter, transport: Transport) -> None:
    route = api.get("/x").respond(200, json={"success": True, "code": 0, "data": None})

    await transport.request("GET", "/x", params={"type": ["buy", "sell"], "symbol": None, "limit": 5})

    assert route.calls.last.request.url.query == b"type=buy&type=sell&limit=5"


async def test_json_body_and_content_type(api: respx.MockRouter, transport: Transport) -> None:
    route = api.delete("/x").respond(200, json={"success": True, "code": 0, "data": None})

    await transport.request("DELETE", "/x", body={"id": [1, 2]}, auth=True)

    request = route.calls.last.request
    assert request.content == b'{"id":[1,2]}'
    assert request.headers["Content-Type"] == "application/json"


async def test_signature_created_after_limiter_wait(api: respx.MockRouter) -> None:
    clock = {"now": 1000.0}

    class SlowLimiter(RateLimiter):
        async def acquire(self) -> None:
            clock["now"] = 2000.0

    signer = Signer(API_KEY, API_SECRET, stamps=StampGenerator(clock=lambda: clock["now"]))
    t = Transport(signer=signer, limiter=SlowLimiter())
    route = api.get("/x").respond(200, json={"success": True, "code": 0, "data": None})
    try:
        await t.request("GET", "/x", auth=True)
    finally:
        await t.aclose()

    assert route.calls.last.request.headers["X-Stamp"] == "2000000"


async def test_keepalive_and_http2_configured() -> None:
    t = Transport(keepalive_expiry=42.0)
    try:
        pool = t._client._transport._pool  # type: ignore[attr-defined]
        assert pool._keepalive_expiry == 42.0
        assert pool._http2 is True
    finally:
        await t.aclose()
