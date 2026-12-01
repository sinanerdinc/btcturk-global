"""Exception hierarchy and mapping of HTTP error responses to exceptions."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


class BtcTurkError(Exception):
    """Base class for every error raised by this package."""


class ConfigError(BtcTurkError):
    """Missing or malformed configuration (credentials, nonce, flags)."""


class RequestValidationError(BtcTurkError, ValueError):
    """A request was rejected client-side before it was sent."""


class TransportError(BtcTurkError):
    """The request failed before a response arrived (timeout, connection error).

    For orders and withdrawals the outcome is unknown: the request may have been
    applied. `client_id` holds the `newOrderClientId` or `uniqueTransactionId` that
    was sent, so the caller can look the result up before retrying.
    """

    def __init__(self, message: str, *, client_id: str | None = None) -> None:
        super().__init__(message)
        self.client_id = client_id


class ApiError(BtcTurkError):
    """The server answered with an error status or an unsuccessful envelope."""

    def __init__(
        self,
        status_code: int,
        *,
        code: int | None = None,
        message: str | None = None,
        data: Any = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.data = data
        super().__init__(self._describe())

    def _describe(self) -> str:
        parts = [f"HTTP {self.status_code}"]
        if self.code is not None:
            parts.append(f"code {self.code}")
        if self.message:
            parts.append(self.message)
        return ": ".join(parts)


class AuthenticationError(ApiError):
    """401: missing headers, stamp outside the window, bad signature, IP or permission."""


class RateLimitError(ApiError):
    """429: wait `retry_after` seconds before the next request."""

    def __init__(self, status_code: int, *, retry_after: float | None = None, **kwargs: Any) -> None:
        self.retry_after = retry_after
        super().__init__(status_code, **kwargs)


class ProblemError(ApiError):
    """RFC 7807 problem document, used by pairs, currencies and wallet endpoints."""

    def __init__(self, status_code: int, *, type: str, title: str | None, detail: str | None) -> None:
        self.type = type
        self.title = title
        self.detail = detail
        super().__init__(status_code, message=f"{type}: {detail or title}")


@dataclass(frozen=True, slots=True)
class FieldError:
    field: str
    message: str


class FieldValidationError(ApiError):
    """A list of `field` / `message` pairs, returned by Create Crypto Withdrawal."""

    def __init__(self, status_code: int, *, errors: list[FieldError]) -> None:
        self.errors = errors
        summary = ", ".join(f"{e.field}: {e.message}" for e in errors)
        super().__init__(status_code, message=summary)


class WebSocketError(BtcTurkError):
    """WebSocket protocol or connection failure."""


class WebSocketAuthError(WebSocketError):
    """The 114 login was rejected. Not retried: repeated bad signatures lock the key."""


def parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return max(seconds, 0.0)


def error_from_response(status_code: int, headers: Mapping[str, str], body: bytes) -> ApiError:
    """Map an error response to an exception, whatever its body format."""
    retry_after = parse_retry_after(headers.get("retry-after"))
    parsed: Any = None
    if body.strip():
        try:
            parsed = json.loads(body)
        except ValueError:
            text = body.decode("utf-8", errors="replace").strip()[:200]
            return _plain_error(status_code, retry_after, message=text)

    if isinstance(parsed, dict):
        if "success" in parsed or "code" in parsed:
            code = parsed.get("code")
            return _plain_error(
                status_code,
                retry_after,
                code=code if isinstance(code, int) else None,
                message=parsed.get("message"),
                data=parsed.get("data"),
            )
        if "type" in parsed and ("title" in parsed or "detail" in parsed):
            return ProblemError(
                status_code,
                type=str(parsed["type"]),
                title=parsed.get("title"),
                detail=parsed.get("detail"),
            )
    if isinstance(parsed, list) and parsed and all(isinstance(e, dict) and "field" in e for e in parsed):
        errors = [FieldError(field=str(e["field"]), message=str(e.get("message", ""))) for e in parsed]
        return FieldValidationError(status_code, errors=errors)
    return _plain_error(status_code, retry_after, data=parsed)


def _plain_error(status_code: int, retry_after: float | None, **kwargs: Any) -> ApiError:
    if status_code == 429:
        return RateLimitError(status_code, retry_after=retry_after, **kwargs)
    if status_code == 401:
        return AuthenticationError(status_code, **kwargs)
    return ApiError(status_code, **kwargs)
