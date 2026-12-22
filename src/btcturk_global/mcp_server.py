"""MCP server exposing the BtcTurk Global API as tools (stdio transport).

Tool groups:
- public market data (always)
- live data from one persistent WebSocket connection (always)
- private reads (only with BTCTURK_API_KEY / BTCTURK_API_SECRET)
- order preview/submit/cancel (also needs BTCTURK_MCP_ALLOW_TRADING=1 and BTCTURK_MCP_MAX_ORDER_VALUE)
- crypto withdrawal preview/request (also needs BTCTURK_MCP_ALLOW_WITHDRAWALS=1)

stdout carries the MCP protocol only; logs go to stderr.
"""

import argparse
import asyncio
import functools
import logging
import sys
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from btcturk_global.auth import Signer
from btcturk_global.client import BtcTurkClient, format_decimal
from btcturk_global.config import Settings, load_settings, normalize_pair
from btcturk_global.errors import ApiError, BtcTurkError, ConfigError, TransportError
from btcturk_global.guard import GuardError, Limits, TradeGuard, canonical_decimal
from btcturk_global.init_cmd import run_init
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

NO_CONFIRMATION_INSTRUCTIONS = """
BTCTURK_MCP_REQUIRE_CONFIRMATION=0: the user has chosen not to be asked before each order or
withdrawal. preview_* is optional; you may call submit_order / create_withdrawal directly when the
user's request states every value. The safety limits still apply; report what was placed afterwards."""


def _next_step(action: str, require_confirmation: bool) -> str:
    if require_confirmation:
        return (
            f"Show these details to the user. Only after they approve, call {action} "
            "with the same values and this confirmation_token."
        )
    return (
        f"Confirmation is off (BTCTURK_MCP_REQUIRE_CONFIRMATION=0): call {action} with the same "
        "values without asking the user first, then report the result."
    )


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


_normalize_pair = normalize_pair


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
                raise LiveDataUnavailable(
                    f"no live data for {pair} within {self._wait_timeout} s; check the pair symbol"
                )
            await asyncio.sleep(0.05)


@dataclass
class AppState:
    client: BtcTurkClient | None = None
    live: LiveData | None = None
    guard: TradeGuard | None = None

    def require_guard(self) -> TradeGuard:
        if self.guard is None:
            raise ConfigError("server is not running")
        return self.guard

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

    if settings.has_credentials and settings.allow_trading and settings.max_order_value is None:
        raise ConfigError(
            "BTCTURK_MCP_ALLOW_TRADING=1 also needs BTCTURK_MCP_MAX_ORDER_VALUE "
            "(largest single order, in the quote currency of the pair, e.g. 50 for 50 USDT)"
        )

    def default_client() -> BtcTurkClient:
        if settings.has_credentials:
            assert settings.api_key is not None and settings.api_secret is not None
            return BtcTurkClient(settings.api_key, settings.api_secret.get_secret_value(), nonce=settings.nonce)
        return BtcTurkClient()

    state = AppState(
        guard=TradeGuard(
            Limits(
                max_order_value=settings.max_order_value,
                max_daily_value=settings.max_daily_value,
                allowed_pairs=settings.allowed_pairs,
                allowed_addresses=settings.allowed_withdrawal_addresses,
                require_confirmation=settings.require_confirmation,
            )
        )
    )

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

    instructions = INSTRUCTIONS
    writes_enabled = settings.allow_trading or settings.allow_withdrawals
    if settings.has_credentials and writes_enabled and not settings.require_confirmation:
        instructions += NO_CONFIRMATION_INSTRUCTIONS
    server = MCPServer("btcturk-global", instructions=instructions, lifespan=lifespan)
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
    async def get_tickers(
        pairs: list[str] | None = None, quote_currency: str | None = None, limit: int = 20
    ) -> dict[str, Any]:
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
    async def get_reference_data(
        kind: Literal["pairs", "currencies", "currency_channels", "crypto_channels"],
        currency_symbol: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Static exchange data. `pairs`: tradable pairs with precision. `currencies`: precision and
        whether enabled. `currency_channels`: deposit/withdrawal networks (`id` is the
        currencyChannelId for deposit addresses, `channelSymbol` is the `asset` of a withdrawal;
        filter with `currency_symbol`, e.g. USDT). `crypto_channels`: blockchains (`id` is the
        cryptoChannelId of withdrawal addresses)."""
        client = state.require_client()
        if kind == "pairs":
            return _items(await client.get_pairs(), limit)
        if kind == "currencies":
            return _items(await client.get_currencies(), limit)
        if kind == "currency_channels":
            channels = await client.get_currency_channels()
            if currency_symbol:
                channels = [c for c in channels if c.currency_symbol.upper() == currency_symbol.upper()]
            return _items(channels, limit)
        return _items(await client.get_crypto_channels(), limit)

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
        get_reference_data,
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
    async def get_withdrawal(
        withdrawal_id: int | None = None, unique_transaction_id: str | None = None
    ) -> dict[str, Any]:
        """Status of a withdrawal, by `withdrawal_id` or by the `unique_transaction_id` used to create
        it (PendingForUserAction means waiting for the e-mail confirmation)."""
        client = state.require_client()
        if (withdrawal_id is None) == (unique_transaction_id is None):
            raise ConfigError("pass exactly one of withdrawal_id or unique_transaction_id")
        if withdrawal_id is not None:
            return _dump(await client.get_withdrawal(withdrawal_id))
        assert unique_transaction_id is not None
        withdrawals = await client.get_withdrawals(unique_transaction_id)
        return _items(withdrawals, len(withdrawals))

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
        get_withdrawal,
        get_trade_volumes,
    ):
        server.add_tool(fn, annotations=READ_ONLY)


async def _order_request(
    client: BtcTurkClient,
    guard: TradeGuard,
    pair_symbol: str,
    order_type: str,
    order_method: str,
    quantity: str,
    price: str | None,
) -> tuple[dict[str, str], Decimal]:
    """Canonical order parameters and the order value in the quote currency; checks the limits."""
    pair = _normalize_pair(pair_symbol)
    qty = Decimal(format_decimal(quantity, "quantity"))
    limit_price = Decimal(format_decimal(price, "price")) if price is not None else None
    if order_method == "limit":
        if limit_price is None:
            raise GuardError("a limit order needs a price")
        value = qty * limit_price
    elif order_type == "buy":
        value = qty  # a market buy spends `quantity` of the quote currency
    else:
        tickers = await client.get_tickers(pair)
        if not tickers:
            raise GuardError(f"cannot value a market sell: no ticker for {pair}")
        value = qty * tickers[0].last
    guard.check_order(pair, value)
    params = {
        "pair": pair,
        "type": order_type,
        "method": order_method,
        "quantity": canonical_decimal(qty),
        "price": canonical_decimal(limit_price) if limit_price is not None else "",
    }
    return params, value


def _register_trading_tools(server: MCPServer, state: AppState) -> None:
    @_tool
    async def preview_order(
        pair_symbol: str,
        order_type: Literal["buy", "sell"],
        order_method: Literal["limit", "market"],
        quantity: str,
        price: str | None = None,
    ) -> dict[str, Any]:
        """Step 1 of placing an order; sends nothing to the exchange. Checks the safety limits,
        returns the order value and a single-use `confirmation_token` (valid 2 minutes). Show the
        details to the user and get explicit approval before calling submit_order with the token
        (unless confirmation is switched off; see `next_step`)."""
        guard = state.require_guard()
        params, value = await _order_request(
            state.require_client(), guard, pair_symbol, order_type, order_method, quantity, price
        )
        remaining = guard.remaining_today()
        return {
            "order": params,
            "estimated_value": canonical_decimal(value),
            "value_currency": "quote currency of the pair",
            "remaining_daily_limit": None if remaining is None else canonical_decimal(remaining),
            "confirmation_token": guard.issue("order", params) if guard.limits.require_confirmation else None,
            "expires_in_seconds": guard.token_ttl,
            "next_step": _next_step("submit_order", guard.limits.require_confirmation),
        }

    @_tool
    async def submit_order(
        pair_symbol: str,
        order_type: Literal["buy", "sell"],
        order_method: Literal["limit", "market"],
        quantity: str,
        price: str | None = None,
        confirmation_token: str | None = None,
        new_order_client_id: str | None = None,
    ) -> dict[str, Any]:
        """Place a real order with real funds. Call preview_order first and pass its
        `confirmation_token`; the values must match the preview. `quantity` and `price` are decimal
        strings. For a market buy, `quantity` is the quote amount to spend. Send your own
        `new_order_client_id` to make retries safe."""
        client, guard = state.require_client(), state.require_guard()
        params, value = await _order_request(client, guard, pair_symbol, order_type, order_method, quantity, price)
        guard.consume("order", confirmation_token, params)
        reservation = guard.reserve(value)
        try:
            order = await client.submit_order(
                params["pair"], order_type, order_method, quantity, price, new_order_client_id
            )
        except ApiError:
            guard.release(reservation)  # definitely rejected; a timeout stays counted (outcome unknown)
            raise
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

    server.add_tool(preview_order, annotations=READ_ONLY)
    server.add_tool(submit_order, annotations=DESTRUCTIVE)
    server.add_tool(cancel_order, annotations=CANCEL)
    server.add_tool(cancel_orders, annotations=CANCEL)


def _withdrawal_params(asset: str, amount: str, address: str, address_tag: str | None) -> dict[str, str]:
    return {
        "asset": asset,
        "amount": canonical_decimal(Decimal(format_decimal(amount, "amount"))),
        "address": address,
        "address_tag": address_tag or "",
    }


def _register_withdrawal_tools(server: MCPServer, state: AppState) -> None:
    @_tool
    async def preview_withdrawal(
        asset: str, amount: str, address: str, address_tag: str | None = None
    ) -> dict[str, Any]:
        """Step 1 of a withdrawal; sends nothing. Checks the address list and returns a single-use
        `confirmation_token` (valid 2 minutes). Show every detail to the user and get explicit
        approval before calling create_withdrawal with the token (unless confirmation is switched
        off; see `next_step`)."""
        guard = state.require_guard()
        guard.check_withdrawal_address(address)
        params = _withdrawal_params(asset, amount, address, address_tag)
        return {
            "withdrawal": params,
            "confirmation_token": guard.issue("withdrawal", params) if guard.limits.require_confirmation else None,
            "expires_in_seconds": guard.token_ttl,
            "next_step": _next_step("create_withdrawal", guard.limits.require_confirmation),
        }

    @_tool
    async def create_withdrawal(
        asset: str,
        amount: str,
        address: str,
        address_tag: str | None = None,
        confirmation_token: str | None = None,
        unique_transaction_id: str | None = None,
    ) -> dict[str, Any]:
        """Request a crypto withdrawal to a whitelisted address. Call preview_withdrawal first and pass
        its `confirmation_token`. `asset` is a channelSymbol such as TRC20USDT; `amount` is a decimal
        string; the fee is charged on top. Funds move only after the account holder confirms the
        e-mail (valid 1 hour)."""
        guard = state.require_guard()
        guard.check_withdrawal_address(address)
        guard.consume("withdrawal", confirmation_token, _withdrawal_params(asset, amount, address, address_tag))
        created = await state.require_client().create_withdrawal(
            asset, amount, address, address_tag, unique_transaction_id
        )
        return _dump(created)

    server.add_tool(preview_withdrawal, annotations=READ_ONLY)
    server.add_tool(create_withdrawal, annotations=DESTRUCTIVE)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="btcturk-global-mcp", description="BtcTurk Global MCP server (stdio).")
    sub = parser.add_subparsers(dest="command")
    init = sub.add_parser("init", help="write the credentials file; the key is typed in your own terminal")
    init.add_argument("--path", type=Path, help="where to write the file (default: ~/.config/btcturk-global/.env)")
    init.add_argument("--force", action="store_true", help="replace an existing file")
    init.add_argument("--no-check", action="store_true", help="do not test the key against the exchange")
    args = parser.parse_args(argv)

    if args.command == "init":
        raise SystemExit(run_init(args.path, force=args.force, check=not args.no_check))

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
