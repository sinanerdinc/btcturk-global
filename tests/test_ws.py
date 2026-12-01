import asyncio
import json
import logging
from decimal import Decimal
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection

from btcturk_global.auth import Signer, StampGenerator
from btcturk_global.errors import WebSocketAuthError
from btcturk_global.models.ws import (
    AllTickers,
    OrderBookDiff,
    OrderInserted,
    PairTicker,
    UserTradeEvent,
)
from btcturk_global.ws import BtcTurkWebSocket, decode_message, encode_message, subscription_message

from .conftest import API_KEY, API_SECRET
from .fakes import TICKER, FakeFeed, eventually, obdiff, snapshot

USER_TRADE = (
    b'[423, {"id": "1110063842133948902", "orderId": 123456789, "timestamp": 1790168707937,'
    b' "numeratorSymbol": "BTC", "denominatorSymbol": "USDT", "amount": "0.01170258", "price": "85400",'
    b' "fee": "0.00000000", "tax": "0.00000000", "orderType": "buy", "role": "taker",'
    b' "orderClientId": "my-client-id", "preciseAmount": 0.011702581234567890123}]'
)


def make_ws(feed: FakeFeed, signer: Signer | None = None, **kwargs: Any) -> BtcTurkWebSocket:
    options: dict[str, Any] = {"ack_timeout": 1.0, "reconnect_min_delay": 0.01, "reconnect_max_delay": 0.05}
    options.update(kwargs)
    return BtcTurkWebSocket(signer, url=feed.url, **options)


def test_encode_subscription() -> None:
    assert json.loads(subscription_message("orderbook", "BTCUSDT", True)) == [
        151,
        {"type": 151, "channel": "orderbook", "event": "BTCUSDT", "join": True},
    ]


@pytest.mark.parametrize(
    "raw",
    [b"not json", b"{}", b"[1]", b"[1, 2, 3]", b'["401", {}]', b"[401, []]",
     b'[991, {"type": 991, "current": "x", "min": "y"}]', b'[999, {"type": 999}]'],
)
def test_decode_ignores_malformed_and_unknown(raw: bytes) -> None:
    assert decode_message(raw) is None


def test_decode_user_trade_from_array_element_with_precise_amount() -> None:
    decoded = decode_message(USER_TRADE)

    assert decoded is not None
    message_type, message = decoded
    assert message_type == 423
    assert isinstance(message, UserTradeEvent)
    assert message.precise_amount == Decimal("0.011702581234567890123")
    assert message.id == "1110063842133948902"


def test_decode_all_tickers() -> None:
    item = {k: v for k, v in TICKER.items() if k not in ("type", "channel", "event")} | {"Ord": 0}
    decoded = decode_message(encode_message(401, {"type": 401, "channel": "ticker", "event": "all", "items": [item]}))

    assert decoded is not None
    assert isinstance(decoded[1], AllTickers)
    assert decoded[1].items[0].average == Decimal("86325.652885850000")


def test_decode_order_events_share_payload_but_not_type() -> None:
    payload = {"type": 451, "id": 1, "userId": 2, "pairId": 19, "symbol": "BTCUSDT", "method": 0, "orderType": 0,
               "price": "85400", "amount": "0.1", "numLeft": "0.1", "denomLeft": "8540", "newOrderClientId": "c"}

    inserted = decode_message(encode_message(451, payload))
    cancelled = decode_message(encode_message(452, payload | {"type": 452}))

    assert inserted is not None and isinstance(inserted[1], OrderInserted)
    assert cancelled is not None and type(cancelled[1]).__name__ == "OrderCancelled"


async def test_ticker_subscription_and_events(feed: FakeFeed) -> None:
    async with make_ws(feed) as ws:
        await ws.subscribe("ticker", "BTCUSDT")
        await feed.push(json.dumps([402, TICKER]))
        events = ws.events()
        event = await asyncio.wait_for(anext(events), 2)

        assert isinstance(event, PairTicker)
        assert event.last == Decimal("85417")
        latest = ws.ticker("BTCUSDT")
        assert latest is not None and latest[0].bid == Decimal("85391")
        assert feed.subscriptions_sent() == [("ticker", "BTCUSDT", True)]


async def test_already_subscribed_is_not_an_error(feed: FakeFeed) -> None:
    async with make_ws(feed) as ws:
        await ws.subscribe("trade", "BTCUSDT")
        await ws.subscribe("trade", "BTCUSDT")

        assert ws.subscriptions == [("trade", "BTCUSDT")]


async def test_unsubscribe_without_reply_does_not_raise(feed: FakeFeed) -> None:
    async with make_ws(feed, ack_timeout=0.1) as ws:
        await ws.unsubscribe("trade", "ETHUSDT")

        assert feed.subscriptions_sent() == [("trade", "ETHUSDT", False)]


async def test_close_does_not_log_connection_lost(feed: FakeFeed, caplog: pytest.LogCaptureFixture) -> None:
    async with make_ws(feed):
        pass

    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


async def test_local_order_book(feed: FakeFeed) -> None:
    async def on_join(conn: ServerConnection, channel: str, event: str) -> None:
        if channel == "orderbook":
            await conn.send(snapshot(10))

    feed.on_join = on_join
    async with make_ws(feed) as ws:
        await ws.subscribe_order_book("BTCUSDT")
        await feed.push(obdiff(11))
        book = ws.order_book("BTCUSDT")
        assert book is not None
        await eventually(lambda: book.change_set == 11)

        assert book.bids == {Decimal("100"): Decimal("5")}
        assert feed.subscriptions_sent() == [("obdiff", "BTCUSDT", True), ("orderbook", "BTCUSDT", True)]


async def test_change_set_gap_triggers_leave_and_join(feed: FakeFeed) -> None:
    snapshots = iter([10, 20])

    async def on_join(conn: ServerConnection, channel: str, event: str) -> None:
        if channel == "orderbook":
            await conn.send(snapshot(next(snapshots)))

    feed.on_join = on_join
    async with make_ws(feed) as ws:
        await ws.subscribe_order_book("BTCUSDT")
        book = ws.order_book("BTCUSDT")
        assert book is not None
        await eventually(lambda: book.change_set == 10)

        await feed.push(obdiff(12))
        await eventually(lambda: book.change_set == 20)

        assert feed.subscriptions_sent()[-2:] == [("orderbook", "BTCUSDT", False), ("orderbook", "BTCUSDT", True)]
        assert book.bids == {Decimal("100"): Decimal("1")}


async def test_login_and_private_events(feed: FakeFeed) -> None:
    signer = Signer(API_KEY, API_SECRET, stamps=StampGenerator())
    async with make_ws(feed, signer=signer) as ws:
        login_type, login = feed.received[0]
        assert login_type == 114
        assert login["publicKey"] == API_KEY
        assert login["signature"] == signer.sign(login["timestamp"])
        assert ws.user_id == 12345

        await feed.push(USER_TRADE)
        event = await asyncio.wait_for(anext(ws.events()), 2)
        assert isinstance(event, UserTradeEvent)


async def test_login_failure_is_fatal_without_reconnect(feed: FakeFeed) -> None:
    feed.login_ok = False
    ws = make_ws(feed, signer=Signer(API_KEY, API_SECRET, stamps=StampGenerator()))
    try:
        with pytest.raises(WebSocketAuthError):
            async with ws:
                pass
        await asyncio.sleep(0.2)
        assert len(feed.connections) == 1
    finally:
        await ws.close()


async def test_reconnect_resends_login_and_subscriptions(feed: FakeFeed) -> None:
    signer = Signer(API_KEY, API_SECRET, stamps=StampGenerator())

    async def on_join(conn: ServerConnection, channel: str, event: str) -> None:
        if channel == "orderbook":
            await conn.send(snapshot(10))

    feed.on_join = on_join
    async with make_ws(feed, signer=signer) as ws:
        await ws.subscribe("trade", "BTCUSDT")
        await ws.subscribe_order_book("BTCUSDT")
        book = ws.order_book("BTCUSDT")
        assert book is not None
        await eventually(lambda: book.ready)
        feed.received.clear()

        await feed.connections[-1].close()
        await eventually(lambda: ws.connection_count == 2 and ws.connected and book.ready)

        types = [t for t, _ in feed.received]
        assert types[0] == 114
        assert sorted(feed.subscriptions_sent()) == [
            ("obdiff", "BTCUSDT", True),
            ("orderbook", "BTCUSDT", True),
            ("trade", "BTCUSDT", True),
        ]


async def test_silent_ticker_triggers_reconnect(feed: FakeFeed) -> None:
    async with make_ws(feed, ticker_silence_timeout=0.2) as ws:
        await ws.subscribe("ticker", "BTCUSDT")

        await eventually(lambda: ws.connection_count >= 2)


async def test_ticker_messages_keep_connection(feed: FakeFeed) -> None:
    async with make_ws(feed, ticker_silence_timeout=0.3) as ws:
        await ws.subscribe("ticker", "BTCUSDT")
        for _ in range(6):
            await feed.push(json.dumps([402, TICKER]))
            await asyncio.sleep(0.1)

        assert ws.connection_count == 1


async def test_bounded_queue_drops_oldest(feed: FakeFeed) -> None:
    async with make_ws(feed, queue_size=2) as ws:
        for cs in range(5):
            await feed.push(obdiff(cs))
        await eventually(lambda: ws.dropped_events == 3)

        events = ws.events()
        first = await asyncio.wait_for(anext(events), 1)
        assert isinstance(first, OrderBookDiff) and first.change_set == 3


async def test_subscription_before_connect_is_sent_on_connect(feed: FakeFeed) -> None:
    ws = make_ws(feed)
    await ws.subscribe("trade", "ETHUSDT")
    try:
        ws.start()
        await ws.wait_connected(2)
        await eventually(lambda: feed.subscriptions_sent() == [("trade", "ETHUSDT", True)])
    finally:
        await ws.close()
