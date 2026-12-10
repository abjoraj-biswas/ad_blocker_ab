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
* Updates: the new Snip.app is unpacked and checked in a temp folder, then
  UPDATE_HELPER swaps the two apps once Snip has quit, opens the new one and
  puts the old one back if it doesn't start. Only asks for the password if
  the Applications folder isn't writable.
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
import platform
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import legacy
import theme
import updater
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


HOSTS_PROMPT = "Snip wants to update the hosts file to block ads."


def build_osascript_command(shell_script: str, prompt: str = HOSTS_PROMPT) -> list[str]:
    script = (
        f"do shell script {applescript_string(shell_script)} "
        f"with prompt {applescript_string(prompt)} "
        "with administrator privileges"
    )
    return ["osascript", "-e", script]


def run_as_admin(shell_script: str, prompt: str = HOSTS_PROMPT) -> None:
    """Run `shell_script` as root after the macOS password prompt."""
    proc = subprocess.run(build_osascript_command(shell_script, prompt), capture_output=True, text=True)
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


# ---- updating -----------------------------------------------------------------

# Runs on its own (as `sh -c`, so there is no script file another program could
# change first) while Snip quits. At every moment one complete Snip.app is in
# place or in $work. The data folder is never touched, except for the marker.
UPDATE_HELPER = r"""
pid=$1 app=$2 new=$3 work=$4 marker=$5 version=$6 uid=$7 log=$8 pattern=$9
shift 9   # what is left is the command that opens Snip
old=$work/previous
as_user() {
  if [ "$(id -u)" = 0 ] && [ "$uid" != 0 ]; then launchctl asuser "$uid" sudo -u "#$uid" "$@"; else "$@"; fi
}
say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" | as_user tee -a "$log" >/dev/null; }
# The DNS filter runs from the app too. It runs as the user, and the system
# starts it again (from the app that is in place now) as soon as it stops.
restart_dns() { pkill -TERM -U "$uid" -f "^$pattern --dns-service" || true; }
finish() { if [ -d "$app" ]; then rm -rf "$work"; fi; exit "$1"; }

i=0
while kill -0 "$pid" 2>/dev/null; do
  if [ $i -ge 240 ]; then say "Snip didn't quit; nothing was changed"; finish 1; fi
  sleep 0.25; i=$((i+1))
done

say "Updating $app to $version"
owner=$(stat -f %u:%g "$app")
if ! mv "$app" "$old"; then
  say "The old app couldn't be moved; nothing was changed"; as_user "$@"; finish 1
fi
if ! mv "$new" "$app"; then
  say "The new app couldn't be put in place; putting the old one back"
  rm -rf "$app"; mv "$old" "$app"; as_user "$@"; finish 1
fi
if [ "$(id -u)" = 0 ]; then chown -R -h -P "$owner" "$app"; fi
xattr -dr com.apple.quarantine "$app" 2>/dev/null
restart_dns
as_user "$@" || say "Opening the new version failed"

i=0
while [ $i -lt "$((${SNIP_START_SECONDS:-30} * 4))" ]; do
  if [ "$(cat "$marker" 2>/dev/null)" = "$version" ]; then
    say "Snip $version started"; rm -f "$marker"; finish 0
  fi
  sleep 0.25; i=$((i+1))
done

say "Snip $version didn't start; putting the old version back"
pkill -KILL -U "$uid" -f "^$pattern" || true
sleep 0.5
if mv "$app" "$work/failed" && mv "$old" "$app"; then
  restart_dns; as_user "$@"; finish 1
fi
say "The old version couldn't be put back. It is in $old"
exit 1
"""


def pattern_quote(text: str) -> str:
    """Escape `text` for pkill -f (an extended regular expression)."""
    return re.sub(r"([][().*+?{}|^$\\])", r"\\\1", text)


def check_bundle(app: Path, version: str) -> None:
    """Refuse an app that isn't a complete, intact Snip.app of this version."""
    try:
        with open(app / "Contents" / "Info.plist", "rb") as f:
            info = plistlib.load(f)
    except Exception as exc:  # noqa: BLE001 (missing or damaged)
        raise updater.UpdateError("The download doesn't contain Snip.app. Nothing was installed.") from exc
    if info.get("CFBundleIdentifier") != BUNDLE_ID or info.get("CFBundleShortVersionString") != version:
        raise updater.UpdateError(f"The download isn't Snip {version}. Nothing was installed.")
    r = subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], capture_output=True, text=True)
    if r.returncode != 0:
        log.error("codesign: %s", r.stderr.strip())
        raise updater.UpdateError("The new app's signature is damaged. Nothing was installed.")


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

class BreathingHalo:
    """The outer halo of the power button, animated by macOS (Core Animation).

    Any change in a Tk window makes Tk repaint all of it on macOS, so a timer
    at 20 pictures a second costs about 20% of a CPU core. This ring is a
    layer above Tk's own drawing; the app does nothing while it moves.
    """

    def __init__(self, widget, size: int, ring: int, color: str, loop_ms: int) -> None:
        from AppKit import NSApplication, NSColor
        from Quartz import CABasicAnimation, CALayer, CAMediaTimingFunction
        self.widget, self.size = widget, size
        top = widget.winfo_toplevel()
        self.top = top
        window = next(w for w in NSApplication.sharedApplication().windows()
                      if w.title() == top.title() and w.className() == "TKWindow")
        self.view = window.contentView()
        self.view.setWantsLayer_(True)
        layer = CALayer.layer()
        rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        layer.setBounds_(((0, 0), (size, size)))
        layer.setCornerRadius_(size / 2)
        layer.setBorderWidth_(ring)
        layer.setBorderColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(*rgb, 1).CGColor())
        layer.setOpacity_(0.55)
        ease = CAMediaTimingFunction.functionWithName_("easeInEaseOut")
        for key, start, end in (("transform.scale", 1.0, 0.94), ("opacity", 0.55, 0.25)):
            move = CABasicAnimation.animationWithKeyPath_(key)
            move.setFromValue_(start)
            move.setToValue_(end)
            move.setDuration_(loop_ms / 2000)
            move.setAutoreverses_(True)
            move.setRepeatCount_(float("inf"))
            move.setTimingFunction_(ease)
            layer.addAnimation_forKey_(move, key)
        self.layer = layer
        self.place()
        self.view.layer().addSublayer_(layer)

    def place(self) -> None:
        """Follow the button (after a resize or scroll)."""
        from Quartz import CATransaction
        x = self.widget.winfo_rootx() - self.top.winfo_rootx() + self.size / 2
        y = self.widget.winfo_rooty() - self.top.winfo_rooty() + self.size / 2
        if not self.view.layer().contentsAreFlipped():
            y = self.view.bounds().size.height - y
        CATransaction.begin()
        CATransaction.setDisableActions_(True)  # jump there, don't glide
        self.layer.setPosition_((x, y))
        CATransaction.commit()

    def remove(self) -> None:
        self.layer.removeAllAnimations()
        self.layer.removeFromSuperlayer()


class MacPlatform(Platform):
    name = "macOS"
    device_name = "this Mac"
    tray_place = "menu bar"
    autostart_title = "Start at login"
    autostart_description = "Open Snip in the menu bar when you log in (adds a LaunchAgent)."
    update_hint = "Download fresh lists every 7 days. Applying them asks for your password."
    cancelled_message = "The password prompt was cancelled. Nothing was changed."
    fallback_font = "Helvetica Neue"
    fallback_display_font = "Helvetica Neue"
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

    # ---- updates -------------------------------------------------------------
    update_kind = "macos"

    def app_bundle(self) -> Path | None:
        """The Snip.app this process runs from (None from source)."""
        if not getattr(sys, "frozen", False):
            return None
        return next((x for x in Path(sys.executable).parents if x.suffix == ".app"), None)

    def update_blocker(self) -> str | None:
        app = self.app_bundle()
        if app is None:
            return "This copy of Snip runs from its source code, so update it with git."
        if "AppTranslocation" in app.parts or str(app).startswith("/Volumes/"):
            return "Move Snip to the Applications folder first, then open it from there."
        if platform.machine() != "arm64":
            return "The download is for Macs with an Apple chip. On this Mac, build the new version yourself."
        return None

    def open_command(self, app: Path) -> list[str]:
        return ["open", "-n", str(app)]

    def install_update(self, download: Path, version: str) -> None:
        app = self.app_bundle()
        work = Path(tempfile.mkdtemp(prefix="snip-install-"))  # only this user can open it
        try:
            unzip = subprocess.run(["ditto", "-x", "-k", str(download), str(work / "new")],
                                   capture_output=True, text=True)
            if unzip.returncode != 0:
                raise updater.UpdateError(f"The download couldn't be unpacked. ({unzip.stderr.strip()})")
            new = work / "new" / "Snip.app"
            check_bundle(new, version)
            args = ["/bin/sh", "-c", UPDATE_HELPER, "snip-update", str(os.getpid()), str(app), str(new), str(work),
                    str(self.data_dir() / updater.STARTED_FILE), version, str(os.getuid()),
                    str(self.log_dir() / "update.log"), pattern_quote(str(app / "Contents" / "MacOS" / "Snip")),
                    *self.open_command(app)]
            if self.can_swap(app):
                subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, cwd="/")
            else:
                run_as_admin(f"cd /; {shlex.join(args)} >/dev/null 2>&1 </dev/null &",
                             f"Snip wants to install version {version} in {app.parent}.")
        except HostsWriteError as exc:
            shutil.rmtree(work, ignore_errors=True)
            raise updater.UpdateError(f"macOS didn't allow the update. ({exc})") from exc
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise

    @staticmethod
    def can_swap(app: Path) -> bool:
        """May this user replace the app without the administrator password?"""
        return os.access(app.parent, os.W_OK) and os.access(app, os.W_OK) and app.stat().st_uid == os.getuid()

    # ---- fonts / window / tray ---------------------------------------------
    _scroll_monitor = None
    _scroll_px: float | None = None

    def watch_scrolling(self) -> None:
        # Tk 8.6 turns every small trackpad movement into a whole line. The
        # system event, seen here just before Tk gets it, has the exact pixels.
        if self._scroll_monitor is not None:
            return
        try:
            from AppKit import NSEvent, NSEventMaskScrollWheel

            def seen(event):
                if event.hasPreciseScrollingDeltas():  # trackpad, Magic Mouse
                    self._scroll_px = (self._scroll_px or 0.0) + event.scrollingDeltaY()
                else:
                    self._scroll_px = None
                return event
            self._scroll_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(NSEventMaskScrollWheel, seen)
        except Exception:  # noqa: BLE001 (scrolling still works, in coarser steps)
            log.warning("Exact trackpad scrolling is unavailable", exc_info=True)

    def scrolled_pixels(self) -> float | None:
        px, self._scroll_px = self._scroll_px, None
        return px

    def register_font(self, path: str) -> bool:
        """Register a .ttf for this process only with CoreText (no extra deps)."""
        try:
            # macOS thickens text by about half a pixel, which makes round shapes
            # (characters of the shape font) squarish. Off for this process only;
            # registered defaults are never written to disk.
            from AppKit import NSUserDefaults
            NSUserDefaults.standardUserDefaults().registerDefaults_({"AppleFontSmoothing": 0})
        except Exception:  # noqa: BLE001 (cosmetic)
            log.debug("Could not turn off font smoothing", exc_info=True)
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

    smooth_canvas = True

    def app_hidden(self) -> bool:  # Cmd+H: Tk still thinks the window is visible
        try:
            from AppKit import NSApplication
            return bool(NSApplication.sharedApplication().isHidden())
        except Exception:  # noqa: BLE001
            return False

    def breathing_halo(self, widget, size: int, ring: int, color: str, loop_ms: int):
        try:
            return BreathingHalo(widget, size, ring, color, loop_ms)
        except Exception:  # noqa: BLE001 (the button then animates with a timer)
            log.debug("Core Animation unavailable", exc_info=True)
            return None

    # ---- quick panel ---------------------------------------------------------
    def style_panel(self, win):
        win.tk.call("::tk::unsupported::MacWindowStyle", "style", win._w, "plain", "none")
        win.attributes("-topmost", True)
        win.attributes("-transparent", True)
        return theme.LINE  # what is outside the rounded corners is cut off in focus_panel()

    def panel_position(self, app, width: int, height: int) -> tuple[int, int]:
        """Centred under the menu bar icon (top right if its place is unknown)."""
        frame = app.menubar.button_frame() if app.menubar else None
        try:
            from AppKit import NSScreen
            screens = list(NSScreen.screens())
            top = screens[0].frame().size.height  # Cocoa counts from the bottom of the main screen
            if frame:
                x, y, w, _h = frame
                area = next((s.frame() for s in screens if s.frame().origin.x <= x < s.frame().origin.x
                             + s.frame().size.width and s.frame().origin.y <= y <= s.frame().origin.y
                             + s.frame().size.height), None)
                if area:
                    left, right = area.origin.x + 8, area.origin.x + area.size.width - width - 8
                    return round(min(max(x + w / 2 - width / 2, left), right)), round(top - y + 6)
            area = screens[0].visibleFrame()
            return (round(area.origin.x + area.size.width - width - 12),
                    round(top - area.origin.y - area.size.height + 6))
        except Exception:  # noqa: BLE001
            return super().panel_position(app, width, height)

    def focus_panel(self, win) -> None:
        try:
            from AppKit import NSApplication, NSColor
            app = NSApplication.sharedApplication()
            for w in app.windows():
                if w.title() == win.title():
                    w.setBackgroundColor_(NSColor.clearColor())
                    view = w.contentView()
                    view.setWantsLayer_(True)
                    view.layer().setCornerRadius_(theme.APP["radius_panel"])
                    view.layer().setMasksToBounds_(True)
                    w.setHasShadow_(True)
                    w.invalidateShadow()
            app.activateIgnoringOtherApps_(True)
        except Exception:  # noqa: BLE001
            log.debug("Could not activate the app", exc_info=True)
        win.focus_force()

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
