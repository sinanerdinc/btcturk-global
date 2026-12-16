# AGENTS.md

This file is for AI assistants working on behalf of a person who wants to install and use this project. That person may not be a developer. Write your replies in plain, step-by-step language, and keep them short. If you use a technical term, briefly explain it.

## What this project does

It is a tool that connects to the BtcTurk Global exchange API. It reads live prices and order books. If an API key is provided, it can also read balances, orders, and trade history. If the user chooses, it can place orders and request withdrawals too; both are off by default and only turned on when the user explicitly allows it.

## Ask the user first

Before installing, check what is available on the computer so you only offer working runtime options:
- `uv --version` (for running directly on the computer)
- `docker info` (for Docker; it must print server information, otherwise Docker is not running or not installed)

If neither is available, tell the user what is missing and ask for permission to install one of them.

Then, ask the user:
1. **What they want to do:** Only watch public prices, view their balances and orders, or also place orders? (If they only want to watch prices, they do not need an API key).
2. **How to run it:** Directly on their computer (`uv`) or in Docker (offer only the valid options found above).

**Security Rule:** Do **NOT** ask the user to paste their BtcTurk Global API key or secret key into this chat.

## Installation steps

All steps run from the project folder. Run `pwd` there to get its full path, as you will need it below.

### Step 1: Set up the `.env` file (both options)

1. Copy `.env.example` to `.env` (if `.env` does not already exist):
   ```bash
   cp -n .env.example .env
   ```
2. Verify that `.env` is listed in `.gitignore` so secrets are never accidentally committed.
3. **If the user wants to use private features (balances, orders, trading):**
   - Instruct the user to open the `.env` file themselves using their text editor and paste their `BTCTURK_API_KEY` and `BTCTURK_API_SECRET` without quotation marks:
     ```env
     BTCTURK_API_KEY=your_public_key_here
     BTCTURK_API_SECRET=your_secret_key_here
     ```
   - Wait for the user to confirm they have saved the `.env` file before proceeding to Step 3.
   - **Never** read, print, or inspect the contents of `.env` after the user adds their keys.

### Step 2, option A: Run directly on the computer (uv)

1. Install the dependencies:
   ```bash
   uv sync --extra mcp
   ```
2. Give the user this `mcp.json` entry. Replace `/full/path/to/btcturk-global` with the real full path of the project folder (from `pwd`), and replace `"uv"` with its full path (from `which uv`) so the AI app can locate it reliably:

```json
{
  "mcpServers": {
    "btcturk-global": {
      "command": "/full/path/to/uv",
      "args": ["--directory", "/full/path/to/btcturk-global", "run", "btcturk-global-mcp"]
    }
  }
}
```

### Step 2, option B: Run with Docker

1. Build the image:
   ```bash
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

### Step 3: Give the entry to the user and verify

- Replace every placeholder with the real value so the user gets a ready-to-paste JSON block. Never leave `/full/path/to/...` in what you hand over.
- Show the finished JSON to the user and explain where to paste it: inside the `mcpServers` section of their AI app's MCP configuration file (for Cursor: `Settings > Tools & MCP`, or `~/.cursor/mcp.json`). Do not edit their global configuration file yourself unless they explicitly ask you to.
- The entry has no keys in it. The server reads them from `.env`, so do not add an `env` section.
- Once the user has pasted it and restarted the app, check that it works: call `get_tickers` with `BTCUSDT`. If a price comes back, the setup is complete.

## Available tools

Without an API key, only public tools work:
- **Market data:** `get_tickers`, `get_order_book`, `get_recent_trades`, `get_exchange_info`, `get_pairs`, `get_currencies`, `get_currency_channels`, `get_crypto_channels`
- **Live data:** `get_live_ticker`, `get_live_order_book`

With a valid API key in `.env`, read-only account tools are also available:
- `get_balances`, `get_open_orders`, `get_all_orders`, `get_order`, `get_trade_history`, `get_crypto_transactions`, `get_deposit_addresses`, `get_withdrawal_addresses`, `get_withdrawals`, `get_withdrawal`, `get_trade_volumes`.

High-risk tools remain hidden unless the user explicitly enables their flags in `.env`:
- `BTCTURK_MCP_ALLOW_TRADING=1` → `submit_order`, `cancel_order`, `cancel_orders` (placing and cancelling orders)
- `BTCTURK_MCP_ALLOW_WITHDRAWALS=1` → `create_withdrawal` (withdrawing funds)

## Hard rules

- **Never ask for, read, print, log, output, or commit API keys or secrets.** If the user accidentally pastes a key into the chat, warn them immediately to revoke/delete that key on BtcTurk Global and generate a new one.
- **Before placing an order or requesting a withdrawal**, write out every detail of the action (pair, buy/sell, amount, price, destination address, and network/fee if applicable) for the user and get explicit approval. Do not call the tool without approval.
- **Do not turn on trading or withdrawal flags in `.env` yourself.** If the user wants to enable them, explain that it allows real financial transactions, instruct them on which flag to add to `.env`, and suggest removing it once the task is done.
- **Do not copy or share the `.env` file** to any other location.
- **Do not give definitive investment advice.** Share market data and point out the risks.
- **An "accepted" reply after placing an order does not mean the order was executed.** Check its status with `get_order` and tell the user the result.
- **If you get an error, explain the error `code` to the user.** Do not make decisions based on the error message text.

## Troubleshooting

- **"uv not found":** `uv` is not installed. Ask the user for permission to install it, or offer the Docker option.
- **"Cannot connect to the Docker daemon" or `docker info` fails:** Docker Desktop is not running. Ask the user to start it.
- **"Unable to find image" (Docker):** The image was not built yet. Run `docker build -t btcturk-global-mcp .` from the project folder.
- **Tools do not appear:** If only public tools are listed, the keys in `.env` are either empty, missing, or wrapped in quotation marks (`"..."`). Ask the user to check `.env` and remove any quotation marks.
- **`401` or "Invalid Nonce":** The computer's clock may be out of sync. Ask the user to sync the system clock or restart Docker Desktop.
- **`429` (too many requests):** Wait a moment and reduce the number of requests.
- **Timeout:** If a timeout happens while placing an order, check with `get_open_orders` and `get_all_orders` whether the order was placed. You can search using the `client_id` from the error response. Do this before sending the order again.
