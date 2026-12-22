"""Settings loaded from environment variables and optional .env files."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv
from pydantic import SecretStr

from btcturk_global.errors import ConfigError

_QUOTES = ("'", '"')


def normalize_pair(pair: str) -> str:
    """BTC_USDT, btcusdt and BTCUSDT all mean the same pair."""
    return pair.replace("_", "").strip().upper()


def config_dir() -> Path:
    """Per-user folder for the credentials file written by `btcturk-global-mcp init`."""
    override = os.environ.get("BTCTURK_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "btcturk-global"


def default_env_file() -> Path:
    return config_dir() / ".env"


@dataclass(frozen=True, slots=True)
class Settings:
    api_key: str | None = None
    api_secret: SecretStr | None = None
    nonce: int | None = None
    allow_trading: bool = False
    allow_withdrawals: bool = False
    # Hard limits for the MCP write tools (see btcturk_global.guard).
    max_order_value: Decimal | None = None
    max_daily_value: Decimal | None = None
    allowed_pairs: frozenset[str] = field(default_factory=frozenset)
    allowed_withdrawal_addresses: frozenset[str] = field(default_factory=frozenset)
    require_confirmation: bool = True

    @property
    def has_credentials(self) -> bool:
        return bool(self.api_key) and self.api_secret is not None


def load_settings(env_file: str | Path | None = None) -> Settings:
    """Read BTCTURK_* variables.

    Real environment variables win. After that come, in order: the explicit `env_file`
    (or `.env` in the working directory) and the per-user file from `init`.
    """
    if env_file is not None:
        load_dotenv(env_file, override=False)
    else:
        load_dotenv(Path.cwd() / ".env", override=False)
        explicit = os.environ.get("BTCTURK_ENV_FILE", "").strip()
        load_dotenv(Path(explicit).expanduser() if explicit else default_env_file(), override=False)

    api_key = _read("BTCTURK_API_KEY")
    api_secret = _read("BTCTURK_API_SECRET")
    if bool(api_key) != bool(api_secret):
        raise ConfigError("set both BTCTURK_API_KEY and BTCTURK_API_SECRET, or neither")

    nonce_text = _read("BTCTURK_NONCE")
    nonce: int | None = None
    if nonce_text:
        try:
            nonce = int(nonce_text)
        except ValueError as exc:
            raise ConfigError("BTCTURK_NONCE must be an integer number of milliseconds") from exc

    return Settings(
        api_key=api_key or None,
        api_secret=SecretStr(api_secret) if api_secret else None,
        nonce=nonce,
        allow_trading=_read("BTCTURK_MCP_ALLOW_TRADING") == "1",
        allow_withdrawals=_read("BTCTURK_MCP_ALLOW_WITHDRAWALS") == "1",
        max_order_value=_read_decimal("BTCTURK_MCP_MAX_ORDER_VALUE"),
        max_daily_value=_read_decimal("BTCTURK_MCP_MAX_DAILY_VALUE"),
        allowed_pairs=frozenset(normalize_pair(p) for p in _read_list("BTCTURK_MCP_ALLOWED_PAIRS")),
        allowed_withdrawal_addresses=frozenset(_read_list("BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES")),
        # Safety default: only the exact value 0 turns the preview/confirm step off.
        require_confirmation=_read("BTCTURK_MCP_REQUIRE_CONFIRMATION") != "0",
    )


def _read(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if len(value) >= 2 and value[0] in _QUOTES and value[-1] == value[0]:
        # `docker run --env-file` keeps quotes as part of the value.
        raise ConfigError(f"{name} is wrapped in quotes; remove them from the env file")
    return value


def _read_decimal(name: str) -> Decimal | None:
    text = _read(name)
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ConfigError(f"{name} must be a decimal number") from exc
    if not value.is_finite() or value <= 0:
        raise ConfigError(f"{name} must be greater than zero")
    return value


def _read_list(name: str) -> list[str]:
    return [item.strip() for item in _read(name).split(",") if item.strip()]
