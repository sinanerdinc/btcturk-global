from decimal import Decimal

import pytest

from btcturk_global.models.ws import OrderBookDiff, OrderBookSnapshot
from btcturk_global.orderbook import LocalOrderBook, OrderBookResyncRequired


def snapshot(cs: int, bids: list[tuple[str, str]], asks: list[tuple[str, str]]) -> OrderBookSnapshot:
    return OrderBookSnapshot.model_validate(
        {
            "CS": cs,
            "PS": "BTCUSDT",
            "BO": [{"P": p, "A": a} for p, a in bids],
            "AO": [{"P": p, "A": a} for p, a in asks],
        }
    )


def diff(cs: int, bids: list[tuple[int, str, str]] = (), asks: list[tuple[int, str, str]] = ()) -> OrderBookDiff:  # type: ignore[assignment]
    return OrderBookDiff.model_validate(
        {
            "CS": cs,
            "PS": "BTCUSDT",
            "BO": [{"CP": cp, "P": p, "A": a} for cp, p, a in bids],
            "AO": [{"CP": cp, "P": p, "A": a} for cp, p, a in asks],
        }
    )


@pytest.fixture
def book() -> LocalOrderBook:
    b = LocalOrderBook("BTCUSDT")
    b.apply_snapshot(snapshot(10, [("100", "1"), ("99", "2")], [("101", "1"), ("102", "3")]), 1.0)
    return b


def test_snapshot_sets_levels(book: LocalOrderBook) -> None:
    assert book.ready
    assert book.change_set == 10
    assert book.top(5) == (
        [(Decimal("100"), Decimal("1")), (Decimal("99"), Decimal("2"))],
        [(Decimal("101"), Decimal("1")), (Decimal("102"), Decimal("3"))],
    )


def test_change_processes(book: LocalOrderBook) -> None:
    book.apply_diff(diff(11, bids=[(0, "100", "5"), (1, "98", "4")], asks=[(3, "101", "1")]), 2.0)

    assert book.bids == {Decimal("100"): Decimal("5"), Decimal("99"): Decimal("2"), Decimal("98"): Decimal("4")}
    assert book.asks == {Decimal("102"): Decimal("3")}
    assert book.change_set == 11
    assert book.updated_at == 2.0


def test_stale_diff_ignored(book: LocalOrderBook) -> None:
    book.apply_diff(diff(10, bids=[(3, "100", "1")]), 2.0)

    assert Decimal("100") in book.bids


def test_gap_requires_resync(book: LocalOrderBook) -> None:
    with pytest.raises(OrderBookResyncRequired):
        book.apply_diff(diff(12, bids=[(0, "100", "5")]), 2.0)


@pytest.mark.parametrize("cp", [2, 7])
def test_unknown_cp_requires_resync_without_mutation(book: LocalOrderBook, cp: int) -> None:
    with pytest.raises(OrderBookResyncRequired):
        book.apply_diff(diff(11, bids=[(0, "100", "9"), (cp, "99", "1")]), 2.0)

    assert book.bids[Decimal("100")] == Decimal("1")
    assert book.change_set == 10


def test_diffs_buffered_until_snapshot() -> None:
    b = LocalOrderBook("BTCUSDT")
    b.apply_diff(diff(9, bids=[(0, "100", "7")]), 1.0)
    b.apply_diff(diff(12, bids=[(1, "97", "1")]), 1.0)
    b.apply_diff(diff(11, bids=[(0, "100", "8")]), 1.0)
    assert not b.ready

    b.apply_snapshot(snapshot(10, [("100", "1")], []), 2.0)

    assert b.change_set == 12
    assert b.bids == {Decimal("100"): Decimal("8"), Decimal("97"): Decimal("1")}


def test_buffered_gap_requires_resync() -> None:
    b = LocalOrderBook("BTCUSDT")
    b.apply_diff(diff(13, bids=[(0, "100", "7")]), 1.0)

    with pytest.raises(OrderBookResyncRequired):
        b.apply_snapshot(snapshot(10, [("100", "1")], []), 2.0)


def test_reset(book: LocalOrderBook) -> None:
    book.reset()

    assert not book.ready
    assert book.bids == {} and book.asks == {}


def test_zero_amount_removes_level(book: LocalOrderBook) -> None:
    book.apply_diff(diff(11, bids=[(0, "100", "0")]), 2.0)

    assert Decimal("100") not in book.bids


def test_top_limits_depth(book: LocalOrderBook) -> None:
    bids, asks = book.top(1)

    assert bids == [(Decimal("100"), Decimal("1"))]
    assert asks == [(Decimal("101"), Decimal("1"))]
