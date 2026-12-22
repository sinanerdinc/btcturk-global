<p align="center">
  <img src="https://raw.githubusercontent.com/sinanerdinc/btcturk-global/main/assets/logo.png" alt="btcturk-global logo" width="160">
</p>

<h1 align="center">btcturk-global</h1>

<p align="center">
  Unofficial async Python client (REST + WebSocket) and MCP server for the BtcTurk Global exchange.
</p>

<p align="center">
  <a href="https://github.com/sinanerdinc/btcturk-global/actions/workflows/ci.yml"><img src="https://github.com/sinanerdinc/btcturk-global/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/btcturk-global/"><img src="https://img.shields.io/pypi/v/btcturk-global.svg" alt="PyPI version"></a>
  <a href="https://pypi.org/project/btcturk-global/"><img src="https://img.shields.io/pypi/pyversions/btcturk-global.svg" alt="Python versions"></a>
  <a href="https://pypi.org/project/btcturk-global/"><img src="https://img.shields.io/pypi/dm/btcturk-global.svg" alt="PyPI downloads"></a>
  <a href="https://github.com/sinanerdinc/btcturk-global/pkgs/container/btcturk-global"><img src="https://img.shields.io/badge/ghcr.io-docker%20image-2496ED?logo=docker&logoColor=white" alt="Docker image"></a>
  <a href="https://github.com/sinanerdinc/btcturk-global/blob/main/LICENSE"><img src="https://img.shields.io/pypi/l/btcturk-global.svg" alt="License"></a>
</p>

---

**btcturk-global** lets you work with the [BtcTurk Global API](https://docs.global.btcturk.com) from Python or from an AI assistant. Read live prices and order books, check balances and orders, and (optionally) place orders or request withdrawals. Use it as a typed async library in your own code, or run the built-in MCP server to give tools such as Claude Desktop or Cursor access to the exchange.

## Disclaimer

This is an **unofficial**, community-driven Python SDK and MCP (Model Context Protocol) server for **[BtcTurk Global API](https://docs.global.btcturk.com)**. This project is not affiliated with, endorsed, sponsored, or officially supported by BtcTurk or any of its subsidiaries.

Use this software at your own risk. Cryptocurrency trading involves significant financial risk, and the authors or contributors of this repository cannot be held responsible for any financial losses, API rate-limit issues, or damages resulting from the use of this tool.

## Features

- `httpx` with HTTP/2 and a long-lived keep-alive connection pool.
- Pydantic v2 models; every price, amount and balance is a `Decimal` (never `float`).
- Client-side rate limiter matching the documented limits (3 requests / 500 ms, 60 requests / 10 s).
- WebSocket client with automatic reconnect, re-login, re-subscribe and a locally maintained order book.
- MCP server (stdio) with public, private, trading and withdrawal tools. Write tools are off by default and, when enabled, are bound by order-size limits, a pair allowlist and a preview-then-confirm step.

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

Create an API key in BtcTurk Global. **Use a key without withdrawal permission and restrict it to your IP
address** unless you really need withdrawals; this is the strongest protection you have, because it holds
even if something else goes wrong.

The easiest way to store the key is the setup command. You type the values in your own terminal (the secret
is hidden), the file is created readable only by you, and the key never has to be pasted into a chat:

```bash
uvx --from "btcturk-global[mcp]" btcturk-global-mcp init
```

It writes `~/.config/btcturk-global/.env`, tests the key with a read-only balance request, and prints the
`mcp.json` entry. Use `--path` to write somewhere else and `--force` to replace an existing file.

You can also write the file yourself (copy `.env.example`):

```dotenv
BTCTURK_API_KEY=your-public-key
BTCTURK_API_SECRET=your-private-key
# BTCTURK_NONCE=5000
```

- Do not wrap values in quotes; quoted values are rejected with a clear error.
- Order of precedence: real environment variables, then `.env` in the working directory (or the file in
  `BTCTURK_ENV_FILE`), then `~/.config/btcturk-global/.env` (`BTCTURK_CONFIG_DIR` changes the folder).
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
| Public | always | `get_tickers`, `get_order_book`, `get_recent_trades`, `get_exchange_info`, `get_reference_data`, `get_live_ticker`, `get_live_order_book` |
| Private (read-only) | API key and secret set | `get_balances`, `get_open_orders`, `get_all_orders`, `get_order`, `get_trade_history`, `get_crypto_transactions`, `get_deposit_addresses`, `get_withdrawal_addresses`, `get_withdrawal`, `get_trade_volumes` |
| Trading | credentials + `BTCTURK_MCP_ALLOW_TRADING=1` + `BTCTURK_MCP_MAX_ORDER_VALUE` | `preview_order`, `submit_order`, `cancel_order`, `cancel_orders` |
| Withdrawals | credentials + `BTCTURK_MCP_ALLOW_WITHDRAWALS=1` | `preview_withdrawal`, `create_withdrawal` |

`get_reference_data` covers pairs, currencies and the deposit/withdrawal networks (`kind` selects which).
`get_withdrawal` takes either a withdrawal id or the `unique_transaction_id` used to create it.

Flags are enabled only by the exact value `1`. The server reads its configuration from environment
variables and the files listed under [Credentials](#credentials).

The `get_live_*` tools open a single WebSocket lazily and keep up to 50 subscriptions (least recently used
pairs are dropped). Their output includes `received_at_ms` and `age_seconds`.

### Safety limits for orders and withdrawals

Write tools are off by default. When you turn them on, these limits are enforced **in code**, whatever the
model decides:

| Variable | Meaning |
|----------|---------|
| `BTCTURK_MCP_MAX_ORDER_VALUE` | **Required with trading.** Largest single order, in the quote currency of its pair (50 means 50 USDT on `BTCUSDT`). Market sells are valued at the last price. |
| `BTCTURK_MCP_MAX_DAILY_VALUE` | Optional. Largest total of submitted orders in any 24 hours. |
| `BTCTURK_MCP_ALLOWED_PAIRS` | Optional, comma separated (`BTCUSDT,ETHUSDT`). Orders for other pairs are refused. |
| `BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES` | Optional, comma separated. Withdrawals to other addresses are refused. |
| `BTCTURK_MCP_REQUIRE_CONFIRMATION` | Default on. Only the exact value `0` turns off the preview step below, and tells the assistant to place orders and withdrawals without asking you first. |

Placing an order or a withdrawal takes two steps. `preview_order` / `preview_withdrawal` checks the limits,
sends nothing to the exchange and returns a single-use `confirmation_token` (valid 2 minutes). The matching
`submit_order` / `create_withdrawal` is refused unless it carries that token and exactly the same values. The
assistant is told to show the details to you and wait for your approval in between. With
`BTCTURK_MCP_REQUIRE_CONFIRMATION=0` there is no token and the assistant is told not to ask; the limits still apply.

Be clear about what this does and does not give you: the limits are hard guards; the token guarantees that
what is executed is what was previewed, but a model can still call both steps in a row. Keep your AI app's own
approval prompt on for destructive tools. The daily total is kept in memory, so it restarts from zero when the
server restarts, and it does not know about orders you place elsewhere. Withdrawals also need the e-mail
confirmation of BtcTurk Global.

### Run from PyPI (recommended)

With [uv](https://docs.astral.sh/uv/) installed, `uvx` downloads and runs the server without a clone. Run
`btcturk-global-mcp init` once (see [Credentials](#credentials)); the server then finds the keys on its own, so
the entry holds no secrets:

```json
{
  "mcpServers": {
    "btcturk-global": {
      "command": "uvx",
      "args": ["--from", "btcturk-global[mcp]", "btcturk-global-mcp"]
    }
  }
}
```

Without keys only the public tools are available. To pass settings through the config instead of a file, add an
`env` block (for example `"BTCTURK_MCP_ALLOW_TRADING": "1"` together with `"BTCTURK_MCP_MAX_ORDER_VALUE": "50"`),
but then the secret sits in that config file, so prefer the setup command.

### Run from source

```bash
uv sync --extra mcp
uv run btcturk-global-mcp init     # once
uv run btcturk-global-mcp
```

Cursor / Claude Desktop `mcp.json`:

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

### Run with Docker (alternative)

A multi-architecture image (amd64 and arm64) is published to the GitHub Container Registry on every release
(`latest`, `X.Y.Z`) and from `main` (`edge`):

```bash
docker pull ghcr.io/sinanerdinc/btcturk-global:latest
docker run --rm -i --init --env-file /absolute/path/to/.env ghcr.io/sinanerdinc/btcturk-global:latest
```

- Use `-i` but **not** `-t`: a TTY corrupts the stdio protocol stream.
- Use an absolute path for `--env-file`. Docker keeps quotes literally, so keep values unquoted.
- The container runs as a non-root user and holds no keys; they come from your env file.
- To build it yourself instead: `docker build -t btcturk-global-mcp .`.
- Instead of an env file you can create the credentials with the container's own setup command, which saves them
  to a folder on your computer (tested with Docker Desktop):
  `docker run --rm -it -v "$HOME/.config/btcturk-global:/home/app/.config/btcturk-global" ghcr.io/sinanerdinc/btcturk-global:latest init`,
  then run the server with `-v "$HOME/.config/btcturk-global:/home/app/.config/btcturk-global:ro"` instead of `--env-file`.

`mcp.json` for Docker:

```json
{
  "mcpServers": {
    "btcturk-global": {
      "command": "docker",
      "args": ["run", "--rm", "-i", "--init", "--env-file", "/absolute/path/to/.env", "ghcr.io/sinanerdinc/btcturk-global:latest"]
    }
  }
}
```

## Development

```bash
uv sync --extra mcp --group dev
uv run pytest                                  # unit tests, no network access
uv run ruff check .                            # lint
uv run pyright                                 # type check
BTCTURK_LIVE_TESTS=1 uv run pytest tests/live  # opt-in smoke tests against public endpoints
```

Live tests only call public endpoints; private and write endpoints are never tested live. CI runs lint, type
checks and the tests on Python 3.11 to 3.13, and also against the oldest and newest dependency versions that
`pyproject.toml` allows.

The version lives in one place, `__version__` in `src/btcturk_global/__init__.py`. To release: bump it, merge,
then publish a GitHub release tagged `vX.Y.Z`. The publish workflow refuses a tag that does not match the
version, and the Docker workflow publishes the image for the same tag.
