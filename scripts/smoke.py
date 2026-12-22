"""Run an end-to-end check of the public and private endpoints with a real API key.

Usage (from the project root): uv run python scripts/smoke.py

What it does with your account:
- Read-only calls for balances, orders, transactions, addresses and volumes.
- Order lifecycle: places BUY limit orders 15% below the last price (they cannot fill),
  reads them back with get_open_orders / get_all_orders / get_order and cancels them
  with cancel_order and cancel_orders. Each order locks about 20 USDT until cancelled.
- create_withdrawal is never called, because it would create a real withdrawal request.

Printed output: statuses, ids, counts, masked addresses (first 6 and last 4 characters),
and balances only for assets you hold. API keys are never printed.
"""

import asyncio
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from pathlib import Path
from typing import TypeVar

from pydantic import ValidationError

from btcturk_global.client import BtcTurkClient
from btcturk_global.errors import BtcTurkError
from btcturk_global.models.private import Balance
from btcturk_global.models.public import SymbolInfo
from btcturk_global.ws import BtcTurkWebSocket

PAIR = "BTCUSDT"
PRICE_FACTOR = Decimal("0.85")
MIN_ORDER_VALUE = Decimal("20")
CANCEL_POLL_SECONDS = 5

T = TypeVar("T")


class Report:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.skipped = 0

    def ok(self, name: str, detail: str = "", elapsed_ms: float | None = None) -> None:
        self.passed += 1
        self._log("OK", name, detail, elapsed_ms)

    def fail(self, name: str, detail: str = "", elapsed_ms: float | None = None) -> None:
        self.failed += 1
        self._log("FAIL", name, detail, elapsed_ms)

    def skip(self, name: str, reason: str) -> None:
        self.skipped += 1
        self._log("SKIP", name, reason, None)

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.ok(name, detail)
        else:
            self.fail(name, detail)

    @staticmethod
    def _log(status: str, name: str, detail: str, elapsed_ms: float | None) -> None:
        timing = f" ({elapsed_ms:.0f} ms)" if elapsed_ms is not None else ""
        suffix = f" {detail}" if detail else ""
        print(f"[{status:<4}] {name}{timing}{suffix}", flush=True)


def mask_address(address: str) -> str:
    if len(address) <= 10:
        return "*" * len(address)
    return f"{address[:6]}...{address[-4:]}"


def describe_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        # Print locations only: the input values would expose account data.
        problems = [f"{'.'.join(str(part) for part in error['loc'])}: {error['type']}" for error in exc.errors()[:3]]
        return f"ValidationError {'; '.join(problems)}"
    if isinstance(exc, BtcTurkError):
        code = getattr(exc, "code", None)
        message = getattr(exc, "message", None) or str(exc)
        return f"{type(exc).__name__} code={code} message={message}"
    return type(exc).__name__


async def step(
    report: Report,
    name: str,
    call: Callable[[], Awaitable[T]],
    describe: Callable[[T], str] | None = None,
) -> tuple[bool, T | None]:
    started = time.perf_counter()
    try:
        result = await call()
    except Exception as exc:
        report.fail(name, describe_error(exc), (time.perf_counter() - started) * 1000)
        return False, None
    detail = describe(result) if describe is not None else ""
    report.ok(name, detail, (time.perf_counter() - started) * 1000)
    return True, result


def section(title: str) -> None:
    print(f"\n== {title} ==", flush=True)


def explain_missing_credentials(env_exists: bool) -> None:
    print("No API credentials were found, so the private endpoints cannot be tested.\n")
    if not env_exists:
        print("There is no .env file in this folder. Set it up first:")
        print("  1. cp .env.example .env")
    else:
        print("A .env file exists, but BTCTURK_API_KEY / BTCTURK_API_SECRET are empty or missing. Fill them in:")
    print("  2. Open .env and set BTCTURK_API_KEY=... and BTCTURK_API_SECRET=... (no quotation marks)")
    print("  3. Run this script again from the project root: uv run python scripts/smoke.py")


async def check_public(client: BtcTurkClient, report: Report) -> None:
    section("Public REST")
    await step(report, "get_exchange_info", client.get_exchange_info, lambda i: f"symbols={len(i.symbols)}")
    await step(report, "get_tickers", lambda: client.get_tickers(PAIR), lambda t: f"last={t[0].last}")
    await step(report, "get_orderbook", lambda: client.get_orderbook(PAIR, limit=5), lambda b: f"bids={len(b.bids)}")


def print_held_balances(balances: list[Balance]) -> None:
    held = [item for item in balances if item.balance > 0]
    if not held:
        print("    no assets with a non-zero balance")
    for item in held:
        print(f"    {item.asset}: free={item.free} locked={item.locked}")


async def check_private_reads(client: BtcTurkClient, report: Report) -> None:
    section("Private REST: read-only")
    ok, balances = await step(
        report,
        "get_balances",
        client.get_balances,
        lambda b: f"count={len(b)} held={sum(1 for item in b if item.balance > 0)}",
    )
    if ok and balances is not None:
        print_held_balances(balances)
    await step(report, "get_balances(USDT)", lambda: client.get_balances("USDT"), lambda b: f"count={len(b)}")
    await step(
        report,
        f"get_trade_transactions({PAIR})",
        lambda: client.get_trade_transactions(pair_symbol=PAIR),
        lambda t: f"count={len(t)}",
    )
    await step(report, "get_crypto_transactions", client.get_crypto_transactions, lambda t: f"count={len(t)}")
    await step(
        report,
        "get_open_orders (all pairs)",
        client.get_open_orders,
        lambda o: f"bids={len(o.bids)} asks={len(o.asks)}",
    )
    await step(report, f"get_all_orders({PAIR})", lambda: client.get_all_orders(PAIR, limit=50), lambda o: f"count={len(o)}")
    today = date.today()
    await step(
        report,
        "get_trade_volumes (last 7 days)",
        lambda: client.get_trade_volumes(today - timedelta(days=7), today),
        lambda v: f"count={len(v)}",
    )


async def check_addresses(client: BtcTurkClient, report: Report) -> None:
    section("Private REST: addresses and withdrawals")
    ok, channels = await step(
        report, "get_currency_channels (public)", client.get_currency_channels, lambda c: f"channels={len(c)}"
    )
    channel = next((c for c in channels or [] if c.currency_symbol == "USDT"), None) if ok else None
    if channel is None:
        report.skip("get_deposit_addresses", "no USDT channel found")
        report.skip("get_deposit_address", "no USDT channel found")
    else:
        ok, deposit_addresses = await step(
            report,
            f"get_deposit_addresses(channel {channel.id})",
            lambda: client.get_deposit_addresses(channel.id),
            lambda a: f"count={len(a)}",
        )
        for item in deposit_addresses or []:
            print(f"    id={item.id} address={mask_address(item.address)}")
        if ok and deposit_addresses:
            await step(
                report,
                "get_deposit_address",
                lambda: client.get_deposit_address(deposit_addresses[0].id),
                lambda a: f"id={a.id} address={mask_address(a.address)}",
            )
        else:
            report.skip("get_deposit_address", "no deposit address on this channel")

    ok, withdrawal_addresses = await step(
        report, "get_withdrawal_addresses", client.get_withdrawal_addresses, lambda a: f"count={len(a)}"
    )
    for item in withdrawal_addresses or []:
        print(f"    id={item.id} currency={item.currency_symbol} address={mask_address(item.address)}")
    if ok and withdrawal_addresses:
        await step(
            report,
            "get_withdrawal_address",
            lambda: client.get_withdrawal_address(withdrawal_addresses[0].id),
            lambda a: f"id={a.id} address={mask_address(a.address)}",
        )
    else:
        report.skip("get_withdrawal_address", "no saved withdrawal address")

    await step(
        report,
        "get_withdrawals (unknown unique id, expects none)",
        lambda: client.get_withdrawals(str(uuid.uuid4())),
        lambda w: f"count={len(w)}",
    )
    report.skip("get_withdrawal", "needs the id of an existing withdrawal; none is created by this script")
    report.skip("create_withdrawal", "never called: it would create a real withdrawal request")


def min_order_value(symbol: SymbolInfo) -> Decimal:
    exchange_minimums = [f.min_exchange_value * 2 for f in symbol.filters if f.min_exchange_value is not None]
    return max([MIN_ORDER_VALUE, *exchange_minimums])


async def plan_order(client: BtcTurkClient, report: Report) -> tuple[Decimal, Decimal] | None:
    _, info = await step(report, "order sizing: get_exchange_info", client.get_exchange_info)
    _, tickers = await step(report, "order sizing: get_tickers", lambda: client.get_tickers(PAIR))
    if info is None or tickers is None:
        return None
    symbol = next(s for s in info.symbols if s.name == PAIR)
    price_step = Decimal(1).scaleb(-symbol.denominator_scale)
    quantity_step = Decimal(1).scaleb(-symbol.numerator_scale)
    price = (tickers[0].last * PRICE_FACTOR).quantize(price_step, rounding=ROUND_DOWN)
    quantity = (min_order_value(symbol) / price).quantize(quantity_step, rounding=ROUND_UP)
    print(f"test order: BUY {quantity} {PAIR} at {price} (last {tickers[0].last}, {PRICE_FACTOR:.0%} of it)")
    return price, quantity


async def place_test_order(
    client: BtcTurkClient, report: Report, name: str, price: Decimal, quantity: Decimal
) -> int | None:
    _, submitted = await step(
        report,
        name,
        lambda: client.submit_order(PAIR, "buy", "limit", quantity=quantity, price=price),
        lambda o: f"id={o.id}",
    )
    return submitted.id if submitted is not None else None


async def wait_for_status(client: BtcTurkClient, order_id: int, expected: str) -> str:
    status = "unknown"
    for _ in range(CANCEL_POLL_SECONDS):
        await asyncio.sleep(1)
        status = (await client.get_order(order_id)).status
        if status == expected:
            break
    return status


async def confirm_cancelled(client: BtcTurkClient, report: Report, order_id: int, open_ids: set[int]) -> None:
    ok, status = await step(
        report, "get_order (after cancel)", lambda: wait_for_status(client, order_id, "Canceled"), lambda s: f"status={s}"
    )
    report.check(f"order {order_id} is Canceled", ok and status == "Canceled")
    if ok and status == "Canceled":
        open_ids.discard(order_id)


async def check_order_lifecycle(client: BtcTurkClient, report: Report) -> None:
    section(f"Private REST: order lifecycle ({PAIR}, orders cannot fill)")
    plan = await plan_order(client, report)
    if plan is None:
        report.skip("order lifecycle", "could not size the test order")
        return
    price, quantity = plan
    open_ids: set[int] = set()
    try:
        order_id = await place_test_order(client, report, "submit_order (order 1)", price, quantity)
        if order_id is None:
            return
        open_ids.add(order_id)

        ok, open_orders = await step(
            report,
            f"get_open_orders({PAIR})",
            lambda: client.get_open_orders(PAIR),
            lambda o: f"bids={len(o.bids)} asks={len(o.asks)}",
        )
        report.check("order 1 is listed in open orders", open_orders is not None and any(o.id == order_id for o in open_orders.bids))

        ok, all_orders = await step(
            report, f"get_all_orders({PAIR})", lambda: client.get_all_orders(PAIR, limit=50), lambda o: f"count={len(o)}"
        )
        report.check("order 1 is listed in all orders", all_orders is not None and any(o.id == order_id for o in all_orders))

        ok, order = await step(report, "get_order", lambda: client.get_order(order_id), lambda o: f"status={o.status}")
        report.check("order 1 is Untouched", order is not None and order.status == "Untouched")

        await step(
            report,
            "get_trade_transactions(order_id)",
            lambda: client.get_trade_transactions(order_id=order_id),
            lambda t: f"count={len(t)} (0 expected)",
        )

        ok, _ = await step(report, "cancel_order", lambda: client.cancel_order(order_id))
        if ok:
            await confirm_cancelled(client, report, order_id, open_ids)

        second_id = await place_test_order(client, report, "submit_order (order 2)", price, quantity)
        if second_id is None:
            return
        open_ids.add(second_id)
        ok, result = await step(
            report,
            "cancel_orders",
            lambda: client.cancel_orders([second_id]),
            lambda r: f"success={r.success} uncancelled={len(r.uncancelled_orders)}",
        )
        report.check("cancel_orders reports success", result is not None and result.success)
        if result is not None:
            await confirm_cancelled(client, report, second_id, open_ids)
    finally:
        for leftover in sorted(open_ids):
            await step(report, f"cleanup: cancel_order({leftover})", lambda leftover=leftover: client.cancel_order(leftover))


async def check_websocket(report: Report) -> None:
    section("WebSocket (public)")
    try:
        async with BtcTurkWebSocket() as ws:
            await ws.subscribe("ticker", PAIR)
            await ws.subscribe_order_book(PAIR)
            await asyncio.sleep(3)
            # Read inside the block: closing the connection resets the local book.
            ticker = ws.ticker(PAIR)
            book = ws.order_book(PAIR)
            book_ready = bool(book and book.ready)
    except Exception as exc:
        report.fail("websocket", describe_error(exc))
        return
    report.check("ticker stream", ticker is not None, f"last={ticker[0].last}" if ticker else "")
    report.check("local order book", book_ready)


async def main() -> int:
    report = Report()
    async with BtcTurkClient() as client:
        if not client.has_credentials:
            explain_missing_credentials(Path(".env").exists())
            return 1
        print("API credentials loaded (values are never printed).")
        await check_public(client, report)
        await check_private_reads(client, report)
        await check_addresses(client, report)
        await check_order_lifecycle(client, report)
    await check_websocket(report)

    print(f"\nSummary: {report.passed} passed, {report.failed} failed, {report.skipped} skipped")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
