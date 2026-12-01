# AGENTS.md

This file is for AI assistants working on behalf of a person who wants to install and use this project. That person may not be a developer. Write your replies in plain, step-by-step language, and keep them short. If you use a technical term, briefly explain it.

## What this project does

It is a tool that connects to the BtcTurk Global exchange API. It reads live prices and order books. If an API key is provided, it can also read balances, orders and trade history. If the user chooses, it can place orders and request withdrawals too; both are off by default and only turned on when the user explicitly allows it.

## Ask the user first

Before installing, ask the user for:

1. Their BtcTurk Global API key (public key) and secret key. Do not make these up, guess them, or fill them with example values.
2. What they want to do: only watch prices, view their balances and orders, or place orders?
3. How to run it: directly on their computer, or in Docker?

Check what is available on the computer before you ask question 3, and only offer the options that can work:

- `uv --version` (for running directly on the computer)
- `docker info` (for Docker; it must print server information, otherwise Docker is installed but not running, or not installed)

If neither is available, tell the user what is missing and ask for permission to install one of them.

Use the keys only if the user gave them to you. Do not repeat, summarize or copy key values anywhere except the `.env` file.

## Installation steps

All steps run from the project folder. Run `pwd` there to get its full path, you need it below.

### Step 1: set up the `.env` file (both options)

1. Copy `.env.example` to `.env`:
   ```
   cp .env.example .env
   ```
2. Open `.env` and write the keys the user gave you, in this format. Do not use quotation marks:
   ```
   BTCTURK_API_KEY=the_users_key
   BTCTURK_API_SECRET=the_users_secret
   ```

### Step 2, option A: run directly on the computer (uv)

1. Install the dependencies:
   ```
   uv sync --extra mcp
   ```
2. Give the user this `mcp.json` entry. Replace `/full/path/to/btcturk-global` with the real full path of the project folder (from `pwd`) and the `command` with the real full path of `uv` if the user's AI app cannot find it (`which uv` prints it):

```json
{
  "mcpServers": {
    "btcturk-global": {
      "command": "uv",
      "args": ["--directory", "/full/path/to/btcturk-global", "run", "btcturk-global-mcp"]
    }
  }
}
```

### Step 2, option B: run with Docker

1. Build the image:
   ```
   docker build -t btcturk-global-mcp .
   ```
2. Give the user this `mcp.json` entry. Replace `/full/path/to/btcturk-global/.env` with the real full path of the `.env` file (the project folder from `pwd`, then `/.env`):

```json
{
  "mcpServers": {
    "btcturk-global-docker": {
      "command": "docker",
      "args": [
        "run",
        "--rm",
        "-i",
        "--init",
        "--env-file",
        "/full/path/to/btcturk-global/.env",
        "btcturk-global-mcp"
      ]
    }
  }
}
```

Docker notes:

- The `--env-file` path must be a full path, not a relative one.
- Use `-i` but never `-t`; a terminal flag breaks the MCP connection.
- Docker Desktop must be running whenever the AI app uses the server.

### Step 3: give the entry to the user and check it

- Replace every placeholder with the real value, so the user gets a finished entry and does not have to edit it. Never leave `/full/path/to/...` in what you hand over.
- Show the finished JSON to the user and explain where to paste it: the `mcpServers` section of the MCP configuration file of their AI app (for Cursor, `Settings > Tools & MCP`, or the file `~/.cursor/mcp.json`). Do not edit their configuration file yourself unless they ask you to.
- The entry has no keys in it. The server reads them from `.env`, so do not add an `env` section.
- Once the user has pasted it and restarted the app, check that it works: call `get_tickers` with `BTCUSDT`. If a price comes back, the setup is complete.

## Available tools

Without a key, only the public tools work:

- **Market data:** `get_tickers`, `get_order_book`, `get_recent_trades`, `get_exchange_info`, `get_pairs`, `get_currencies`, `get_currency_channels`, `get_crypto_channels`
- **Live data:** `get_live_ticker`, `get_live_order_book`

With a key, these read-only tools are also available: `get_balances`, `get_open_orders`, `get_all_orders`, `get_order`, `get_trade_history`, `get_crypto_transactions`, `get_deposit_addresses`, `get_withdrawal_addresses`, `get_withdrawals`, `get_withdrawal`, `get_trade_volumes`.

Extra tools appear only when the user explicitly allows them (set in `.env`):

- `BTCTURK_MCP_ALLOW_TRADING=1` → `submit_order`, `cancel_order`, `cancel_orders` (placing and cancelling orders)
- `BTCTURK_MCP_ALLOW_WITHDRAWALS=1` → `create_withdrawal` (withdrawing funds)

## Hard rules

- **Before placing an order or requesting a withdrawal**, write out every detail of the action (pair, buy/sell, amount, price, address and sum) for the user and get explicit approval. Do not call the tool without approval.
- **Do not turn on the trading or withdrawal flags unless the user asks.** Before turning one on, explain that it allows real transactions and ask for approval. Once the work is done, suggest turning it off again.
- **Never show, print, log, output or commit the secret key.**
- **Do not copy or share the `.env` file** to any other location.
- **Do not give definitive investment advice.** Share market data and point out the risks.
- **An "accepted" reply after placing an order does not mean the order was executed.** Check its status with `get_order` and tell the user the result.
- **If you get an error, explain the error `code` to the user.** Do not make decisions based on the error message text.

## Troubleshooting

- **"uv not found":** `uv` is not installed. Ask the user for permission to install it, or offer the Docker option.
- **"Cannot connect to the Docker daemon" or `docker info` fails:** Docker Desktop is not running. Ask the user to start it.
- **"Unable to find image" (Docker):** The image was not built yet. Run `docker build -t btcturk-global-mcp .` from the project folder.
- **Tools do not appear:** If only the public tools are listed, the keys in `.env` are empty or wrapped in quotation marks. Remove the quotation marks.
- **`401` or "Invalid Nonce":** The computer's clock may be out of sync. Ask the user to sync the clock or restart Docker Desktop.
- **`429` (too many requests):** Wait a moment and reduce the number of requests.
- **Timeout:** If a timeout happens while placing an order, check with `get_open_orders` and `get_all_orders` whether the order was placed. You can search using the `client_id` from the error response. Do this before sending the order again.
