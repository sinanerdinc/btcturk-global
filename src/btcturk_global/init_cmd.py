"""`btcturk-global-mcp init`: write the credentials file without the key ever touching a chat.

The user types the API key and secret into their own terminal. The secret prompt is hidden,
the file is created with mode 0600 and the secret is never echoed or logged.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import os
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

from btcturk_global.auth import Signer
from btcturk_global.client import BtcTurkClient
from btcturk_global.config import default_env_file, normalize_pair
from btcturk_global.errors import BtcTurkError, ConfigError

MCP_CONFIG = {
    "mcpServers": {
        "btcturk-global": {
            "command": "uvx",
            "args": ["--from", "btcturk-global[mcp]", "btcturk-global-mcp"],
        }
    }
}


def _clean(value: str) -> str:
    """Strip whitespace and the quotes people tend to paste around values."""
    value = value.strip()
    if len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
        value = value[1:-1].strip()
    return value


def _positive_decimal(text: str, label: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ConfigError(f"{label} must be a number") from exc
    if not value.is_finite() or value <= 0:
        raise ConfigError(f"{label} must be greater than zero")
    return value


async def _check_credentials(api_key: str, api_secret: str) -> str:
    async with BtcTurkClient(api_key, api_secret) as client:
        await client.get_balances()
    return "ok"


def run_init(
    path: Path | None = None,
    *,
    force: bool = False,
    check: bool = True,
    ask: Callable[[str], str] = input,
    ask_secret: Callable[[str], str] = getpass.getpass,
    say: Callable[[str], None] = print,
    verify: Callable[[str, str], str] | None = None,
) -> int:
    """Interactive setup. Returns a process exit code."""
    target = path or default_env_file()
    if target.exists() and not force:
        say(f"{target} already exists. Use --force to replace it, or edit it yourself.")
        return 1

    say("BtcTurk Global setup. Type the values here in your own terminal; do not paste them into a chat.")
    say("Tip: create the API key without withdrawal permission and restrict it to your IP address.\n")
    api_key = _clean(ask("API key (public key): "))
    api_secret = _clean(ask_secret("API secret (hidden while typing): "))
    try:
        Signer(api_key, api_secret)  # key present and secret valid Base64
    except ConfigError as exc:
        say(f"Error: {exc}")
        return 2

    lines = [f"BTCTURK_API_KEY={api_key}", f"BTCTURK_API_SECRET={api_secret}"]
    try:
        if ask("Allow the assistant to place and cancel orders? [y/N]: ").strip().lower() == "y":
            lines.append("BTCTURK_MCP_ALLOW_TRADING=1")
            max_order = _positive_decimal(
                _clean(ask("Largest single order, in the quote currency (e.g. 50 for 50 USDT): ")),
                "largest order",
            )
            lines.append(f"BTCTURK_MCP_MAX_ORDER_VALUE={max_order:f}")
            daily = _clean(ask("Largest total per 24 hours (empty = no daily limit): "))
            if daily:
                lines.append(f"BTCTURK_MCP_MAX_DAILY_VALUE={_positive_decimal(daily, 'daily limit'):f}")
            pairs = _clean(ask("Only allow these pairs, comma separated (empty = all, e.g. BTCUSDT,ETHUSDT): "))
            if pairs:
                normalized = ",".join(normalize_pair(p) for p in pairs.split(",") if p.strip())
                lines.append(f"BTCTURK_MCP_ALLOWED_PAIRS={normalized}")
        if ask("Allow the assistant to request withdrawals? [y/N]: ").strip().lower() == "y":
            lines.append("BTCTURK_MCP_ALLOW_WITHDRAWALS=1")
    except ConfigError as exc:
        say(f"Error: {exc}")
        return 2

    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if force else os.O_EXCL)
    fd = os.open(target, flags, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(lines) + "\n")
    os.chmod(target, 0o600)
    say(f"\nSaved to {target} (readable only by you).")

    if check:
        say("Checking the key with BtcTurk Global (read-only balance request)...")
        try:
            (verify or (lambda k, s: asyncio.run(_check_credentials(k, s))))(api_key, api_secret)
            say("The key works.")
        except BtcTurkError as exc:
            say(f"The key was saved but the check failed: {exc}")
            say("Fix the key in BtcTurk Global (permissions, IP restriction) or run init again with --force.")
            return 3

    say("\nAdd this to the mcpServers section of your AI app. It contains no keys:\n")
    say(json.dumps(MCP_CONFIG, indent=2))
    return 0
