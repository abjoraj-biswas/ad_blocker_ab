"""Tests for the OS layer, controller and blocklist parser.

Everything runs against temp files. The real /etc/hosts is never touched,
and no password prompt is shown.
"""
import grp
import os
import plistlib
import pwd
import shutil
import subprocess
import sys

import pytest

import blocklists
import hosts_manager as hm
import platform_ops

ORIGINAL = "127.0.0.1\tlocalhost\n::1 localhost\n# my line\n10.0.0.2 nas.home\n"


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Fake HOME (settings, cache, LaunchAgents) + fake hosts file."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    etc = tmp_path / "etc dir with 'quotes' & spaces"
    etc.mkdir()
    hosts = etc / "hosts"
    hosts.write_text(ORIGINAL)
    os.chmod(hosts, 0o644)
    monkeypatch.setenv("MYADBLOCKER_HOSTS", str(hosts))
    return hosts


# ---------------------------------------------------------------------------
# Direct (unprivileged) write path
# ---------------------------------------------------------------------------

def test_write_creates_backup_once_and_restore(sandbox):
    new, _ = hm.compute_new_hosts(ORIGINAL, ["ads.com"], [], True)
    platform_ops.write_hosts(new)
    assert sandbox.read_text() == new
    bk = platform_ops.backup_path()
    assert bk.name == "hosts.myadblocker.bak" and bk.read_text() == ORIGINAL

    # A second write must NOT overwrite the original backup.
    new2, _ = hm.compute_new_hosts(new, ["other.com"], [], True)
    platform_ops.write_hosts(new2)
    assert bk.read_text() == ORIGINAL

    platform_ops.restore_backup()
    assert sandbox.read_text() == ORIGINAL
    # no temp files left behind
    assert sorted(p.name for p in sandbox.parent.iterdir()) == ["hosts", "hosts.myadblocker.bak"]


def test_write_keeps_permissions(sandbox):
    os.chmod(sandbox, 0o640)
    platform_ops.write_hosts(ORIGINAL + "# x\n")
    assert (os.stat(sandbox).st_mode & 0o777) == 0o640


def test_odd_bytes_survive_round_trip(sandbox):
    raw = b"127.0.0.1 localhost\n# caf\xe9 latin-1 comment\n"
    sandbox.write_bytes(raw)
    text = platform_ops.read_hosts()
    new, _ = hm.compute_new_hosts(text, ["ads.com"], [], True)
    platform_ops.write_hosts(new)
    off, _ = hm.compute_new_hosts(platform_ops.read_hosts(), [], [], False)
    platform_ops.write_hosts(off)
    assert sandbox.read_bytes() == raw


def test_restore_without_backup_raises(sandbox):
    with pytest.raises(FileNotFoundError):
        platform_ops.restore_backup()


# ---------------------------------------------------------------------------
# macOS privileged script (executed for real, but unprivileged in a temp dir)
# ---------------------------------------------------------------------------

def _me():
    return f"{pwd.getpwuid(os.getuid()).pw_name}:{grp.getgrgid(os.getgid()).gr_name}"


def test_root_script_installs_atomically_and_backs_up_once(sandbox, tmp_path):
    staged_src = tmp_path / "new hosts"
    staged_src.write_text("NEW CONTENT\n")
    backup = platform_ops.backup_path()
    script = platform_ops.build_mac_root_script(str(staged_src), str(sandbox), str(backup),
                                                flush=False, owner=_me())
    subprocess.run(["/bin/sh", "-c", script], check=True)
    assert sandbox.read_text() == "NEW CONTENT\n"
    assert backup.read_text() == ORIGINAL
    assert (os.stat(sandbox).st_mode & 0o777) == 0o644

    staged_src.write_text("NEWER\n")
    subprocess.run(["/bin/sh", "-c", script], check=True)
    assert sandbox.read_text() == "NEWER\n"
    assert backup.read_text() == ORIGINAL  # untouched the second time
    assert not (sandbox.parent / "hosts.myadblocker.new").exists()


def test_root_script_failure_leaves_hosts_untouched(sandbox, tmp_path):
    missing = tmp_path / "does-not-exist"
    script = platform_ops.build_mac_root_script(str(missing), str(sandbox),
                                                str(platform_ops.backup_path()), flush=False,
                                                owner=_me())
    r = subprocess.run(["/bin/sh", "-c", script], capture_output=True)
    assert r.returncode != 0
    assert sandbox.read_text() == ORIGINAL


@pytest.mark.skipif(not shutil.which("osascript"), reason="macOS only")
def test_applescript_string_round_trips():
    nasty = 'set -e; cp \'/tmp/a "b"\' "/x\\y"; echo $HOME'
    out = subprocess.run(["osascript", "-e", f"return {platform_ops.applescript_string(nasty)}"],
                         capture_output=True, text=True, check=True).stdout.rstrip("\n")
    assert out == nasty


def test_osascript_command_shape():
    cmd = platform_ops.build_osascript_command("echo hi")
    assert cmd[:2] == ["osascript", "-e"]
    assert cmd[2].startswith('do shell script "echo hi"')
    assert cmd[2].endswith("with administrator privileges")


# ---------------------------------------------------------------------------
# Start at login (LaunchAgent)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_launch_agent_written_and_removed(sandbox):
    platform_ops.set_autostart(True)
    path = platform_ops.launch_agent_path()
    assert str(path).startswith(os.environ["HOME"])
    with open(path, "rb") as f:
        plist = plistlib.load(f)
    assert plist["Label"] == "com.myadblocker.app"
    assert plist["RunAtLoad"] is True
    assert plist["ProgramArguments"][-1] == "--background"
    assert platform_ops.autostart_enabled()
    platform_ops.set_autostart(False)
    assert not path.exists() and not platform_ops.autostart_enabled()


# ---------------------------------------------------------------------------
# Controller end-to-end (temp hosts + temp settings)
# ---------------------------------------------------------------------------

def test_controller_enable_disable_allowlist(sandbox, monkeypatch):
    from controller import Controller

    blocklists.save_cache(["ads.example.com", "tracker.net", "cdn.good.org"])
    ctrl = Controller()
    ctrl.settings["allowlist"] = ["good.org"]
    ctrl.settings["custom_block"] = ["mine.example"]

    n = ctrl.apply(True)
    assert n == 3
    text = sandbox.read_text()
    assert text.startswith(ORIGINAL)
    assert hm.section_domains(text) == ["ads.example.com", "mine.example", "tracker.net"]
    assert ctrl.status()["protected"] and ctrl.status()["blocked_count"] == 3

    # Re-applying the same state must not rewrite (no extra password prompt).
    calls = []
    real_write = platform_ops.write_hosts

    def counting_write(content):
        calls.append(content)
        real_write(content)

    monkeypatch.setattr(platform_ops, "write_hosts", counting_write)
    ctrl.apply(True)
    assert calls == []

    ctrl.apply(False)
    assert len(calls) == 1
    assert sandbox.read_text() == ORIGINAL
    assert not ctrl.status()["protected"]


def test_controller_refuses_broken_markers(sandbox):
    from controller import Controller

    broken = ORIGINAL + hm.MARK_START + "\n0.0.0.0 x.com\n"  # no END marker
    sandbox.write_text(broken)
    with pytest.raises(hm.HostsFormatError):
        Controller().apply(True)
    assert sandbox.read_text() == broken  # untouched


# ---------------------------------------------------------------------------
# Blocklist parsing
# ---------------------------------------------------------------------------

def test_parse_list_formats():
    text = """
# StevenBlack style
0.0.0.0 ads.one.com
127.0.0.1 ads.two.com ads.three.com  # inline comment
0.0.0.0 0.0.0.0
127.0.0.1 localhost
! AdGuard style
||ads.four.com^
||ads.five.com^$important
||skip.me^$client=192.168.1.1
@@||allowed.com^
/regex.*/
||path.com/ads^
# OISD domainswild2 style
ads.six.com
*.ads.seven.com
"""
    assert blocklists.parse_list(text) == {
        "ads.one.com", "ads.two.com", "ads.three.com", "ads.four.com", "ads.five.com",
        "ads.six.com", "ads.seven.com",
    }
