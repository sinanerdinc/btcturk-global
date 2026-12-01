from __future__ import annotations

from btcturk_global.models.base import ApiModel, Dec


class PriceFilter(ApiModel):
    filter_type: str
    min_price: Dec | None = None
    max_price: Dec | None = None
    tick_size: Dec | None = None
    min_exchange_value: Dec | None = None
    min_amount: Dec | None = None
    max_amount: Dec | None = None


class SymbolInfo(ApiModel):
    id: int
    name: str
    name_normalized: str
    status: str
    numerator: str
    denominator: str
    numerator_scale: int
    denominator_scale: int
    has_fraction: bool | None = None
    filters: list[PriceFilter] = []
    order_methods: list[str] = []
    display_format: str | None = None
    commission_from_numerator: bool | None = None
    order: int | None = None
    price_rounding: bool | None = None
    is_new: bool | None = None
    market_price_warning_threshold_percentage: Dec | None = None
    maximum_order_amount: Dec | None = None
    maximum_limit_order_price: Dec | None = None
    minimum_limit_order_price: Dec | None = None


class AddressRule(ApiModel):
    min_len: int | None = None
    max_len: int | None = None


class TagRule(ApiModel):
    enable: bool
    name: str | None = None
    min_len: int | None = None
    max_len: int | None = None


class CurrencyInfo(ApiModel):
    id: int
    symbol: str
    name: str
    min_withdrawal: Dec | None = None
    min_deposit: Dec | None = None
    precision: int
    address: AddressRule | None = None
    currency_type: str
    tag: TagRule | None = None
    color: str | None = None
    is_address_renewable: bool | None = None
    get_auto_address_disabled: bool | None = None
    is_partial_withdrawal_enabled: bool | None = None
    is_new: bool | None = None


class CurrencyOperationBlock(ApiModel):
    currency_symbol: str
    withdrawal_disabled: bool
    deposit_disabled: bool


class ExchangeInfo(ApiModel):
    time_zone: str
    server_time: int
    symbols: list[SymbolInfo]
    currencies: list[CurrencyInfo]
    currency_operation_blocks: list[CurrencyOperationBlock] = []


class Ticker(ApiModel):
    """Market ticker for one pair.

    `daily` is the net change of the price in the quote currency over a rolling 24-hour
    window. Because that window and the cached `last` update at different moments, `daily`
    can differ slightly from `last - open`.

    `daily_percent` is `(last - open) / open * 100`, where `open` is the price at 00:00 UTC.
    For percentage change, use `open` and `last` together; this gives consistent results.
    """

    pair: str
    pair_normalized: str
    timestamp: int
    last: Dec
    high: Dec
    low: Dec
    bid: Dec
    ask: Dec
    open: Dec
    volume: Dec
    average: Dec
    daily: Dec
    daily_percent: Dec
    denominator_symbol: str
    numerator_symbol: str
    order: int | None = None


class OrderBook(ApiModel):
    timestamp: int
    bids: list[tuple[Dec, Dec]]
    asks: list[tuple[Dec, Dec]]


class Trade(ApiModel):
    pair: str
    pair_normalized: str
    numerator: str
    denominator: str
    date: int
    tid: str
    price: Dec
    amount: Dec
    side: str


class Pair(ApiModel):
    id: int
    pair_symbol: str
    numerator_id: int
    numerator_symbol: str
    numerator_precision: int
    denominator_id: int
    denominator_symbol: str
    denominator_precision: int
    is_enabled: bool


class CurrencyImage(ApiModel):
    size: str
    url: str


class Currency(ApiModel):
    id: int
    name: str
    symbol: str
    type: str
    precision: int
    color: str | None = None
    images: list[CurrencyImage] = []
    is_enabled: bool
    is_airdrop: bool | None = None


class CurrencyChannel(ApiModel):
    id: int
    currency_symbol: str
    channel_symbol: str
    channel_name: str


class CryptoChannel(ApiModel):
    id: int
    name: str
