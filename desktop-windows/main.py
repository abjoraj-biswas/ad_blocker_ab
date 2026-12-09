"""
Snip for Windows: cut out ads and trackers system-wide, through the hosts file.

  Snip.exe                 open the window (and the system tray icon)
  Snip.exe --background    start hidden in the tray (used at sign-in)
  Snip.exe --status | --enable | --disable | --update | --restore
  Snip.exe --uninstall     undo all changes (used by the uninstaller)
  Snip.exe --restore-dns   emergency: switch back from the DNS filter
  Snip.exe --dns-service   the local DNS filter (run by the
                                  "Snip DNS" task as SYSTEM)
  SnipHost.exe             the Chrome statistics bridge (started by Chrome)

From source:  python main.py   (relaunches itself as administrator via UAC)

All app logic lives in ..\\desktop-shared. This file only sets up the import
path, makes sure we're elevated, and installs the Windows platform.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not getattr(sys, "frozen", False):
    # Running from source: make ..\desktop-shared importable. (In the built
    # app, PyInstaller has already bundled it.)
    sys.path.insert(0, str(HERE.parent / "desktop-shared"))

import app_main  # noqa: E402
from platform_windows import WindowsPlatform  # noqa: E402


def main() -> int:
    p = WindowsPlatform()
    # Started by Chrome (statistics bridge) or by the SYSTEM task (DNS filter):
    # no window, no UAC prompt. Neither needs to relaunch itself.
    if app_main.runs_without_window(sys.argv):
        return app_main.run(p)
    # The built .exe is marked "requires administrator" (UAC prompt at launch).
    # From source, relaunch elevated if needed.
    state = p.ensure_admin(sys.argv)
    if state == "relaunched":
        return 0
    if state == "declined":
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, "Snip needs administrator rights to change the hosts file.\n\n"
                  "Open it again and choose Yes in the Windows prompt.",
            "Snip", 0x30)  # MB_ICONWARNING
        return 1
    return app_main.run(p)


if __name__ == "__main__":
    sys.exit(main())
