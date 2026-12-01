import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from websockets.asyncio.server import ServerConnection

TICKER = {
    "type": 402,
    "channel": "ticker",
    "event": "BTCUSDT",
    "PS": "BTCUSDT",
    "NS": "BTC",
    "DS": "USDT",
    "PId": 19,
    "B": "85391",
    "A": "85420",
    "BA": "0.00292756",
    "AA": "0.0983193",
    "LA": "85417",
    "H": "87232",
    "L": "85274",
    "O": "86140",
    "V": "12.97543029",
    "AV": "86325.652885850000",
    "D": "-720",
    "DP": "-0.84",
}


def ticker_message(pair: str = "BTCUSDT") -> str:
    return json.dumps([402, TICKER | {"event": pair, "PS": pair}])


def snapshot(cs: int, pair: str = "BTCUSDT") -> str:
    return json.dumps(
        [431, {"type": 431, "channel": "orderbook", "event": pair, "CS": cs, "PS": pair,
               "BO": [{"P": "100", "A": "1"}], "AO": [{"P": "101", "A": "2"}]}]
    )


def obdiff(cs: int, price: str = "100", amount: str = "5") -> str:
    return json.dumps(
        [432, {"type": 432, "channel": "obdiff", "event": "BTCUSDT", "CS": cs, "PS": "BTCUSDT",
               "BO": [{"CP": 0, "P": price, "A": amount}], "AO": []}]
    )


class FakeFeed:
    """Minimal stand-in for wss://ws.global.btcturk.com."""

    def __init__(self) -> None:
        self.received: list[list[Any]] = []
        self.connections: list[ServerConnection] = []
        self.login_ok = True
        self.on_join: Callable[[ServerConnection, str, str], Awaitable[None]] | None = None
        self.url = ""

    async def handler(self, conn: ServerConnection) -> None:
        self.connections.append(conn)
        subscribed: set[tuple[str, str]] = set()
        await conn.send(json.dumps([991, {"type": 991, "current": "1", "min": "1"}]))
        async for raw in conn:
            message = json.loads(raw)
            self.received.append(message)
            message_type, payload = message
            if message_type == 114:
                reply = {"type": 114, "ok": self.login_ok, "id": 12345 if self.login_ok else 0,
                         "message": None if self.login_ok else "Invalid signature"}
                await conn.send(json.dumps([114, reply]))
            elif message_type == 151:
                key = (payload["channel"], payload["event"])
                action = "join" if payload["join"] else "leave"
                result = [100, {"type": 100, "ok": True, "message": f"{action}|{key[0]}:{key[1]}"}]
                if payload["join"]:
                    result[1]["ok"] = key not in subscribed
                    subscribed.add(key)
                    await conn.send(json.dumps(result))
                    if self.on_join is not None:
                        await self.on_join(conn, *key)
                elif key in subscribed:
                    subscribed.discard(key)
                    await conn.send(json.dumps(result))

    def subscriptions_sent(self) -> list[tuple[str, str, bool]]:
        return [(p["channel"], p["event"], p["join"]) for t, p in self.received if t == 151]

    async def push(self, text: str | bytes) -> None:
        await self.connections[-1].send(text)


async def eventually(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)
