"""Settings loaded from environment variables and an optional .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from pydantic import SecretStr

from btcturk_global.errors import ConfigError

_QUOTES = ("'", '"')


@dataclass(frozen=True, slots=True)
class Settings:
    api_key: str | None = None
    api_secret: SecretStr | None = None
    nonce: int | None = None
    allow_trading: bool = False
    allow_withdrawals: bool = False

    @property
    def has_credentials(self) -> bool:
        return bool(self.api_key) and self.api_secret is not None


def load_settings(env_file: str | Path | None = None) -> Settings:
    """Read BTCTURK_* variables. A .env file fills in variables that are not already set."""
    if env_file is not None:
        load_dotenv(env_file, override=False)
    else:
        load_dotenv(Path.cwd() / ".env", override=False)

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
    )


def _read(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if len(value) >= 2 and value[0] in _QUOTES and value[-1] == value[0]:
        # `docker run --env-file` keeps quotes as part of the value.
        raise ConfigError(f"{name} is wrapped in quotes; remove them from the env file")
    return value
