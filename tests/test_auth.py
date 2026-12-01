import threading

import pytest

from btcturk_global.auth import Signer, StampGenerator, stamp_generator_for
from btcturk_global.errors import ConfigError

SECRET = "YnRjdHVyay1nbG9iYWwtdGVzdC1zZWNyZXQ="
# Computed with: printf 'PUBKEY1735866257711' | openssl dgst -sha256 -mac HMAC -macopt hexkey:<secret hex> -binary | base64
EXPECTED_SIGNATURE = "SXS22QdOMtt9sEof/niXdqt8593hti6Cq+Xxve0uPP8="


def test_signature_matches_openssl_vector() -> None:
    signer = Signer("PUBKEY", SECRET, stamps=StampGenerator())

    assert signer.sign(1735866257711) == EXPECTED_SIGNATURE


def test_headers_use_one_stamp_for_stamp_and_signature() -> None:
    stamps = StampGenerator(clock=lambda: 1735866257.711)
    signer = Signer("PUBKEY", SECRET, stamps=stamps)

    headers = signer.headers()

    assert headers == {
        "X-PCK": "PUBKEY",
        "X-Stamp": "1735866257711",
        "X-Signature": EXPECTED_SIGNATURE,
    }


def test_nonce_header_only_when_configured() -> None:
    signer = Signer("PUBKEY", SECRET, nonce=10000, stamps=StampGenerator())

    assert signer.headers()["X-Nonce"] == "10000"


@pytest.mark.parametrize("nonce", [0, -1, 60001])
def test_nonce_out_of_range_rejected(nonce: int) -> None:
    with pytest.raises(ConfigError):
        Signer("PUBKEY", SECRET, nonce=nonce)


@pytest.mark.parametrize("secret", ["not base64!!", ""])
def test_invalid_secret_rejected(secret: str) -> None:
    with pytest.raises(ConfigError):
        Signer("PUBKEY", secret)


def test_repr_hides_secret() -> None:
    signer = Signer("PUBKEY", SECRET)

    assert SECRET not in repr(signer)


def test_stamps_strictly_increase_with_frozen_clock() -> None:
    stamps = StampGenerator(clock=lambda: 1000.0)

    values = [stamps.next() for _ in range(5)]

    assert values == [1000000, 1000001, 1000002, 1000003, 1000004]


def test_stamps_unique_across_threads() -> None:
    stamps = StampGenerator(clock=lambda: 1000.0)
    results: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        local = [stamps.next() for _ in range(200)]
        with lock:
            results.extend(local)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(set(results)) == len(results) == 1600


def test_same_key_shares_generator_between_rest_and_ws() -> None:
    rest = Signer("SHARED", SECRET)
    ws = Signer("SHARED", SECRET)

    assert stamp_generator_for("SHARED") is stamp_generator_for("SHARED")
    stamp_rest = int(rest.headers()["X-Stamp"])
    stamp_ws = int(ws.ws_login_payload()["timestamp"])  # type: ignore[arg-type]
    assert stamp_ws > stamp_rest


def test_ws_login_payload() -> None:
    signer = Signer("PUBKEY", SECRET, nonce=5000, stamps=StampGenerator(clock=lambda: 1735866257.711))

    assert signer.ws_login_payload() == {
        "type": 114,
        "publicKey": "PUBKEY",
        "timestamp": 1735866257711,
        "signature": EXPECTED_SIGNATURE,
        "nonce": 5000,
    }
