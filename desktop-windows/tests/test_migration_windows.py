"""Windows side of the MyAdBlocker -> Snip upgrade (faked Task Scheduler,
kernel32 and file system; runs on any OS)."""
import subprocess
from pathlib import Path

import pytest

import platform_base
import platform_windows as pw
from conftest import ORIGINAL

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def tasks(fakes, monkeypatch):
    """A fake Task Scheduler that knows which tasks exist."""
    existing = set()

    def run(cmd, **kw):
        fakes.run.calls.append((list(cmd), kw))
        if cmd[0] == "schtasks":
            name = cmd[cmd.index("/TN") + 1] if "/TN" in cmd else None
            if cmd[1] == "/Query":
                return subprocess.CompletedProcess(cmd, 0 if name in existing else 1, "", "")
            if cmd[1] == "/Delete":
                existing.discard(name)
            if cmd[1] == "/Create":
                existing.add(name)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return existing, run


@pytest.fixture
def wtask(fakes, tasks, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERNAME", "alex")
    p = platform_base.install(pw.WindowsPlatform(windll=fakes.windll, run=tasks[1]))
    yield p
    platform_base._current = None


def test_old_task_replaced_by_snip_task(wtask, tasks):
    existing, _ = tasks
    existing.add("MyAdBlocker")
    assert wtask.migrate_legacy_autostart()
    assert existing == {"Snip"}
    assert wtask.autostart_enabled()
    assert not wtask.migrate_legacy_autostart()  # done once


def test_no_old_task_means_nothing_created(wtask, tasks):
    existing, _ = tasks
    assert not wtask.migrate_legacy_autostart()
    assert existing == set()


def test_old_running_copy_found_by_its_mutex(win, fakes):
    opened = {}

    def open_mutex(access, inherit, name):
        opened["name"] = name
        return 77 if name in fakes.windll.kernel32.mutexes else 0
    fakes.windll.kernel32.OpenMutexW = open_mutex
    fakes.windll.kernel32.CloseHandle = lambda h: True
    assert not win.legacy_instance_running()
    assert opened["name"] == "Local\\MyAdBlocker.SingleInstance"
    fakes.windll.kernel32.mutexes.add("Local\\MyAdBlocker.SingleInstance")  # old app running
    assert win.legacy_instance_running()
    # Snip's own lock uses the new name, so the two never collide.
    assert win.acquire_instance_lock()
    assert "Local\\Snip.SingleInstance" in fakes.windll.kernel32.mutexes


def test_old_backup_adopted_on_first_write(win, sandbox, fakes):
    old_bk = sandbox.with_name("hosts.myadblocker.bak")
    old_bk.write_bytes(ORIGINAL.encode())
    sandbox.write_bytes((ORIGINAL + "# >>> MyAdBlocker START\r\n0.0.0.0 a.com\r\n"
                         "# >>> MyAdBlocker END\r\n").encode())
    win.write_hosts("NEW\r\n")
    assert sandbox.with_name("hosts.snip.bak").read_bytes() == ORIGINAL.encode()
    assert old_bk.read_bytes() == ORIGINAL.encode()


def test_installer_upgrades_the_old_install():
    iss = (ROOT / "installer" / "Snip.iss").read_text()
    assert "AppId={{6B3E1C52-7D0A-4C8E-9A51-2F4B8D7E1A90}" in iss  # same as MyAdBlocker 1.0
    assert f'#define AppVersion "{platform_base.APP_VERSION}"' in iss
    assert "OutputBaseFilename=Snip-Setup-v{#AppVersion}" in iss
    install_delete = iss.split("[InstallDelete]", 1)[1].split("\n[", 1)[0]
    for old in ('{autopf}\\{#OldName}', '{autoprograms}\\{#OldName}', '{autodesktop}\\{#OldName}.lnk'):
        assert old in install_delete
    assert '#define OldName "MyAdBlocker"' in iss
    assert "{userappdata}" not in install_delete  # old settings/statistics are never deleted
    assert "CloseProgram('{#OldName}.exe')" in iss
    assert '"/Delete /TN ""{#OldName}"" /F"' in iss  # fallback in the uninstaller


def test_names():
    assert (pw.TASK_NAME, pw.DNS_TASK_NAME, pw.HOST_EXE) == ("Snip", "Snip DNS", "SnipHost.exe")
    assert pw.MUTEX_NAME == "Local\\Snip.SingleInstance" and pw.APP_USER_MODEL_ID == "Snip.App"


# ---- v1.2: quick panel ------------------------------------------------------

def test_left_click_on_the_tray_icon_opens_the_quick_panel():
    import tray
    assert tray.Tray.DEFAULT == "panel"
