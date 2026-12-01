import pytest

from btcturk_global.errors import (
    ApiError,
    AuthenticationError,
    FieldError,
    FieldValidationError,
    ProblemError,
    RateLimitError,
    error_from_response,
    parse_retry_after,
)


def test_envelope_error() -> None:
    body = b'{ "data": null, "success": false, "message": "PAIR_NOT_FOUND_ERROR", "code": 1027 }'

    error = error_from_response(400, {}, body)

    assert type(error) is ApiError
    assert (error.status_code, error.code, error.message) == (400, 1027, "PAIR_NOT_FOUND_ERROR")


def test_envelope_error_keeps_data() -> None:
    body = b'{ "success": false, "message": "INVALID_MODEL", "code": 1000, "data": { "quantity": ["INVALID_VALUE"] } }'

    error = error_from_response(400, {}, body)

    assert error.code == 1000
    assert error.data == {"quantity": ["INVALID_VALUE"]}


def test_problem_document() -> None:
    body = b'{"title": "Symbol Not Found", "type": "symbol-not-found", "status": 400, "detail": "Symbol \'XYZ\' not found"}'

    error = error_from_response(400, {}, body)

    assert isinstance(error, ProblemError)
    assert error.type == "symbol-not-found"
    assert error.detail == "Symbol 'XYZ' not found"
    assert error.status_code == 400


def test_field_error_list() -> None:
    body = b'[{ "field": "Address", "message": "MIN_LENGTH_10" }]'

    error = error_from_response(400, {}, body)

    assert isinstance(error, FieldValidationError)
    assert error.errors == [FieldError(field="Address", message="MIN_LENGTH_10")]


def test_401_without_body() -> None:
    error = error_from_response(401, {}, b"")

    assert isinstance(error, AuthenticationError)
    assert error.code is None


@pytest.mark.parametrize("status", [502, 504])
def test_non_json_gateway_body(status: int) -> None:
    error = error_from_response(status, {}, b"<html><body>Bad Gateway</body></html>")

    assert type(error) is ApiError
    assert error.status_code == status
    assert "Bad Gateway" in (error.message or "")


def test_429_envelope_with_retry_after() -> None:
    body = b'{ "success": false, "message": "TOO_MANY_REQUESTS", "code": 8018 }'

    error = error_from_response(429, {"retry-after": "3"}, body)

    assert isinstance(error, RateLimitError)
    assert error.retry_after == 3.0
    assert error.code == 8018


def test_429_without_body() -> None:
    error = error_from_response(429, {"retry-after": "52"}, b"")

    assert isinstance(error, RateLimitError)
    assert error.retry_after == 52.0


@pytest.mark.parametrize(("value", "expected"), [("2", 2.0), ("0.5", 0.5), ("-1", 0.0), ("soon", None), (None, None)])
def test_parse_retry_after(value: str | None, expected: float | None) -> None:
    assert parse_retry_after(value) == expected
