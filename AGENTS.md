# AGENTS.md

This file is for AI assistants working on behalf of a person who wants to install and use this project. That person may not be a developer. Write your replies in plain, step-by-step language, and keep them short. If you use a technical term, briefly explain it.

## What this project does

It is a tool that connects to the BtcTurk Global exchange API. It reads live prices and order books. If an API key is provided, it can also read balances, orders and trade history. If the user chooses, it can place orders and request withdrawals too; both are off by default and only turned on when the user explicitly allows it, and both are bound by safety limits.

## The API secret never goes through you

The user types their API key and secret **into their own terminal**, using the project's `init` command. You do not ask for them, you do not receive them, you do not write them into any file. A secret typed into a chat stays in the conversation history.

- Never ask the user to paste the API key or secret into the chat.
- If the user pastes a key or secret anyway: do not copy it anywhere (no file, no command, no summary). Tell them it is now in this conversation, so the safest thing is to delete that key in BtcTurk Global and create a new one, and then use `init` below.
- Never show, print, log, output or commit the secret key, and never read the contents of `.env` or `~/.config/btcturk-global/.env` back to the user.

## Ask the user first

1. What do they want to do: only watch prices, view their balances and orders, or place orders? (Watching prices needs no API key.)
2. How to run it. Check what is available on the computer before you ask, and only offer the options that can work:
   - `uv --version` (recommended: runs the published package, nothing to download or build)
   - `docker info` (alternative; it must print server information, otherwise Docker is installed but not running, or not installed)

If neither is available, tell the user what is missing and ask for permission to install one of them.

If the user wants a key, tell them how to create it: in BtcTurk Global, create an API key **without withdrawal permission** (unless they truly need withdrawals) and **restricted to their own IP address**. This limits the damage if the key ever leaks.

## Installation

### Option A (recommended): uv, no download needed

1. The user runs this in their own terminal (in an AI app with a built-in terminal, they open it there). Do not run it for them, because it asks for the secret:
   ```
   uvx --from "btcturk-global[mcp]" btcturk-global-mcp init
   ```
   It asks for the API key, then the secret (hidden while typing), then whether trading or withdrawals may be allowed. It saves the file to `~/.config/btcturk-global/.env` readable only by the user, checks the key with a read-only request, and prints the entry for step 2.
2. The entry to paste into the AI app contains no keys:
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
   If the AI app cannot find `uvx`, replace `"uvx"` with the full path that `which uvx` prints.

### Option B: Docker

Docker Desktop must be running whenever the AI app uses the server.

1. The user runs this in their own terminal. It asks for the key and secret and saves them in a folder on their computer, not inside the image:
   ```
   docker run --rm -it -v "$HOME/.config/btcturk-global:/home/app/.config/btcturk-global" ghcr.io/sinanerdinc/btcturk-global:latest init
   ```
2. The entry to paste into the AI app (replace `/Users/NAME` with the output of `echo $HOME`; it must be a full path):
   ```json
   {
     "mcpServers": {
       "btcturk-global": {
         "command": "docker",
         "args": [
           "run", "--rm", "-i", "--init",
           "-v", "/Users/NAME/.config/btcturk-global:/home/app/.config/btcturk-global:ro",
           "ghcr.io/sinanerdinc/btcturk-global:latest"
         ]
       }
     }
   }
   ```

Docker notes:

- Use `-i` for the server but never `-t`; a terminal flag breaks the MCP connection. (`init` is the one command that needs `-it`.)
- Tested with Docker Desktop. On Linux, the folder may need to be writable by the container; if `init` cannot save the file, add `--user "$(id -u):$(id -g)"` to the `init` command.

### Finish: give the entry to the user and check it

- Replace every placeholder with the real value, so the user gets a finished entry and does not have to edit it. Never leave `NAME` or `/full/path/...` in what you hand over.
- Show the finished JSON and explain where to paste it: the `mcpServers` section of the MCP configuration file of their AI app (for Cursor, `Settings > Tools & MCP`, or the file `~/.cursor/mcp.json`). Do not edit their configuration file yourself unless they ask you to.
- The entry has no keys in it. Do not add an `env` section with keys.
- Once the user has pasted it and restarted the app, check that it works: call `get_tickers` with `BTCUSDT`. If a price comes back, the setup is complete. If the user set a key, also call `get_balances` to confirm the private tools work.

## Available tools

Without a key, only the public tools work:

- **Market data:** `get_tickers`, `get_order_book`, `get_recent_trades`, `get_exchange_info`, `get_reference_data` (`kind`: `pairs`, `currencies`, `currency_channels` or `crypto_channels`)
- **Live data:** `get_live_ticker`, `get_live_order_book`

With a key, these read-only tools are also available: `get_balances`, `get_open_orders`, `get_all_orders`, `get_order`, `get_trade_history`, `get_crypto_transactions`, `get_deposit_addresses`, `get_withdrawal_addresses`, `get_withdrawal` (by id or by `unique_transaction_id`), `get_trade_volumes`.

Extra tools appear only when the user explicitly allows them (written to the settings file by `init`, or set later by the user):

- `BTCTURK_MCP_ALLOW_TRADING=1` → `preview_order`, `submit_order`, `cancel_order`, `cancel_orders`. Also requires `BTCTURK_MCP_MAX_ORDER_VALUE` (largest single order in the quote currency of the pair); the server will not start trading without it. Optional: `BTCTURK_MCP_MAX_DAILY_VALUE` and `BTCTURK_MCP_ALLOWED_PAIRS`.
- `BTCTURK_MCP_ALLOW_WITHDRAWALS=1` → `preview_withdrawal`, `create_withdrawal`. Optional: `BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES`.

## Check the safety settings

Do this check after setup, before the first order or withdrawal in a conversation, and whenever the user changes the settings file.

**Where the settings come from.** The server reads, in this order, and the first value found for a setting wins: the `env` section of the AI app's MCP configuration, then `.env` in the folder the server runs in (or the file named in `BTCTURK_ENV_FILE`), then `~/.config/btcturk-global/.env`. A setting can therefore be on in one place and off in another. Check every place that exists.

**How to look without seeing the secret.** Read only the lines of the settings you are checking, for example `grep -E '^\s*#?\s*BTCTURK_MCP_' <file>`. Never open, print or search the whole file, and never read the `BTCTURK_API_KEY` or `BTCTURK_API_SECRET` lines. To check those two, only confirm that the lines exist; do not show their values.

**What to check, and what to tell the user:**

| Setting | Safe | Warn the user when |
|---|---|---|
| API key in BtcTurk Global | no withdrawal permission, restricted to the user's IP address | the user says the key can withdraw or works from any IP |
| `BTCTURK_MCP_ALLOW_TRADING` | missing or `0` when the user is not trading | it is `1` but the user only wants to watch prices or balances |
| `BTCTURK_MCP_MAX_ORDER_VALUE` | a small amount the user chose | it is very large compared with their balance |
| `BTCTURK_MCP_MAX_DAILY_VALUE` | set | trading is on and it is missing (no daily ceiling) |
| `BTCTURK_MCP_ALLOWED_PAIRS` | set to the pairs the user trades | trading is on and it is missing (every pair is allowed) |
| `BTCTURK_MCP_ALLOW_WITHDRAWALS` | missing or `0` | it is `1`; ask whether they really need it |
| `BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES` | the user's own addresses | withdrawals are on and it is missing or empty (any address is allowed) |
| `BTCTURK_MCP_REQUIRE_CONFIRMATION` | missing or `1` | it is `0`: orders and withdrawals are placed without asking the user |
| `BTCTURK_NONCE` | missing (default) or a few thousand milliseconds | it is close to `60000`; a signed request then stays valid for a long time |
| File permissions | readable only by the user (`ls -l` shows `-rw-------`) | others can read it; suggest `chmod 600 <file>` |
| `.env` inside a project folder | listed in `.gitignore` | it is not ignored; it could be committed together with the secret |

**The most dangerous combination** is withdrawals on, `BTCTURK_MCP_REQUIRE_CONFIRMATION=0` and no `BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES`. Then money can be sent to any address without asking anyone. If you find it, tell the user clearly before doing anything else.

**After a change, the app must be restarted.** The server reads the settings only when it starts. If the file was changed after the server started, the old values are still active. You can compare the file's change time (`stat`) with the server's start time (`ps -eo lstart,command | grep btcturk-global-mcp`).

Report what you found in plain words and suggest a fix. Do not change these settings yourself: the user decides (see Hard rules).

## Placing orders and withdrawals

`BTCTURK_MCP_REQUIRE_CONFIRMATION` decides whether you ask the user before each order or withdrawal. It is on by default.

**When it is on (default): always two steps.**

1. Call `preview_order` (or `preview_withdrawal`). It sends nothing to the exchange. It checks the safety limits and returns the details and a `confirmation_token`.
2. Write out every detail for the user (pair, buy/sell, amount, price, estimated value; for a withdrawal the asset, network, amount, fee if known and full address) and ask for explicit approval.
3. Only after the user clearly says yes, call `submit_order` (or `create_withdrawal`) with the same values and the token. Do not call it earlier, and do not reuse a token; each one works once, for 2 minutes, for exactly the previewed values.

**When the user has set it to `0`:** the user has chosen not to be asked. If their request states every value (pair, buy/sell, amount, price; for a withdrawal the asset including its network, amount and address), call `submit_order` (or `create_withdrawal`) directly, without asking for approval. If a value is missing or unclear, ask about that value only. The preview tools' `next_step` field tells you which mode is active. Afterwards, tell the user exactly what was placed.

If a limit refuses the action, tell the user which limit it was. Do not look for a way around it: not by splitting an order into smaller ones, not by changing the pair, and not by editing the settings file.

## Hard rules

- **Do not turn on the trading or withdrawal flags, and do not raise or remove limits, unless the user asks.** Before turning one on, explain that it allows real transactions and ask for approval. The user changes these by running `init --force` themselves or by editing the settings file. Once the work is done, suggest turning the flag off again.
- **Do not turn off `BTCTURK_MCP_REQUIRE_CONFIRMATION` yourself.** Only the user changes it. If they ask how, explain that orders will then be placed without asking them first.
- **Do not copy or share the settings file** (`.env` or `~/.config/btcturk-global/.env`) to any other location.
- **Do not give definitive investment advice.** Share market data and point out the risks.
- **An "accepted" reply after placing an order does not mean the order was executed.** Check its status with `get_order` and tell the user the result.
- **If you get an error, explain the error `code` to the user.** Do not make decisions based on the error message text.

## Troubleshooting

- **"uv not found" or `uvx: command not found`:** `uv` is not installed. Ask the user for permission to install it, or offer the Docker option.
- **"Cannot connect to the Docker daemon" or `docker info` fails:** Docker Desktop is not running. Ask the user to start it.
- **"Unable to find image" (Docker):** the image could not be downloaded. Ask the user to check their internet connection and run `docker pull ghcr.io/sinanerdinc/btcturk-global:latest`. If it says access is denied, the image may not have been made public yet; fall back to Option A.
- **Tools do not appear:** if only the public tools are listed, the keys are missing or wrapped in quotation marks. Ask the user to run `init --force` again (it removes quotes for them).
- **The server does not start and says `BTCTURK_MCP_MAX_ORDER_VALUE`:** trading is on but no order limit is set. Ask the user to choose a limit and run `init --force`, or add the value to the settings file.
- **`401` or "Invalid Nonce":** the computer's clock may be out of sync. Ask the user to sync the clock or restart Docker Desktop. A `401` can also mean the key is wrong, expired, or restricted to a different IP address.
- **`429` (too many requests):** wait a moment and reduce the number of requests.
- **Timeout:** if a timeout happens while placing an order, check with `get_open_orders` and `get_all_orders` whether the order was placed. You can search using the `client_id` from the error response. Do this before sending the order again.
