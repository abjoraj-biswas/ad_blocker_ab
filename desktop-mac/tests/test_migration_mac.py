"""macOS side of the MyAdBlocker -> Snip upgrade (no password prompt, no real
launchctl: subprocess.run is faked where it would touch the system)."""
import grp
import os
import plistlib
import pwd
import subprocess
import sys

import pytest

import platform_mac
from conftest import ORIGINAL

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")

OLD_SECTION = "# >>> MyAdBlocker START\n0.0.0.0 old.example.com\n# >>> MyAdBlocker END\n"


def _me():
    return f"{pwd.getpwuid(os.getuid()).pw_name}:{grp.getgrgid(os.getgid()).gr_name}"


@pytest.fixture
def launchctl(monkeypatch):
    calls = []
    real = subprocess.run

    def run(cmd, *a, **k):
        if cmd and cmd[0] == "launchctl":
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_old_launch_agent_replaced(mac, launchctl):
    old = mac.legacy_launch_agent_path()
    old.parent.mkdir(parents=True)
    with open(old, "wb") as f:
        plistlib.dump({"Label": "com.myadblocker.app",
                       "ProgramArguments": ["/Applications/MyAdBlocker.app/Contents/MacOS/MyAdBlocker",
                                            "--background"]}, f)
    assert mac.migrate_legacy_autostart()
    assert not old.exists()
    new = mac.launch_agent_path()
    assert new.name == "com.snip.desktop.plist"
    plist = plistlib.loads(new.read_bytes())
    assert plist["Label"] == "com.snip.desktop" and plist["ProgramArguments"][-1] == "--background"
    assert ["launchctl", "bootout", f"gui/{os.getuid()}/com.myadblocker.app"] in launchctl
    assert mac.autostart_enabled()
    assert not mac.migrate_legacy_autostart()  # done once


def test_no_old_launch_agent_means_start_at_login_stays_off(mac, launchctl):
    assert not mac.migrate_legacy_autostart()
    assert not mac.launch_agent_path().exists() and launchctl == []


def test_bundle_and_labels():
    assert platform_mac.BUNDLE_ID == "com.snip.desktop"
    assert platform_mac.DNS_LABEL == "com.snip.dnsfilter"


def test_old_app_locations(mac):
    paths = [str(p) for p in mac.legacy_app_paths()]
    assert "/Applications/MyAdBlocker.app" in paths
    assert any(p.endswith("/Applications/MyAdBlocker.app") and p != "/Applications/MyAdBlocker.app"
               for p in paths)  # ~/Applications too


def test_root_script_adopts_old_backup(mac, sandbox, tmp_path):
    """Executed for real (unprivileged) in a temp folder: the old backup is
    the true original, so it is copied to the new name and kept."""
    old_bk = mac.legacy_backup_path()
    old_bk.write_text(ORIGINAL)
    sandbox.write_text(ORIGINAL + OLD_SECTION)
    src = tmp_path / "new hosts"
    src.write_text("NEW\n")
    script = platform_mac.build_root_script(str(src), str(sandbox), str(mac.backup_path()),
                                            flush=False, owner=_me(),
                                            legacy_backup=str(old_bk))
    subprocess.run(["/bin/sh", "-c", script], check=True)
    assert sandbox.read_text() == "NEW\n"
    assert mac.backup_path().read_text() == ORIGINAL     # not the file with the old section
    assert old_bk.read_text() == ORIGINAL                # kept
    assert not sandbox.with_name("hosts.snip.new").exists()


def test_root_script_without_old_backup_backs_up_current(mac, sandbox, tmp_path):
    src = tmp_path / "new hosts"
    src.write_text("NEW\n")
    script = platform_mac.build_root_script(str(src), str(sandbox), str(mac.backup_path()),
                                            flush=False, owner=_me(),
                                            legacy_backup=str(mac.legacy_backup_path()))
    subprocess.run(["/bin/sh", "-c", script], check=True)
    assert mac.backup_path().read_text() == ORIGINAL
    assert not mac.legacy_backup_path().exists()


def test_privileged_write_passes_old_backup(mac, sandbox, monkeypatch):
    scripts = []
    monkeypatch.setattr(platform_mac, "run_as_admin", scripts.append)
    mac.privileged_write(sandbox, b"x\n")
    assert "hosts.myadblocker.bak" in scripts[0] and "hosts.snip.bak" in scripts[0]
