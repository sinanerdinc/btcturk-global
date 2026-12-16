# btcturk-global
## Disclaimer

This is an **unofficial**, community-driven Python SDK and MCP (Model Context Protocol) server for **[BtcTurk Global API](https://docs.global.btcturk.com)**. This project is not affiliated with, endorsed, sponsored, or officially supported by BtcTurk or any of its subsidiaries.

Use this software at your own risk. Cryptocurrency trading involves significant financial risk, and the authors or contributors of this repository cannot be held responsible for any financial losses, API rate-limit issues, or damages resulting from the use of this tool.

## Overview
Unofficial Async Python client (REST + WebSocket) and MCP server for the [BtcTurk Global API](https://docs.global.btcturk.com).

- `httpx` with HTTP/2 and a long-lived keep-alive connection pool.
- Pydantic v2 models; every price, amount and balance is a `Decimal` (never `float`).
- Client-side rate limiter matching the documented limits (3 requests / 500 ms, 60 requests / 10 s).
- WebSocket client with automatic reconnect, re-login, re-subscribe and a locally maintained order book.
- MCP server (stdio) with public, private, trading and withdrawal tools; write tools are off by default.

Requires Python 3.11+.

## Install

From [PyPI](https://pypi.org/project/btcturk-global/):

```bash
pip install btcturk-global            # client only
pip install "btcturk-global[mcp]"     # client + MCP server
```

From source:

```bash
git clone <repo-url> btcturk-global
cd btcturk-global
uv sync                 # client only
uv sync --extra mcp     # client + MCP server
```

## Credentials

Create API keys in BtcTurk Global and copy `.env.example` to `.env`:

```dotenv
BTCTURK_API_KEY=your-public-key
BTCTURK_API_SECRET=your-private-key
# BTCTURK_NONCE=5000
```

- Do not wrap values in quotes; quoted values are rejected with a clear error.
- `.env` is read from the current working directory; real environment variables win over `.env`.
- If you installed from PyPI there is no project folder, so `.env` is not found automatically. Pass the keys
  through the `env` block of your MCP config instead (see below).
- The secret is held as a `SecretStr` and never appears in logs, `repr` or tool output.
- Without credentials only public endpoints work.

## REST client

```python
import asyncio
from decimal import Decimal

from btcturk_global.client import BtcTurkClient


async def main() -> None:
    # Reads BTCTURK_API_KEY / BTCTURK_API_SECRET from the environment or .env.
    # Alternatively: BtcTurkClient(api_key="...", api_secret="...")
    async with BtcTurkClient() as client:
        tickers = await client.get_tickers("BTCUSDT")
        print(tickers[0].last)

        book = await client.get_orderbook("BTCUSDT", limit=10)
        print(book.bids[0])

        if client.has_credentials:
            balances = await client.get_balances()
            order = await client.submit_order(
                "BTCUSDT", "buy", "limit", quantity=Decimal("0.001"), price=Decimal("50000")
            )
            print(order.id)


asyncio.run(main())
```

Public methods: `get_exchange_info`, `get_tickers`, `get_tickers_by_currency`, `get_orderbook`, `get_trades`,
`get_pairs`, `get_currencies`, `get_currency_channels`, `get_crypto_channels`.

Private methods: `get_balances`, `get_trade_transactions`, `get_crypto_transactions`, `get_open_orders`,
`get_all_orders`, `get_order`, `submit_order`, `cancel_order`, `cancel_orders`, `get_deposit_addresses`,
`get_deposit_address`, `get_withdrawal_addresses`, `get_withdrawal_address`, `create_withdrawal`,
`get_withdrawals`, `get_withdrawal`, `get_trade_volumes`.

### Behaviour worth knowing

- **Decimals.** Responses are parsed with `json.loads(parse_float=Decimal)`, so no precision is lost.
  Order prices and quantities accept `Decimal`, `int` or `str`; `float` is rejected.
- **Errors.** All errors derive from `btcturk_global.errors.BtcTurkError`. API errors are `ApiError`
  (with `status_code`, `code`, `message`); subclasses cover authentication (`AuthenticationError`),
  rate limiting (`RateLimitError`), RFC 7807 problem documents (`ProblemError`) and per-field withdrawal
  errors (`FieldValidationError`). Handle errors by `code`, not by message.
- **429.** Retried at most 2 times, and only when the server sends `Retry-After` of 5 seconds or less.
  Otherwise `RateLimitError` is raised immediately.
- **No automatic retry on 5xx or connection errors.** A timeout raises `TransportError`. For
  `submit_order` it carries the generated `client_id`, so you can look the order up before retrying.
- **Rate limiter is per process.** Other processes (or other machines behind the same IP) using the same
  key share the server-side quota without knowing about each other.
- **Cancellation** means "accepted", not "applied"; confirm with `get_order`. `cancel_orders` returns
  partial failures in `uncancelled_orders` instead of raising.
- **`BTCTURK_NONCE`** (1..60000 ms) is the window in which a signed request is valid. If your clock drifts
  (common in Docker Desktop after the host sleeps) you will see `401 Invalid Nonce`; sync the clock or
  restart Docker Desktop.

## WebSocket client

```python
import asyncio

from btcturk_global.ws import BtcTurkWebSocket


async def main() -> None:
    async with BtcTurkWebSocket() as ws:
        await ws.subscribe("ticker", "BTCUSDT")
        await ws.subscribe_order_book("BTCUSDT")
        await asyncio.sleep(2)

        book = ws.order_book("BTCUSDT")
        if book is not None and book.ready:
            bids, asks = book.top(5)
            print(bids[0], asks[0])

        async for event in ws.events():
            print(type(event).__name__)


asyncio.run(main())
```

- Pass `signer=client.signer` to receive private events (balances, orders, user trades).
  REST and WebSocket logins share one stamp sequence per API key, so signatures are never reused.
- On disconnect the client reconnects with jittered backoff, logs in again and re-sends every subscription.
  A failed login is fatal and is raised from `wait_connected` / `events`.
- If a subscribed ticker stays silent for 5 seconds the connection is considered dead and reopened.
- The local order book buffers diffs until the snapshot arrives and resyncs itself on a change-set gap.
- The event queue is bounded (1000 by default); when it is full the oldest event is dropped and
  `dropped_events` is incremented.

## MCP server

### Tools

| Group | Enabled when | Tools |
|-------|--------------|-------|
| Public | always | `get_tickers`, `get_order_book`, `get_recent_trades`, `get_exchange_info`, `get_pairs`, `get_currencies`, `get_currency_channels`, `get_crypto_channels`, `get_live_ticker`, `get_live_order_book` |
| Private (read-only) | API key and secret set | `get_balances`, `get_open_orders`, `get_all_orders`, `get_order`, `get_trade_history`, `get_crypto_transactions`, `get_deposit_addresses`, `get_withdrawal_addresses`, `get_withdrawals`, `get_withdrawal`, `get_trade_volumes` |
| Trading | credentials + `BTCTURK_MCP_ALLOW_TRADING=1` | `submit_order`, `cancel_order`, `cancel_orders` |
| Withdrawals | credentials + `BTCTURK_MCP_ALLOW_WITHDRAWALS=1` | `create_withdrawal` |

Flags are enabled only by the exact value `1`. The MCP server reads configuration from environment
variables only (and `.env` in its working directory).

The `get_live_*` tools open a single WebSocket lazily and keep up to 50 subscriptions (least recently used
pairs are dropped). Their output includes `received_at_ms` and `age_seconds`.

### Run from PyPI

With [uv](https://docs.astral.sh/uv/) installed, `uvx` downloads and runs the server without a clone.
Put the keys in the `env` block, since there is no project `.env` to read:

```json
{
  "mcpServers": {
    "btcturk-global": {
      "command": "uvx",
      "args": ["--from", "btcturk-global[mcp]", "btcturk-global-mcp"],
      "env": {
        "BTCTURK_API_KEY": "your-public-key",
        "BTCTURK_API_SECRET": "your-private-key"
      }
    }
  }
}
```

Remove the `env` block if you only need public tools. To enable trading or withdrawals, add
`"BTCTURK_MCP_ALLOW_TRADING": "1"` or `"BTCTURK_MCP_ALLOW_WITHDRAWALS": "1"` to the same block.

### Run from source

```bash
uv sync --extra mcp
uv run btcturk-global-mcp
```

Cursor / Claude Desktop `mcp.json` (keys come from the project `.env`; do not put them in this file):

```json
{
  "mcpServers": {
    "btcturk-global": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/btcturk-global", "run", "btcturk-global-mcp"]
    }
  }
}
```

### Run with Docker

```bash
git clone <repo-url> btcturk-global
cd btcturk-global
docker build -t btcturk-global-mcp .
docker run --rm -i --init --env-file /absolute/path/to/.env btcturk-global-mcp
```

- Use `-i` but **not** `-t`: a TTY corrupts the stdio protocol stream.
- Use an absolute path for `--env-file`. Docker keeps quotes literally, so keep values unquoted.
- `.env` is excluded from the build context and never ends up in the image. The container runs as a
  non-root user.

`mcp.json` for Docker:

```json
{
  "mcpServers": {
    "btcturk-global": {
      "command": "docker",
      "args": ["run", "--rm", "-i", "--init", "--env-file", "/absolute/path/to/.env", "btcturk-global-mcp"]
    }
  }
}
```

## Tests

```bash
uv run pytest                                  # unit tests, no network access
BTCTURK_LIVE_TESTS=1 uv run pytest tests/live  # opt-in smoke tests against public endpoints
```

Live tests only call public endpoints; private and write endpoints are never tested live.
