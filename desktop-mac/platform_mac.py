"""
platform_mac.py: macOS implementation of platform_base.Platform.

* hosts file:  /etc/hosts  (backup: /etc/hosts.myadblocker.bak)
* The app runs as the normal user. Each hosts change asks for the admin
  password with the standard macOS dialog (osascript "with administrator
  privileges") and runs ONE small shell script as root that backs up,
  swaps in the new file atomically, and flushes the DNS cache.
* Start at login: a LaunchAgent plist in ~/Library/LaunchAgents.
* Settings: ~/Library/Application Support/MyAdBlocker
* Logs:     ~/Library/Logs/MyAdBlocker
"""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import plistlib
import shlex
import subprocess
from pathlib import Path

from platform_base import HostsWriteError, Platform, PrivilegeCancelled

log = logging.getLogger(__name__)

BUNDLE_ID = "com.myadblocker.app"
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Building blocks for the privileged write (module-level so tests can run them)
# ---------------------------------------------------------------------------

def build_root_script(tmp: str, hosts: str, backup: str, flush: bool = True,
                      owner: str = "root:wheel") -> str:
    """The shell script run as root (via osascript) to install a new hosts file.

    `set -e` stops at the first error. Up to the final `mv` nothing touches
    the real hosts file, and `mv` within one folder is an atomic rename.
    (`owner` is only overridden by the tests, which run it unprivileged.)
    """
    q = shlex.quote
    staged = hosts + ".myadblocker.new"
    steps = [
        "set -e",
        f"rm -f {q(staged)}",
        # back up the original only the first time
        f"if [ -e {q(hosts)} ] && [ ! -e {q(backup)} ]; then cp -p {q(hosts)} {q(backup)}; fi",
        f"cp {q(tmp)} {q(staged)}",
        f"chown {q(owner)} {q(staged)}",
        f"chmod 644 {q(staged)}",
        f"mv -f {q(staged)} {q(hosts)}",
    ]
    if flush:
        steps += ["dscacheutil -flushcache || true", "killall -HUP mDNSResponder || true"]
    return "; ".join(steps)


def applescript_string(s: str) -> str:
    """Quote a Python string as an AppleScript string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_osascript_command(shell_script: str) -> list[str]:
    script = (
        f"do shell script {applescript_string(shell_script)} "
        f"with prompt {applescript_string('MyAdBlocker wants to update the hosts file to block ads.')} "
        "with administrator privileges"
    )
    return ["osascript", "-e", script]


def run_as_admin(shell_script: str) -> None:
    """Run `shell_script` as root after the macOS password prompt."""
    proc = subprocess.run(build_osascript_command(shell_script), capture_output=True, text=True)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        if "-128" in err or "User canceled" in err or "cancelled" in err.lower():
            raise PrivilegeCancelled("The password prompt was cancelled.")
        raise HostsWriteError(err or f"osascript exited with code {proc.returncode}")


def build_launch_agent(program_args: list[str]) -> dict:
    return {
        "Label": BUNDLE_ID,
        "ProgramArguments": program_args,
        "RunAtLoad": True,
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",  # only in a GUI login session
    }


# ---------------------------------------------------------------------------
# The platform
# ---------------------------------------------------------------------------

class MacPlatform(Platform):
    name = "macOS"
    device_name = "this Mac"
    tray_place = "menu bar"
    autostart_title = "Start at login"
    autostart_description = "Open MyAdBlocker in the menu bar when you log in (adds a LaunchAgent)."
    update_hint = "Download fresh lists every 7 days. Applying them asks for your password."
    cancelled_message = "The password prompt was cancelled. Nothing was changed."
    fallback_font = "Helvetica Neue"
    mono_font = "Menlo"

    def __init__(self, app_dir: Path | str | None = HERE) -> None:
        super().__init__(app_dir)

    # ---- paths -------------------------------------------------------------
    def config_base(self) -> Path:
        return Path.home() / "Library" / "Application Support"

    def log_dir(self) -> Path:
        d = Path.home() / "Library" / "Logs" / "MyAdBlocker"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- hosts file --------------------------------------------------------
    def privileged_write(self, path: Path, data: bytes) -> None:
        """Temp file as the user, then one root script behind the password prompt."""
        tmp = self.fsynced_temp(data)
        try:
            os.chmod(tmp, 0o644)
            run_as_admin(build_root_script(tmp, str(path), str(self.backup_path())))
        finally:
            os.unlink(tmp)

    def flush_dns(self) -> None:
        # Best effort without root (the root script does the full flush).
        try:
            subprocess.run(["dscacheutil", "-flushcache"], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass

    # ---- start at login (LaunchAgent) --------------------------------------
    @staticmethod
    def launch_agent_path() -> Path:
        return Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"

    def autostart_enabled(self) -> bool:
        return self.launch_agent_path().exists()

    def set_autostart(self, enabled: bool) -> None:
        path = self.launch_agent_path()
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "wb") as f:
                plistlib.dump(build_launch_agent(self.launch_command()), f)
            # Not bootstrapped now on purpose: RunAtLoad would start a second
            # copy immediately. launchd picks it up at the next login.
        else:
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{BUNDLE_ID}"],
                           capture_output=True)
            path.unlink(missing_ok=True)

    # ---- fonts / window / tray ---------------------------------------------
    def register_font(self, path: str) -> bool:
        """Register a .ttf for this process only with CoreText (no extra deps)."""
        cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
        ct = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreText"))
        cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
        cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
        ct.CTFontManagerRegisterFontsForURL.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
        raw = path.encode("utf-8")
        url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
        if not url:
            return False
        try:
            # 1 = kCTFontManagerScopeProcess: only this app sees the font.
            # Returns False if it's already registered, which is fine too.
            ct.CTFontManagerRegisterFontsForURL(url, 1, None)
            return True
        finally:
            cf.CFRelease(url)

    def setup_window(self, app) -> None:
        # Clicking the Dock icon re-opens the window; Cmd+Q really quits.
        app.createcommand("tk::mac::ReopenApplication", app.show_window)
        app.createcommand("tk::mac::Quit", app.quit_app)

    def create_tray(self, **callbacks):
        from menubar import MenuBar
        bar = MenuBar(image_path=self.resource_path("assets/menubar.png"), **callbacks)
        bar.start()
        return bar

    def friendly_error(self, exc: BaseException):
        if isinstance(exc, PermissionError):
            return ("Permission denied",
                    "MyAdBlocker couldn't write /etc/hosts. Security or \"Mac cleaner\" software "
                    "may be protecting it. Allow the change there and try again.")
        return None

    def open_path(self, path: Path) -> None:
        subprocess.run(["open", str(path)])
