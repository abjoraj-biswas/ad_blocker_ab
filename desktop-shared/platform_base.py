"""
platform_base.py: the single interface between the shared app code and the OS.

The UI, controller, settings and blocklist code never import macOS or Windows
code. They call `platform_base.current()` and use the methods below. Each app
installs its own implementation at startup:

    desktop-mac/platform_mac.py          MacPlatform
    desktop-windows/platform_windows.py  WindowsPlatform

`Platform` itself is a complete, generic implementation (direct writes, no
elevation, no tray). The tests use it, and the OS classes only override what
differs.

Safety rules for the hosts file, enforced here for every platform:
  * the original file is backed up once, before our first change
  * new content goes to a temp file in the same folder, is fsync'ed, then
    atomically renamed over the hosts file (os.replace), so the file is never
    half-written
  * after writing, the file is read back. If it doesn't match (antivirus
    reverted it), we raise HostsVerifyError instead of claiming success.

Set MYADBLOCKER_HOSTS=/some/file to point any platform at a copy of the hosts
file (tests, dry runs).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP_NAME = "MyAdBlocker"
SHARED_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Errors the UI knows how to explain
# ---------------------------------------------------------------------------

class PrivilegeCancelled(Exception):
    """The user cancelled the password / UAC prompt."""


class HostsWriteError(Exception):
    """Writing the hosts file failed. The original is left untouched."""


class HostsVerifyError(HostsWriteError):
    """The write 'succeeded' but the file doesn't contain what we wrote.

    Usually security software (Windows Defender, an antivirus or a cleaner)
    blocked or reverted the change.
    """


# ---------------------------------------------------------------------------
# The interface (with generic implementations)
# ---------------------------------------------------------------------------

class Platform:
    # ---- wording and fonts used by the shared UI ----------------------------
    name = "Generic"
    device_name = "this computer"          # "this Mac" / "this PC"
    tray_place = "tray"                    # "menu bar" / "system tray"
    autostart_title = "Start at login"
    autostart_description = "Open MyAdBlocker when you log in."
    # Shown under "Update blocklists automatically".
    update_hint = "Download fresh lists every 7 days."
    cancelled_message = "The admin prompt was cancelled. Nothing was changed."
    fallback_font = "Helvetica"
    mono_font = "Courier"

    def __init__(self, app_dir: Path | str | None = None) -> None:
        # Folder of the platform-specific app (desktop-mac / desktop-windows),
        # searched for resources before desktop-shared when running from source.
        self.app_dir = Path(app_dir) if app_dir else None

    # ---- paths -------------------------------------------------------------
    def default_hosts_path(self) -> Path:
        return Path("/etc/hosts")

    def hosts_path(self) -> Path:
        override = os.environ.get("MYADBLOCKER_HOSTS")
        return Path(override) if override else self.default_hosts_path()

    def backup_path(self) -> Path:
        """Backup of the ORIGINAL hosts file, made before our first change."""
        hp = self.hosts_path()
        return hp.with_name(hp.name + ".myadblocker.bak")

    def config_base(self) -> Path:
        """Parent folder of the app's settings folder."""
        return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))

    def data_dir(self) -> Path:
        d = self.config_base() / APP_NAME
        d.mkdir(parents=True, exist_ok=True)
        return d

    def log_dir(self) -> Path:
        d = self.data_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def log_file(self) -> Path:
        return self.log_dir() / "myadblocker.log"

    def resource_path(self, rel: str) -> Path:
        """Find a bundled resource such as "assets/mark.png".

        Frozen (PyInstaller): everything is in one folder (sys._MEIPASS).
        From source: look in the app folder first, then desktop-shared.
        """
        if getattr(sys, "frozen", False):
            return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / rel
        candidates = ([self.app_dir / rel] if self.app_dir else []) + [SHARED_DIR / rel]
        for c in candidates:
            if c.exists():
                return c
        return candidates[-1]

    # ---- hosts file --------------------------------------------------------
    # Text is decoded with "surrogateescape" so any odd bytes in the user's
    # hosts file survive a read/modify/write round trip unchanged.

    def read_hosts(self) -> str:
        p = self.hosts_path()
        if not p.exists():
            return ""
        return p.read_bytes().decode("utf-8", errors="surrogateescape")

    @staticmethod
    def encode(content: str) -> bytes:
        return content.encode("utf-8", errors="surrogateescape")

    def can_write_directly(self, path: Path) -> bool:
        parent_ok = os.access(path.parent, os.W_OK)
        file_ok = (not path.exists()) or os.access(path, os.W_OK)
        return parent_ok and file_ok

    def write_hosts(self, content: str) -> None:
        """Safely replace the hosts file with `content`, then flush DNS."""
        path = self.hosts_path()
        data = self.encode(content)
        if self.can_write_directly(path):
            self.direct_write(path, data)
            self.flush_dns()
        else:
            self.privileged_write(path, data)  # backs up + flushes DNS itself
        self.verify_written(content)

    def verify_written(self, content: str) -> None:
        if self.read_hosts() != content:
            raise HostsVerifyError(
                "The hosts file was changed back right after writing it. "
                "Security software is probably blocking changes to it.")

    def privileged_write(self, path: Path, data: bytes) -> None:
        raise PermissionError(f"No permission to write {path}.")

    @staticmethod
    def fsynced_temp(data: bytes, directory: str | None = None) -> str:
        """Write `data` to a new temp file, fsync it, return its path."""
        fd, tmp = tempfile.mkstemp(prefix="myadblocker-", suffix=".hosts", dir=directory)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            os.unlink(tmp)
            raise
        return tmp

    def ensure_backup(self, path: Path) -> None:
        backup = self.backup_path()
        if path.exists() and not backup.exists():
            shutil.copy2(path, backup)

    def direct_write(self, path: Path, data: bytes) -> None:
        """Backup + temp file in the same folder + atomic os.replace."""
        self.ensure_backup(path)
        tmp = self.fsynced_temp(data, directory=str(path.parent))
        try:
            if path.exists():
                shutil.copymode(path, tmp)  # keep the original permissions
            else:
                os.chmod(tmp, 0o644)
            self.replace_with_retry(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @staticmethod
    def replace_with_retry(src: str, dst: Path, attempts: int = 6, delay: float = 0.5) -> None:
        """os.replace, retried briefly: antivirus/indexers sometimes hold the
        hosts file open for a moment."""
        for attempt in range(attempts):
            try:
                os.replace(src, dst)
                return
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                time.sleep(delay)

    def has_backup(self) -> bool:
        return self.backup_path().exists()

    def restore_backup(self) -> None:
        """Put the original hosts file (from before MyAdBlocker) back."""
        bk = self.backup_path()
        if not bk.exists():
            raise FileNotFoundError(f"No backup found at {bk}")
        self.write_hosts(bk.read_bytes().decode("utf-8", errors="surrogateescape"))

    def flush_dns(self) -> None:
        """Clear the OS DNS cache so changes apply immediately."""

    # ---- start at login ----------------------------------------------------
    def launch_command(self) -> list[str]:
        """Command that starts the app hidden in the tray / menu bar."""
        if getattr(sys, "frozen", False):
            return [sys.executable, "--background"]
        main = (self.app_dir or SHARED_DIR) / "main.py"
        return [sys.executable, str(main), "--background"]

    def autostart_enabled(self) -> bool:
        return False

    def set_autostart(self, enabled: bool) -> None:
        raise NotImplementedError("Start at login isn't supported on this platform.")

    # ---- single instance ---------------------------------------------------
    _lock_handle = None

    def acquire_instance_lock(self) -> bool:
        """Return False if another copy of the app already holds the lock."""
        path = self.data_dir() / "app.lock"
        self._lock_handle = open(path, "a+")
        try:
            if sys.platform.startswith("win"):
                import msvcrt
                msvcrt.locking(self._lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self._lock_handle.close()
            self._lock_handle = None
            return False

    # ---- process / window hooks (called by the shared UI) -------------------
    def prepare_process(self) -> None:
        """Called once before any window exists (DPI awareness etc.)."""

    def register_font(self, path: str) -> bool:
        """Make a .ttf visible to this process only. True on success."""
        return False

    def setup_window(self, app) -> None:
        """Called once after the main window is built."""

    def set_window_icon(self, app) -> None:
        from PIL import Image, ImageTk
        app._icon_photo = ImageTk.PhotoImage(
            Image.open(self.resource_path("assets/icon.png")).resize((256, 256)))
        app.iconphoto(True, app._icon_photo)

    def bring_to_front(self, app) -> None:
        """Raise and focus the (already deiconified) main window."""
        app.lift()
        app.focus_force()

    def on_appearance_changed(self, app, dark: bool) -> None:
        """Called when the window switches between light and dark."""

    def create_tray(self, **callbacks):
        """Return a started tray/menu bar icon object, or None if unsupported.

        callbacks: is_enabled, on_enable, on_disable, on_open, on_quit
        """
        return None

    def friendly_error(self, exc: BaseException) -> tuple[str, str] | None:
        """Platform-specific (title, message) for an error, or None."""
        return None

    def open_path(self, path: Path) -> None:
        """Open a folder in the file manager."""
        subprocess.run(["xdg-open", str(path)])


# ---------------------------------------------------------------------------
# The active platform
# ---------------------------------------------------------------------------

_current: Platform | None = None


def install(platform: Platform) -> Platform:
    """Set the platform the shared code should use. Call once at startup."""
    global _current
    _current = platform
    return platform


def current() -> Platform:
    if _current is None:
        raise RuntimeError("No platform installed: call platform_base.install(...) first")
    return _current
