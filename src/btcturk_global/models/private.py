from __future__ import annotations

from datetime import datetime

from btcturk_global.models.base import ApiModel, Dec


class AverageCost(ApiModel):
    """Average cost at which the held amount of an asset was bought, per unit.

    `symbol` is the currency the cost is priced in (for example TRY or USDT).
    """

    symbol: str
    cost: Dec | None = None


class Balance(ApiModel):
    asset: str
    asset_name: str
    balance: Dec
    locked: Dec
    free: Dec
    order_fund: Dec
    request_fund: Dec
    precision: int
    timestamp: int
    average_costs: list[AverageCost] = []


class UserTrade(ApiModel):
    id: str
    timestamp: int
    amount: Dec
    precise_amount: Dec | None = None
    fee: Dec
    tax: Dec
    price: Dec
    numerator_symbol: str
    denominator_symbol: str
    order_type: str
    role: str | None = None
    order_id: int
    order_client_id: str | None = None


class CryptoTransaction(ApiModel):
    id: int
    timestamp: int
    amount: Dec
    precise_amount: Dec | None = None
    fee: Dec
    tax: Dec
    balance_type: str
    currency_symbol: str
    address: str | None = None
    tag: str | None = None
    tx_hash: str | None = None
    confirmation_count: int | None = None
    is_confirmed: bool | None = None


class Order(ApiModel):
    """An order as returned by the order endpoints.

    For a market buy, `quantity` is synthetic (the TRY budget divided by an internal
    reference price) and must be ignored. Use `amount` for the base asset received
    and `amount * price` for the quote amount spent.

    For limit orders and market sells, `quantity` is the requested base amount. A fully
    filled order has `amount == quantity` and `left_amount == 0`.
    """

    id: int
    price: Dec
    amount: Dec
    quantity: Dec
    stop_price: Dec | None = None
    pair_symbol: str
    pair_symbol_normalized: str
    type: str
    method: str
    order_client_id: str | None = None
    time: int
    update_time: int
    status: str
    left_amount: Dec | None = None


class OpenOrders(ApiModel):
    asks: list[Order]
    bids: list[Order]


class SubmittedOrder(ApiModel):
    id: int
    datetime: int
    type: str
    method: str
    price: Dec | None = None
    stop_price: Dec | None = None
    quantity: Dec
    pair_symbol: str
    pair_symbol_normalized: str
    new_order_client_id: str | None = None


class UncancelledOrder(ApiModel):
    id: int
    code: int
    message: str | None = None


class CancelOrdersResult(ApiModel):
    """`success` is False when at least one id could not be cancelled; see `uncancelled_orders`."""

    success: bool
    uncancelled_orders: list[UncancelledOrder] = []


class DepositAddress(ApiModel):
    id: int
    address: str
    tag: str | None = None


class WithdrawalAddress(ApiModel):
    id: int
    address: str
    receiver_name: str | None = None
    currency_symbol: str
    tag: str | None = None
    crypto_channel_id: int


class CreatedWithdrawal(ApiModel):
    id: int
    timestamp: int
    type: str
    amount: Dec
    fee: Dec
    address: str
    address_tag: str | None = None
    asset: str


class Withdrawal(ApiModel):
    id: int
    address: str
    amount: Dec
    confirmation_date: datetime | None = None
    confirm_count: int | None = None
    crypto_channel_id: int
    crypto_status: str
    crypto_type: str
    currency_id: int
    currency_symbol: str
    fee: Dec
    fee_currency_id: int | None = None
    pair_last_price: Dec | None = None
    remaining_funds: Dec | None = None
    tag: str | None = None
    tx_hash: str | None = None
    user_id: int | None = None
    unique_transaction_id: str
    created_date: datetime
    updated_date: datetime | None = None


class WithdrawalDetail(ApiModel):
    id: int
    address: str
    balance_amount: Dec
    fee_balance_amount: Dec
    created_at: datetime
    crypto_channel_id: int
    currency_id: int
    status: str


class TradeVolume(ApiModel):
    date: datetime
    pair_id: int
    volume: Dec
