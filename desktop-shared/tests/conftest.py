"""Shared test setup: make desktop-shared importable and provide a generic
platform that keeps everything inside a temp folder."""
import sys
from pathlib import Path

import pytest

SHARED = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHARED))

import platform_base  # noqa: E402

ORIGINAL = "127.0.0.1\tlocalhost\n::1 localhost\n# my line\n10.0.0.2 nas.home\n"


class TempPlatform(platform_base.Platform):
    """The generic platform, with its settings folder under a temp dir."""

    def __init__(self, base: Path):
        super().__init__()
        self._base = base

    def config_base(self) -> Path:
        return self._base


@pytest.fixture
def plat(tmp_path):
    p = platform_base.install(TempPlatform(tmp_path / "config"))
    yield p
    platform_base._current = None


@pytest.fixture
def sandbox(plat, tmp_path, monkeypatch):
    """A fake hosts file (in a folder with awkward characters in its name)."""
    etc = tmp_path / "etc dir with 'quotes' & spaces"
    etc.mkdir()
    hosts = etc / "hosts"
    hosts.write_text(ORIGINAL)
    monkeypatch.setenv("MYADBLOCKER_HOSTS", str(hosts))
    return hosts
