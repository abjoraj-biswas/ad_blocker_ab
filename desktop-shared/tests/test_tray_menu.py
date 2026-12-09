"""The menu bar / tray menu: every old item is still there, plus the quick panel."""
import sys
import types

import pytest
from PIL import Image

import status_icon


class FakeItem:
    def __init__(self, text, action, enabled=True, default=False):
        self.text, self.action, self.enabled, self.default = text, action, enabled, default


class FakeMenu:
    SEPARATOR = object()

    def __init__(self, *items):
        self.items = [i for i in items if i is not self.SEPARATOR]


@pytest.fixture
def make(monkeypatch, tmp_path):
    fake = types.SimpleNamespace(MenuItem=FakeItem, Menu=FakeMenu,
                                 Icon=lambda name, image, title, menu: types.SimpleNamespace(menu=menu))
    monkeypatch.setitem(sys.modules, "pystray", fake)
    path = tmp_path / "icon.png"
    Image.new("RGBA", (8, 8), "#EE4B2B").save(path)

    def build(default):
        calls = []
        cls = type("Icon", (status_icon.StatusIcon,), {"DEFAULT": default})
        names = ("on_enable", "on_disable", "on_open", "on_panel", "on_quit")
        icon = cls(image_path=path, is_enabled=lambda: True,
                   **{n: (lambda n=n: calls.append(n)) for n in names})
        return icon.icon.menu.items, calls
    return build


def test_items_and_actions(make):
    items, calls = make("open")
    assert [i.text for i in items[1:]] == ["Enable protection", "Disable protection", "Open quick panel",
                                           "Open Snip", "Quit Snip"]
    for i in items[1:]:
        i.action()
    assert calls == ["on_enable", "on_disable", "on_panel", "on_open", "on_quit"]


@pytest.mark.parametrize("default, text", [("open", "Open Snip"), ("panel", "Open quick panel")])
def test_default_item(make, default, text):
    items, _ = make(default)
    assert [i.text for i in items if i.default] == [text]
