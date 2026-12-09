"""
MyAdBlocker for macOS: system-wide ad blocking through /etc/hosts.

  python main.py                 open the window (and the menu bar icon)
  python main.py --background    start hidden in the menu bar (used at login)
  python main.py --status | --enable | --disable | --update | --restore

Set MYADBLOCKER_HOSTS=/some/file to work on a copy instead of the real
hosts file (no password needed if that file is writable).

All app logic lives in ../desktop-shared. This file only sets up the
import path and the macOS platform.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not getattr(sys, "frozen", False):
    # Running from source: make ../desktop-shared importable. (In the built
    # .app, PyInstaller has already bundled it.)
    sys.path.insert(0, str(HERE.parent / "desktop-shared"))

import app_main  # noqa: E402
from platform_mac import MacPlatform  # noqa: E402

if __name__ == "__main__":
    sys.exit(app_main.run(MacPlatform()))
