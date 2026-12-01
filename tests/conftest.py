from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import respx
from websockets.asyncio.server import serve

from btcturk_global.client import BtcTurkClient
from btcturk_global.transport import DEFAULT_BASE_URL

from .fakes import FakeFeed

FIXTURES = Path(__file__).parent / "fixtures"
API_KEY = "PUBKEY"
API_SECRET = "YnRjdHVyay1nbG9iYWwtdGVzdC1zZWNyZXQ="
ENV_NAMES = [
    "BTCTURK_API_KEY",
    "BTCTURK_API_SECRET",
    "BTCTURK_NONCE",
    "BTCTURK_MCP_ALLOW_TRADING",
    "BTCTURK_MCP_ALLOW_WITHDRAWALS",
]


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the developer's real credentials and .env out of every test."""
    # setenv first so monkeypatch also removes values that load_dotenv sets during a test.
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def api() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=DEFAULT_BASE_URL, assert_all_called=False) as router:
        yield router


@pytest.fixture
async def public_client() -> AsyncIterator[BtcTurkClient]:
    async with BtcTurkClient(rate_limit=False) as client:
        yield client


@pytest.fixture
async def private_client() -> AsyncIterator[BtcTurkClient]:
    async with BtcTurkClient(API_KEY, API_SECRET, rate_limit=False) as client:
        yield client


@pytest.fixture
async def feed() -> AsyncIterator[FakeFeed]:
    fake = FakeFeed()
    async with serve(fake.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        fake.url = f"ws://127.0.0.1:{port}"
        yield fake
