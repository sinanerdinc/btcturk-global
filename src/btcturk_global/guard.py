"""Hard limits and single-use confirmation tokens for money-moving MCP tools.

The limits are enforced here, in code, so they hold no matter what a model decides.
The confirmation token only guarantees that the order or withdrawal that is executed is
exactly the one that was previewed; it is not a substitute for the human approval your
MCP client asks for on destructive tools.

State lives in memory, so it resets when the server restarts. Run one server per API key
if the daily limit has to be meaningful.
"""

from __future__ import annotations

import contextlib
import secrets
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from btcturk_global.errors import BtcTurkError

DAY_SECONDS = 24 * 60 * 60
TOKEN_TTL_SECONDS = 120.0
MAX_PENDING_TOKENS = 100


class GuardError(BtcTurkError):
    """An action was refused by a configured safety limit or a missing confirmation."""


@dataclass(frozen=True, slots=True)
class Limits:
    max_order_value: Decimal | None = None
    max_daily_value: Decimal | None = None
    allowed_pairs: frozenset[str] = field(default_factory=frozenset)
    allowed_addresses: frozenset[str] = field(default_factory=frozenset)
    require_confirmation: bool = True


def canonical_decimal(value: Decimal) -> str:
    """Plain decimal text with no trailing zeros, so 0.10 and 0.1 compare equal."""
    text = format(value.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".")


class TradeGuard:
    def __init__(
        self,
        limits: Limits,
        *,
        clock: Callable[[], float] = time.monotonic,
        token_ttl: float = TOKEN_TTL_SECONDS,
    ) -> None:
        self.limits = limits
        self._clock = clock
        self._token_ttl = token_ttl
        self._tokens: dict[str, tuple[str, tuple[tuple[str, str], ...], float]] = {}
        self._spent: deque[tuple[float, Decimal]] = deque()

    # --- limits -----------------------------------------------------------------

    def check_order(self, pair: str, value: Decimal) -> None:
        """Raise GuardError when the order breaks the pair list or a value limit."""
        limits = self.limits
        if limits.allowed_pairs and pair not in limits.allowed_pairs:
            allowed = ", ".join(sorted(limits.allowed_pairs))
            raise GuardError(f"{pair} is not in BTCTURK_MCP_ALLOWED_PAIRS ({allowed})")
        if limits.max_order_value is not None and value > limits.max_order_value:
            raise GuardError(
                f"order value {canonical_decimal(value)} exceeds BTCTURK_MCP_MAX_ORDER_VALUE "
                f"({canonical_decimal(limits.max_order_value)})"
            )
        if limits.max_daily_value is not None:
            remaining = limits.max_daily_value - self.spent_today()
            if value > remaining:
                raise GuardError(
                    f"order value {canonical_decimal(value)} exceeds the remaining daily limit "
                    f"({canonical_decimal(max(remaining, Decimal(0)))} of "
                    f"{canonical_decimal(limits.max_daily_value)} in the last 24 h)"
                )

    def check_withdrawal_address(self, address: str) -> None:
        allowed = self.limits.allowed_addresses
        if allowed and address not in allowed:
            raise GuardError("address is not in BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES")

    def spent_today(self) -> Decimal:
        cutoff = self._clock() - DAY_SECONDS
        while self._spent and self._spent[0][0] <= cutoff:
            self._spent.popleft()
        return sum((value for _, value in self._spent), Decimal(0))

    def remaining_today(self) -> Decimal | None:
        if self.limits.max_daily_value is None:
            return None
        return max(self.limits.max_daily_value - self.spent_today(), Decimal(0))

    def reserve(self, value: Decimal) -> tuple[float, Decimal]:
        """Count `value` against the daily limit before sending, so parallel calls cannot overshoot."""
        entry = (self._clock(), value)
        self._spent.append(entry)
        return entry

    def release(self, entry: tuple[float, Decimal]) -> None:
        """Give a reservation back after the exchange definitely rejected the order."""
        with contextlib.suppress(ValueError):
            self._spent.remove(entry)

    # --- confirmation tokens ------------------------------------------------------

    def issue(self, kind: str, params: Mapping[str, str]) -> str:
        """Return a single-use token bound to exactly these parameters."""
        now = self._clock()
        self._tokens = {t: v for t, v in self._tokens.items() if v[2] > now}
        while len(self._tokens) >= MAX_PENDING_TOKENS:
            self._tokens.pop(next(iter(self._tokens)))
        token = secrets.token_urlsafe(16)
        self._tokens[token] = (kind, tuple(sorted(params.items())), now + self._token_ttl)
        return token

    def consume(self, kind: str, token: str | None, params: Mapping[str, str]) -> None:
        """Validate and burn a token. No-op when confirmation is switched off."""
        if not self.limits.require_confirmation:
            return
        if not token:
            raise GuardError(
                f"confirmation_token is required: call preview_{kind} first and show the result to the user"
            )
        entry = self._tokens.pop(token, None)  # burned even when the check below fails
        if entry is None or entry[2] <= self._clock():
            raise GuardError(f"confirmation_token is unknown, used or expired: call preview_{kind} again")
        if entry[0] != kind or entry[1] != tuple(sorted(params.items())):
            raise GuardError(f"the {kind} differs from the one that was previewed: call preview_{kind} again")

    @property
    def token_ttl(self) -> float:
        return self._token_ttl
