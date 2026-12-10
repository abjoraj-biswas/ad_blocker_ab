"""Updating on Windows, with a mocked installer, and what the real one may touch."""
import re
import sqlite3
import sys
from pathlib import Path

import pytest

import platform_windows as pw
import settings
import updater as U
from controller import Controller

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop-shared" / "tests"))
from fake_github import FakeGitHub  # noqa: E402

SETUP = "Snip-Setup-v1.6.0.exe"


@pytest.fixture
def world(win, sandbox, fakes, tmp_path, monkeypatch):
    """An installed Snip 1.5.0 and a published 1.6.0."""
    program = tmp_path / "Program Files" / "Snip"
    program.mkdir(parents=True)
    (program / "Snip.exe").write_text("1.5.0")
    (program / "unins000.exe").write_text("")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(program / "Snip.exe"))
    gh = FakeGitHub()
    s = settings.load()
    s.update(custom_block=["ads.example.com"], allowlist=["ok.example"], theme="dark")
    settings.save(s)
    (win.data_dir() / "blocklist_cache.txt").write_text("a.example\n")
    ctrl = Controller()
    ctrl.updater = U.Updater(win.data_dir(), gh.source(), "1.5.0", temp=tmp_path / "temp")
    ctrl.stats.record(dns={"a.example": 5}, chrome={"b.example": 7}, protected_seconds=60)
    ctrl.apply(True)
    yield ctrl, gh, program, fakes.shell32
    ctrl.close()
    gh.close()


def snapshot(p) -> dict:
    c = sqlite3.connect(p.data_dir() / "stats.db")
    rows = {t: sorted(c.execute(f"SELECT * FROM {t}").fetchall(), key=repr)
            for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    c.close()
    return {"stats": rows, "settings": settings.load(), "hosts": p.hosts_path().read_bytes(),
            "cache": (p.data_dir() / "blocklist_cache.txt").read_bytes()}


def test_update_runs_the_installer_and_keeps_the_data(world, win):
    ctrl, gh, program, shell = world
    gh.add("1.6.0", {SETUP: b"1.6.0"})
    ctrl.updater.check()
    before = snapshot(win)

    def installer(hwnd, verb, exe, params, cwd, show):
        shell.shellexecute.append((verb, exe, params))
        (program / "Snip.exe").write_bytes(Path(exe).read_bytes())
        return 42
    shell.ShellExecuteW = installer
    ctrl.install_update(ctrl.available_update())
    (verb, exe, params), = shell.shellexecute
    assert verb == "runas" and Path(exe).name == SETUP
    assert params.startswith("/VERYSILENT /SUPPRESSMSGBOXES /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /NORESTART ")
    assert params.endswith(f'"/DIR={program}"')  # an upgrade in place, also in a folder the user chose
    assert (program / "Snip.exe").read_text() == "1.6.0"
    ctrl.close()
    again = Controller()
    assert again.stats.lifetime()["total_blocked"] == 12 and again.status()["protected"]
    again.close()
    assert snapshot(win) == before
    assert U.mark_started(win.data_dir(), "1.6.0").startswith("Updated to 1.6.0")
    assert len(list(win.data_dir().glob("pre-update-1.5.0-to-1.6.0-*/stats.db"))) == 1


@pytest.mark.parametrize("rc,error", [(5, pw.PrivilegeCancelled), (2, U.UpdateError)])
def test_refused_prompt_changes_nothing(world, win, rc, error):
    ctrl, gh, program, shell = world
    gh.add("1.6.0", {SETUP: b"1.6.0"})
    ctrl.updater.check()
    shell.shellexecute_rc = rc
    with pytest.raises(error):
        ctrl.install_update(ctrl.available_update())
    assert not (win.data_dir() / U.PENDING_FILE).exists() and (program / "Snip.exe").read_text() == "1.5.0"


def test_wrong_checksum_never_runs(world, win):
    ctrl, gh, _program, shell = world
    gh.add("1.6.0", {SETUP: b"evil"}, sums="wrong")
    ctrl.updater.check()
    with pytest.raises(U.ChecksumError):
        ctrl.install_update(ctrl.available_update())
    assert shell.shellexecute == []


def test_portable_and_source_copies_say_why(world, win, monkeypatch):
    _ctrl, _gh, program, _shell = world
    assert win.update_blocker() is None
    (program / "unins000.exe").unlink()
    assert "portable" in win.update_blocker()
    monkeypatch.setattr(sys, "frozen", False)
    assert "source code" in win.update_blocker()


def test_extension_folder(win, tmp_path):
    assert win.extension_dir() == tmp_path / "Local" / "Snip" / "extension"


# ---- installer/Snip.iss -------------------------------------------------------------------

def iss() -> str:
    text = (ROOT / "desktop-windows" / "installer" / "Snip.iss").read_text(encoding="utf-8")
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(";"))


def test_installer_never_touches_the_users_data():
    for word in ("appdata", "userdocs", "userprofile", "deltree", "delfile"):
        assert word not in re.sub(r"\s", "", iss()).lower(), word


def test_installer_upgrades_in_place_and_reopens_snip():
    text = iss()
    assert "AppId={{6B3E1C52-7D0A-4C8E-9A51-2F4B8D7E1A90}" in text
    assert "OutputBaseFilename=Snip-Setup-v{#AppVersion}" in text
    run = text.split("[Run]")[1].split("[")[0]
    assert any("{#AppExe}" in ln and "skipifnotsilent" in ln and "nowait" in ln for ln in run.splitlines())
    assert '/Run /TN ""{#AppName} DNS""' in run
