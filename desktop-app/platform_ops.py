"""
platform_ops.py: everything that touches the operating system.

macOS (primary target)
  * hosts file:  /etc/hosts  (backup: /etc/hosts.myadblocker.bak)
  * The app runs as the normal user. Each hosts change asks for the admin
    password with the standard macOS dialog (osascript "with administrator
    privileges") and runs ONE small shell script as root that backs up,
    swaps in the new file atomically, and flushes the DNS cache.
  * Start at login: a LaunchAgent plist in ~/Library/LaunchAgents.
  * Settings: ~/Library/Application Support/MyAdBlocker, logs: ~/Library/Logs/MyAdBlocker

Windows (kept working for a future build)
  * hosts file: C:\\Windows\\System32\\drivers\\etc\\hosts
  * The whole app runs elevated (UAC), so it writes directly.
  * Start at login: a Task Scheduler task with highest privileges.

Set the environment variable MYADBLOCKER_HOSTS to point the app at a
different file (used by tests and for safe dry runs). If that file is
writable by the current user, no password is needed.
"""
from __future__ import annotations

import ctypes
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP_NAME = "MyAdBlocker"
BUNDLE_ID = "com.myadblocker.app"
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform.startswith("win")

# Hide console windows for subprocesses on Windows.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class PrivilegeCancelled(Exception):
    """The user closed or cancelled the admin password dialog."""


class HostsWriteError(Exception):
    """Writing the hosts file failed (the original is left untouched)."""


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def hosts_path() -> Path:
    override = os.environ.get("MYADBLOCKER_HOSTS")
    if override:
        return Path(override)
    if IS_WIN:
        root = os.environ.get("SystemRoot", r"C:\Windows")
        return Path(root) / "System32" / "drivers" / "etc" / "hosts"
    return Path("/etc/hosts")


def backup_path() -> Path:
    """Backup of the ORIGINAL hosts file, made before our first change."""
    hp = hosts_path()
    return hp.with_name(hp.name + ".myadblocker.bak")


def data_dir() -> Path:
    if IS_WIN:
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_dir() -> Path:
    if IS_MAC:
        d = Path.home() / "Library" / "Logs" / APP_NAME
    else:
        d = data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resource_path(rel: str) -> Path:
    """Path to a bundled resource (works from source and in PyInstaller builds)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel


# ---------------------------------------------------------------------------
# Reading / writing the hosts file
# ---------------------------------------------------------------------------
# Text is decoded with "surrogateescape" so that any odd bytes in the user's
# hosts file survive a read/modify/write round-trip unchanged.

def read_hosts() -> str:
    p = hosts_path()
    if not p.exists():
        return ""
    return p.read_bytes().decode("utf-8", errors="surrogateescape")


def _encode(content: str) -> bytes:
    return content.encode("utf-8", errors="surrogateescape")


def _can_write_directly(path: Path) -> bool:
    """True if the current user can replace `path` without elevation."""
    parent_ok = os.access(path.parent, os.W_OK)
    file_ok = (not path.exists()) or os.access(path, os.W_OK)
    return parent_ok and file_ok


def write_hosts(content: str) -> None:
    """Safely replace the hosts file with `content`.

    1. Back up the original once (hosts.myadblocker.bak).
    2. Write the new text to a temp file and fsync it.
    3. Atomically rename it over the hosts file.
    4. Flush the DNS cache.
    If any step before the rename fails, the hosts file is not touched.
    """
    path = hosts_path()
    if _can_write_directly(path):
        _direct_write(path, _encode(content))
        flush_dns()
    elif IS_MAC:
        _mac_privileged_write(path, _encode(content))  # includes DNS flush
    else:
        raise PermissionError(f"No permission to write {path}. Run the app as administrator.")


def _fsynced_temp(data: bytes, directory: str | None = None) -> str:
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


def _direct_write(path: Path, data: bytes) -> None:
    """Backup + temp file in the same folder + os.replace (atomic)."""
    backup = backup_path()
    if path.exists() and not backup.exists():
        shutil.copy2(path, backup)

    tmp = _fsynced_temp(data, directory=str(path.parent))
    try:
        if path.exists():
            shutil.copymode(path, tmp)  # keep the original permissions
        else:
            os.chmod(tmp, 0o644)
        # Antivirus/indexers sometimes hold the hosts file for a moment.
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.5)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ---- macOS: privileged write through the standard password dialog --------

def build_mac_root_script(tmp: str, hosts: str, backup: str, flush: bool = True,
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


def run_as_admin_mac(shell_script: str) -> None:
    """Run `shell_script` as root after the macOS password prompt."""
    proc = subprocess.run(build_osascript_command(shell_script), capture_output=True, text=True)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        if "-128" in err or "User canceled" in err or "cancelled" in err.lower():
            raise PrivilegeCancelled("The password prompt was cancelled.")
        raise HostsWriteError(err or f"osascript exited with code {proc.returncode}")


def _mac_privileged_write(path: Path, data: bytes) -> None:
    tmp = _fsynced_temp(data)
    try:
        os.chmod(tmp, 0o644)
        run_as_admin_mac(build_mac_root_script(tmp, str(path), str(backup_path())))
    finally:
        os.unlink(tmp)


# ---- restore ---------------------------------------------------------------

def has_backup() -> bool:
    return backup_path().exists()


def restore_backup() -> None:
    """Put the original hosts file (from before MyAdBlocker) back."""
    bk = backup_path()
    if not bk.exists():
        raise FileNotFoundError(f"No backup found at {bk}")
    write_hosts(bk.read_bytes().decode("utf-8", errors="surrogateescape"))


# ---------------------------------------------------------------------------
# DNS cache
# ---------------------------------------------------------------------------

def flush_dns() -> None:
    """Best-effort DNS cache flush (on macOS the root script already does it)."""
    try:
        if IS_WIN:
            subprocess.run(["ipconfig", "/flushdns"], capture_output=True, creationflags=_NO_WINDOW,
                           timeout=30)
        elif IS_MAC:
            subprocess.run(["dscacheutil", "-flushcache"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


# ---------------------------------------------------------------------------
# Start at login
# ---------------------------------------------------------------------------

def launch_command() -> list[str]:
    """Command that starts the app hidden in the menu bar / tray."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--background"]
    return [sys.executable, str(Path(__file__).resolve().parent / "main.py"), "--background"]


def launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"


def build_launch_agent(program_args: list[str]) -> dict:
    return {
        "Label": BUNDLE_ID,
        "ProgramArguments": program_args,
        "RunAtLoad": True,
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",  # only in a GUI login session
    }


def autostart_enabled() -> bool:
    if IS_MAC:
        return launch_agent_path().exists()
    if IS_WIN:
        r = subprocess.run(["schtasks", "/Query", "/TN", APP_NAME], capture_output=True,
                           creationflags=_NO_WINDOW)
        return r.returncode == 0
    return False


def set_autostart(enabled: bool) -> None:
    if IS_MAC:
        path = launch_agent_path()
        if enabled:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "wb") as f:
                plistlib.dump(build_launch_agent(launch_command()), f)
            # Not bootstrapped now on purpose: RunAtLoad would start a second
            # copy immediately. launchd picks it up at the next login.
        else:
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{BUNDLE_ID}"],
                           capture_output=True)
            path.unlink(missing_ok=True)
    elif IS_WIN:
        if enabled:
            tr = subprocess.list2cmdline(launch_command())
            # /RL HIGHEST = run elevated without a UAC prompt at every login.
            subprocess.run(["schtasks", "/Create", "/TN", APP_NAME, "/TR", tr, "/SC", "ONLOGON",
                            "/RL", "HIGHEST", "/F"], check=True, capture_output=True,
                           creationflags=_NO_WINDOW)
        else:
            subprocess.run(["schtasks", "/Delete", "/TN", APP_NAME, "/F"], capture_output=True,
                           creationflags=_NO_WINDOW)


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

def is_admin() -> bool:
    if IS_WIN:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0


def relaunch_as_admin_windows() -> bool:
    """Windows only: restart this program elevated via UAC ("runas")."""
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, subprocess.list2cmdline(sys.argv[1:])
    else:
        exe, params = sys.executable, subprocess.list2cmdline([os.path.abspath(sys.argv[0])] + sys.argv[1:])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    return rc > 32  # >32 means success


def open_path(path: Path) -> None:
    """Open a folder/file in Finder / Explorer."""
    if IS_MAC:
        subprocess.run(["open", str(path)])
    elif IS_WIN:
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.run(["xdg-open", str(path)])
