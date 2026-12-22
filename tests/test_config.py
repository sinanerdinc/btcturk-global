from decimal import Decimal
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
    "BTCTURK_MCP_MAX_ORDER_VALUE",
    "BTCTURK_MCP_MAX_DAILY_VALUE",
    "BTCTURK_MCP_ALLOWED_PAIRS",
    "BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES",
    "BTCTURK_MCP_REQUIRE_CONFIRMATION",
    "BTCTURK_ENV_FILE",
    "BTCTURK_CONFIG_DIR",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # setenv first so monkeypatch also removes values that load_dotenv sets during a test.
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    # Never read the developer's real ~/.config/btcturk-global/.env during tests.
    monkeypatch.setenv("BTCTURK_CONFIG_DIR", str(tmp_path / "config"))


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


def test_safety_defaults() -> None:
    settings = load_settings()

    assert settings.require_confirmation is True
    assert settings.max_order_value is None
    assert settings.allowed_pairs == frozenset()


def test_reads_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_MCP_MAX_ORDER_VALUE", "50.5")
    monkeypatch.setenv("BTCTURK_MCP_MAX_DAILY_VALUE", "200")
    monkeypatch.setenv("BTCTURK_MCP_ALLOWED_PAIRS", "btc_usdt, ETHUSDT ,")
    monkeypatch.setenv("BTCTURK_MCP_ALLOWED_WITHDRAWAL_ADDRESSES", "TXabc,TXdef")

    settings = load_settings()

    assert settings.max_order_value == Decimal("50.5")
    assert settings.max_daily_value == Decimal("200")
    assert settings.allowed_pairs == {"BTCUSDT", "ETHUSDT"}
    assert settings.allowed_withdrawal_addresses == {"TXabc", "TXdef"}


@pytest.mark.parametrize("value", ["abc", "0", "-5", "NaN", "Infinity"])
def test_bad_limit_rejected(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("BTCTURK_MCP_MAX_ORDER_VALUE", value)

    with pytest.raises(ConfigError, match="MAX_ORDER_VALUE"):
        load_settings()


def test_only_exact_zero_disables_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTCTURK_MCP_REQUIRE_CONFIRMATION", "false")
    assert load_settings().require_confirmation is True

    monkeypatch.setenv("BTCTURK_MCP_REQUIRE_CONFIRMATION", "0")
    assert load_settings().require_confirmation is False


def test_reads_user_config_file(tmp_path: Path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / ".env").write_text("BTCTURK_API_KEY=userkey\nBTCTURK_API_SECRET=c2VjcmV0\n")

    assert load_settings().api_key == "userkey"


def test_working_directory_env_wins_over_user_config(tmp_path: Path) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / ".env").write_text("BTCTURK_API_KEY=userkey\nBTCTURK_API_SECRET=c2VjcmV0\n")
    (tmp_path / ".env").write_text("BTCTURK_API_KEY=cwdkey\nBTCTURK_API_SECRET=c2VjcmV0\n")

    assert load_settings().api_key == "cwdkey"


def test_env_file_variable_points_to_another_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = tmp_path / "other.env"
    other.write_text("BTCTURK_API_KEY=otherkey\nBTCTURK_API_SECRET=c2VjcmV0\n")
    monkeypatch.setenv("BTCTURK_ENV_FILE", str(other))

    assert load_settings().api_key == "otherkey"
