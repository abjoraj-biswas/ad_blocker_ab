"""
menubar.py: the macOS menu bar icon.

Tk already runs the Cocoa (NSApplication) event loop, so we use pystray's
run_detached(): it only creates the NSStatusItem and lets Tk's loop deliver
its events. Must be started on the main thread after the Tk window exists.
The menu itself lives in desktop-shared/status_icon.py.
"""
from __future__ import annotations

from status_icon import StatusIcon


class MenuBar(StatusIcon):
    def start(self) -> None:
        self.icon.run_detached(setup=lambda icon: None)
        self.icon.visible = True

    def button_frame(self) -> tuple[float, float, float, float] | None:
        """(x, y, width, height) of the icon on screen, in Cocoa coordinates."""
        try:
            f = self.icon._status_item.button().window().frame()
            return f.origin.x, f.origin.y, f.size.width, f.size.height
        except Exception:  # noqa: BLE001 (the panel then opens at the top right)
            return None
