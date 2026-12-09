"""Where the quick panel opens on macOS (no window is created)."""
import types

import pytest

from platform_mac import MacPlatform

AppKit = pytest.importorskip("AppKit")


def rect(x, y, w, h):
    return types.SimpleNamespace(origin=types.SimpleNamespace(x=x, y=y), size=types.SimpleNamespace(width=w, height=h))


@pytest.fixture
def screens(monkeypatch):
    main = types.SimpleNamespace(frame=lambda: rect(0, 0, 1470, 956), visibleFrame=lambda: rect(0, 80, 1470, 840))
    left = types.SimpleNamespace(frame=lambda: rect(-1000, 0, 1000, 800), visibleFrame=lambda: rect(-1000, 0, 1000, 770))
    monkeypatch.setattr(AppKit, "NSScreen", types.SimpleNamespace(screens=lambda: [main, left]))


def app(frame):
    return types.SimpleNamespace(menubar=types.SimpleNamespace(button_frame=lambda: frame))


def test_panel_is_centred_under_the_icon(screens):
    assert MacPlatform().panel_position(app((1000, 923, 38, 33)), 320, 431) == (859, 39)


def test_panel_stays_on_the_icons_screen(screens):
    assert MacPlatform().panel_position(app((1440, 923, 38, 33)), 320, 431)[0] == 1470 - 320 - 8
    assert MacPlatform().panel_position(app((-995, 767, 38, 33)), 320, 431)[0] == -1000 + 8


def test_panel_opens_top_right_when_the_icon_is_unknown(screens):
    assert MacPlatform().panel_position(app(None), 320, 431) == (1470 - 320 - 12, 956 - 920 + 6)
