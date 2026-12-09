"""Tests for the macOS platform (platform_mac.py).

Nothing here touches the real /etc/hosts or shows a password prompt: the root
script is executed for real but unprivileged in a temp folder, and osascript
is mocked where a prompt would appear.
"""
import grp
import os
import plistlib
import pwd
import shutil
import subprocess
import sys

import pytest

import platform_base
import theme
import platform_mac
from conftest import ORIGINAL

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")


def _me():
    return f"{pwd.getpwuid(os.getuid()).pw_name}:{grp.getgrgid(os.getgid()).gr_name}"


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def test_paths(mac, monkeypatch):
    monkeypatch.delenv("SNIP_HOSTS", raising=False)
    home = os.environ["HOME"]
    assert str(mac.hosts_path()) == "/etc/hosts"
    assert str(mac.backup_path()) == "/etc/hosts.snip.bak"
    assert str(mac.data_dir()) == f"{home}/Library/Application Support/Snip"
    assert str(mac.log_file()) == f"{home}/Library/Logs/Snip/snip.log"
    assert mac.device_name == "this Mac" and mac.tray_place == "menu bar"


def test_resource_lookup_finds_mac_and_shared_assets(mac):
    assert mac.resource_path("assets/menubar.png").parent.parent.name == "desktop-mac"
    assert mac.resource_path("assets/mark.png").parent.parent.name == "desktop-shared"


# ---------------------------------------------------------------------------
# Writing: direct when writable, privileged (osascript) otherwise
# ---------------------------------------------------------------------------

def test_direct_write_when_writable(mac, sandbox, monkeypatch):
    monkeypatch.setattr(platform_mac, "run_as_admin",
                        lambda s: pytest.fail("must not ask for a password"))
    mac.write_hosts(ORIGINAL + "0.0.0.0 ads.com\n")
    assert sandbox.read_text().endswith("0.0.0.0 ads.com\n")
    assert mac.backup_path().read_text() == ORIGINAL


def test_privileged_write_runs_root_script_and_cleans_up(mac, sandbox, monkeypatch):
    """Simulate a root-owned file: the script built for osascript is run
    (unprivileged, with our own user as owner) instead of showing a prompt."""
    monkeypatch.setattr(mac, "can_write_directly", lambda path: False)
    temps = []

    def fake_admin(script):
        temps.append(script)
        script = script.replace("chown root:wheel", f"chown {_me()}")
        script = script.replace("dscacheutil -flushcache || true; killall -HUP mDNSResponder || true",
                                "true")
        subprocess.run(["/bin/sh", "-c", script], check=True)

    monkeypatch.setattr(platform_mac, "run_as_admin", fake_admin)
    made = []
    real_temp = mac.fsynced_temp
    monkeypatch.setattr(mac, "fsynced_temp", lambda data, directory=None: (
        made.append(real_temp(data, directory)) or made[-1]))

    mac.write_hosts(ORIGINAL + "0.0.0.0 ads.com\n")
    assert sandbox.read_text() == ORIGINAL + "0.0.0.0 ads.com\n"
    assert mac.backup_path().read_text() == ORIGINAL
    assert "killall -HUP mDNSResponder" in temps[0]  # DNS flush is part of the root script
    # the user-side temp file was used by the script, then deleted
    assert len(made) == 1 and made[0] in temps[0]
    assert not os.path.exists(made[0])


def test_cancelled_password_prompt(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 1, "", "execution error: User canceled. (-128)"))
    with pytest.raises(platform_base.PrivilegeCancelled):
        platform_mac.run_as_admin("true")


def test_other_osascript_failure(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 1, "", "mv: /etc/hosts: Operation not permitted"))
    with pytest.raises(platform_base.HostsWriteError):
        platform_mac.run_as_admin("true")


# ---------------------------------------------------------------------------
# The root script itself (executed for real, unprivileged, in a temp dir)
# ---------------------------------------------------------------------------

def test_root_script_installs_atomically_and_backs_up_once(mac, sandbox, tmp_path):
    src = tmp_path / "new hosts"
    src.write_text("NEW CONTENT\n")
    backup = mac.backup_path()
    script = platform_mac.build_root_script(str(src), str(sandbox), str(backup),
                                            flush=False, owner=_me())
    subprocess.run(["/bin/sh", "-c", script], check=True)
    assert sandbox.read_text() == "NEW CONTENT\n"
    assert backup.read_text() == ORIGINAL
    assert (os.stat(sandbox).st_mode & 0o777) == 0o644

    src.write_text("NEWER\n")
    subprocess.run(["/bin/sh", "-c", script], check=True)
    assert sandbox.read_text() == "NEWER\n"
    assert backup.read_text() == ORIGINAL  # untouched the second time
    assert not (sandbox.parent / "hosts.snip.new").exists()


def test_root_script_failure_leaves_hosts_untouched(mac, sandbox, tmp_path):
    script = platform_mac.build_root_script(str(tmp_path / "missing"), str(sandbox),
                                            str(mac.backup_path()), flush=False, owner=_me())
    r = subprocess.run(["/bin/sh", "-c", script], capture_output=True)
    assert r.returncode != 0
    assert sandbox.read_text() == ORIGINAL


@pytest.mark.skipif(not shutil.which("osascript"), reason="needs osascript")
def test_applescript_string_round_trips():
    nasty = 'set -e; cp \'/tmp/a "b"\' "/x\\y"; echo $HOME'
    out = subprocess.run(["osascript", "-e", f"return {platform_mac.applescript_string(nasty)}"],
                         capture_output=True, text=True, check=True).stdout.rstrip("\n")
    assert out == nasty


def test_osascript_command_shape():
    cmd = platform_mac.build_osascript_command("echo hi")
    assert cmd[:2] == ["osascript", "-e"]
    assert cmd[2].startswith('do shell script "echo hi"')
    assert cmd[2].endswith("with administrator privileges")


# ---------------------------------------------------------------------------
# Start at login (LaunchAgent)
# ---------------------------------------------------------------------------

def test_launch_agent_written_and_removed(mac):
    mac.set_autostart(True)
    path = mac.launch_agent_path()
    assert str(path).startswith(os.environ["HOME"])
    with open(path, "rb") as f:
        plist = plistlib.load(f)
    assert plist["Label"] == "com.snip.desktop"
    assert plist["RunAtLoad"] is True
    assert plist["ProgramArguments"][-1] == "--background"
    assert plist["ProgramArguments"][-2].endswith("desktop-mac/main.py")
    assert mac.autostart_enabled()
    mac.set_autostart(False)
    assert not path.exists() and not mac.autostart_enabled()


# ---------------------------------------------------------------------------
# Fonts and errors
# ---------------------------------------------------------------------------

def test_register_bundled_fonts(mac):
    for files in theme.FONT_FILES.values():
        for name in files.values():
            assert mac.register_font(str(mac.resource_path(f"assets/fonts/{name}")))


def test_friendly_permission_error_mentions_hosts(mac):
    title, msg = mac.friendly_error(PermissionError("denied"))
    assert title == "Permission denied" and "/etc/hosts" in msg
