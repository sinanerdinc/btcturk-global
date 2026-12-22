from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import SecretStr
from websockets.asyncio.server import ServerConnection

from btcturk_global import mcp_server
from btcturk_global.client import BtcTurkClient
from btcturk_global.config import Settings
from btcturk_global.errors import ConfigError
from btcturk_global.mcp_server import LiveData, create_server
from btcturk_global.ws import BtcTurkWebSocket

from .conftest import API_KEY, API_SECRET, fixture_bytes
from .fakes import FakeFeed, eventually, snapshot, ticker_message


def text_of(result: CallToolResult) -> str:
    content = result.content[0]
    assert isinstance(content, TextContent)
    return content.text


def hints(tool: Any) -> ToolAnnotations:
    assert tool.annotations is not None
    return tool.annotations


PUBLIC_TOOLS = {
    "get_tickers",
    "get_order_book",
    "get_recent_trades",
    "get_exchange_info",
    "get_reference_data",
    "get_live_ticker",
    "get_live_order_book",
}
PRIVATE_TOOLS = {
    "get_balances",
    "get_open_orders",
    "get_all_orders",
    "get_order",
    "get_trade_history",
    "get_crypto_transactions",
    "get_deposit_addresses",
    "get_withdrawal_addresses",
    "get_withdrawal",
    "get_trade_volumes",
}
TRADING_TOOLS = {"preview_order", "submit_order", "cancel_order", "cancel_orders"}
WITHDRAWAL_TOOLS = {"preview_withdrawal", "create_withdrawal"}


def settings(
    credentials: bool = True,
    trading: bool = False,
    withdrawals: bool = False,
    **overrides: Any,
) -> Settings:
    values: dict[str, Any] = {"max_order_value": Decimal("1000")} if trading else {}
    values.update(overrides)
    return Settings(
        api_key=API_KEY if credentials else None,
        api_secret=SecretStr(API_SECRET) if credentials else None,
        allow_trading=trading,
        allow_withdrawals=withdrawals,
        **values,
    )


def server_for(s: Settings, feed: FakeFeed | None = None, **kwargs: Any) -> Any:
    def client_factory() -> BtcTurkClient:
        if s.has_credentials:
            return BtcTurkClient(API_KEY, API_SECRET, rate_limit=False)
        return BtcTurkClient(rate_limit=False)

    ws_factory: Callable[[], BtcTurkWebSocket] | None = None
    if feed is not None:
        ws_factory = lambda: BtcTurkWebSocket(url=feed.url, ack_timeout=1.0)  # noqa: E731
    return create_server(s, client_factory=client_factory, ws_factory=ws_factory, **kwargs)


async def tool_names(s: Settings) -> set[str]:
    async with Client(server_for(s)) as client:
        return {tool.name for tool in (await client.list_tools()).tools}


async def test_without_credentials_only_public_tools() -> None:
    assert await tool_names(settings(credentials=False, trading=True, withdrawals=True)) == PUBLIC_TOOLS


async def test_credentials_add_private_reads_but_no_writes() -> None:
    assert await tool_names(settings()) == PUBLIC_TOOLS | PRIVATE_TOOLS


async def test_trading_flag_adds_order_tools_only() -> None:
    assert await tool_names(settings(trading=True)) == PUBLIC_TOOLS | PRIVATE_TOOLS | TRADING_TOOLS


async def test_withdrawal_flag_adds_withdrawal_tool_only() -> None:
    assert await tool_names(settings(withdrawals=True)) == PUBLIC_TOOLS | PRIVATE_TOOLS | WITHDRAWAL_TOOLS


async def test_annotations_mark_read_only_and_destructive_tools() -> None:
    async with Client(server_for(settings(trading=True, withdrawals=True))) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert hints(tools["get_balances"]).read_only_hint is True
    assert hints(tools["get_live_order_book"]).read_only_hint is True
    assert hints(tools["submit_order"]).destructive_hint is True
    assert hints(tools["submit_order"]).read_only_hint is False
    assert hints(tools["create_withdrawal"]).destructive_hint is True
    assert hints(tools["cancel_order"]).idempotent_hint is True


async def test_tool_schema_keeps_parameters() -> None:
    async with Client(server_for(settings(trading=True))) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    schema = tools["submit_order"].input_schema
    assert set(schema["required"]) == {"pair_symbol", "order_type", "order_method", "quantity"}
    assert schema["properties"]["quantity"]["type"] == "string"
    assert "confirmation_token" in schema["properties"]
    assert "confirmation_token" not in schema["required"]


async def test_tickers_return_decimal_strings(api: respx.MockRouter) -> None:
    api.get("/api/v2/ticker").respond(200, content=fixture_bytes("ticker.json"))

    async with Client(server_for(settings(credentials=False))) as client:
        result = await client.call_tool("get_tickers", {"pairs": ["BTC_USDT"]})

    assert result.is_error is False
    item = result.structured_content["items"][0]
    assert item["daily_percent"] == "-0.839331321105177617831437200"
    assert item["last"] == "85417.0"


async def test_ticker_output_is_capped(api: respx.MockRouter) -> None:
    body = fixture_bytes("ticker.json").decode()
    many = body.replace('"data": [', '"data": [' + body.split('"data": [')[1].split("]")[0] + ",", 1)
    api.get("/api/v2/ticker").respond(200, content=many.encode())

    async with Client(server_for(settings(credentials=False))) as client:
        result = await client.call_tool("get_tickers", {"limit": 1})

    content = result.structured_content
    assert (content["count"], content["total"]) == (1, 2)


async def test_exchange_info_filtered_by_pair(api: respx.MockRouter) -> None:
    api.get("/api/v2/server/exchangeinfo").respond(200, content=fixture_bytes("exchangeinfo.json"))

    async with Client(server_for(settings(credentials=False))) as client:
        hit = await client.call_tool("get_exchange_info", {"pairs": ["btcusdt"]})
        miss = await client.call_tool("get_exchange_info", {"pairs": ["ETHUSDT"]})

    assert hit.structured_content["symbols"]["items"][0]["name"] == "BTCUSDT"
    assert miss.structured_content["symbols"]["total"] == 0


async def test_api_error_is_readable_with_code(api: respx.MockRouter) -> None:
    api.get("/api/v2/orderbook").respond(
        400, json={"data": None, "success": False, "message": "PAIR_NOT_FOUND_ERROR", "code": 1027}
    )

    async with Client(server_for(settings(credentials=False))) as client:
        result = await client.call_tool("get_order_book", {"pair_symbol": "NOPE"})

    assert result.is_error is True
    assert "code 1027" in text_of(result)
    assert "PAIR_NOT_FOUND_ERROR" in text_of(result)


ORDER = {"pair_symbol": "BTCUSDT", "order_type": "buy", "order_method": "limit", "quantity": "0.001", "price": "85400"}
ORDER_RESPONSE = {
    "success": True,
    "code": 0,
    "data": {
        "id": 1, "datetime": 2, "type": "buy", "method": "limit", "price": "85400", "stopPrice": None,
        "quantity": "0.001", "pairSymbol": "BTCUSDT", "pairSymbolNormalized": "BTC_USDT", "newOrderClientId": "c",
    },
}


async def preview(client: Client, **order: Any) -> Any:
    return await client.call_tool("preview_order", {**ORDER, **order})


async def test_submit_order_timeout_reports_client_id(api: respx.MockRouter) -> None:
    api.post("/api/v1/order").mock(side_effect=httpx.ReadTimeout("slow"))

    async with Client(server_for(settings(trading=True))) as client:
        token = (await preview(client)).structured_content["confirmation_token"]
        result = await client.call_tool(
            "submit_order", {**ORDER, "confirmation_token": token, "new_order_client_id": "cid-42"}
        )

    assert result.is_error is True
    assert "cid-42" in text_of(result)


async def test_submit_order_success(api: respx.MockRouter) -> None:
    route = api.post("/api/v1/order").respond(200, json=ORDER_RESPONSE)

    async with Client(server_for(settings(trading=True))) as client:
        preview_result = await preview(client)
        token = preview_result.structured_content["confirmation_token"]
        result = await client.call_tool("submit_order", {**ORDER, "confirmation_token": token})

    assert preview_result.structured_content["estimated_value"] == "85.4"
    assert result.is_error is False
    assert route.called
    assert result.structured_content["quantity"] == "0.001"


async def test_submit_order_without_token_is_refused(api: respx.MockRouter) -> None:
    route = api.post("/api/v1/order").respond(200, json=ORDER_RESPONSE)

    async with Client(server_for(settings(trading=True))) as client:
        result = await client.call_tool("submit_order", ORDER)

    assert result.is_error is True
    assert "preview_order" in text_of(result)
    assert not route.called


async def test_token_is_single_use_and_bound_to_the_order(api: respx.MockRouter) -> None:
    route = api.post("/api/v1/order").respond(200, json=ORDER_RESPONSE)

    async with Client(server_for(settings(trading=True))) as client:
        token = (await preview(client)).structured_content["confirmation_token"]
        changed = await client.call_tool("submit_order", {**ORDER, "quantity": "0.002", "confirmation_token": token})
        # The mismatch burned the token, so even the original order needs a new preview.
        replay = await client.call_tool("submit_order", {**ORDER, "confirmation_token": token})

    assert changed.is_error is True and "differs" in text_of(changed)
    assert replay.is_error is True and "unknown, used or expired" in text_of(replay)
    assert not route.called


async def test_equivalent_decimal_spelling_matches_the_preview(api: respx.MockRouter) -> None:
    api.post("/api/v1/order").respond(200, json=ORDER_RESPONSE)

    async with Client(server_for(settings(trading=True))) as client:
        token = (await preview(client, quantity="0.0010")).structured_content["confirmation_token"]
        result = await client.call_tool("submit_order", {**ORDER, "quantity": "0.001", "confirmation_token": token})

    assert result.is_error is False


async def test_order_above_max_value_is_refused_at_preview(api: respx.MockRouter) -> None:
    async with Client(server_for(settings(trading=True, max_order_value=Decimal("50")))) as client:
        result = await preview(client)

    assert result.is_error is True
    assert "BTCTURK_MCP_MAX_ORDER_VALUE" in text_of(result)


async def test_pair_outside_allowlist_is_refused(api: respx.MockRouter) -> None:
    async with Client(server_for(settings(trading=True, allowed_pairs=frozenset({"ETHUSDT"})))) as client:
        result = await preview(client)

    assert result.is_error is True
    assert "BTCTURK_MCP_ALLOWED_PAIRS" in text_of(result)


async def test_daily_limit_counts_submitted_orders(api: respx.MockRouter) -> None:
    api.post("/api/v1/order").respond(200, json=ORDER_RESPONSE)

    async with Client(server_for(settings(trading=True, max_daily_value=Decimal("100")))) as client:
        token = (await preview(client)).structured_content["confirmation_token"]
        await client.call_tool("submit_order", {**ORDER, "confirmation_token": token})
        second = await preview(client)

    assert second.is_error is True
    assert "daily limit" in text_of(second)


async def test_rejected_order_does_not_use_the_daily_limit(api: respx.MockRouter) -> None:
    api.post("/api/v1/order").respond(400, json={"data": None, "success": False, "message": "NOPE", "code": 1})

    async with Client(server_for(settings(trading=True, max_daily_value=Decimal("100")))) as client:
        token = (await preview(client)).structured_content["confirmation_token"]
        rejected = await client.call_tool("submit_order", {**ORDER, "confirmation_token": token})
        again = await preview(client)

    assert rejected.is_error is True
    assert again.is_error is False


async def test_confirmation_can_be_switched_off(api: respx.MockRouter) -> None:
    route = api.post("/api/v1/order").respond(200, json=ORDER_RESPONSE)

    async with Client(server_for(settings(trading=True, require_confirmation=False))) as client:
        result = await client.call_tool("submit_order", ORDER)

    assert result.is_error is False
    assert route.called


async def test_next_step_and_instructions_follow_the_confirmation_setting(api: respx.MockRouter) -> None:
    api.get("/api/v2/ticker").respond(200, content=fixture_bytes("ticker.json"))

    on = server_for(settings(trading=True))
    off = server_for(settings(trading=True, require_confirmation=False))
    assert "REQUIRE_CONFIRMATION=0" not in (on.instructions or "")
    assert "REQUIRE_CONFIRMATION=0" in (off.instructions or "")

    async with Client(on) as client:
        asked = (await preview(client)).structured_content
    async with Client(off) as client:
        direct = (await preview(client)).structured_content

    assert asked["confirmation_token"] and "Only after they approve" in asked["next_step"]
    assert direct["confirmation_token"] is None and "without asking" in direct["next_step"]


async def test_market_sell_is_valued_with_the_last_price(api: respx.MockRouter) -> None:
    api.get("/api/v2/ticker").respond(200, content=fixture_bytes("ticker.json"))

    async with Client(server_for(settings(trading=True, max_order_value=Decimal("50")))) as client:
        result = await preview(client, order_type="sell", order_method="market", price=None)

    assert result.is_error is True  # 0.001 * 85417 is far above 50


def test_trading_without_max_order_value_fails_at_startup() -> None:
    with pytest.raises(ConfigError, match="MAX_ORDER_VALUE"):
        create_server(Settings(api_key=API_KEY, api_secret=SecretStr(API_SECRET), allow_trading=True))


WITHDRAWAL = {"asset": "TRC20USDT", "amount": "10", "address": "TXaddress", "address_tag": None}


async def test_withdrawal_needs_a_matching_preview(api: respx.MockRouter) -> None:
    route = api.post("/api/v1/crypto-withdrawals").respond(200, json={"success": True, "code": 0, "data": {}})

    async with Client(server_for(settings(withdrawals=True))) as client:
        missing = await client.call_tool("create_withdrawal", WITHDRAWAL)
        token = (await client.call_tool("preview_withdrawal", WITHDRAWAL)).structured_content["confirmation_token"]
        changed = await client.call_tool(
            "create_withdrawal", {**WITHDRAWAL, "address": "TXother", "confirmation_token": token}
        )

    assert missing.is_error is True and "preview_withdrawal" in text_of(missing)
    assert changed.is_error is True
    assert not route.called


async def test_withdrawal_address_allowlist(api: respx.MockRouter) -> None:
    allowed = settings(withdrawals=True, allowed_withdrawal_addresses=frozenset({"TXallowed"}))

    async with Client(server_for(allowed)) as client:
        result = await client.call_tool("preview_withdrawal", WITHDRAWAL)

    assert result.is_error is True
    assert "ALLOWED_WITHDRAWAL_ADDRESSES" in text_of(result)


async def test_get_reference_data_filters_channels(api: respx.MockRouter) -> None:
    api.get("/api/v2/currency-channels").respond(200, content=fixture_bytes("currency_channels.json"))

    async with Client(server_for(settings(credentials=False))) as client:
        everything = await client.call_tool("get_reference_data", {"kind": "currency_channels"})
        nothing = await client.call_tool(
            "get_reference_data", {"kind": "currency_channels", "currency_symbol": "NOSUCH"}
        )

    assert everything.is_error is False, everything.content
    assert everything.structured_content["total"] >= 1
    assert nothing.structured_content["total"] == 0


async def test_get_withdrawal_needs_exactly_one_identifier() -> None:
    async with Client(server_for(settings())) as client:
        neither = await client.call_tool("get_withdrawal", {})
        both = await client.call_tool("get_withdrawal", {"withdrawal_id": 1, "unique_transaction_id": "x"})

    assert neither.is_error is True and both.is_error is True


async def test_balances_hide_zero(api: respx.MockRouter) -> None:
    body = fixture_bytes("balances.json").replace(b'"9.7502186644553258"', b'"0"', 1)
    api.get("/api/v1/users/balances").respond(200, content=body)

    async with Client(server_for(settings())) as client:
        hidden = await client.call_tool("get_balances", {})
        shown = await client.call_tool("get_balances", {"include_zero": True})

    assert [b["asset"] for b in hidden.structured_content["items"]] == ["TRY"]
    assert shown.structured_content["total"] == 2


async def test_live_ticker_subscribes_once(feed: FakeFeed) -> None:
    async def on_join(conn: ServerConnection, channel: str, event: str) -> None:
        if channel == "ticker":
            await conn.send(ticker_message(event))

    feed.on_join = on_join
    async with Client(server_for(settings(credentials=False), feed)) as client:
        first = await client.call_tool("get_live_ticker", {"pair_symbol": "btc_usdt"})
        second = await client.call_tool("get_live_ticker", {"pair_symbol": "BTCUSDT"})

    assert first.is_error is False, first.content
    assert first.structured_content["last"] == "85417"
    assert "received_at_ms" in first.structured_content
    assert second.structured_content["pair_symbol"] == "BTCUSDT"
    assert feed.subscriptions_sent().count(("ticker", "BTCUSDT", True)) == 1


async def test_live_order_book(feed: FakeFeed) -> None:
    async def on_join(conn: ServerConnection, channel: str, event: str) -> None:
        if channel == "orderbook":
            await conn.send(snapshot(10))

    feed.on_join = on_join
    async with Client(server_for(settings(credentials=False), feed)) as client:
        result = await client.call_tool("get_live_order_book", {"pair_symbol": "BTCUSDT", "depth": 5})

    assert result.is_error is False, result.content
    assert result.structured_content["bids"] == [["100", "1"]]
    assert result.structured_content["change_set"] == 10


async def test_live_unknown_pair_times_out(feed: FakeFeed) -> None:
    async with Client(server_for(settings(credentials=False), feed, live_wait_timeout=0.3)) as client:
        result = await client.call_tool("get_live_ticker", {"pair_symbol": "NOPE"})

    assert result.is_error is True
    assert "no live data for NOPE" in text_of(result)


async def test_live_data_drops_least_recently_used(feed: FakeFeed) -> None:
    async def on_join(conn: ServerConnection, channel: str, event: str) -> None:
        if channel == "ticker":
            await conn.send(ticker_message(event))
        if channel == "orderbook":
            await conn.send(snapshot(1, event))

    feed.on_join = on_join
    live = LiveData(lambda: BtcTurkWebSocket(url=feed.url, ack_timeout=1.0), max_subscriptions=3)
    try:
        await live.ticker("AAA")
        await live.ticker("BBB")
        await live.ticker("AAA")
        await live.order_book("CCC", 5)

        assert live.topics == [("ticker", "AAA"), ("book", "CCC")]
        await eventually(lambda: ("ticker", "BBB", False) in feed.subscriptions_sent())
    finally:
        await live.close()


def test_malformed_secret_fails_at_startup() -> None:
    with pytest.raises(ConfigError):
        create_server(Settings(api_key="k", api_secret=SecretStr("not base64!!")))


def test_main_rejects_quoted_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_API_KEY", '"key"')
    monkeypatch.setenv("BTCTURK_API_SECRET", API_SECRET)

    with pytest.raises(SystemExit) as info:
        mcp_server.main()

    assert info.value.code == 2
