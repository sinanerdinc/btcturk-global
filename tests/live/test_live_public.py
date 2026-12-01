"""Smoke tests against the real API. Public endpoints only; private and write endpoints are never called.

Run with: BTCTURK_LIVE_TESTS=1 uv run pytest tests/live
"""

import os
from collections.abc import AsyncIterator

import pytest

from btcturk_global.client import BtcTurkClient
from btcturk_global.errors import ApiError
from btcturk_global.ws import BtcTurkWebSocket

from ..fakes import eventually

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("BTCTURK_LIVE_TESTS") != "1", reason="set BTCTURK_LIVE_TESTS=1"),
]

PAIR = "BTCUSDT"


@pytest.fixture
async def client() -> AsyncIterator[BtcTurkClient]:
    async with BtcTurkClient() as c:
        yield c


async def test_exchange_info(client: BtcTurkClient) -> None:
    info = await client.get_exchange_info()

    assert any(symbol.name == PAIR for symbol in info.symbols)


async def test_ticker(client: BtcTurkClient) -> None:
    tickers = await client.get_tickers(PAIR)

    assert tickers[0].pair == PAIR
    assert tickers[0].last > 0


async def test_tickers_by_currency(client: BtcTurkClient) -> None:
    tickers = await client.get_tickers_by_currency("USDT")

    assert all(t.denominator_symbol == "USDT" for t in tickers)


async def test_orderbook(client: BtcTurkClient) -> None:
    book = await client.get_orderbook(PAIR, limit=5)

    assert 0 < len(book.bids) <= 5
    assert book.bids[0][0] < book.asks[0][0]


async def test_trades(client: BtcTurkClient) -> None:
    trades = await client.get_trades(PAIR, last=5)

    assert 0 < len(trades) <= 5


async def test_reference_data(client: BtcTurkClient) -> None:
    pairs = await client.get_pairs()
    currencies = await client.get_currencies()
    currency_channels = await client.get_currency_channels()
    crypto_channels = await client.get_crypto_channels()

    assert any(p.pair_symbol == PAIR for p in pairs)
    assert any(c.symbol == "BTC" for c in currencies)
    assert currency_channels and crypto_channels


async def test_unknown_pair_error_code(client: BtcTurkClient) -> None:
    with pytest.raises(ApiError) as info:
        await client.get_tickers("NOSUCHPAIR")

    assert info.value.code == 1027


async def test_websocket_ticker_and_order_book() -> None:
    async with BtcTurkWebSocket() as ws:
        await ws.subscribe("ticker", PAIR)
        await ws.subscribe_order_book(PAIR)

        await eventually(lambda: ws.ticker(PAIR) is not None, timeout=10)
        book = ws.order_book(PAIR)
        assert book is not None
        await eventually(lambda: book.ready, timeout=10)
        bids, asks = book.top(1)
        assert bids[0][0] < asks[0][0]
