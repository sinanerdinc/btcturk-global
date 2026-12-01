from decimal import Decimal

import pytest
import respx

from btcturk_global.client import BtcTurkClient
from btcturk_global.errors import ApiError, ProblemError

from .conftest import fixture_bytes


async def test_exchange_info(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/server/exchangeinfo").respond(200, content=fixture_bytes("exchangeinfo.json"))

    info = await public_client.get_exchange_info()

    symbol = info.symbols[0]
    assert symbol.name == "BTCUSDT"
    assert symbol.numerator_scale == 8
    assert symbol.filters[0].min_exchange_value == Decimal("9.91")
    assert symbol.filters[0].min_amount is None
    assert symbol.minimum_limit_order_price == Decimal("8535.6")
    assert info.currencies[0].tag is not None and info.currencies[0].tag.enable is False
    assert info.currency_operation_blocks[3].withdrawal_disabled is True


async def test_tickers_keep_full_decimal_precision(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/ticker").respond(200, content=fixture_bytes("ticker.json"))

    tickers = await public_client.get_tickers()

    ticker = tickers[0]
    assert ticker.daily_percent == Decimal("-0.839331321105177617831437200")
    assert ticker.timestamp == 1790169091385
    assert ticker.volume == Decimal("12.97543029")


async def test_ticker_for_pair_sends_pair_symbol(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    route = api.get("/api/v2/ticker", params={"pairSymbol": "BTCUSDT"}).respond(
        200, content=fixture_bytes("ticker.json")
    )

    await public_client.get_tickers("BTCUSDT")

    assert route.called


async def test_ticker_pair_not_found(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/ticker").respond(
        400, json={"data": None, "success": False, "message": "PAIR_NOT_FOUND_ERROR", "code": 1027}
    )

    with pytest.raises(ApiError) as info:
        await public_client.get_tickers("NOPE")

    assert info.value.code == 1027


async def test_tickers_by_currency(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    route = api.get("/api/v2/ticker/currency", params={"symbol": "usdt"}).respond(
        200, content=fixture_bytes("ticker.json")
    )

    tickers = await public_client.get_tickers_by_currency("usdt")

    assert route.called
    assert tickers[0].denominator_symbol == "USDT"


async def test_orderbook(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    route = api.get("/api/v2/orderbook", params={"pairSymbol": "BTCUSDT", "limit": "25"}).respond(
        200, content=fixture_bytes("orderbook.json")
    )

    book = await public_client.get_orderbook("BTCUSDT", limit=25)

    assert route.called
    assert book.bids[0] == (Decimal("85391"), Decimal("0.00292756"))
    assert book.asks[-1] == (Decimal("85421"), Decimal("0.02341344"))


async def test_orderbook_unavailable_503(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/orderbook").respond(
        503, json={"data": None, "success": False, "message": "INTERNAL_ERROR", "code": 500}
    )

    with pytest.raises(ApiError) as info:
        await public_client.get_orderbook("BTCUSDT")

    assert info.value.status_code == 503


async def test_trades(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    route = api.get("/api/v2/trades", params={"pairSymbol": "BTCUSDT", "last": "30"}).respond(
        200, content=fixture_bytes("trades.json")
    )

    trades = await public_client.get_trades("BTCUSDT", last=30)

    assert route.called
    assert trades[0].tid == "101963842125958698"
    assert trades[1].amount == Decimal("0.00058489")


async def test_pairs(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v1/pairs").respond(200, content=fixture_bytes("pairs.json"))

    pairs = await public_client.get_pairs()

    assert pairs[0].pair_symbol == "BTCUSDT"
    assert pairs[0].denominator_precision == 0


async def test_pairs_problem_error(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v1/pairs").respond(
        500, json={"title": "Internal", "type": "internal-server-error", "status": 500, "detail": "boom"}
    )

    with pytest.raises(ProblemError) as info:
        await public_client.get_pairs()

    assert info.value.type == "internal-server-error"


async def test_currencies(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v1/currencies").respond(200, content=fixture_bytes("currencies.json"))

    currencies = await public_client.get_currencies()

    assert [c.symbol for c in currencies] == ["BTC", "TRY"]
    assert currencies[0].images[1].size == "MediumMono"


async def test_currency_channels(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/currency-channels").respond(200, content=fixture_bytes("currency_channels.json"))

    channels = await public_client.get_currency_channels()

    assert channels[0].channel_symbol == "TRC20USDT"


async def test_crypto_channels(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/crypto-channels").respond(200, content=fixture_bytes("crypto_channels.json"))

    channels = await public_client.get_crypto_channels()

    assert channels[1].name == "Trc20"


async def test_unknown_fields_are_ignored(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/crypto-channels").respond(200, json=[{"id": 1, "name": "X", "brandNew": True}])

    channels = await public_client.get_crypto_channels()

    assert channels[0].id == 1


async def test_decimal_serialized_in_plain_notation(api: respx.MockRouter, public_client: BtcTurkClient) -> None:
    api.get("/api/v2/orderbook").respond(
        200, json={"success": True, "code": 0, "data": {"timestamp": 1, "bids": [["1", "0.00000001"]], "asks": []}}
    )

    book = await public_client.get_orderbook("BTCUSDT")

    assert book.model_dump(mode="json")["bids"] == [["1", "0.00000001"]]


async def test_public_client_has_no_credentials(public_client: BtcTurkClient) -> None:
    assert public_client.has_credentials is False
