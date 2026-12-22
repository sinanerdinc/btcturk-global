from decimal import Decimal
from typing import Any

import pytest

from btcturk_global.guard import GuardError, Limits, TradeGuard, canonical_decimal


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(clock: Clock | None = None, **limits: Any) -> TradeGuard:
    return TradeGuard(Limits(**limits), clock=clock or Clock())


def test_canonical_decimal() -> None:
    assert canonical_decimal(Decimal("0.0010")) == "0.001"
    assert canonical_decimal(Decimal("100")) == "100"
    assert canonical_decimal(Decimal("1E+2")) == "100"
    assert canonical_decimal(Decimal("85.40")) == "85.4"


def test_order_value_limit() -> None:
    guard = make(max_order_value=Decimal("50"))

    guard.check_order("BTCUSDT", Decimal("50"))
    with pytest.raises(GuardError, match="MAX_ORDER_VALUE"):
        guard.check_order("BTCUSDT", Decimal("50.01"))


def test_pair_allowlist() -> None:
    guard = make(allowed_pairs=frozenset({"BTCUSDT"}))

    guard.check_order("BTCUSDT", Decimal(1))
    with pytest.raises(GuardError, match="ALLOWED_PAIRS"):
        guard.check_order("ETHUSDT", Decimal(1))


def test_daily_limit_rolls_over_after_24_hours() -> None:
    clock = Clock()
    guard = make(clock, max_daily_value=Decimal("100"))
    guard.reserve(Decimal("80"))

    with pytest.raises(GuardError, match="daily limit"):
        guard.check_order("BTCUSDT", Decimal("30"))
    assert guard.remaining_today() == Decimal("20")

    clock.now += 24 * 60 * 60 + 1
    guard.check_order("BTCUSDT", Decimal("30"))
    assert guard.remaining_today() == Decimal("100")


def test_release_gives_the_reservation_back() -> None:
    guard = make(max_daily_value=Decimal("100"))
    entry = guard.reserve(Decimal("80"))

    guard.release(entry)
    guard.release(entry)  # releasing twice is harmless

    assert guard.spent_today() == 0


def test_no_limits_means_no_remaining() -> None:
    assert make().remaining_today() is None


def test_token_is_single_use() -> None:
    guard = make()
    token = guard.issue("order", {"pair": "BTCUSDT"})

    guard.consume("order", token, {"pair": "BTCUSDT"})
    with pytest.raises(GuardError, match="unknown, used or expired"):
        guard.consume("order", token, {"pair": "BTCUSDT"})


def test_token_is_bound_to_kind_and_parameters() -> None:
    guard = make()

    token = guard.issue("order", {"pair": "BTCUSDT"})
    with pytest.raises(GuardError, match="differs"):
        guard.consume("order", token, {"pair": "ETHUSDT"})

    token = guard.issue("order", {"pair": "BTCUSDT"})
    with pytest.raises(GuardError, match="differs"):
        guard.consume("withdrawal", token, {"pair": "BTCUSDT"})


def test_token_expires() -> None:
    clock = Clock()
    guard = TradeGuard(Limits(), clock=clock, token_ttl=60)
    token = guard.issue("order", {"pair": "BTCUSDT"})

    clock.now += 61
    with pytest.raises(GuardError, match="expired"):
        guard.consume("order", token, {"pair": "BTCUSDT"})


def test_missing_token_is_refused_but_not_when_confirmation_is_off() -> None:
    with pytest.raises(GuardError, match="preview_order"):
        make().consume("order", None, {})

    make(require_confirmation=False).consume("order", None, {})


def test_pending_tokens_are_capped() -> None:
    guard = make()
    first = guard.issue("order", {"n": "0"})
    for n in range(1, 150):
        guard.issue("order", {"n": str(n)})

    with pytest.raises(GuardError):
        guard.consume("order", first, {"n": "0"})


def test_withdrawal_address_allowlist() -> None:
    guard = make(allowed_addresses=frozenset({"TXok"}))

    guard.check_withdrawal_address("TXok")
    with pytest.raises(GuardError, match="ALLOWED_WITHDRAWAL_ADDRESSES"):
        guard.check_withdrawal_address("TXno")
    make().check_withdrawal_address("anything")
