"""
platform_windows.py: Windows implementation of platform_base.Platform.

* hosts file: C:\\Windows\\System32\\drivers\\etc\\hosts
  (backup: hosts.snip.bak next to it)
* The app runs as administrator: the built .exe asks via UAC at launch
  (PyInstaller uac_admin). From source, main.py relaunches itself elevated
  with ShellExecuteW "runas". Writes are then direct: temp file + os.replace.
  A read-only attribute on the hosts file is cleared for the write and put
  back afterwards.
* After every change: `ipconfig /flushdns`, run hidden (CREATE_NO_WINDOW).
* Start with Windows: a Task Scheduler task "Snip" that runs at logon
  with highest privileges, so there's no UAC prompt at every boot.
* Settings: %APPDATA%\\Snip   Logs: %LOCALAPPDATA%\\Snip\\logs
* Fonts: the bundled fonts are loaded for this process only (AddFontResourceExW, FR_PRIVATE).
* Dark title bar (DwmSetWindowAttribute) and per-monitor DPI awareness.
* DNS filter (optional): a scheduled task "Snip DNS" runs the filter
  as SYSTEM at boot (restarted if it stops) on 127.0.0.1/::1:53, and each
  physical adapter's DNS is set to it with Set-DnsClientServerAddress. The
  original settings are saved and restored when it's switched off.
* Chrome bridge: SnipHost.exe (a small console exe without the
  admin manifest, so Chrome can start it) registered under
  HKCU\\Software\\<browser>\\NativeMessagingHosts.
* Updates: the downloaded installer runs silently over the current install.
  It never touches %APPDATA%\\Snip or %LOCALAPPDATA%\\Snip, and opens Snip again.

Upgrading from MyAdBlocker: its "MyAdBlocker" start-up task is replaced by
"Snip", and a still-running old copy is found by its mutex.

Every Windows API call goes through `self.windll` and every command through
`self.run`, so the tests can replace both and run on any OS.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

import legacy
import updater
from platform_base import DnsFilterError, HostsVerifyError, Platform, PrivilegeCancelled

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
TASK_NAME = "Snip"
DNS_TASK_NAME = "Snip DNS"
HOST_EXE = "SnipHost.exe"
BROWSER_KEYS = [r"Software\Google\Chrome", r"Software\Microsoft\Edge",
                r"Software\BraveSoftware\Brave-Browser", r"Software\Chromium"]
TCPIP_IF = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
TCPIP6_IF = r"SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces"
MUTEX_NAME = "Local\\Snip.SingleInstance"
APP_USER_MODEL_ID = "Snip.App"

# Win32 constants
CREATE_NO_WINDOW = 0x08000000
FILE_ATTRIBUTE_READONLY = 0x1
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
FR_PRIVATE = 0x10
ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000
ERROR_SHARING_VIOLATION = 32
ASFW_ANY = -1
SW_RESTORE = 9
SW_SHOWNORMAL = 1
SE_ERR_ACCESSDENIED = 5  # ShellExecute: the UAC prompt was refused
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19  # Windows 10 before build 18985
DWMWA_WINDOW_CORNER_PREFERENCE = 33     # Windows 11
DWMWCP_ROUND = 2
SPI_GETWORKAREA = 0x0030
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
    "3. Come back to Snip and try again."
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
    <Description>Starts Snip in the system tray when you sign in.</Description>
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


def dns_task_xml(command: list[str]) -> str:
    """The DNS filter service: SYSTEM, at boot, restarted every minute if it
    stops, never killed for running too long."""
    exe, args = command[0], subprocess.list2cmdline(command[1:])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Snip DNS filter: blocks ad domains and counts blocked lookups (this PC only).</Description>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger><Enabled>true</Enabled></BootTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-18</UserId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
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
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>{escape(args)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def ps_quote(s: str) -> str:
    """A PowerShell single-quoted string literal."""
    return "'" + s.replace("'", "''") + "'"


def split_servers(value: str) -> list[str]:
    """Registry NameServer / DhcpNameServer: comma- or space-separated."""
    return [x for x in value.replace(",", " ").split() if x]


class WindowsPlatform(Platform):
    name = "Windows"
    device_name = "this PC"
    tray_place = "system tray"
    autostart_title = "Start with Windows"
    autostart_description = ("Open Snip in the system tray when you sign in "
                             "(a Task Scheduler task, so there's no UAC prompt).")
    update_hint = "Download fresh lists every 7 days and apply them automatically."
    cancelled_message = "The administrator prompt was cancelled. Nothing was changed."
    fallback_font = "Segoe UI"
    fallback_display_font = "Segoe UI Semibold"
    mono_font = "Consolas"

    def __init__(self, app_dir: Path | str | None = HERE, windll=None, run=None,
                 registry=None, sleep=None) -> None:
        super().__init__(app_dir)
        self._windll = windll
        self.run = run or subprocess.run
        self._registry = registry
        self.sleep = sleep or __import__("time").sleep
        self._mutex = None

    @property
    def registry(self):
        """winreg (only exists on Windows); tests pass a fake."""
        if self._registry is None:
            import winreg
            self._registry = winreg
        return self._registry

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

    def default_log_dir(self) -> Path:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        d = local / "Snip" / "logs"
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
        if os.environ.get("SNIP_HOSTS") or os.environ.get(legacy.OLD_HOSTS_ENV) or self.is_admin():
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
        fd, xml_path = tempfile.mkstemp(prefix="snip-task-", suffix=".xml")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(task_xml(self.launch_command(), user).encode("utf-16"))
            r = self._schtasks("/Create", "/TN", TASK_NAME, "/XML", xml_path, "/F")
            if r.returncode != 0:
                raise RuntimeError(f"Task Scheduler refused the task: {(r.stderr or r.stdout).strip()}")
        finally:
            os.unlink(xml_path)

    def migrate_legacy_autostart(self) -> bool:
        """MyAdBlocker's "MyAdBlocker" task -> Snip's "Snip" task. Only if the
        old one exists, i.e. start with Windows was on."""
        try:
            if self._schtasks("/Query", "/TN", legacy.OLD_WIN_TASK).returncode != 0:
                return False
        except OSError:
            return False
        self._schtasks("/Delete", "/TN", legacy.OLD_WIN_TASK, "/F")
        self.set_autostart(True)
        log.info('Replaced the "%s" start-up task with "%s"', legacy.OLD_WIN_TASK, TASK_NAME)
        return True

    # ---- DNS filter --------------------------------------------------------
    supports_dns_filter = True

    def _powershell(self, script: str) -> subprocess.CompletedProcess:
        return self.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                         "-Command", script], capture_output=True, text=True,
                        creationflags=CREATE_NO_WINDOW, timeout=60)

    def adapters(self) -> list[dict]:
        """Physical network adapters (Wi-Fi, Ethernet), connected or not."""
        r = self._powershell("Get-NetAdapter -Physical | Select-Object ifIndex, Name, InterfaceGuid "
                             "| ConvertTo-Json -Compress")
        if r.returncode != 0 or not r.stdout.strip():
            return []
        data = json.loads(r.stdout)
        return data if isinstance(data, list) else [data]

    def _reg_value(self, path: str, name: str) -> str:
        reg = self.registry
        try:
            with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, path) as k:
                value, _ = reg.QueryValueEx(k, name)
                return value if isinstance(value, str) else " ".join(value)
        except OSError:
            return ""

    def dns_filter_installed(self) -> bool:
        try:
            return self._schtasks("/Query", "/TN", DNS_TASK_NAME).returncode == 0
        except OSError:
            return False

    def service_command(self) -> list[str]:
        """The service runs as SYSTEM, so it's told the user's folders explicitly."""
        if getattr(sys, "frozen", False):
            base = [sys.executable, "--dns-service"]
        else:
            base = [self._python_for_gui(), str(HERE / "main.py"), "--dns-service"]
        return base + ["--data-dir", str(self.data_dir()), "--log-dir", str(self.log_dir())]

    def _save_original_dns(self, adapters: list[dict]) -> list[dict]:
        path = self.dns_original_path()
        saved = json.loads(path.read_text()) if path.exists() else {"adapters": []}
        known = {a["guid"] for a in saved["adapters"]}
        for a in adapters:
            guid = a["InterfaceGuid"]
            if guid in known:
                continue  # an earlier save holds the real originals
            v4 = self._reg_value(rf"{TCPIP_IF}\{guid}", "NameServer")
            v6 = self._reg_value(rf"{TCPIP6_IF}\{guid}", "NameServer")
            ours = {"127.0.0.1", "::1"}
            saved["adapters"].append({"index": a["ifIndex"], "name": a["Name"], "guid": guid,
                                      "v4": [x for x in split_servers(v4) if x not in ours],
                                      "v6": [x for x in split_servers(v6) if x not in ours]})
        path.write_text(json.dumps(saved, indent=2))
        return saved["adapters"]

    def _wait_for_filter(self, seconds: float = 15) -> bool:
        import dns_filter
        for _ in range(int(seconds / 0.5)):
            if dns_filter.health_check(timeout=0.5):
                return True
            self.sleep(0.5)
        return False

    def enable_dns_filter(self, hosts_text: str | None = None) -> None:
        adapters = self.adapters()
        if not adapters:
            raise DnsFilterError("No network adapter was found to apply the DNS filter to.")
        self._save_original_dns(adapters)
        # 1) the service
        fd, xml_path = tempfile.mkstemp(prefix="snip-dns-", suffix=".xml")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(dns_task_xml(self.service_command()).encode("utf-16"))
            r = self._schtasks("/Create", "/TN", DNS_TASK_NAME, "/XML", xml_path, "/F")
            if r.returncode != 0:
                raise DnsFilterError(f"Task Scheduler refused the DNS filter task: "
                                     f"{(r.stderr or r.stdout).strip()}")
        finally:
            os.unlink(xml_path)
        self._schtasks("/Run", "/TN", DNS_TASK_NAME)
        # 2) only once it answers, point the adapters at it
        if not self._wait_for_filter():
            self._schtasks("/End", "/TN", DNS_TASK_NAME)
            self._schtasks("/Delete", "/TN", DNS_TASK_NAME, "/F")
            raise DnsFilterError("The DNS filter didn't start (is another program using port 53?), "
                                 "so your DNS settings were left unchanged.")
        idx = ",".join(str(int(a["ifIndex"])) for a in adapters)
        r = self._powershell(f"foreach ($i in @({idx})) {{ Set-DnsClientServerAddress -InterfaceIndex $i "
                             "-ServerAddresses ('127.0.0.1','::1') }")
        if r.returncode != 0:
            self.disable_dns_filter()
            raise DnsFilterError(f"Windows refused the DNS change: {(r.stderr or r.stdout).strip()}")
        if hosts_text is not None:
            self.write_hosts(hosts_text)
        self.flush_dns()

    def disable_dns_filter(self, hosts_text: str | None = None) -> None:
        path = self.dns_original_path()
        saved = json.loads(path.read_text())["adapters"] if path.exists() else [
            {"index": a["ifIndex"], "v4": [], "v6": []} for a in self.adapters()]
        lines = []
        for a in saved:  # DNS first, so names resolve again right away
            servers = a.get("v4", []) + a.get("v6", [])
            if servers:
                lst = ",".join(ps_quote(x) for x in servers)
                lines.append(f"Set-DnsClientServerAddress -InterfaceIndex {int(a['index'])} "
                             f"-ServerAddresses @({lst})")
            else:
                lines.append(f"Set-DnsClientServerAddress -InterfaceIndex {int(a['index'])} "
                             "-ResetServerAddresses")
        if lines:
            r = self._powershell("; ".join(f"try {{ {ln} -ErrorAction Stop }} catch {{ }}" for ln in lines))
            if r.returncode != 0:
                log.warning("Restoring DNS reported: %s", (r.stderr or r.stdout).strip())
        self._schtasks("/End", "/TN", DNS_TASK_NAME)
        self._schtasks("/Delete", "/TN", DNS_TASK_NAME, "/F")
        path.unlink(missing_ok=True)
        if hosts_text is not None:
            self.write_hosts(hosts_text)
        self.flush_dns()

    def upstream_dns(self) -> list[str]:
        """Static DNS servers the user had before, otherwise what DHCP offers
        each adapter (re-read every 30 s, so it follows network changes)."""
        path = self.dns_original_path()
        saved = json.loads(path.read_text())["adapters"] if path.exists() else []
        static = [x for a in saved for x in a.get("v4", []) + a.get("v6", [])]
        if static:
            return static
        dhcp: list[str] = []
        for a in saved:
            for x in split_servers(self._reg_value(rf"{TCPIP_IF}\{a['guid']}", "DhcpNameServer")):
                if x not in dhcp:
                    dhcp.append(x)
        return dhcp

    # ---- Chrome bridge -----------------------------------------------------
    def native_host_path(self) -> str:
        if getattr(sys, "frozen", False):
            return str(Path(sys.executable).with_name(HOST_EXE))
        bat = self.data_dir() / "native-host.bat"
        # python.exe (not pythonw): Chrome talks to the host over stdin/stdout.
        bat.write_text(f'@echo off\r\n"{sys.executable}" "{HERE / "main.py"}" --native-host %*\r\n', newline="")
        return str(bat)

    def native_host_manifest_dirs(self) -> list[Path]:
        return [self.data_dir() / "native-host"]

    def register_native_host(self) -> list[Path]:
        written = super().register_native_host()
        import native_host
        reg = self.registry
        for key in BROWSER_KEYS:
            with reg.CreateKey(reg.HKEY_CURRENT_USER, rf"{key}\NativeMessagingHosts\{native_host.HOST_NAME}") as k:
                reg.SetValueEx(k, "", 0, reg.REG_SZ, str(written[0]))
        return written

    def unregister_native_host(self) -> None:
        super().unregister_native_host()
        import native_host
        reg = self.registry
        for key in BROWSER_KEYS:
            try:
                reg.DeleteKey(reg.HKEY_CURRENT_USER, rf"{key}\NativeMessagingHosts\{native_host.HOST_NAME}")
            except OSError:
                pass

    # ---- updates -------------------------------------------------------------
    update_kind = "windows"
    # /NORESTART: without it, /VERYSILENT may restart Windows without asking.
    INSTALLER_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/NORESTART"]

    def extension_dir(self) -> Path:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return local / "Snip" / "extension"

    def install_dir(self) -> Path | None:
        """Where the installer put this copy (None from source or portable)."""
        folder = Path(sys.executable).parent
        return folder if getattr(sys, "frozen", False) and (folder / "unins000.exe").exists() else None

    def update_blocker(self) -> str | None:
        if not getattr(sys, "frozen", False):
            return "This copy of Snip runs from its source code, so update it with git."
        if self.install_dir() is None:
            return "The portable version can't update itself. Download the new one from the release page."
        return None

    def install_update(self, download: Path, version: str) -> None:
        # /DIR: the installer doesn't remember a folder the user chose.
        params = subprocess.list2cmdline([*self.INSTALLER_ARGS, f"/DIR={self.install_dir()}"])
        rc = self.windll.shell32.ShellExecuteW(None, "runas", str(download), params, None, SW_SHOWNORMAL)
        if rc == SE_ERR_ACCESSDENIED:
            raise PrivilegeCancelled("The administrator prompt was refused.")
        if rc <= 32:
            raise updater.UpdateError(f"Windows couldn't start the installer (error {rc}). Nothing was changed.")

    # ---- single instance ---------------------------------------------------
    def acquire_instance_lock(self) -> bool:
        k32 = self.windll.kernel32
        self._mutex = k32.CreateMutexW(None, False, MUTEX_NAME)
        if k32.GetLastError() == ERROR_ALREADY_EXISTS:
            # Let the running copy take the foreground when we ask it to show.
            self.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
            return False
        return True

    def legacy_instance_running(self) -> bool:
        """An old MyAdBlocker copy holds its own mutex while it runs."""
        try:
            k32 = self.windll.kernel32
            handle = k32.OpenMutexW(SYNCHRONIZE, False, legacy.OLD_WIN_MUTEX)
        except Exception:  # noqa: BLE001
            return False
        if handle:
            k32.CloseHandle(handle)
            return True
        return False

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

    # ---- quick panel ---------------------------------------------------------
    def style_panel(self, win):
        super().style_panel(win)
        try:  # Windows 11 rounds the window itself; Windows 10 keeps square corners
            win.update_idletasks()
            value = ctypes.c_int(DWMWCP_ROUND)
            self.windll.dwmapi.DwmSetWindowAttribute(self._hwnd(win), DWMWA_WINDOW_CORNER_PREFERENCE,
                                                     ctypes.byref(value), ctypes.sizeof(value))
        except Exception:  # noqa: BLE001 (cosmetic)
            log.debug("Could not round the quick panel", exc_info=True)
        return None

    def panel_position(self, app, width: int, height: int) -> tuple[int, int]:
        """Bottom right, just above the taskbar."""
        right, bottom = app.winfo_screenwidth(), app.winfo_screenheight() - 48
        try:
            area = (ctypes.c_long * 4)()  # RECT: left, top, right, bottom without the taskbar
            if self.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(area), 0):
                right, bottom = area[2], area[3]
        except Exception:  # noqa: BLE001
            log.debug("Could not read the work area", exc_info=True)
        return right - width - 12, bottom - height - 12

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
                        "Snip must run as administrator to change the hosts file. "
                        "Close it and open it again, then choose Yes in the Windows prompt.")
            return "Windows blocked the change", DEFENDER_HELP.format(hosts=hosts)
        return None

    def open_path(self, path: Path) -> None:
        os.startfile(str(path))  # type: ignore[attr-defined]
