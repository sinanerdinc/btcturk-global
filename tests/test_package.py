import re
from importlib.metadata import version

import btcturk_global


def test_version_is_semver_and_matches_the_installed_metadata() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", btcturk_global.__version__)
    assert version("btcturk-global") == btcturk_global.__version__
