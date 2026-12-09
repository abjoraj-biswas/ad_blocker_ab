"""
menubar.py: the menu bar icon (macOS) / system tray icon (Windows).

Built on pystray. On macOS, Tk already runs the Cocoa (NSApplication)
event loop, so we use pystray's run_detached(), which only creates the
status item and lets Tk's loop deliver its events. On Windows the icon
runs its own loop in a background thread.

Menu: status line, Enable, Disable, Open MyAdBlocker, Quit.
Callbacks are plain functions. The app marshals them onto the Tk thread.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from PIL import Image, ImageOps

import platform_ops

log = logging.getLogger(__name__)


def _grey(img: Image.Image) -> Image.Image:
    """Greyed-out version of the icon, shown while protection is off."""
    alpha = img.getchannel("A")
    grey = ImageOps.grayscale(img.convert("RGB")).convert("RGBA")
    grey.putalpha(alpha.point(lambda a: int(a * 0.75)))
    return grey


class MenuBar:
    def __init__(self, *, is_enabled: Callable[[], bool], on_enable: Callable[[], None],
                 on_disable: Callable[[], None], on_open: Callable[[], None],
                 on_quit: Callable[[], None]) -> None:
        import pystray  # imported lazily so a missing backend can't break the app

        self._pystray = pystray
        self._is_enabled = is_enabled
        self._img_on = Image.open(platform_ops.resource_path("assets/menubar.png")).convert("RGBA")
        self._img_off = _grey(self._img_on)

        Item = pystray.MenuItem
        menu = pystray.Menu(
            Item(lambda _: "Protection: ON" if self._is_enabled() else "Protection: OFF",
                 None, enabled=False),
            pystray.Menu.SEPARATOR,
            Item("Enable protection", lambda: on_enable(), enabled=lambda _: not self._is_enabled()),
            Item("Disable protection", lambda: on_disable(), enabled=lambda _: self._is_enabled()),
            pystray.Menu.SEPARATOR,
            Item("Open MyAdBlocker", lambda: on_open(), default=True),
            Item("Quit", lambda: on_quit()),
        )
        self.icon = pystray.Icon("MyAdBlocker", self._current_image(), "MyAdBlocker", menu)

    def _current_image(self) -> Image.Image:
        return self._img_on if self._is_enabled() else self._img_off

    def start(self) -> None:
        if platform_ops.IS_MAC:
            # Must be called on the main thread after Tk is created.
            self.icon.run_detached(setup=lambda icon: None)
            self.icon.visible = True
        else:
            def setup(icon):
                icon.visible = True
            threading.Thread(target=self.icon.run, kwargs={"setup": setup}, daemon=True).start()

    def refresh(self) -> None:
        """Update the icon colour and menu after the protection state changed."""
        try:
            self.icon.icon = self._current_image()
            self.icon.update_menu()
        except Exception:  # noqa: BLE001 (cosmetic, never fatal)
            log.debug("menu bar refresh failed", exc_info=True)

    def stop(self) -> None:
        try:
            self.icon.visible = False
            if not platform_ops.IS_MAC:
                self.icon.stop()
        except Exception:  # noqa: BLE001
            log.debug("menu bar stop failed", exc_info=True)
