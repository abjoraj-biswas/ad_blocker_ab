"""
platform_windows.py: Windows implementation of platform_base.Platform.

* hosts file: C:\\Windows\\System32\\drivers\\etc\\hosts
  (backup: hosts.myadblocker.bak next to it)
* The app runs as administrator: the built .exe asks via UAC at launch
  (PyInstaller uac_admin). From source, main.py relaunches itself elevated
  with ShellExecuteW "runas". Writes are then direct: temp file + os.replace.
  A read-only attribute on the hosts file is cleared for the write and put
  back afterwards.
* After every change: `ipconfig /flushdns`, run hidden (CREATE_NO_WINDOW).
* Start with Windows: a Task Scheduler task "MyAdBlocker" that runs at logon
  with highest privileges, so there's no UAC prompt at every boot.
* Settings: %APPDATA%\\MyAdBlocker   Logs: %LOCALAPPDATA%\\MyAdBlocker\\logs
* Fonts: DM Sans loaded for this process only (AddFontResourceExW, FR_PRIVATE).
* Dark title bar (DwmSetWindowAttribute) and per-monitor DPI awareness.

Every Windows API call goes through `self.windll` and every command through
`self.run`, so the tests can replace both and run on any OS.
"""
from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from platform_base import HostsVerifyError, Platform

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
TASK_NAME = "MyAdBlocker"
MUTEX_NAME = "Local\\MyAdBlocker.SingleInstance"
APP_USER_MODEL_ID = "MyAdBlocker.App"

# Win32 constants
CREATE_NO_WINDOW = 0x08000000
FILE_ATTRIBUTE_READONLY = 0x1
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
FR_PRIVATE = 0x10
ERROR_ALREADY_EXISTS = 183
ERROR_SHARING_VIOLATION = 32
ASFW_ANY = -1
SW_RESTORE = 9
SW_SHOWNORMAL = 1
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19  # Windows 10 before build 18985
PROCESS_PER_MONITOR_DPI_AWARE = 2

DEFENDER_HELP = (
    "Windows Defender or another antivirus program is probably blocking changes to the "
    "hosts file.\n\n"
    "To allow it:\n"
    "1. Open Windows Security → Virus & threat protection → Protection history.\n"
    "2. Open the blocked item about the hosts file (often named "
    "\"SettingsModifier:Win32/HostsFileHijack\") and choose Actions → Allow on device.\n"
    "   Or: Virus & threat protection settings → Exclusions → Add an exclusion → File, "
    "and pick {hosts}\n"
    "3. Come back to MyAdBlocker and try again."
)


def task_xml(command: list[str], user: str) -> str:
    """Task Scheduler definition: run `command` at `user`'s logon, elevated.

    Compared with plain `schtasks /SC ONLOGON` flags, the XML also turns off
    the 3-day execution limit (which would kill the app) and the "only on
    AC power" condition (which would skip it on laptops).
    """
    exe, args = command[0], subprocess.list2cmdline(command[1:])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts MyAdBlocker in the system tray when you sign in.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
      <Delay>PT5S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>{escape(args)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


class WindowsPlatform(Platform):
    name = "Windows"
    device_name = "this PC"
    tray_place = "system tray"
    autostart_title = "Start with Windows"
    autostart_description = ("Open MyAdBlocker in the system tray when you sign in "
                             "(a Task Scheduler task, so there's no UAC prompt).")
    update_hint = "Download fresh lists every 7 days and apply them automatically."
    cancelled_message = "The administrator prompt was cancelled. Nothing was changed."
    fallback_font = "Segoe UI"
    mono_font = "Consolas"

    def __init__(self, app_dir: Path | str | None = HERE, windll=None, run=None) -> None:
        super().__init__(app_dir)
        self._windll = windll
        self.run = run or subprocess.run
        self._mutex = None

    @property
    def windll(self):
        if self._windll is None:
            self._windll = ctypes.windll  # only exists on Windows
        return self._windll

    # ---- paths -------------------------------------------------------------
    def default_hosts_path(self) -> Path:
        root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
        return Path(root) / "System32" / "drivers" / "etc" / "hosts"

    def config_base(self) -> Path:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")

    def log_dir(self) -> Path:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        d = local / "MyAdBlocker" / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- elevation ---------------------------------------------------------
    def is_admin(self) -> bool:
        try:
            return bool(self.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            return False

    def _python_for_gui(self) -> str:
        """pythonw.exe (no console window) next to python.exe, if present."""
        exe = Path(sys.executable)
        w = exe.with_name("pythonw.exe")
        return str(w) if w.exists() else str(exe)

    def relaunch_elevated(self, argv: list[str]) -> bool:
        """Restart this program as administrator via the UAC prompt.
        Returns False if the user said No (or elevation failed)."""
        if getattr(sys, "frozen", False):
            exe, params = sys.executable, subprocess.list2cmdline(argv[1:])
        else:
            exe = self._python_for_gui()
            params = subprocess.list2cmdline([os.path.abspath(argv[0])] + list(argv[1:]))
        rc = self.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, SW_SHOWNORMAL)
        return rc > 32  # ShellExecute returns >32 on success

    def ensure_admin(self, argv: list[str]) -> str:
        """'ok' if we may continue, 'relaunched' if an elevated copy was
        started (this one should exit), 'declined' if UAC was refused."""
        if os.environ.get("MYADBLOCKER_HOSTS") or self.is_admin():
            return "ok"
        return "relaunched" if self.relaunch_elevated(argv) else "declined"

    # ---- hosts file --------------------------------------------------------
    def can_write_directly(self, path: Path) -> bool:
        # We run elevated. A read-only attribute makes os.access say "no",
        # but direct_write handles it, so always write directly.
        return True

    def _get_attrs(self, path: Path) -> int | None:
        attrs = self.windll.kernel32.GetFileAttributesW(str(path))
        return None if attrs == INVALID_FILE_ATTRIBUTES else attrs

    def _set_attrs(self, path: Path, attrs: int) -> None:
        if not self.windll.kernel32.SetFileAttributesW(str(path), attrs):
            raise PermissionError(f"Could not change the attributes of {path}")

    def direct_write(self, path: Path, data: bytes) -> None:
        """Clear a read-only attribute, write atomically, then restore it."""
        attrs = self._get_attrs(path) if path.exists() else None
        readonly = attrs is not None and bool(attrs & FILE_ATTRIBUTE_READONLY)
        if readonly:
            log.info("Hosts file is read-only; clearing the attribute for the write")
            self._set_attrs(path, attrs & ~FILE_ATTRIBUTE_READONLY)
        try:
            super().direct_write(path, data)
        finally:
            if readonly:
                # Re-applied to the new file, or to the untouched original if
                # the write failed, so the attribute is never lost.
                try:
                    self._set_attrs(path, attrs)
                except PermissionError:
                    log.warning("Could not restore the read-only attribute on %s", path)

    def flush_dns(self) -> None:
        try:
            self.run(["ipconfig", "/flushdns"], capture_output=True,
                     creationflags=CREATE_NO_WINDOW, timeout=30)
        except (OSError, subprocess.SubprocessError):
            log.warning("ipconfig /flushdns failed", exc_info=True)

    # ---- start with Windows (Task Scheduler) -------------------------------
    def launch_command(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--background"]
        return [self._python_for_gui(), str(HERE / "main.py"), "--background"]

    def _schtasks(self, *args: str) -> subprocess.CompletedProcess:
        return self.run(["schtasks", *args], capture_output=True, text=True,
                        creationflags=CREATE_NO_WINDOW)

    def autostart_enabled(self) -> bool:
        try:
            return self._schtasks("/Query", "/TN", TASK_NAME).returncode == 0
        except OSError:
            return False

    def set_autostart(self, enabled: bool) -> None:
        if not enabled:
            self._schtasks("/Delete", "/TN", TASK_NAME, "/F")  # fine if it didn't exist
            return
        user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
        fd, xml_path = tempfile.mkstemp(prefix="myadblocker-task-", suffix=".xml")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(task_xml(self.launch_command(), user).encode("utf-16"))
            r = self._schtasks("/Create", "/TN", TASK_NAME, "/XML", xml_path, "/F")
            if r.returncode != 0:
                raise RuntimeError(f"Task Scheduler refused the task: {(r.stderr or r.stdout).strip()}")
        finally:
            os.unlink(xml_path)

    # ---- single instance ---------------------------------------------------
    def acquire_instance_lock(self) -> bool:
        k32 = self.windll.kernel32
        self._mutex = k32.CreateMutexW(None, False, MUTEX_NAME)
        if k32.GetLastError() == ERROR_ALREADY_EXISTS:
            # Let the running copy take the foreground when we ask it to show.
            self.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
            return False
        return True

    def _hwnd(self, app) -> int:
        # Tk's toplevel frame is a child of the real window that has the title bar.
        return self.windll.user32.GetParent(app.winfo_id()) or app.winfo_id()

    def bring_to_front(self, app) -> None:
        super().bring_to_front(app)
        try:
            u32 = self.windll.user32
            hwnd = self._hwnd(app)
            u32.ShowWindow(hwnd, SW_RESTORE)
            u32.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001 (cosmetic)
            log.debug("SetForegroundWindow failed", exc_info=True)

    # ---- process / window --------------------------------------------------
    def prepare_process(self) -> None:
        """Sharp text on high-DPI screens + our own taskbar icon grouping."""
        try:
            self.windll.shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)
        except Exception:  # noqa: BLE001 (older Windows: system-DPI aware is the best we get)
            try:
                self.windll.user32.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                log.debug("DPI awareness unavailable", exc_info=True)
        try:
            self.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:  # noqa: BLE001
            pass

    def register_font(self, path: str) -> bool:
        return self.windll.gdi32.AddFontResourceExW(path, FR_PRIVATE, 0) > 0

    def set_window_icon(self, app) -> None:
        ico = self.resource_path("icon.ico")
        if ico.exists():
            app.iconbitmap(default=str(ico))  # taskbar + title bar, all sizes
        super().set_window_icon(app)

    def setup_window(self, app) -> None:
        try:
            import customtkinter as ctk
            dark = ctk.get_appearance_mode() == "Dark"
        except Exception:  # noqa: BLE001
            dark = False
        app.update_idletasks()  # make sure the native window exists
        self.on_appearance_changed(app, dark)

    def on_appearance_changed(self, app, dark: bool) -> None:
        """Dark (or light) title bar to match the app's appearance."""
        try:
            hwnd = self._hwnd(app)
            value = ctypes.c_int(1 if dark else 0)
            dwm = self.windll.dwmapi
            for attr in (DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD):
                if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                    break
        except Exception:  # noqa: BLE001 (cosmetic)
            log.debug("Could not set the title bar colour", exc_info=True)

    def create_tray(self, **callbacks):
        from tray import Tray
        tray = Tray(image_path=self.resource_path("assets/tray.png"), **callbacks)
        tray.start()
        return tray

    # ---- errors ------------------------------------------------------------
    def friendly_error(self, exc: BaseException):
        hosts = str(self.hosts_path())
        if isinstance(exc, OSError) and getattr(exc, "winerror", None) == ERROR_SHARING_VIOLATION:
            return ("Hosts file is in use",
                    "Another program (often an antivirus scan) has the hosts file open. "
                    "Wait a few seconds and try again.")
        if isinstance(exc, (PermissionError, HostsVerifyError)):
            if not self.is_admin():
                return ("Administrator rights needed",
                        "MyAdBlocker must run as administrator to change the hosts file. "
                        "Close it and open it again, then choose Yes in the Windows prompt.")
            return "Windows blocked the change", DEFENDER_HELP.format(hosts=hosts)
        return None

    def open_path(self, path: Path) -> None:
        os.startfile(str(path))  # type: ignore[attr-defined]
