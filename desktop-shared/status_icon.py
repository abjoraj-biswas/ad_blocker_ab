"""
status_icon.py: the menu bar (macOS) / system tray (Windows) icon, built on
pystray. The menu is identical on both platforms:

    Protection: ON / OFF   (status, greyed out)
    Enable protection
    Disable protection
    Open quick panel       (left-click on the icon on Windows)
    Open Snip
    Quit Snip

The icon is in colour while protection is on and grey while it's off. The
platform subclasses (desktop-mac/menubar.py, desktop-windows/tray.py) only
decide how the icon's event loop runs. Callbacks may arrive on another
thread, so the app passes thread-safe callbacks.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps

log = logging.getLogger(__name__)


def grey(img: Image.Image) -> Image.Image:
    """Greyed-out version of the icon, shown while protection is off."""
    alpha = img.getchannel("A")
    g = ImageOps.grayscale(img.convert("RGB")).convert("RGBA")
    g.putalpha(alpha.point(lambda a: int(a * 0.75)))
    return g


class StatusIcon:
    DEFAULT = "open"  # what the default menu item does: "open" or "panel"

    def __init__(self, *, image_path: Path, is_enabled: Callable[[], bool],
                 on_enable: Callable[[], None], on_disable: Callable[[], None],
                 on_open: Callable[[], None], on_panel: Callable[[], None],
                 on_quit: Callable[[], None]) -> None:
        import pystray  # imported lazily so a missing backend can't break the app

        self._pystray = pystray
        self._is_enabled = is_enabled
        self._img_on = Image.open(image_path).convert("RGBA")
        self._img_off = grey(self._img_on)

        Item = pystray.MenuItem
        menu = pystray.Menu(
            Item(lambda _: "Protection: ON" if self._is_enabled() else "Protection: OFF",
                 None, enabled=False),
            pystray.Menu.SEPARATOR,
            Item("Enable protection", lambda: on_enable(), enabled=lambda _: not self._is_enabled()),
            Item("Disable protection", lambda: on_disable(), enabled=lambda _: self._is_enabled()),
            pystray.Menu.SEPARATOR,
            Item("Open quick panel", lambda: on_panel(), default=self.DEFAULT == "panel"),
            Item("Open Snip", lambda: on_open(), default=self.DEFAULT == "open"),
            Item("Quit Snip", lambda: on_quit()),
        )
        self.icon = pystray.Icon("Snip", self.current_image(), "Snip", menu)

    def current_image(self) -> Image.Image:
        return self._img_on if self._is_enabled() else self._img_off

    def start(self) -> None:  # overridden per platform
        raise NotImplementedError

    def refresh(self) -> None:
        """Update the icon colour and menu after the protection state changed."""
        try:
            self.icon.icon = self.current_image()
            self.icon.update_menu()
        except Exception:  # noqa: BLE001 (cosmetic, never fatal)
            log.debug("status icon refresh failed", exc_info=True)

    def stop(self) -> None:
        try:
            self.icon.visible = False
        except Exception:  # noqa: BLE001
            log.debug("status icon stop failed", exc_info=True)
