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

Set SNIP_HOSTS=/some/file to point any platform at a copy of the hosts file
(tests, dry runs). The old MYADBLOCKER_HOSTS is still accepted.

Upgrading from MyAdBlocker (the name before v1.1.0): the legacy_* methods
below find what the old app left behind; migration.py uses them.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import legacy

APP_NAME = "Snip"
APP_VERSION = "1.5.0"
TAGLINE = "Snip: cut out ads and trackers."
WEBSITE_URL = "https://abjoraj-biswas.github.io/snip/"  # set by design/build-website-meta.js from design/website.json
SHARED_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Errors the UI knows how to explain
# ---------------------------------------------------------------------------

class PrivilegeCancelled(Exception):
    """The user cancelled the password / UAC prompt."""


class HostsWriteError(Exception):
    """Writing the hosts file failed. The original is left untouched."""


class DnsFilterError(Exception):
    """The DNS filter couldn't be switched on or off. Nothing was changed."""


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
    autostart_description = "Open Snip when you log in."
    # Shown under "Update blocklists automatically".
    update_hint = "Download fresh lists every 7 days."
    cancelled_message = "The admin prompt was cancelled. Nothing was changed."
    fallback_font = "Helvetica"            # if the bundled fonts can't be used (fonts.py)
    fallback_display_font = "Helvetica"
    mono_font = "Courier"

    def __init__(self, app_dir: Path | str | None = None) -> None:
        # Folder of the platform-specific app (desktop-mac / desktop-windows),
        # searched for resources before desktop-shared when running from source.
        self.app_dir = Path(app_dir) if app_dir else None

    # ---- paths -------------------------------------------------------------
    def default_hosts_path(self) -> Path:
        return Path("/etc/hosts")

    def hosts_path(self) -> Path:
        override = os.environ.get("SNIP_HOSTS") or os.environ.get(legacy.OLD_HOSTS_ENV)
        return Path(override) if override else self.default_hosts_path()

    def backup_path(self) -> Path:
        """Backup of the ORIGINAL hosts file, made before our first change."""
        hp = self.hosts_path()
        return hp.with_name(hp.name + ".snip.bak")

    def legacy_backup_path(self) -> Path:
        """The backup MyAdBlocker made (hosts + legacy.OLD_BACKUP_SUFFIX). If it exists and
        ours doesn't, it IS the original: it's copied to the new name (and
        kept) at the next write, and used for Restore until then."""
        hp = self.hosts_path()
        return hp.with_name(hp.name + legacy.OLD_BACKUP_SUFFIX)

    def existing_backup(self) -> Path | None:
        for bk in (self.backup_path(), self.legacy_backup_path()):
            if bk.exists():
                return bk
        return None

    def config_base(self) -> Path:
        """Parent folder of the app's settings folder."""
        return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))

    def data_dir(self) -> Path:
        # SNIP_DATA_DIR: set for the DNS filter service, which runs as
        # root/SYSTEM but must use the signed-in user's folder.
        override = os.environ.get("SNIP_DATA_DIR")
        d = Path(override) if override else self.config_base() / APP_NAME
        d.mkdir(parents=True, exist_ok=True)
        return d

    def log_dir(self) -> Path:
        override = os.environ.get("SNIP_LOG_DIR")
        d = Path(override) if override else self.default_log_dir()
        d.mkdir(parents=True, exist_ok=True)
        return d

    def default_log_dir(self) -> Path:
        return self.data_dir() / "logs"

    def log_file(self) -> Path:
        return self.log_dir() / "snip.log"

    # ---- upgrading from MyAdBlocker ------------------------------------------
    def legacy_data_dir(self) -> Path:
        """MyAdBlocker's settings/statistics folder (never created here)."""
        return self.config_base() / legacy.OLD_NAME

    def legacy_instance_running(self) -> bool:
        """True if an old MyAdBlocker copy is running (it holds its lock)."""
        path = self.legacy_data_dir() / "app.lock"
        if not path.exists():
            return False
        try:
            with open(path, "a+") as f:
                if sys.platform.startswith("win"):
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            return False
        except OSError:
            return True

    def migrate_legacy_autostart(self) -> bool:
        """Replace MyAdBlocker's start-at-login entry with Snip's. Returns
        True if the old one existed (so start at login is on)."""
        return False

    def legacy_app_paths(self) -> list[Path]:
        """Old MyAdBlocker app copies the user may want to delete."""
        return []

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
        fd, tmp = tempfile.mkstemp(prefix="snip-", suffix=".hosts", dir=directory)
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
        if backup.exists():
            return
        old = self.legacy_backup_path()
        if old.exists():
            shutil.copy2(old, backup)  # MyAdBlocker's backup is the original; keep it too
        elif path.exists():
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
        return self.existing_backup() is not None

    def restore_backup(self) -> None:
        """Put the original hosts file (from before Snip, or before
        MyAdBlocker) back."""
        bk = self.existing_backup()
        if bk is None:
            raise FileNotFoundError(f"No backup found at {self.backup_path()}")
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

    # ---- DNS filter (Settings → Blocking method) -----------------------------
    # The filter itself is shared (dns_filter.py / dns_service.py); the
    # platform installs it as a system service and points the system DNS at
    # 127.0.0.1. See desktop-mac/platform_mac.py and platform_windows.py.
    supports_dns_filter = False
    dns_prompt_note = ""  # e.g. "macOS will ask for your password."

    def dns_original_path(self) -> Path:
        """The DNS settings from before the filter was switched on."""
        return self.data_dir() / "dns_original.json"

    def service_command(self) -> list[str]:
        """Command that runs the DNS filter service."""
        if getattr(sys, "frozen", False):
            return [sys.executable, "--dns-service"]
        return [sys.executable, str((self.app_dir or SHARED_DIR) / "main.py"), "--dns-service"]

    def dns_filter_installed(self) -> bool:
        return False

    def enable_dns_filter(self, hosts_text: str | None = None) -> None:
        """Install + start the service, wait until it answers, then point the
        system DNS at it. `hosts_text`, if given, is written to the hosts file
        in the same step (to take our section out). On any failure, nothing
        is left changed and DnsFilterError is raised."""
        raise DnsFilterError("The DNS filter isn't available on this platform.")

    def disable_dns_filter(self, hosts_text: str | None = None) -> None:
        """Restore the original DNS settings, then stop and remove the service."""
        raise DnsFilterError("The DNS filter isn't available on this platform.")

    def upstream_dns(self) -> list[str]:
        """The real DNS servers to forward to (never 127.0.0.1)."""
        servers = []
        try:
            for line in Path("/etc/resolv.conf").read_text().splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0] == "nameserver":
                    servers.append(parts[1])
        except OSError:
            pass
        return servers

    # ---- Chrome bridge (native messaging host) -------------------------------
    def native_host_path(self) -> str:
        """The program Chrome starts to deliver statistics."""
        if getattr(sys, "frozen", False):
            return sys.executable
        return str(self.native_host_wrapper())

    def native_host_wrapper(self) -> Path:
        """From source, Chrome needs one executable file: a tiny wrapper script."""
        main = (self.app_dir or SHARED_DIR) / "main.py"
        path = self.data_dir() / "native-host.sh"
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{main}" --native-host "$@"\n')
        path.chmod(0o755)
        return path

    def native_host_manifest_dirs(self) -> list[Path]:
        return []

    def register_native_host(self) -> list[Path]:
        """Tell Chrome (and Edge, Brave, Chromium) where the bridge is.
        Per-user, no admin needed. Returns the manifest files written."""
        import json
        import native_host
        written = []
        data = json.dumps(native_host.manifest(self.native_host_path()), indent=2)
        for d in self.native_host_manifest_dirs():
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{native_host.HOST_NAME}.json"
            if not f.exists() or f.read_text() != data:
                f.write_text(data)
            written.append(f)
        return written

    def unregister_native_host(self) -> None:
        import native_host
        for d in self.native_host_manifest_dirs():
            (d / f"{native_host.HOST_NAME}.json").unlink(missing_ok=True)

    # ---- updates (updater.py, extension_files.py) ----------------------------
    update_kind = ""  # which file of a release this system needs: see updater.ASSETS

    def extension_dir(self) -> Path:
        """The Chrome extension's permanent folder."""
        return self.data_dir() / "extension"

    def update_blocker(self) -> str | None:
        """Why this copy of the app can't update itself (a sentence), or None."""
        return "Snip can't update itself on this system."

    def install_update(self, download: Path, version: str) -> None:
        """Check the (already verified) download and start the program that
        installs it as soon as this app has quit. Raises if nothing was started."""
        raise NotImplementedError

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

    def watch_scrolling(self) -> None:
        """Start collecting exact trackpad distances, where Tk rounds them."""

    def scrolled_pixels(self) -> float | None:
        """The exact distance since the last call; None: use Tk's own number."""
        return None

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

        callbacks: is_enabled, on_enable, on_disable, on_open, on_panel, on_quit
        """
        return None

    smooth_canvas = False  # True where Tk draws its own shapes smoothly (see widgets.py)

    def breathing_halo(self, widget, size: int, ring: int, color: str, loop_ms: int):
        """The power button's outer halo, animated by the system: an object
        with place() and remove(), or None to animate it with a timer."""
        return None

    def app_hidden(self) -> bool:
        """True if the whole app is hidden in a way Tk doesn't report."""
        return False

    # ---- quick panel ---------------------------------------------------------
    def style_panel(self, win):
        """Remove the title bar (before the first show). Returns the colour to
        draw behind the card's rounded corners where focus_panel() cuts the
        window to that shape, or None for a plain rectangular window."""
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        return None

    def panel_position(self, app, width: int, height: int) -> tuple[int, int]:
        return app.winfo_screenwidth() - width - 12, 36

    def focus_panel(self, win) -> None:
        """Called each time the panel has been shown."""
        win.focus_force()

    def panel_has_focus(self, win) -> bool:
        try:
            f = win.focus_displayof()
        except KeyError:  # a native dialog has it
            return True
        return f is not None and f.winfo_toplevel() is win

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
