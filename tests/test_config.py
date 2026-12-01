from pathlib import Path

import pytest

from btcturk_global.config import load_settings
from btcturk_global.errors import ConfigError

ENV_NAMES = [
    "BTCTURK_API_KEY",
    "BTCTURK_API_SECRET",
    "BTCTURK_NONCE",
    "BTCTURK_MCP_ALLOW_TRADING",
    "BTCTURK_MCP_ALLOW_WITHDRAWALS",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # setenv first so monkeypatch also removes values that load_dotenv sets during a test.
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


def test_empty_environment() -> None:
    settings = load_settings()

    assert not settings.has_credentials
    assert settings.allow_trading is False
    assert settings.allow_withdrawals is False


def test_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_API_KEY", "key")
    monkeypatch.setenv("BTCTURK_API_SECRET", "c2VjcmV0")
    monkeypatch.setenv("BTCTURK_NONCE", "10000")
    monkeypatch.setenv("BTCTURK_MCP_ALLOW_TRADING", "1")

    settings = load_settings()

    assert settings.has_credentials
    assert settings.api_key == "key"
    assert settings.api_secret is not None
    assert settings.api_secret.get_secret_value() == "c2VjcmV0"
    assert settings.nonce == 10000
    assert settings.allow_trading is True
    assert settings.allow_withdrawals is False


def test_secret_masked_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_API_KEY", "key")
    monkeypatch.setenv("BTCTURK_API_SECRET", "c2VjcmV0")

    assert "c2VjcmV0" not in repr(load_settings())


def test_reads_dotenv_file(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("BTCTURK_API_KEY=filekey\nBTCTURK_API_SECRET=c2VjcmV0\n")

    settings = load_settings()

    assert settings.api_key == "filekey"


def test_environment_wins_over_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("BTCTURK_API_KEY=filekey\nBTCTURK_API_SECRET=c2VjcmV0\n")
    monkeypatch.setenv("BTCTURK_API_KEY", "envkey")
    monkeypatch.setenv("BTCTURK_API_SECRET", "ZW52")

    assert load_settings().api_key == "envkey"


def test_quoted_value_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_API_KEY", '"key"')
    monkeypatch.setenv("BTCTURK_API_SECRET", "c2VjcmV0")

    with pytest.raises(ConfigError, match="quotes"):
        load_settings()


def test_key_without_secret_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_API_KEY", "key")

    with pytest.raises(ConfigError):
        load_settings()


def test_invalid_nonce_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_NONCE", "five")

    with pytest.raises(ConfigError):
        load_settings()
