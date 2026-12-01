import json
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest
import respx

from btcturk_global.auth import Signer
from btcturk_global.client import BtcTurkClient, format_decimal
from btcturk_global.errors import (
    ApiError,
    ConfigError,
    FieldValidationError,
    ProblemError,
    RequestValidationError,
    TransportError,
)

from .conftest import API_KEY, API_SECRET, fixture_bytes

ORDER = {
    "id": 61912740,
    "price": "85400.00",
    "amount": "0.12345678",
    "quantity": "0.12345678",
    "stopPrice": "0",
    "pairSymbol": "BTCUSDT",
    "pairSymbolNormalized": "BTC_USDT",
    "type": "sell",
    "method": "limit",
    "orderClientId": "my-order-1",
    "time": 1647883449587,
    "updateTime": 1647883449587,
    "status": "Untouched",
    "leftAmount": "0.1234567800000000",
}

SUBMITTED = {
    "id": 9932534,
    "datetime": 1543996112263,
    "type": "buy",
    "method": "limit",
    "price": "85400.00",
    "stopPrice": None,
    "quantity": "0.001",
    "pairSymbol": "BTCUSDT",
    "pairSymbolNormalized": "BTC_USDT",
    "newOrderClientId": "test",
}


def envelope(data: object) -> dict[str, object]:
    return {"success": True, "message": "SUCCESS", "code": 0, "data": data}


def assert_signed(request: httpx.Request) -> None:
    stamp = int(request.headers["X-Stamp"])
    assert request.headers["X-PCK"] == API_KEY
    assert request.headers["X-Signature"] == Signer(API_KEY, API_SECRET).sign(stamp)


async def test_balances_signed(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.get("/api/v1/users/balances").respond(200, content=fixture_bytes("balances.json"))

    balances = await private_client.get_balances()

    assert_signed(route.calls.last.request)
    assert balances[0].balance == Decimal("27223.7283250757643288")
    assert balances[1].average_costs[0].cost == Decimal("1245000.12")
    assert balances[0].average_costs[0].cost is None


async def test_balances_unknown_symbol_problem(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/users/balances", params={"symbol": "XYZ"}).respond(
        400,
        json={"title": "Symbol Not Found", "type": "symbol-not-found", "status": 400, "detail": "Symbol 'XYZ' not found"},
    )

    with pytest.raises(ProblemError) as info:
        await private_client.get_balances("XYZ")

    assert info.value.type == "symbol-not-found"


async def test_private_call_without_credentials(public_client: BtcTurkClient) -> None:
    with pytest.raises(ConfigError):
        await public_client.get_balances()


async def test_trade_transactions(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.get("/api/v1/users/transactions/trade").respond(200, content=fixture_bytes("user_trades.json"))

    trades = await private_client.get_trade_transactions(type=["buy", "sell"], symbol=["btc", "try"])

    assert route.calls.last.request.url.query == b"type=buy&type=sell&symbol=btc&symbol=try"
    trade = trades[0]
    assert trade.id == "1181163798924649598"
    assert trade.precise_amount == Decimal("-0.3384081100000000")
    assert trade.role == "taker"


async def test_trade_transactions_order_id_alone(private_client: BtcTurkClient) -> None:
    with pytest.raises(RequestValidationError):
        await private_client.get_trade_transactions(order_id=1, pair_symbol="BTCUSDT")


async def test_trade_transactions_symbol_xor_pair(private_client: BtcTurkClient) -> None:
    with pytest.raises(RequestValidationError):
        await private_client.get_trade_transactions(symbol="btc", pair_symbol="BTCUSDT")


async def test_crypto_transactions(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.get("/api/v1/users/transactions/crypto").respond(200, content=fixture_bytes("crypto_transactions.json"))

    txs = await private_client.get_crypto_transactions(type="deposit", symbol="usdt", start_date=1, end_date=2)

    assert route.calls.last.request.url.query == b"type=deposit&symbol=usdt&startDate=1&endDate=2"
    assert txs[0].confirmation_count == 12
    assert txs[0].precise_amount == Decimal("0.5")


async def test_open_orders(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/openOrders", params={"pairSymbol": "BTCUSDT"}).respond(200, content=fixture_bytes("open_orders.json"))

    orders = await private_client.get_open_orders("BTCUSDT")

    assert orders.asks[0].id == 16060235
    assert orders.bids[0].left_amount == Decimal("0.08956055")


async def test_all_orders(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.get("/api/v1/allOrders").respond(200, content=fixture_bytes("all_orders.json"))

    orders = await private_client.get_all_orders("BTCUSDT", limit=50, page=0)

    assert route.calls.last.request.url.query == b"pairSymbol=BTCUSDT&page=0&limit=50"
    assert orders[1].status == "Canceled"
    assert orders[1].left_amount is None


async def test_all_orders_missing_pair_error(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/allOrders").respond(400, json={"success": False, "message": "PAIR_SYMBOL_IS_NECESSARY", "code": 1079})

    with pytest.raises(ApiError) as info:
        await private_client.get_all_orders("")

    assert info.value.code == 1079


async def test_get_order(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/order/61912740").respond(200, json=envelope(ORDER))

    order = await private_client.get_order(61912740)

    assert order.order_client_id == "my-order-1"
    assert order.left_amount == Decimal("0.1234567800000000")


async def test_submit_limit_order_body(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.post("/api/v1/order").respond(200, json=envelope(SUBMITTED))

    result = await private_client.submit_order(
        "BTCUSDT", "buy", "limit", Decimal("0.00000001"), "85400", new_order_client_id="test"
    )

    request = route.calls.last.request
    assert_signed(request)
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content) == {
        "quantity": "0.00000001",
        "price": "85400",
        "newOrderClientId": "test",
        "orderMethod": "limit",
        "orderType": "buy",
        "pairSymbol": "BTCUSDT",
    }
    assert result.id == 9932534


async def test_submit_order_generates_client_id(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.post("/api/v1/order").respond(200, json=envelope(SUBMITTED))

    await private_client.submit_order("BTCUSDT", "buy", "market", "12")

    body = json.loads(route.calls.last.request.content)
    assert len(body["newOrderClientId"]) == 36
    assert "price" not in body


async def test_submit_order_timeout_exposes_client_id(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.post("/api/v1/order").mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(TransportError) as info:
        await private_client.submit_order("BTCUSDT", "sell", "limit", "0.001", "85400")

    sent = json.loads(route.calls.last.request.content)["newOrderClientId"]
    assert info.value.client_id == sent


async def test_submit_order_duplicate_client_id(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.post("/api/v1/order").respond(
        400, json={"success": False, "message": "DUPLICATE_CLIENT_ORDER_ID", "code": 1246, "data": {"id": 42}}
    )

    with pytest.raises(ApiError) as info:
        await private_client.submit_order("BTCUSDT", "buy", "limit", "0.001", "85400", "dup")

    assert info.value.code == 1246
    assert info.value.data == {"id": 42}


async def test_submit_limit_without_price_rejected(private_client: BtcTurkClient) -> None:
    with pytest.raises(RequestValidationError):
        await private_client.submit_order("BTCUSDT", "buy", "limit", "0.001")


async def test_submit_float_rejected(private_client: BtcTurkClient) -> None:
    with pytest.raises(RequestValidationError):
        await private_client.submit_order("BTCUSDT", "buy", "limit", 0.001, "85400")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("0.00000001"), "0.00000001"),
        (Decimal("1E+2"), "100"),
        ("85400.50", "85400.50"),
        ("1e-8", "0.00000001"),
        (12, "12"),
    ],
)
def test_format_decimal(value: Decimal | str | int, expected: str) -> None:
    assert format_decimal(value, "x") == expected


@pytest.mark.parametrize(
    "value", [0.1, True, "-1", "abc", Decimal("NaN"), "1234567890123", "0.12345678901234567", None]
)
def test_format_decimal_rejects(value: object) -> None:
    with pytest.raises(RequestValidationError):
        format_decimal(value, "x")  # type: ignore[arg-type]


async def test_cancel_order(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.delete("/api/v1/order/123456789").respond(200, json={"success": True, "message": "SUCCESS", "code": 0})

    await private_client.cancel_order(123456789)

    assert_signed(route.calls.last.request)


async def test_cancel_order_not_found(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.delete("/api/v1/order/1").respond(400, json={"success": False, "message": "NO_ORDER_MATCHES_YOUR_REQUEST", "code": 1052})

    with pytest.raises(ApiError) as info:
        await private_client.cancel_order(1)

    assert info.value.code == 1052


async def test_cancel_orders_sends_body_with_delete(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.delete("/api/v1/order").respond(
        200, json={"success": True, "message": None, "code": 0, "data": {"uncancelledOrders": []}}
    )

    result = await private_client.cancel_orders([123456789, 123456790])

    assert route.calls.last.request.content == b'{"id":[123456789,123456790]}'
    assert result.success is True
    assert result.uncancelled_orders == []


async def test_cancel_orders_partial_failure_is_returned(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.delete("/api/v1/order").respond(
        200,
        json={
            "success": False,
            "message": None,
            "code": 0,
            "data": {"uncancelledOrders": [{"id": 123456790, "code": 1052, "message": "NO_ORDER_MATCHES_YOUR_REQUEST"}]},
        },
    )

    result = await private_client.cancel_orders([123456789, 123456790])

    assert result.success is False
    assert result.uncancelled_orders[0].id == 123456790
    assert result.uncancelled_orders[0].code == 1052


async def test_cancel_orders_empty_rejected(private_client: BtcTurkClient) -> None:
    with pytest.raises(RequestValidationError):
        await private_client.cancel_orders([])


async def test_deposit_addresses(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/crypto-deposit-addresses", params={"currencyChannelId": "43"}).respond(
        200, json=[{"id": 1029384, "address": "bc1q", "tag": None}]
    )
    api.get("/api/v1/crypto-deposit-addresses/1029384").respond(200, json={"id": 1029384, "address": "bc1q", "tag": None})

    listed = await private_client.get_deposit_addresses(43)
    single = await private_client.get_deposit_address(1029384)

    assert listed[0] == single


async def test_deposit_address_not_found(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/crypto-deposit-addresses/9").respond(
        404, json={"title": "Not Found", "type": "crypto-deposit-address-not-found", "status": 404, "detail": "Not found"}
    )

    with pytest.raises(ProblemError) as info:
        await private_client.get_deposit_address(9)

    assert info.value.status_code == 404


async def test_withdrawal_addresses(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    item = {
        "id": 5501,
        "address": "bc1q",
        "receiverName": "My Cold Wallet",
        "currencySymbol": "BTC",
        "tag": None,
        "cryptoChannelId": 25,
    }
    route = api.get("/api/v1/crypto-withdrawal-addresses").respond(200, json=[item])
    api.get("/api/v1/crypto-withdrawal-addresses/5501").respond(200, json=item)

    listed = await private_client.get_withdrawal_addresses(currency_symbol="BTC", page_size=10, order_by="Id", order="Desc")
    single = await private_client.get_withdrawal_address(5501)

    assert route.calls.last.request.url.query == b"currencySymbol=BTC&pageSize=10&orderBy=Id&order=Desc"
    assert listed[0].receiver_name == "My Cold Wallet"
    assert single.crypto_channel_id == 25


async def test_create_withdrawal(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    created = {
        "id": 778899,
        "timestamp": 1735866257711,
        "type": "Withdrawal",
        "amount": "-0.5",
        "fee": "-0.0001",
        "address": "bc1q",
        "addressTag": None,
        "asset": "BTC",
    }
    route = api.post("/api/v1/crypto-withdrawals").respond(200, json=envelope(created))

    result = await private_client.create_withdrawal("BTC", Decimal("0.5"), "bc1q", unique_transaction_id="u-1")

    assert json.loads(route.calls.last.request.content) == {
        "asset": "BTC",
        "amount": "0.5",
        "address": "bc1q",
        "uniqueTransactionId": "u-1",
    }
    assert result.fee == Decimal("-0.0001")


async def test_create_withdrawal_timeout_exposes_transaction_id(
    api: respx.MockRouter, private_client: BtcTurkClient
) -> None:
    route = api.post("/api/v1/crypto-withdrawals").mock(side_effect=httpx.ConnectTimeout("slow"))

    with pytest.raises(TransportError) as info:
        await private_client.create_withdrawal("TRC20USDT", "10", "TX", address_tag="memo")

    body = json.loads(route.calls.last.request.content)
    assert body["addressTag"] == "memo"
    assert info.value.client_id == body["uniqueTransactionId"]


async def test_create_withdrawal_field_errors(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.post("/api/v1/crypto-withdrawals").respond(400, json=[{"field": "Address", "message": "MIN_LENGTH_10"}])

    with pytest.raises(FieldValidationError) as info:
        await private_client.create_withdrawal("BTC", "0.5", "short")

    assert info.value.errors[0].message == "MIN_LENGTH_10"


async def test_create_withdrawal_pending_conflict(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.post("/api/v1/crypto-withdrawals").respond(409, json={"success": False, "code": 1059, "message": "EXIST_PENDING_REQUEST"})

    with pytest.raises(ApiError) as info:
        await private_client.create_withdrawal("BTC", "0.5", "bc1q")

    assert (info.value.status_code, info.value.code) == (409, 1059)


async def test_withdrawals_list_keeps_number_precision(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/crypto-withdrawals", params={"uniqueTransactionId": "b1a2"}).respond(
        200, content=fixture_bytes("withdrawals.json")
    )

    withdrawals = await private_client.get_withdrawals("b1a2")

    item = withdrawals[0]
    assert item.amount == Decimal("-0.5")
    assert item.fee == Decimal("-0.0001")
    assert item.created_date == datetime(2025, 8, 24, 10, 0, tzinfo=UTC)
    assert item.confirmation_date is None


async def test_withdrawal_detail(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    api.get("/api/v1/crypto-withdrawals/778899").respond(
        200,
        content=b'{"id":778899,"address":"bc1q","balanceAmount":-0.5,"feeBalanceAmount":-0.0001,'
        b'"createdAt":"2025-08-24T10:00:00Z","cryptoChannelId":25,"currencyId":2,"status":"PendingForUserAction"}',
    )

    detail = await private_client.get_withdrawal(778899)

    assert detail.fee_balance_amount == Decimal("-0.0001")
    assert detail.status == "PendingForUserAction"


async def test_trade_volumes(api: respx.MockRouter, private_client: BtcTurkClient) -> None:
    route = api.get("/api/v1/volumes").respond(
        200,
        content=b'[{"date":"2025-08-20T00:00:00Z","pairId":1,"volume":0.42891234}]',
    )

    volumes = await private_client.get_trade_volumes(date(2025, 8, 1), "2025-08-24", pair_id=1)

    assert route.calls.last.request.url.query == b"startDate=2025-08-01&endDate=2025-08-24&pairId=1"
    assert volumes[0].volume == Decimal("0.42891234")


async def test_credentials_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_API_KEY", API_KEY)
    monkeypatch.setenv("BTCTURK_API_SECRET", API_SECRET)

    async with BtcTurkClient(rate_limit=False) as client:
        assert client.has_credentials


def test_only_one_credential_rejected() -> None:
    with pytest.raises(ConfigError):
        BtcTurkClient(api_key="k")
