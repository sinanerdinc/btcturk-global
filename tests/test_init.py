import stat
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from btcturk_global.config import load_settings
from btcturk_global.errors import ApiError
from btcturk_global.init_cmd import run_init

from .conftest import API_KEY, API_SECRET


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BTCTURK_CONFIG_DIR", str(tmp_path / "config"))
    for name in ("BTCTURK_API_KEY", "BTCTURK_API_SECRET", "BTCTURK_MCP_ALLOW_TRADING", "BTCTURK_MCP_MAX_ORDER_VALUE"):
        monkeypatch.delenv(name, raising=False)


def answers(*values: str) -> Callable[[str], str]:
    iterator: Iterator[str] = iter(values)
    return lambda _prompt: next(iterator)


def run(path: Path, *typed: str, secret: str = API_SECRET, force: bool = False) -> tuple[int, list[str]]:
    output: list[str] = []
    code = run_init(
        path,
        check=False,
        ask=answers(*typed),
        ask_secret=lambda _p: secret,
        say=output.append,
        force=force,
    )
    return code, output


def test_writes_read_only_setup_with_private_permissions(tmp_path: Path) -> None:
    target = tmp_path / "out" / ".env"

    code, output = run(target, API_KEY, "n", "n")

    assert code == 0
    assert target.read_text() == f"BTCTURK_API_KEY={API_KEY}\nBTCTURK_API_SECRET={API_SECRET}\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700
    assert API_SECRET not in "\n".join(output)


def test_written_file_is_read_back_by_load_settings(tmp_path: Path) -> None:
    run(tmp_path / "config" / ".env", API_KEY, "y", "50", "200", "btc_usdt,ethusdt", "y")

    settings = load_settings()

    assert settings.has_credentials
    assert settings.allow_trading and settings.allow_withdrawals
    assert str(settings.max_order_value) == "50"
    assert str(settings.max_daily_value) == "200"
    assert settings.allowed_pairs == {"BTCUSDT", "ETHUSDT"}


def test_pasted_quotes_are_stripped(tmp_path: Path) -> None:
    target = tmp_path / ".env"

    run(target, f'"{API_KEY}"', "n", "n", secret=f"'{API_SECRET}'")

    assert target.read_text().startswith(f"BTCTURK_API_KEY={API_KEY}\n")
    assert f"'{API_SECRET}'" not in target.read_text()


def test_existing_file_is_not_overwritten_without_force(tmp_path: Path) -> None:
    target = tmp_path / ".env"
    target.write_text("keep me")

    code, _ = run(target)

    assert code == 1
    assert target.read_text() == "keep me"


def test_force_replaces_the_file(tmp_path: Path) -> None:
    target = tmp_path / ".env"
    target.write_text("old")

    code, _ = run(target, API_KEY, "n", "n", force=True)

    assert code == 0
    assert "old" not in target.read_text()


def test_invalid_secret_writes_nothing(tmp_path: Path) -> None:
    target = tmp_path / ".env"

    code, output = run(target, API_KEY, secret="not base64!!")

    assert code == 2
    assert not target.exists()
    assert "not base64!!" not in "\n".join(output)


def test_trading_needs_a_positive_max_order_value(tmp_path: Path) -> None:
    target = tmp_path / ".env"

    code, _ = run(target, API_KEY, "y", "0")

    assert code == 2
    assert not target.exists()


def test_failed_key_check_is_reported_without_the_secret(tmp_path: Path) -> None:
    target = tmp_path / ".env"
    output: list[str] = []

    def reject(_key: str, _secret: str) -> str:
        raise ApiError(401, code=1001, message="bad key")

    code = run_init(
        target,
        ask=answers(API_KEY, "n", "n"),
        ask_secret=lambda _p: API_SECRET,
        say=output.append,
        verify=reject,
    )

    assert code == 3
    assert target.exists()
    assert API_SECRET not in "\n".join(output)
