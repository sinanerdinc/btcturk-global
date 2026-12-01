"""MCP server exposing the BtcTurk Global API as tools (stdio transport).

Tool groups:
- public market data (always)
- live data from one persistent WebSocket connection (always)
- private reads (only with BTCTURK_API_KEY / BTCTURK_API_SECRET)
- order submit/cancel (also needs BTCTURK_MCP_ALLOW_TRADING=1)
- crypto withdrawal requests (also needs BTCTURK_MCP_ALLOW_WITHDRAWALS=1)

stdout carries the MCP protocol only; logs go to stderr.
"""

import asyncio
import functools
import logging
import sys
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from btcturk_global.auth import Signer
from btcturk_global.client import BtcTurkClient
from btcturk_global.config import Settings, load_settings
from btcturk_global.errors import ApiError, BtcTurkError, ConfigError, TransportError
from btcturk_global.ws import BtcTurkWebSocket

logger = logging.getLogger(__name__)

MAX_WS_SUBSCRIPTIONS = 50
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)
CANCEL = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)

INSTRUCTIONS = """BtcTurk Global spot exchange. Pair symbols look like BTCUSDT.
Prices, amounts and balances are decimal strings; never convert them to floats.
Times are Unix milliseconds (UTC) unless a field says otherwise.
Errors carry the API `code`; handle them by code, not by message.
Live tools keep a WebSocket subscription open, so repeated calls are cheap and fresh."""


class LiveDataUnavailable(BtcTurkError):
    """No WebSocket data arrived for a pair in time."""


def _dump(value: BaseModel | Sequence[BaseModel]) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return [item.model_dump(mode="json") for item in value]


def _items(values: Sequence[BaseModel], limit: int) -> dict[str, Any]:
    """Cap list output so a full market listing does not flood the model context."""
    return {"items": _dump(values[:limit]), "count": min(len(values), limit), "total": len(values)}


def _wall_clock_ms(monotonic_at: float) -> int:
    return int((time.time() - (time.monotonic() - monotonic_at)) * 1000)


def _normalize_pair(pair: str) -> str:
    return pair.replace("_", "").upper()


def _describe(error: BtcTurkError) -> str:
    if isinstance(error, TransportError) and error.client_id:
        return (
            f"{error}. The outcome is unknown: look up client id {error.client_id} "
            "(orderClientId / uniqueTransactionId) before retrying."
        )
    if isinstance(error, ApiError) and error.data is not None:
        return f"{error} (data: {error.data})"
    return str(error)


def _tool(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Turn package errors into tool errors that keep the API code readable."""

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except BtcTurkError as exc:
            raise ToolError(_describe(exc)) from exc

    return wrapper


class LiveData:
    """One lazily opened WebSocket shared by every live tool.

    The first call for a pair subscribes; later calls read the in-memory state. When
    the 50-subscription limit would be exceeded the least recently used pair is dropped.
    """

    def __init__(
        self,
        ws_factory: Callable[[], BtcTurkWebSocket],
        *,
        max_subscriptions: int = MAX_WS_SUBSCRIPTIONS,
        wait_timeout: float = 5.0,
    ) -> None:
        self._ws_factory = ws_factory
        self._max_subscriptions = max_subscriptions
        self._wait_timeout = wait_timeout
        self._ws: BtcTurkWebSocket | None = None
        self._topics: OrderedDict[tuple[str, str], int] = OrderedDict()
        self._lock = asyncio.Lock()

    @property
    def topics(self) -> list[tuple[str, str]]:
        return list(self._topics)

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()

    async def order_book(self, pair: str, depth: int) -> dict[str, Any]:
        ws = await self._ensure("book", pair)
        await self._wait_for(lambda: (b := ws.order_book(pair)) is not None and b.ready, pair)
        book = ws.order_book(pair)
        assert book is not None and book.updated_at is not None
        bids, asks = book.top(depth)
        return {
            "pair": pair,
            "change_set": book.change_set,
            "bids": [[format(p, "f"), format(a, "f")] for p, a in bids],
            "asks": [[format(p, "f"), format(a, "f")] for p, a in asks],
            "received_at_ms": _wall_clock_ms(book.updated_at),
            "age_seconds": round(time.monotonic() - book.updated_at, 3),
        }

    async def ticker(self, pair: str) -> dict[str, Any]:
        ws = await self._ensure("ticker", pair)
        await self._wait_for(lambda: ws.ticker(pair) is not None, pair)
        latest = ws.ticker(pair)
        assert latest is not None
        ticker, received_at = latest
        return {
            **ticker.model_dump(mode="json"),
            "received_at_ms": _wall_clock_ms(received_at),
            "age_seconds": round(time.monotonic() - received_at, 3),
        }

    async def _ensure(self, kind: Literal["book", "ticker"], pair: str) -> BtcTurkWebSocket:
        async with self._lock:
            if self._ws is None:
                self._ws = self._ws_factory()
                self._ws.start()
            ws = self._ws
            await ws.wait_connected(self._wait_timeout)
            key = (kind, pair)
            if key in self._topics:
                self._topics.move_to_end(key)
                return ws
            cost = 2 if kind == "book" else 1
            while self._topics and sum(self._topics.values()) + cost > self._max_subscriptions:
                (old_kind, old_pair), _ = self._topics.popitem(last=False)
                await self._unsubscribe(ws, old_kind, old_pair)
            self._topics[key] = cost
            try:
                if kind == "book":
                    await ws.subscribe_order_book(pair)
                else:
                    await ws.subscribe("ticker", pair)
            except BtcTurkError:
                self._topics.pop(key, None)
                await self._unsubscribe(ws, kind, pair)
                raise
            return ws

    @staticmethod
    async def _unsubscribe(ws: BtcTurkWebSocket, kind: str, pair: str) -> None:
        if kind == "book":
            await ws.unsubscribe_order_book(pair)
        else:
            await ws.unsubscribe("ticker", pair)

    async def _wait_for(self, ready: Callable[[], bool], pair: str) -> None:
        deadline = time.monotonic() + self._wait_timeout
        while not ready():
            if time.monotonic() >= deadline:
                raise LiveDataUnavailable(f"no live data for {pair} within {self._wait_timeout} s; check the pair symbol")
            await asyncio.sleep(0.05)


@dataclass
class AppState:
    client: BtcTurkClient | None = None
    live: LiveData | None = None

    def require_client(self) -> BtcTurkClient:
        if self.client is None:
            raise ConfigError("server is not running")
        return self.client

    def require_live(self) -> LiveData:
        if self.live is None:
            raise ConfigError("server is not running")
        return self.live


def create_server(
    settings: Settings,
    *,
    client_factory: Callable[[], BtcTurkClient] | None = None,
    ws_factory: Callable[[], BtcTurkWebSocket] | None = None,
    live_wait_timeout: float = 5.0,
) -> MCPServer:
    if settings.has_credentials:
        assert settings.api_key is not None and settings.api_secret is not None
        # Fail at startup, not on the first private call, if the secret is malformed.
        Signer(settings.api_key, settings.api_secret.get_secret_value(), nonce=settings.nonce)

    def default_client() -> BtcTurkClient:
        if settings.has_credentials:
            assert settings.api_key is not None and settings.api_secret is not None
            return BtcTurkClient(settings.api_key, settings.api_secret.get_secret_value(), nonce=settings.nonce)
        return BtcTurkClient()

    state = AppState()

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[AppState]:
        state.client = (client_factory or default_client)()
        state.live = LiveData(ws_factory or BtcTurkWebSocket, wait_timeout=live_wait_timeout)
        try:
            yield state
        finally:
            await state.live.close()
            await state.client.aclose()
            state.client = None
            state.live = None

    server = MCPServer("btcturk-global", instructions=INSTRUCTIONS, lifespan=lifespan)
    _register_public_tools(server, state)
    if settings.has_credentials:
        _register_private_tools(server, state)
        if settings.allow_trading:
            _register_trading_tools(server, state)
        if settings.allow_withdrawals:
            _register_withdrawal_tools(server, state)
    return server


def _register_public_tools(server: MCPServer, state: AppState) -> None:
    @_tool
    async def get_tickers(pairs: list[str] | None = None, quote_currency: str | None = None, limit: int = 20) -> dict[str, Any]:
        """Last price, best bid/ask, 24h high/low/volume. Filter by `pairs` (e.g. ["BTCUSDT"]) or by
        `quote_currency` (e.g. "USDT"); at most `limit` tickers are returned."""
        client = state.require_client()
        if quote_currency:
            tickers = await client.get_tickers_by_currency(quote_currency)
        elif pairs and len(pairs) == 1:
            tickers = await client.get_tickers(pairs[0])
        else:
            tickers = await client.get_tickers()
        if pairs:
            wanted = {_normalize_pair(p) for p in pairs}
            tickers = [t for t in tickers if t.pair in wanted]
        return _items(tickers, limit)

    @_tool
    async def get_order_book(pair_symbol: str, depth: int = 10) -> dict[str, Any]:
        """Order book snapshot over REST: `depth` levels per side (server maximum 100)."""
        book = await state.require_client().get_orderbook(pair_symbol, limit=depth)
        return _dump(book)

    @_tool
    async def get_recent_trades(pair_symbol: str, last: int = 20) -> dict[str, Any]:
        """Latest trades for a pair (`last` between 1 and 50). `side` is the taker's side."""
        trades = await state.require_client().get_trades(pair_symbol, last=last)
        return _items(trades, len(trades))

    @_tool
    async def get_exchange_info(pairs: list[str] | None = None, limit: int = 20) -> dict[str, Any]:
        """Pair rules: status, numeratorScale (quantity decimals), denominatorScale (price decimals),
        filters (minPrice, maxPrice, minExchangeValue) and allowed order methods. Filter by `pairs`."""
        info = await state.require_client().get_exchange_info()
        symbols = info.symbols
        if pairs:
            wanted = {_normalize_pair(p) for p in pairs}
            symbols = [s for s in symbols if s.name in wanted]
        return {"server_time": info.server_time, "symbols": _items(symbols, limit)}

    @_tool
    async def get_pairs(limit: int = 100) -> dict[str, Any]:
        """Tradable pairs with their numerator/denominator symbols and precision."""
        return _items(await state.require_client().get_pairs(), limit)

    @_tool
    async def get_currencies(limit: int = 100) -> dict[str, Any]:
        """Currencies with precision and whether they are enabled."""
        return _items(await state.require_client().get_currencies(), limit)

    @_tool
    async def get_currency_channels(currency_symbol: str | None = None) -> dict[str, Any]:
        """Deposit/withdrawal networks. `id` is the currencyChannelId for deposit addresses and
        `channelSymbol` the `asset` of a withdrawal. Filter by `currency_symbol` (e.g. USDT)."""
        channels = await state.require_client().get_currency_channels()
        if currency_symbol:
            channels = [c for c in channels if c.currency_symbol.upper() == currency_symbol.upper()]
        return _items(channels, len(channels))

    @_tool
    async def get_crypto_channels() -> dict[str, Any]:
        """Blockchain networks; `id` is the cryptoChannelId of withdrawal addresses."""
        channels = await state.require_client().get_crypto_channels()
        return _items(channels, len(channels))

    @_tool
    async def get_live_ticker(pair_symbol: str) -> dict[str, Any]:
        """Ticker from the WebSocket feed (refreshed about every 750 ms), with the time it arrived."""
        return await state.require_live().ticker(_normalize_pair(pair_symbol))

    @_tool
    async def get_live_order_book(pair_symbol: str, depth: int = 10) -> dict[str, Any]:
        """Order book kept up to date from the WebSocket feed, with the time of the last change."""
        return await state.require_live().order_book(_normalize_pair(pair_symbol), depth)

    for fn in (
        get_tickers,
        get_order_book,
        get_recent_trades,
        get_exchange_info,
        get_pairs,
        get_currencies,
        get_currency_channels,
        get_crypto_channels,
        get_live_ticker,
        get_live_order_book,
    ):
        server.add_tool(fn, annotations=READ_ONLY)


def _register_private_tools(server: MCPServer, state: AppState) -> None:
    @_tool
    async def get_balances(symbol: str | None = None, include_zero: bool = False) -> dict[str, Any]:
        """Your balances: free, locked (orderFund + requestFund) and total. Zero balances are
        hidden unless `include_zero` is true."""
        balances = await state.require_client().get_balances(symbol)
        if not include_zero:
            balances = [b for b in balances if b.balance != 0]
        return _items(balances, len(balances))

    @_tool
    async def get_open_orders(pair_symbol: str | None = None) -> dict[str, Any]:
        """Your open orders, split into asks and bids."""
        return _dump(await state.require_client().get_open_orders(pair_symbol))

    @_tool
    async def get_all_orders(
        pair_symbol: str,
        start_time: int | None = None,
        end_time: int | None = None,
        page: int | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Your orders of any status for one pair (last month by default; `limit` 1-50, `page` from 0)."""
        orders = await state.require_client().get_all_orders(
            pair_symbol, start_time=start_time, end_time=end_time, page=page, limit=limit
        )
        return _items(orders, len(orders))

    @_tool
    async def get_order(order_id: int) -> dict[str, Any]:
        """One of your orders by id."""
        return _dump(await state.require_client().get_order(order_id))

    @_tool
    async def get_trade_history(
        pair_symbol: str | None = None,
        order_id: int | None = None,
        start_date: int | None = None,
        end_date: int | None = None,
    ) -> dict[str, Any]:
        """Your fills, newest first, at most 200 (last 30 days by default). `order_id` cannot be
        combined with other filters."""
        trades = await state.require_client().get_trade_transactions(
            order_id=order_id, pair_symbol=pair_symbol, start_date=start_date, end_date=end_date
        )
        return _items(trades, len(trades))

    @_tool
    async def get_crypto_transactions(
        type: Literal["deposit", "withdrawal"] | None = None,
        symbol: str | None = None,
        start_date: int | None = None,
        end_date: int | None = None,
    ) -> dict[str, Any]:
        """Your confirmed crypto deposits and withdrawals, newest first, at most 200."""
        txs = await state.require_client().get_crypto_transactions(
            type=type, symbol=symbol, start_date=start_date, end_date=end_date
        )
        return _items(txs, len(txs))

    @_tool
    async def get_deposit_addresses(currency_channel_id: int) -> dict[str, Any]:
        """Your deposit addresses for a currency channel (id from get_currency_channels)."""
        addresses = await state.require_client().get_deposit_addresses(currency_channel_id)
        return _items(addresses, len(addresses))

    @_tool
    async def get_withdrawal_addresses(
        currency_symbol: str | None = None, crypto_channel_id: int | None = None
    ) -> dict[str, Any]:
        """Your whitelisted withdrawal addresses (added in the app with 2FA)."""
        addresses = await state.require_client().get_withdrawal_addresses(
            currency_symbol=currency_symbol, crypto_channel_id=crypto_channel_id
        )
        return _items(addresses, len(addresses))

    @_tool
    async def get_withdrawals(unique_transaction_id: str) -> dict[str, Any]:
        """Find a withdrawal by the uniqueTransactionId used to create it."""
        withdrawals = await state.require_client().get_withdrawals(unique_transaction_id)
        return _items(withdrawals, len(withdrawals))

    @_tool
    async def get_withdrawal(withdrawal_id: int) -> dict[str, Any]:
        """Status of one withdrawal (PendingForUserAction means waiting for the e-mail confirmation)."""
        return _dump(await state.require_client().get_withdrawal(withdrawal_id))

    @_tool
    async def get_trade_volumes(start_date: str, end_date: str, pair_id: int | None = None) -> dict[str, Any]:
        """Your daily traded volume. Dates are ISO-8601 (e.g. 2025-08-01); range at most 30 days."""
        volumes = await state.require_client().get_trade_volumes(start_date, end_date, pair_id)
        return _items(volumes, len(volumes))

    for fn in (
        get_balances,
        get_open_orders,
        get_all_orders,
        get_order,
        get_trade_history,
        get_crypto_transactions,
        get_deposit_addresses,
        get_withdrawal_addresses,
        get_withdrawals,
        get_withdrawal,
        get_trade_volumes,
    ):
        server.add_tool(fn, annotations=READ_ONLY)


def _register_trading_tools(server: MCPServer, state: AppState) -> None:
    @_tool
    async def submit_order(
        pair_symbol: str,
        order_type: Literal["buy", "sell"],
        order_method: Literal["limit", "market"],
        quantity: str,
        price: str | None = None,
        new_order_client_id: str | None = None,
    ) -> dict[str, Any]:
        """Place a real order with real funds. `quantity` and `price` are decimal strings. For a
        market buy, `quantity` is the quote amount to spend. Send your own `new_order_client_id`
        to make retries safe."""
        order = await state.require_client().submit_order(
            pair_symbol, order_type, order_method, quantity, price, new_order_client_id
        )
        return _dump(order)

    @_tool
    async def cancel_order(order_id: int) -> dict[str, Any]:
        """Cancel one open order. Accepted means queued; confirm with get_order."""
        await state.require_client().cancel_order(order_id)
        return {"order_id": order_id, "accepted": True}

    @_tool
    async def cancel_orders(order_ids: list[int]) -> dict[str, Any]:
        """Cancel several open orders one by one. Ids that failed are listed in uncancelled_orders."""
        return _dump(await state.require_client().cancel_orders(order_ids))

    server.add_tool(submit_order, annotations=DESTRUCTIVE)
    server.add_tool(cancel_order, annotations=CANCEL)
    server.add_tool(cancel_orders, annotations=CANCEL)


def _register_withdrawal_tools(server: MCPServer, state: AppState) -> None:
    @_tool
    async def create_withdrawal(
        asset: str,
        amount: str,
        address: str,
        address_tag: str | None = None,
        unique_transaction_id: str | None = None,
    ) -> dict[str, Any]:
        """Request a crypto withdrawal to a whitelisted address. `asset` is a channelSymbol such as
        TRC20USDT; `amount` is a decimal string; the fee is charged on top. Funds move only after
        the account holder confirms the e-mail (valid 1 hour)."""
        created = await state.require_client().create_withdrawal(
            asset, amount, address, address_tag, unique_transaction_id
        )
        return _dump(created)

    server.add_tool(create_withdrawal, annotations=DESTRUCTIVE)


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = load_settings()
        server = create_server(settings)
    except ConfigError as exc:
        print(f"btcturk-global-mcp: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    server.run("stdio")


if __name__ == "__main__":
    main()
