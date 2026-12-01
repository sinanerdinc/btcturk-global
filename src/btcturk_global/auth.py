"""HMAC-SHA256 request signing shared by the REST and WebSocket clients."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import threading
import time
from collections.abc import Callable

from btcturk_global.errors import ConfigError

MAX_NONCE = 60000

_generators: dict[str, StampGenerator] = {}
_generators_lock = threading.Lock()


class StampGenerator:
    """Produces strictly increasing millisecond stamps.

    The server rejects a repeated (public key, stamp) pair, and the WebSocket login
    goes through the same validator as REST, so every signature for one API key
    must use a stamp that was never used before.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._last = 0
        self._lock = threading.Lock()

    def next(self) -> int:
        with self._lock:
            stamp = max(int(self._clock() * 1000), self._last + 1)
            self._last = stamp
            return stamp


def stamp_generator_for(api_key: str) -> StampGenerator:
    """Return the process-wide stamp generator for an API key."""
    with _generators_lock:
        generator = _generators.get(api_key)
        if generator is None:
            generator = StampGenerator()
            _generators[api_key] = generator
        return generator


class Signer:
    """Builds the X-PCK / X-Stamp / X-Signature headers for one API key."""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        nonce: int | None = None,
        stamps: StampGenerator | None = None,
    ) -> None:
        if not api_key:
            raise ConfigError("API key is empty")
        if nonce is not None and not (0 < nonce <= MAX_NONCE):
            raise ConfigError(f"nonce must be between 1 and {MAX_NONCE} milliseconds")
        try:
            self._secret = base64.b64decode(api_secret, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ConfigError("API secret is not valid Base64") from exc
        if not self._secret:
            raise ConfigError("API secret is empty")
        self.api_key = api_key
        self.nonce = nonce
        self._stamps = stamps if stamps is not None else stamp_generator_for(api_key)

    def __repr__(self) -> str:
        return f"Signer(api_key={self.api_key!r}, api_secret='**********')"

    def sign(self, stamp: int) -> str:
        message = f"{self.api_key}{stamp}".encode()
        digest = hmac.new(self._secret, message, hashlib.sha256).digest()
        return base64.b64encode(digest).decode()

    def headers(self) -> dict[str, str]:
        """Sign a fresh stamp. Call right before sending: a stamp is valid for a short window only."""
        stamp = self._stamps.next()
        headers = {
            "X-PCK": self.api_key,
            "X-Stamp": str(stamp),
            "X-Signature": self.sign(stamp),
        }
        if self.nonce is not None:
            headers["X-Nonce"] = str(self.nonce)
        return headers

    def ws_login_payload(self) -> dict[str, object]:
        stamp = self._stamps.next()
        payload: dict[str, object] = {
            "type": 114,
            "publicKey": self.api_key,
            "timestamp": stamp,
            "signature": self.sign(stamp),
        }
        if self.nonce is not None:
            payload["nonce"] = self.nonce
        return payload
