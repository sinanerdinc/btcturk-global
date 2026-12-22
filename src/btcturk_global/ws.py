"""WebSocket feed client.

The protocol helpers (`encode_message`, `decode_message`) do no I/O. `BtcTurkWebSocket`
owns one connection, logs in, keeps subscriptions across reconnects, maintains local
order books and the latest tickers, and exposes every event through a bounded queue.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import time
from collections.abc import AsyncIterator, Callable
from decimal import Decimal
from types import TracebackType
from typing import Any

import orjson
from pydantic import BaseModel, ValidationError
from websockets.asyncio.client import ClientConnection, connect

from btcturk_global.auth import Signer
from btcturk_global.errors import WebSocketAuthError, WebSocketError
from btcturk_global.models.ws import (
    AllTickers,
    BalanceUpdated,
    LoginResult,
    OrderBookDiff,
    OrderBookSnapshot,
    OrderCancelled,
    OrderInserted,
    OrderMatched,
    PairTicker,
    RecentTrades,
    SubscriptionResult,
    TradeEvent,
    UserTradeEvent,
    WsEvent,
)
from btcturk_global.orderbook import LocalOrderBook, OrderBookResyncRequired
from btcturk_global.ratelimit import RateLimiter

logger = logging.getLogger(__name__)

WS_URL = "wss://ws.global.btcturk.com"
SUBSCRIBE = 151
LOGIN = 114
USER_TRADE = 423

_MESSAGE_MODELS: dict[int, type[BaseModel]] = {
    100: SubscriptionResult,
    114: LoginResult,
    201: BalanceUpdated,
    401: AllTickers,
    402: PairTicker,
    421: RecentTrades,
    422: TradeEvent,
    423: UserTradeEvent,
    431: OrderBookSnapshot,
    432: OrderBookDiff,
    441: OrderMatched,
    451: OrderInserted,
    452: OrderCancelled,
}

_CLOSED = object()


def encode_message(message_type: int, payload: dict[str, Any]) -> str:
    return orjson.dumps([message_type, payload]).decode()


def subscription_message(channel: str, event: str, join: bool) -> str:
    return encode_message(SUBSCRIBE, {"type": SUBSCRIBE, "channel": channel, "event": event, "join": join})


def subscription_key(channel: str, event: str, join: bool) -> str:
    """The `message` of the matching 100 reply."""
    return f"{'join' if join else 'leave'}|{channel}:{event}"


def decode_message(raw: str | bytes) -> tuple[int, BaseModel] | None:
    """Parse one frame. Returns None for malformed frames, 991 and unknown types."""
    try:
        parsed = orjson.loads(raw)
    except orjson.JSONDecodeError:
        return None
    if not (isinstance(parsed, list) and len(parsed) == 2 and type(parsed[0]) is int and isinstance(parsed[1], dict)):
        return None
    message_type, payload = parsed
    model = _MESSAGE_MODELS.get(message_type)
    if model is None:
        return None
    if message_type == USER_TRADE:
        # preciseAmount is a JSON number; orjson would round it through float.
        payload = json.loads(raw, parse_float=Decimal)[1]
    try:
        return message_type, model.model_validate(payload)
    except ValidationError as exc:
        logger.warning("ignoring malformed %s message: %s", message_type, exc)
        return None


class BtcTurkWebSocket:
    def __init__(
        self,
        signer: Signer | None = None,
        *,
        url: str = WS_URL,
        queue_size: int = 1000,
        open_timeout: float = 10.0,
        ack_timeout: float = 5.0,
        ticker_silence_timeout: float = 5.0,
        reconnect_min_delay: float = 0.5,
        reconnect_max_delay: float = 30.0,
        max_messages_per_second: int = 10,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._signer = signer
        self._url = url
        self._open_timeout = open_timeout
        self._ack_timeout = ack_timeout
        self._ticker_silence_timeout = ticker_silence_timeout
        self._reconnect_min_delay = reconnect_min_delay
        self._reconnect_max_delay = reconnect_max_delay
        self._clock = clock
        self._send_limiter = RateLimiter([(max_messages_per_second, 1.0)], clock=clock)
        self._events: asyncio.Queue[Any] = asyncio.Queue(maxsize=queue_size)
        self._subscriptions: dict[tuple[str, str], None] = {}
        self._books: dict[str, LocalOrderBook] = {}
        self._tickers: dict[str, tuple[PairTicker, float]] = {}
        self._pending: dict[str, asyncio.Future[SubscriptionResult]] = {}
        self._login_future: asyncio.Future[LoginResult] | None = None
        self._resyncing: set[str] = set()
        self._background: set[asyncio.Task[None]] = set()
        self._ws: ClientConnection | None = None
        self._connected = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._fatal: BaseException | None = None
        self._closing = False
        self._last_ticker_at = 0.0
        self.dropped_events = 0
        self.connection_count = 0
        self.user_id: int | None = None

    async def __aenter__(self) -> BtcTurkWebSocket:
        self.start()
        await self.wait_connected(self._open_timeout)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    @property
    def connected(self) -> bool:
        return self._ws is not None and self._connected.is_set() and self._fatal is None

    @property
    def subscriptions(self) -> list[tuple[str, str]]:
        return list(self._subscriptions)

    def start(self) -> None:
        """Start the background connection loop. Reconnects until close() is called."""
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def wait_connected(self, timeout: float | None = None) -> None:
        try:
            await asyncio.wait_for(self._connected.wait(), timeout)
        except TimeoutError as exc:
            raise WebSocketError("WebSocket did not connect in time") from exc
        if self._fatal is not None:
            raise self._fatal

    async def close(self) -> None:
        self._closing = True
        if self._ws is not None:
            await self._ws.close()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        for task in list(self._background):
            task.cancel()
        self._publish(_CLOSED)

    async def subscribe(self, channel: str, event: str) -> None:
        """Subscribe now if connected, and again after every reconnect."""
        self._subscriptions[(channel, event)] = None
        if channel == "ticker":
            self._last_ticker_at = self._clock()
        if self.connected:
            await self._join(channel, event)

    async def unsubscribe(self, channel: str, event: str) -> None:
        self._subscriptions.pop((channel, event), None)
        if self.connected:
            await self._leave(channel, event)

    async def subscribe_order_book(self, pair: str) -> None:
        """Keep a local book for `pair`: differences first, so none is missed before the snapshot."""
        self._books.setdefault(pair, LocalOrderBook(pair))
        await self.subscribe("obdiff", pair)
        await self.subscribe("orderbook", pair)

    async def unsubscribe_order_book(self, pair: str) -> None:
        self._books.pop(pair, None)
        await self.unsubscribe("orderbook", pair)
        await self.unsubscribe("obdiff", pair)

    def order_book(self, pair: str) -> LocalOrderBook | None:
        return self._books.get(pair)

    def ticker(self, pair: str) -> tuple[PairTicker, float] | None:
        """Latest ticker for `pair` and the monotonic time it arrived."""
        return self._tickers.get(pair)

    async def events(self) -> AsyncIterator[WsEvent]:
        """Every market and private event. When the consumer lags, the oldest events are dropped."""
        while True:
            item = await self._events.get()
            if item is _CLOSED:
                if self._fatal is not None:
                    raise self._fatal
                return
            yield item

    async def _run(self) -> None:
        attempt = 0
        while not self._closing:
            try:
                async with connect(self._url, open_timeout=self._open_timeout) as ws:
                    attempt = 0
                    await self._serve(ws)
            except WebSocketAuthError as exc:
                logger.error("WebSocket login rejected, not reconnecting: %s", exc)
                self._fatal = exc
                self._connected.set()
                self._publish(_CLOSED)
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not self._closing:
                    logger.warning("WebSocket connection lost: %r", exc)
            finally:
                self._on_closed()
            if self._closing:
                return
            delay = min(self._reconnect_max_delay, self._reconnect_min_delay * 2**attempt)
            attempt += 1
            await asyncio.sleep(delay * random.uniform(0.5, 1.0))  # noqa: S311 - reconnect jitter, not crypto

    async def _serve(self, ws: ClientConnection) -> None:
        self._ws = ws
        self.connection_count += 1
        reader = asyncio.create_task(self._read(ws))
        try:
            if self._signer is not None:
                await self._login(ws)
            # Loop until nothing is left: subscribe() may add entries while we await.
            sent: set[tuple[str, str]] = set()
            while remaining := [key for key in self._subscriptions if key not in sent]:
                for channel, event in remaining:
                    await self._send(ws, subscription_message(channel, event, True))
                    sent.add((channel, event))
            self._last_ticker_at = self._clock()
            self._connected.set()
            await reader
        finally:
            reader.cancel()

    async def _login(self, ws: ClientConnection) -> None:
        assert self._signer is not None
        self._login_future = asyncio.get_running_loop().create_future()
        await self._send(ws, encode_message(LOGIN, self._signer.ws_login_payload()))
        try:
            result = await asyncio.wait_for(self._login_future, self._ack_timeout)
        except TimeoutError as exc:
            raise WebSocketError("no reply to login") from exc
        if not result.ok:
            raise WebSocketAuthError(result.message or "login rejected")
        self.user_id = result.id

    async def _read(self, ws: ClientConnection) -> None:
        try:
            while True:
                timeout = self._silence_budget()
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout)
                except TimeoutError as exc:
                    raise WebSocketError(f"ticker silent for over {self._ticker_silence_timeout} s") from exc
                self._handle(raw)
        finally:
            self._fail_pending(WebSocketError("connection closed"))

    def _silence_budget(self) -> float | None:
        if not self._connected.is_set() or not any(channel == "ticker" for channel, _ in self._subscriptions):
            return None
        return max(0.0, self._ticker_silence_timeout - (self._clock() - self._last_ticker_at))

    def _handle(self, raw: str | bytes) -> None:
        decoded = decode_message(raw)
        if decoded is None:
            return
        _, message = decoded
        now = self._clock()
        if isinstance(message, SubscriptionResult):
            future = self._pending.pop(message.message, None)
            if future is not None and not future.done():
                future.set_result(message)
            return
        if isinstance(message, LoginResult):
            if self._login_future is not None and not self._login_future.done():
                self._login_future.set_result(message)
            return
        if isinstance(message, PairTicker):
            self._tickers[message.pair_symbol] = (message, now)
            self._last_ticker_at = now
        elif isinstance(message, AllTickers):
            for item in message.items:
                self._tickers[item.pair_symbol] = (item, now)
            self._last_ticker_at = now
        elif isinstance(message, (OrderBookSnapshot, OrderBookDiff)):
            self._update_book(message, now)
        self._publish(message)

    def _update_book(self, message: OrderBookSnapshot | OrderBookDiff, now: float) -> None:
        book = self._books.get(message.pair_symbol)
        if book is None or message.pair_symbol in self._resyncing:
            return
        try:
            if isinstance(message, OrderBookSnapshot):
                book.apply_snapshot(message, now)
            else:
                book.apply_diff(message, now)
        except OrderBookResyncRequired as exc:
            logger.info("resyncing order book: %s", exc)
            self._resync(book)

    def _resync(self, book: LocalOrderBook) -> None:
        book.reset()
        self._resyncing.add(book.pair)
        task = asyncio.create_task(self._rejoin_order_book(book.pair))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _rejoin_order_book(self, pair: str) -> None:
        # A join on a channel we are already on returns ok: false without a snapshot.
        try:
            await self._leave("orderbook", pair)
            self._resyncing.discard(pair)
            await self._join("orderbook", pair)
        except WebSocketError as exc:
            logger.warning("order book resync for %s failed: %s", pair, exc)
        finally:
            self._resyncing.discard(pair)

    async def _join(self, channel: str, event: str) -> SubscriptionResult:
        return await self._request_ack(channel, event, join=True)

    async def _leave(self, channel: str, event: str) -> None:
        # Leaving a channel we are not on gets no reply, so a timeout is not an error.
        with contextlib.suppress(WebSocketError):
            await self._request_ack(channel, event, join=False)

    async def _request_ack(self, channel: str, event: str, *, join: bool) -> SubscriptionResult:
        ws = self._ws
        if ws is None:
            raise WebSocketError("not connected")
        key = subscription_key(channel, event, join)
        future = self._pending.get(key)
        if future is None:
            future = asyncio.get_running_loop().create_future()
            self._pending[key] = future
            await self._send(ws, subscription_message(channel, event, join))
        try:
            return await asyncio.wait_for(asyncio.shield(future), self._ack_timeout)
        except TimeoutError as exc:
            self._pending.pop(key, None)
            raise WebSocketError(f"no reply to {key}") from exc

    async def _send(self, ws: ClientConnection, text: str) -> None:
        await self._send_limiter.acquire()
        await ws.send(text)

    def _publish(self, item: Any) -> None:
        if self._events.full():
            self._events.get_nowait()
            self.dropped_events += 1
        self._events.put_nowait(item)

    def _fail_pending(self, error: Exception) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
                future.exception()
        self._pending.clear()
        if self._login_future is not None and not self._login_future.done():
            self._login_future.set_exception(error)
            self._login_future.exception()

    def _on_closed(self) -> None:
        self._ws = None
        if self._fatal is None:
            self._connected.clear()
        for book in self._books.values():
            book.reset()
        self._resyncing.clear()
        self._fail_pending(WebSocketError("connection closed"))
