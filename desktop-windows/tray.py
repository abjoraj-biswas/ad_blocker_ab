"""
tray.py: the Windows system tray icon.

pystray's Windows backend runs its own message loop, so the icon runs in a
background thread. Left-clicking the icon triggers the menu's default item,
"Open quick panel". The menu itself lives in desktop-shared/status_icon.py.
Callbacks arrive on the tray thread; the app only queues work for Tk.
"""
from __future__ import annotations

import threading

from status_icon import StatusIcon


class Tray(StatusIcon):
    DEFAULT = "panel"

    def start(self) -> None:
        def setup(icon):
            icon.visible = True

        threading.Thread(target=self.icon.run, kwargs={"setup": setup},
                         name="tray", daemon=True).start()

    def stop(self) -> None:
        super().stop()
        try:
            self.icon.stop()
        except Exception:  # noqa: BLE001
            pass
