"""WebSocket feed messages. Market data uses short codes (PS, B, A, ...), private messages camelCase."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from btcturk_global.models.base import ApiModel, Dec


class _CodedModel(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_by_name=True, validate_by_alias=True, frozen=True)


class TickerUpdate(_CodedModel):
    pair_symbol: str = Field(alias="PS")
    numerator_symbol: str = Field(alias="NS")
    denominator_symbol: str = Field(alias="DS")
    pair_id: int | None = Field(None, alias="PId")
    bid: Dec = Field(alias="B")
    ask: Dec = Field(alias="A")
    bid_amount: Dec = Field(alias="BA")
    ask_amount: Dec = Field(alias="AA")
    last: Dec = Field(alias="LA")
    high: Dec = Field(alias="H")
    low: Dec = Field(alias="L")
    open: Dec = Field(alias="O")
    volume: Dec = Field(alias="V")
    average: Dec = Field(alias="AV")
    daily: Dec = Field(alias="D")
    daily_percent: Dec = Field(alias="DP")
    order: int | None = Field(None, alias="Ord")


class PairTicker(TickerUpdate):
    """401 item or 402 payload: one pair's ticker."""


class AllTickers(_CodedModel):
    """401: every pair's ticker in one message."""

    items: list[PairTicker]


class WsTrade(_CodedModel):
    timestamp: int = Field(alias="D")
    id: str = Field(alias="I")
    amount: Dec = Field(alias="A")
    price: Dec = Field(alias="P")
    pair_symbol: str | None = Field(None, alias="PS")
    side: int = Field(alias="S")


class TradeEvent(WsTrade):
    """422: one execution. `side` is the taker's side: 0 buy, 1 sell."""


class RecentTrades(_CodedModel):
    """421: the pair's recent trades, sent once after subscribing to `trade`, oldest first."""

    symbol: str
    items: list[WsTrade]


class BookLevel(_CodedModel):
    price: Dec = Field(alias="P")
    amount: Dec = Field(alias="A")


class BookChange(BookLevel):
    change: int = Field(alias="CP")


class OrderBookSnapshot(_CodedModel):
    """431: full book."""

    change_set: int = Field(alias="CS")
    pair_symbol: str = Field(alias="PS")
    bids: list[BookLevel] = Field(alias="BO")
    asks: list[BookLevel] = Field(alias="AO")


class OrderBookDiff(_CodedModel):
    """432: levels changed since the previous change set."""

    change_set: int = Field(alias="CS")
    pair_symbol: str = Field(alias="PS")
    bids: list[BookChange] = Field(alias="BO")
    asks: list[BookChange] = Field(alias="AO")


class SubscriptionResult(ApiModel):
    """100: reply to a 151 join/leave. `message` is "<join|leave>|<channel>:<event>"."""

    ok: bool
    message: str


class LoginResult(ApiModel):
    """114 reply."""

    ok: bool
    id: int = 0
    message: str | None = None


class BalanceUpdated(ApiModel):
    """201: balances changed; re-read them over REST. The payload is opaque."""

    user_id: int


class UserTradeEvent(ApiModel):
    """423: one of your orders executed."""

    id: str
    order_id: int
    timestamp: int
    numerator_symbol: str
    denominator_symbol: str
    amount: Dec
    price: Dec
    fee: Dec
    tax: Dec
    order_type: str
    role: str | None = None
    order_client_id: str | None = None
    precise_amount: Dec | None = None


class OrderMatched(ApiModel):
    """441: one of your orders matched."""

    id: int
    user: int
    is_bid: bool
    method: int
    pair: int
    symbol: str
    amount: Dec
    price: Dec
    client_id: str | None = None
    timestamp: int


class OrderEvent(ApiModel):
    id: int
    user_id: int
    pair_id: int
    symbol: str
    method: int
    order_type: int
    price: Dec
    amount: Dec
    num_left: Dec
    denom_left: Dec
    new_order_client_id: str | None = None


class OrderInserted(OrderEvent):
    """451: one of your orders entered the book."""


class OrderCancelled(OrderEvent):
    """452: one of your orders was cancelled."""


WsEvent = (
    AllTickers
    | PairTicker
    | RecentTrades
    | TradeEvent
    | OrderBookSnapshot
    | OrderBookDiff
    | BalanceUpdated
    | UserTradeEvent
    | OrderMatched
    | OrderInserted
    | OrderCancelled
)
