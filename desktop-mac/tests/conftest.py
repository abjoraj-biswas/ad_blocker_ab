"""macOS test setup: import this app's modules and desktop-shared."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent / "desktop-shared"))
sys.path.insert(0, str(HERE))

import platform_base  # noqa: E402
from platform_mac import MacPlatform  # noqa: E402

ORIGINAL = "127.0.0.1\tlocalhost\n::1 localhost\n# my line\n10.0.0.2 nas.home\n"


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """MacPlatform with HOME (settings, logs, LaunchAgents) in a temp folder."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    p = platform_base.install(MacPlatform())
    yield p
    platform_base._current = None


@pytest.fixture
def sandbox(mac, tmp_path, monkeypatch):
    etc = tmp_path / "etc dir with 'quotes' & spaces"
    etc.mkdir()
    hosts = etc / "hosts"
    hosts.write_text(ORIGINAL)
    hosts.chmod(0o644)
    monkeypatch.setenv("MYADBLOCKER_HOSTS", str(hosts))
    return hosts
