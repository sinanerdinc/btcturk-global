"""BtcTurkClient: async access to every public and private REST endpoint."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, TypeVar, cast

import httpx
from pydantic import TypeAdapter

from btcturk_global.auth import Signer
from btcturk_global.config import load_settings
from btcturk_global.errors import ApiError, ConfigError, RequestValidationError
from btcturk_global.models import (
    Balance,
    CancelOrdersResult,
    CreatedWithdrawal,
    CryptoChannel,
    CryptoTransaction,
    Currency,
    CurrencyChannel,
    DepositAddress,
    ExchangeInfo,
    OpenOrders,
    Order,
    OrderBook,
    Pair,
    SubmittedOrder,
    Ticker,
    Trade,
    TradeVolume,
    UserTrade,
    Withdrawal,
    WithdrawalAddress,
    WithdrawalDetail,
)
from btcturk_global.ratelimit import DEFAULT_WINDOWS, RateLimiter
from btcturk_global.transport import (
    DEFAULT_BASE_URL,
    DEFAULT_KEEPALIVE_EXPIRY,
    DEFAULT_TIMEOUT,
    Transport,
)

T = TypeVar("T")

DecimalInput = Decimal | str | int
OrderType = Literal["buy", "sell"]
OrderMethod = Literal["limit", "market"]

# Server-side pattern for order prices/quantities and withdrawal amounts.
_DECIMAL_PATTERN = re.compile(r"^\d{0,12}(\.\d{1,16})?$")

_adapters: dict[Any, TypeAdapter[Any]] = {}


def _parse(model: type[T] | Any, data: Any) -> T:
    adapter = _adapters.get(model)
    if adapter is None:
        adapter = TypeAdapter(model)
        _adapters[model] = adapter
    return cast(T, adapter.validate_python(data))


def format_decimal(value: DecimalInput, field: str) -> str:
    """Format a price, quantity or amount as the plain decimal string the API expects.

    float is rejected because it cannot represent most decimal values exactly.
    """
    if isinstance(value, (float, bool)) or not isinstance(value, (Decimal, str, int)):
        raise RequestValidationError(f"{field} must be Decimal, str or int, not {type(value).__name__}")
    try:
        number = Decimal(value) if not isinstance(value, Decimal) else value
    except InvalidOperation as exc:
        raise RequestValidationError(f"{field} is not a decimal number: {value!r}") from exc
    if not number.is_finite():
        raise RequestValidationError(f"{field} must be finite")
    text = format(number, "f")
    if not _DECIMAL_PATTERN.match(text):
        raise RequestValidationError(
            f"{field}={text} must be non-negative with at most 12 integer and 16 decimal digits"
        )
    return text


def _as_list(value: str | Sequence[str] | None) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    return list(value)


def _iso(value: date | datetime | str) -> str:
    return value if isinstance(value, str) else value.isoformat()


class BtcTurkClient:
    """Async BtcTurk Global REST client.

    Credentials come from `api_key` / `api_secret`; when both are omitted they are
    read from BTCTURK_API_KEY / BTCTURK_API_SECRET (environment or .env). Without
    credentials only public endpoints work.
    """

    def __init__(
        self,
        api_key: str | None = None,
        api_secret: str | None = None,
        *,
        nonce: int | None = None,
        env_file: str | Path | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        keepalive_expiry: float = DEFAULT_KEEPALIVE_EXPIRY,
        http2: bool = True,
        rate_limit: bool = True,
        rate_limit_windows: Sequence[tuple[int, float]] = DEFAULT_WINDOWS,
        max_429_retries: int = 2,
        max_retry_after: float = 5.0,
    ) -> None:
        if (api_key is None) != (api_secret is None):
            raise ConfigError("pass both api_key and api_secret, or neither")
        if api_key is None:
            settings = load_settings(env_file)
            if settings.has_credentials:
                assert settings.api_secret is not None
                api_key = settings.api_key
                api_secret = settings.api_secret.get_secret_value()
                nonce = nonce if nonce is not None else settings.nonce

        self.signer = Signer(api_key, api_secret, nonce=nonce) if api_key and api_secret else None
        self._transport = Transport(
            base_url=base_url,
            signer=self.signer,
            limiter=RateLimiter(rate_limit_windows, enabled=rate_limit),
            timeout=timeout,
            keepalive_expiry=keepalive_expiry,
            http2=http2,
            max_429_retries=max_429_retries,
            max_retry_after=max_retry_after,
        )

    @property
    def has_credentials(self) -> bool:
        return self.signer is not None

    async def __aenter__(self) -> BtcTurkClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._transport.aclose()

    async def get_exchange_info(self) -> ExchangeInfo:
        data = await self._transport.request("GET", "/api/v2/server/exchangeinfo")
        return _parse(ExchangeInfo, data)

    async def get_tickers(self, pair_symbol: str | None = None) -> list[Ticker]:
        """Tickers for every pair, or for one pair when `pair_symbol` is set."""
        data = await self._transport.request("GET", "/api/v2/ticker", params={"pairSymbol": pair_symbol})
        return _parse(list[Ticker], data)

    async def get_tickers_by_currency(self, symbol: str) -> list[Ticker]:
        """Tickers for every pair quoted in `symbol` (e.g. USDT)."""
        data = await self._transport.request("GET", "/api/v2/ticker/currency", params={"symbol": symbol})
        return _parse(list[Ticker], data)

    async def get_orderbook(self, pair_symbol: str, limit: int | None = None) -> OrderBook:
        data = await self._transport.request(
            "GET", "/api/v2/orderbook", params={"pairSymbol": pair_symbol, "limit": limit}
        )
        return _parse(OrderBook, data)

    async def get_trades(self, pair_symbol: str, last: int | None = None) -> list[Trade]:
        data = await self._transport.request("GET", "/api/v2/trades", params={"pairSymbol": pair_symbol, "last": last})
        return _parse(list[Trade], data)

    async def get_pairs(self) -> list[Pair]:
        data = await self._transport.request("GET", "/api/v1/pairs", envelope=False)
        return _parse(list[Pair], data)

    async def get_currencies(self) -> list[Currency]:
        data = await self._transport.request("GET", "/api/v1/currencies", envelope=False)
        return _parse(list[Currency], data)

    async def get_currency_channels(self) -> list[CurrencyChannel]:
        data = await self._transport.request("GET", "/api/v2/currency-channels", envelope=False)
        return _parse(list[CurrencyChannel], data)

    async def get_crypto_channels(self) -> list[CryptoChannel]:
        data = await self._transport.request("GET", "/api/v2/crypto-channels", envelope=False)
        return _parse(list[CryptoChannel], data)

    async def get_balances(self, symbol: str | None = None) -> list[Balance]:
        data = await self._transport.request("GET", "/api/v1/users/balances", params={"symbol": symbol}, auth=True)
        return _parse(list[Balance], data)

    async def get_trade_transactions(
        self,
        *,
        order_id: int | None = None,
        type: OrderType | Sequence[OrderType] | None = None,
        symbol: str | Sequence[str] | None = None,
        pair_symbol: str | None = None,
        start_date: int | None = None,
        end_date: int | None = None,
    ) -> list[UserTrade]:
        """Your fills, newest first, at most 200. Dates are Unix milliseconds."""
        others = (type, symbol, pair_symbol, start_date, end_date)
        if order_id is not None and any(value is not None for value in others):
            raise RequestValidationError("order_id cannot be combined with any other filter")
        if symbol is not None and pair_symbol is not None:
            raise RequestValidationError("symbol and pair_symbol cannot be combined")
        params = {
            "orderId": order_id,
            "type": _as_list(type),
            "symbol": _as_list(symbol),
            "pairSymbol": pair_symbol,
            "startDate": start_date,
            "endDate": end_date,
        }
        data = await self._transport.request("GET", "/api/v1/users/transactions/trade", params=params, auth=True)
        return _parse(list[UserTrade], data)

    async def get_crypto_transactions(
        self,
        *,
        type: Literal["deposit", "withdrawal"] | Sequence[Literal["deposit", "withdrawal"]] | None = None,
        symbol: str | Sequence[str] | None = None,
        start_date: int | None = None,
        end_date: int | None = None,
    ) -> list[CryptoTransaction]:
        """Confirmed crypto deposits and withdrawals, newest first, at most 200."""
        params = {
            "type": _as_list(type),
            "symbol": _as_list(symbol),
            "startDate": start_date,
            "endDate": end_date,
        }
        data = await self._transport.request("GET", "/api/v1/users/transactions/crypto", params=params, auth=True)
        return _parse(list[CryptoTransaction], data)

    async def get_open_orders(self, pair_symbol: str | None = None) -> OpenOrders:
        data = await self._transport.request("GET", "/api/v1/openOrders", params={"pairSymbol": pair_symbol}, auth=True)
        return _parse(OpenOrders, data)

    async def get_all_orders(
        self,
        pair_symbol: str,
        *,
        order_id: int | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        page: int | None = None,
        limit: int | None = None,
    ) -> list[Order]:
        params = {
            "pairSymbol": pair_symbol,
            "orderId": order_id,
            "startTime": start_time,
            "endTime": end_time,
            "page": page,
            "limit": limit,
        }
        data = await self._transport.request("GET", "/api/v1/allOrders", params=params, auth=True)
        return _parse(list[Order], data)

    async def get_order(self, order_id: int) -> Order:
        data = await self._transport.request("GET", f"/api/v1/order/{int(order_id)}", auth=True)
        return _parse(Order, data)

    async def submit_order(
        self,
        pair_symbol: str,
        order_type: OrderType,
        order_method: OrderMethod,
        quantity: DecimalInput,
        price: DecimalInput | None = None,
        new_order_client_id: str | None = None,
    ) -> SubmittedOrder:
        """Place a limit or market order.

        For a market buy, `quantity` is the quote amount to spend. A client order id
        is generated when omitted; if the request times out, the raised
        TransportError carries it in `client_id` so the order can be looked up.
        """
        if order_type not in ("buy", "sell"):
            raise RequestValidationError("order_type must be 'buy' or 'sell'")
        if order_method not in ("limit", "market"):
            raise RequestValidationError("order_method must be 'limit' or 'market'")
        if order_method == "limit" and price is None:
            raise RequestValidationError("price is required for limit orders")
        client_id = new_order_client_id or str(uuid.uuid4())
        body: dict[str, Any] = {
            "quantity": format_decimal(quantity, "quantity"),
            "newOrderClientId": client_id,
            "orderMethod": order_method,
            "orderType": order_type,
            "pairSymbol": pair_symbol,
        }
        if price is not None:
            body["price"] = format_decimal(price, "price")
        data = await self._transport.request("POST", "/api/v1/order", body=body, auth=True, client_id=client_id)
        return _parse(SubmittedOrder, data)

    async def cancel_order(self, order_id: int) -> None:
        """Request cancellation. Success means accepted, not necessarily applied yet."""
        await self._transport.request("DELETE", f"/api/v1/order/{int(order_id)}", auth=True)

    async def cancel_orders(self, order_ids: Sequence[int]) -> CancelOrdersResult:
        """Cancel several orders one by one. A partial failure is returned, not raised."""
        ids = [int(order_id) for order_id in order_ids]
        if not ids:
            raise RequestValidationError("order_ids must contain at least one id")
        envelope = await self._transport.request("DELETE", "/api/v1/order", body={"id": ids}, auth=True, envelope=False)
        data = envelope.get("data") or {}
        success = bool(envelope.get("success"))
        if not success and not data.get("uncancelledOrders"):
            raise ApiError(200, code=envelope.get("code"), message=envelope.get("message"), data=data)
        return _parse(CancelOrdersResult, {"success": success, **data})

    async def get_deposit_addresses(self, currency_channel_id: int) -> list[DepositAddress]:
        data = await self._transport.request(
            "GET",
            "/api/v1/crypto-deposit-addresses",
            params={"currencyChannelId": currency_channel_id},
            auth=True,
            envelope=False,
        )
        return _parse(list[DepositAddress], data)

    async def get_deposit_address(self, address_id: int) -> DepositAddress:
        data = await self._transport.request(
            "GET", f"/api/v1/crypto-deposit-addresses/{int(address_id)}", auth=True, envelope=False
        )
        return _parse(DepositAddress, data)

    async def get_withdrawal_addresses(
        self,
        *,
        currency_symbol: str | None = None,
        crypto_channel_id: int | None = None,
        page: int | None = None,
        page_size: int | None = None,
        order_by: Literal["Id"] | None = None,
        order: Literal["Asc", "Desc"] | None = None,
    ) -> list[WithdrawalAddress]:
        params = {
            "currencySymbol": currency_symbol,
            "cryptoChannelId": crypto_channel_id,
            "page": page,
            "pageSize": page_size,
            "orderBy": order_by,
            "order": order,
        }
        data = await self._transport.request(
            "GET", "/api/v1/crypto-withdrawal-addresses", params=params, auth=True, envelope=False
        )
        return _parse(list[WithdrawalAddress], data)

    async def get_withdrawal_address(self, address_id: int) -> WithdrawalAddress:
        data = await self._transport.request(
            "GET", f"/api/v1/crypto-withdrawal-addresses/{int(address_id)}", auth=True, envelope=False
        )
        return _parse(WithdrawalAddress, data)

    async def create_withdrawal(
        self,
        asset: str,
        amount: DecimalInput,
        address: str,
        address_tag: str | None = None,
        unique_transaction_id: str | None = None,
    ) -> CreatedWithdrawal:
        """Create a withdrawal request; funds move only after the e-mail confirmation.

        `asset` is a channelSymbol such as TRC20USDT. A uniqueTransactionId is
        generated when omitted; a TransportError carries it in `client_id`.
        """
        if not asset or not address:
            raise RequestValidationError("asset and address are required")
        transaction_id = unique_transaction_id or str(uuid.uuid4())
        body: dict[str, Any] = {
            "asset": asset,
            "amount": format_decimal(amount, "amount"),
            "address": address,
            "uniqueTransactionId": transaction_id,
        }
        if address_tag is not None:
            body["addressTag"] = address_tag
        data = await self._transport.request(
            "POST", "/api/v1/crypto-withdrawals", body=body, auth=True, client_id=transaction_id
        )
        return _parse(CreatedWithdrawal, data)

    async def get_withdrawals(self, unique_transaction_id: str) -> list[Withdrawal]:
        data = await self._transport.request(
            "GET",
            "/api/v1/crypto-withdrawals",
            params={"uniqueTransactionId": unique_transaction_id},
            auth=True,
            envelope=False,
        )
        return _parse(list[Withdrawal], data)

    async def get_withdrawal(self, withdrawal_id: int) -> WithdrawalDetail:
        data = await self._transport.request(
            "GET", f"/api/v1/crypto-withdrawals/{int(withdrawal_id)}", auth=True, envelope=False
        )
        return _parse(WithdrawalDetail, data)

    async def get_trade_volumes(
        self,
        start_date: date | datetime | str,
        end_date: date | datetime | str,
        pair_id: int | None = None,
    ) -> list[TradeVolume]:
        """Daily traded volume. Dates are ISO-8601; the range must be 30 days or less."""
        params = {"startDate": _iso(start_date), "endDate": _iso(end_date), "pairId": pair_id}
        data = await self._transport.request("GET", "/api/v1/volumes", params=params, auth=True, envelope=False)
        return _parse(list[TradeVolume], data)
