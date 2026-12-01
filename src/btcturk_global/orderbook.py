"""Local order book built from 431 snapshots and 432 differences. No I/O."""

from __future__ import annotations

import heapq
from collections import deque
from decimal import Decimal

from btcturk_global.models.ws import BookChange, OrderBookDiff, OrderBookSnapshot

_SET_AMOUNT = (0, 1)
_REMOVE_LEVEL = 3


class OrderBookResyncRequired(Exception):
    """A change set gap or an unknown CP code: drop the book and fetch a new snapshot."""


class LocalOrderBook:
    def __init__(self, pair: str, *, max_buffer: int = 1000) -> None:
        self.pair = pair
        self.bids: dict[Decimal, Decimal] = {}
        self.asks: dict[Decimal, Decimal] = {}
        self.change_set: int | None = None
        self.updated_at: float | None = None
        # Differences that arrive before the first snapshot are applied once it lands.
        self._buffer: deque[OrderBookDiff] = deque(maxlen=max_buffer)

    @property
    def ready(self) -> bool:
        return self.change_set is not None

    def reset(self) -> None:
        self.bids.clear()
        self.asks.clear()
        self.change_set = None
        self.updated_at = None
        self._buffer.clear()

    def apply_snapshot(self, snapshot: OrderBookSnapshot, received_at: float) -> None:
        self.bids = {level.price: level.amount for level in snapshot.bids}
        self.asks = {level.price: level.amount for level in snapshot.asks}
        self.change_set = snapshot.change_set
        self.updated_at = received_at
        buffered = sorted(self._buffer, key=lambda diff: diff.change_set)
        self._buffer.clear()
        for diff in buffered:
            self.apply_diff(diff, received_at)

    def apply_diff(self, diff: OrderBookDiff, received_at: float) -> None:
        if self.change_set is None:
            self._buffer.append(diff)
            return
        if diff.change_set <= self.change_set:
            return
        if diff.change_set != self.change_set + 1:
            raise OrderBookResyncRequired(f"{self.pair}: expected CS {self.change_set + 1}, got {diff.change_set}")
        for level in (*diff.bids, *diff.asks):
            if level.change not in (*_SET_AMOUNT, _REMOVE_LEVEL):
                raise OrderBookResyncRequired(f"{self.pair}: unknown CP {level.change}")
        _apply_levels(self.bids, diff.bids)
        _apply_levels(self.asks, diff.asks)
        self.change_set = diff.change_set
        self.updated_at = received_at

    def top(self, depth: int) -> tuple[list[tuple[Decimal, Decimal]], list[tuple[Decimal, Decimal]]]:
        """Best `depth` bids (highest first) and asks (lowest first)."""
        bids = heapq.nlargest(depth, self.bids.items())
        asks = heapq.nsmallest(depth, self.asks.items())
        return bids, asks


def _apply_levels(side: dict[Decimal, Decimal], levels: list[BookChange]) -> None:
    for level in levels:
        if level.change == _REMOVE_LEVEL or level.amount <= 0:
            side.pop(level.price, None)
        else:
            side[level.price] = level.amount
