"""
platform_mac.py: macOS implementation of platform_base.Platform.

* hosts file:  /etc/hosts  (backup: /etc/hosts.snip.bak)
* The app runs as the normal user. Each hosts change asks for the admin
  password with the standard macOS dialog (osascript "with administrator
  privileges") and runs ONE small shell script as root that backs up,
  swaps in the new file atomically, and flushes the DNS cache.
* Start at login: a LaunchAgent plist in ~/Library/LaunchAgents.
* Settings: ~/Library/Application Support/Snip
* Logs:     ~/Library/Logs/Snip
* DNS filter (optional): a LaunchDaemon that runs the filter on 127.0.0.1:53
  (root only to open the port, then your user), and every network service's
  DNS set to 127.0.0.1 / ::1 with networksetup. One password prompt to turn
  it on, one to turn it off; the original DNS settings are saved and restored.
* Chrome bridge: a native messaging host manifest in each Chromium browser's
  NativeMessagingHosts folder (no password needed).
* Upgrading from MyAdBlocker: its LaunchAgent is replaced by Snip's, its hosts
  backup is copied to the new name inside the same root script, and the old
  MyAdBlocker.app is pointed out once so it can go to the Bin.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import logging
import os
import plistlib
import shlex
import subprocess
import tempfile
from pathlib import Path

import legacy
from platform_base import DnsFilterError, HostsWriteError, Platform, PrivilegeCancelled

log = logging.getLogger(__name__)

BUNDLE_ID = "com.snip.desktop"  # also the LaunchAgent label
DNS_LABEL = "com.snip.dnsfilter"
DNS_PLIST = Path("/Library/LaunchDaemons") / f"{DNS_LABEL}.plist"
DNS_STDERR = "/Library/Logs/Snip-dnsfilter.log"
DNS_NOT_STARTED = "SNIP_DNS_NOT_STARTED"
# Chromium-based browsers that read NativeMessagingHosts (under ~/Library/Application Support).
BROWSER_DIRS = ["Google/Chrome", "Google/Chrome Beta", "Google/Chrome Canary", "Chromium",
                "BraveSoftware/Brave-Browser", "Microsoft Edge"]
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Building blocks for the privileged write (module-level so tests can run them)
# ---------------------------------------------------------------------------

def build_root_script(tmp: str, hosts: str, backup: str, flush: bool = True,
                      owner: str = "root:wheel", legacy_backup: str | None = None) -> str:
    """The shell script run as root (via osascript) to install a new hosts file.

    `set -e` stops at the first error. Up to the final `mv` nothing touches
    the real hosts file, and `mv` within one folder is an atomic rename.
    (`owner` is only overridden by the tests, which run it unprivileged.)

    `legacy_backup` is MyAdBlocker's backup (hosts.myadblocker.bak). If it
    exists and ours doesn't, it is the true original: it's copied to the new
    name (and kept), instead of backing up the current file.
    """
    q = shlex.quote
    staged = hosts + ".snip.new"
    steps = ["set -e", f"rm -f {q(staged)}"]
    if legacy_backup:
        steps.append(f"if [ ! -e {q(backup)} ] && [ -e {q(legacy_backup)} ]; "
                     f"then cp -p {q(legacy_backup)} {q(backup)}; fi")
    steps += [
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
        f"with prompt {applescript_string('Snip wants to update the hosts file to block ads.')} "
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


# ---- DNS filter helpers -------------------------------------------------------

def parse_service_order(text: str) -> list[tuple[str, str]]:
    """`networksetup -listnetworkserviceorder` -> [(service, device)] for
    enabled services that have a network device (skips VPNs and disabled)."""
    out, name = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("(") and not line.startswith("(Hardware Port"):
            head, _, rest = line.partition(") ")
            name = None if head == "(*" else rest.strip()
        elif line.startswith("(Hardware Port") and name:
            device = line.rsplit("Device:", 1)[-1].strip(" )")
            if device:
                out.append((name, device))
            name = None
    return out


def parse_dns_servers(text: str) -> list[str]:
    """`networksetup -getdnsservers` output -> list ([] means "from DHCP")."""
    if "aren't any" in text or "Error" in text:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def parse_dhcp_dns(packet: str) -> list[str]:
    """`ipconfig getpacket en0` -> the DNS servers the network offered."""
    for line in packet.splitlines():
        if line.strip().startswith("domain_name_server"):
            inside = line.split("{", 1)[-1].split("}", 1)[0]
            return [x.strip() for x in inside.split(",") if x.strip()]
    return []


def build_dns_enable_script(plist_tmp: str, services: list[str], hosts_part: str | None) -> str:
    """Root script: install + start the daemon, wait until it answers, THEN
    point every service's DNS at it. If the daemon never answers, it's removed
    again and DNS is left untouched (exit code 3)."""
    q = shlex.quote
    label, plist = q(DNS_LABEL), q(str(DNS_PLIST))
    steps = [
        "set -e",
        f"cp {q(plist_tmp)} {plist}", f"chown root:wheel {plist}", f"chmod 644 {plist}",
        f"launchctl bootout system/{label} >/dev/null 2>&1 || true",
        "sleep 0.5",
        f"launchctl bootstrap system {plist}",
        "ok=0; i=0; while [ $i -lt 60 ]; do "
        "if /usr/bin/dig @127.0.0.1 +time=1 +tries=1 +short health.snip.internal A 2>/dev/null "
        "| grep -q '^127.0.0.9$'; then ok=1; break; fi; sleep 0.25; i=$((i+1)); done",
        f'if [ "$ok" != 1 ]; then launchctl bootout system/{label} >/dev/null 2>&1 || true; '
        f"rm -f {plist}; echo {DNS_NOT_STARTED} >&2; exit 3; fi",
    ]
    steps += [f"networksetup -setdnsservers {q(s)} 127.0.0.1 ::1" for s in services]
    if hosts_part:
        steps.append(hosts_part)
    steps += ["dscacheutil -flushcache || true", "killall -HUP mDNSResponder || true"]
    return "; ".join(steps)


def build_dns_disable_script(original: dict[str, list[str]], hosts_part: str | None) -> str:
    """Root script: give every service its original DNS back FIRST (so names
    resolve again), then stop and remove the daemon. Best effort throughout."""
    q = shlex.quote
    steps = [f"networksetup -setdnsservers {q(svc)} {' '.join(q(x) for x in servers) or 'Empty'} || true"
             for svc, servers in original.items()]
    steps += [f"launchctl bootout system/{q(DNS_LABEL)} >/dev/null 2>&1 || true",
              f"rm -f {q(str(DNS_PLIST))}"]
    if hosts_part:
        steps.append(hosts_part)
    steps += ["dscacheutil -flushcache || true", "killall -HUP mDNSResponder || true"]
    return "; ".join(steps)


# ---------------------------------------------------------------------------
# The platform
# ---------------------------------------------------------------------------

class MacPlatform(Platform):
    name = "macOS"
    device_name = "this Mac"
    tray_place = "menu bar"
    autostart_title = "Start at login"
    autostart_description = "Open Snip in the menu bar when you log in (adds a LaunchAgent)."
    update_hint = "Download fresh lists every 7 days. Applying them asks for your password."
    cancelled_message = "The password prompt was cancelled. Nothing was changed."
    fallback_font = "Helvetica Neue"
    mono_font = "Menlo"

    def __init__(self, app_dir: Path | str | None = HERE) -> None:
        super().__init__(app_dir)

    # ---- paths -------------------------------------------------------------
    def config_base(self) -> Path:
        return Path.home() / "Library" / "Application Support"

    def default_log_dir(self) -> Path:
        d = Path.home() / "Library" / "Logs" / "Snip"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- hosts file --------------------------------------------------------
    def privileged_write(self, path: Path, data: bytes) -> None:
        """Temp file as the user, then one root script behind the password prompt."""
        tmp = self.fsynced_temp(data)
        try:
            os.chmod(tmp, 0o644)
            run_as_admin(build_root_script(tmp, str(path), str(self.backup_path()),
                                           legacy_backup=str(self.legacy_backup_path())))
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

    @staticmethod
    def legacy_launch_agent_path() -> Path:
        return Path.home() / "Library" / "LaunchAgents" / f"{legacy.OLD_MAC_AGENT_LABEL}.plist"

    def migrate_legacy_autostart(self) -> bool:
        """MyAdBlocker's LaunchAgent (com.myadblocker.app) -> Snip's
        (com.snip.desktop). Only if the old one exists, i.e. it was on."""
        old = self.legacy_launch_agent_path()
        if not old.exists():
            return False
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{legacy.OLD_MAC_AGENT_LABEL}"],
                       capture_output=True)
        old.unlink(missing_ok=True)
        self.set_autostart(True)
        log.info("Replaced LaunchAgent %s with %s", old.name, self.launch_agent_path().name)
        return True

    def legacy_app_paths(self) -> list[Path]:
        return [Path("/Applications") / legacy.OLD_MAC_APP,
                Path.home() / "Applications" / legacy.OLD_MAC_APP]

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

    # ---- DNS filter --------------------------------------------------------
    supports_dns_filter = True
    dns_prompt_note = "macOS asks for your password to change the DNS settings."

    def _out(self, *cmd: str) -> str:
        r = subprocess.run(list(cmd), capture_output=True, text=True, timeout=20)
        return r.stdout

    def network_services(self) -> list[tuple[str, str]]:
        return parse_service_order(self._out("networksetup", "-listnetworkserviceorder"))

    def dns_filter_installed(self) -> bool:
        return DNS_PLIST.exists()

    def dns_daemon_plist(self) -> dict:
        return {
            "Label": DNS_LABEL,
            "ProgramArguments": self.service_command() + ["--run-as", f"{os.getuid()}:{os.getgid()}"],
            "EnvironmentVariables": {"HOME": str(Path.home()),
                                     "SNIP_DATA_DIR": str(self.data_dir()),
                                     "SNIP_LOG_DIR": str(self.log_dir())},
            "RunAtLoad": True,
            "KeepAlive": True,          # restarted if it ever stops
            "ThrottleInterval": 2,
            "StandardErrorPath": DNS_STDERR,
        }

    def _save_original_dns(self, services: list[str]) -> dict[str, list[str]]:
        """Remember each service's DNS servers before we change them. Never
        overwrite an earlier save (it holds the real originals)."""
        path = self.dns_original_path()
        if path.exists():
            saved = json.loads(path.read_text())
        else:
            saved = {"services": {}}
        for svc in services:
            if svc not in saved["services"]:
                current = parse_dns_servers(self._out("networksetup", "-getdnsservers", svc))
                saved["services"][svc] = [x for x in current if x not in ("127.0.0.1", "::1")]
        path.write_text(json.dumps(saved, indent=2))
        return saved["services"]

    def _hosts_part(self, hosts_text: str | None) -> tuple[str | None, str | None]:
        if hosts_text is None:
            return None, None
        tmp = self.fsynced_temp(self.encode(hosts_text))
        os.chmod(tmp, 0o644)
        return tmp, build_root_script(tmp, str(self.hosts_path()), str(self.backup_path()), flush=False,
                                      legacy_backup=str(self.legacy_backup_path()))

    def enable_dns_filter(self, hosts_text: str | None = None) -> None:
        services = [name for name, _dev in self.network_services()]
        if not services:
            raise DnsFilterError("No network connection was found to apply the DNS filter to.")
        self._save_original_dns(services)
        fd, plist_tmp = tempfile.mkstemp(prefix="snip-", suffix=".plist")
        hosts_tmp, hosts_part = self._hosts_part(hosts_text)
        try:
            with os.fdopen(fd, "wb") as f:
                plistlib.dump(self.dns_daemon_plist(), f)
            os.chmod(plist_tmp, 0o644)
            try:
                run_as_admin(build_dns_enable_script(plist_tmp, services, hosts_part))
            except HostsWriteError as exc:
                if DNS_NOT_STARTED in str(exc) or "exited with code 3" in str(exc):
                    raise DnsFilterError(
                        "The DNS filter didn't start, so your DNS settings were left unchanged. "
                        f"Details: {DNS_STDERR} and the Snip log.") from exc
                raise
        finally:
            os.unlink(plist_tmp)
            if hosts_tmp:
                os.unlink(hosts_tmp)
        if hosts_text is not None:
            self.verify_written(hosts_text)

    def disable_dns_filter(self, hosts_text: str | None = None) -> None:
        path = self.dns_original_path()
        original = json.loads(path.read_text())["services"] if path.exists() else {}
        if not original:  # nothing saved: hand every service back to DHCP
            original = {name: [] for name, _ in self.network_services()}
        hosts_tmp, hosts_part = self._hosts_part(hosts_text)
        try:
            run_as_admin(build_dns_disable_script(original, hosts_part))
        finally:
            if hosts_tmp:
                os.unlink(hosts_tmp)
        path.unlink(missing_ok=True)
        if hosts_text is not None:
            self.verify_written(hosts_text)

    def upstream_dns(self) -> list[str]:
        """Manual DNS servers the user had before (if any), otherwise the ones
        the current network offers via DHCP (re-read as you change Wi-Fi)."""
        path = self.dns_original_path()
        saved = json.loads(path.read_text())["services"] if path.exists() else {}
        route = self._out("route", "-n", "get", "default")
        iface = next((ln.split(":", 1)[1].strip() for ln in route.splitlines()
                      if ln.strip().startswith("interface:")), "")
        services = dict((dev, name) for name, dev in self.network_services())
        manual = saved.get(services.get(iface, ""), [])
        if manual:
            return manual
        if iface:
            dhcp = parse_dhcp_dns(self._out("ipconfig", "getpacket", iface))
            if dhcp:
                return dhcp
        return [x for v in saved.values() for x in v]

    # ---- Chrome bridge -----------------------------------------------------
    def native_host_manifest_dirs(self) -> list[Path]:
        base = Path.home() / "Library" / "Application Support"
        return [base / b / "NativeMessagingHosts" for b in BROWSER_DIRS if (base / b).is_dir()]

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
                    "Snip couldn't write /etc/hosts. Security or \"Mac cleaner\" software "
                    "may be protecting it. Allow the change there and try again.")
        return None

    def open_path(self, path: Path) -> None:
        subprocess.run(["open", str(path)])
