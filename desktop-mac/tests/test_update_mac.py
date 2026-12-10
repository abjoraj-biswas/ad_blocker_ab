"""Updating Snip.app, end to end: a fake GitHub, real zips, real code signatures
and the real helper script, in a temporary "Applications" folder."""
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

import platform_mac as pm
import settings
import stats
import updater as U
from controller import Controller

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "desktop-shared" / "tests"))
from fake_github import FakeGitHub  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")


def make_app(folder: Path, version: str, log: Path, marker: Path | None) -> Path:
    """A tiny signed Snip.app that notes that it was opened, says it has
    started (unless it's a broken one), and stays open for a moment."""
    app = folder / "Snip.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump({"CFBundleIdentifier": pm.BUNDLE_ID, "CFBundleExecutable": "Snip", "LSUIElement": True,
                       "CFBundlePackageType": "APPL", "CFBundleShortVersionString": version}, f)
    exe = app / "Contents" / "MacOS" / "Snip"
    exe.write_text(f'#!/bin/sh\necho {version} >> "{log}"\n'
                   + (f'printf {version} > "{marker}"\n' if marker else "") + "sleep 1\n")
    exe.chmod(0o755)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True, capture_output=True)
    return app


def version_of(app: Path) -> str:
    with open(app / "Contents" / "Info.plist", "rb") as f:
        return plistlib.load(f)["CFBundleShortVersionString"]


def snapshot(p) -> dict:
    """Everything the user would miss."""
    d = p.data_dir()
    c = sqlite3.connect(d / "stats.db")
    tables = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    rows = {t: sorted(c.execute(f"SELECT * FROM {t}").fetchall(), key=repr) for t in tables}
    c.close()
    return {"settings": settings.load(), "cache": (d / "blocklist_cache.txt").read_bytes(), "stats": rows,
            "hosts": p.hosts_path().read_bytes()}


class World:
    pass


@pytest.fixture
def world(mac, sandbox, tmp_path, monkeypatch):
    w = World()
    w.p, w.gh, w.log = mac, FakeGitHub(), tmp_path / "opened.txt"
    w.marker = mac.data_dir() / U.STARTED_FILE
    w.apps = tmp_path / "Applications (test) & more"
    w.app = make_app(w.apps, "1.5.0", w.log, None)
    # "Snip" that is running while the update is prepared, and quits later
    w.running = subprocess.Popen(["sleep", "600"])
    monkeypatch.setattr(pm.os, "getpid", lambda: w.running.pid)
    monkeypatch.setattr(mac, "app_bundle", lambda: w.app)
    monkeypatch.setenv("SNIP_START_SECONDS", "6")
    monkeypatch.setattr(pm.tempfile, "mkdtemp", lambda prefix: str(_mk(tmp_path / "work")))
    w.work = tmp_path / "work"

    s = settings.load()
    s.update(custom_block=["ads.example.com"], allowlist=["ok.example"], theme="dark")
    settings.save(s)
    (mac.data_dir() / "blocklist_cache.txt").write_text("a.example\nb.example\n")
    w.ctrl = Controller()
    w.ctrl.updater = U.Updater(mac.data_dir(), w.gh.source(), "1.5.0", temp=tmp_path / "temp")
    w.ctrl.stats.record(dns={"a.example": 5}, chrome={"b.example": 7}, protected_seconds=3600)
    w.ctrl.apply(True)  # protection on: our section is in the (fake) hosts file

    def publish(version="1.6.0", works=True, sums="good", tamper=None, app_version=None):
        src = make_app(tmp_path / "build", app_version or version, w.log, w.marker if works else None)
        if tamper:
            tamper(src)
        z = tmp_path / "build.zip"
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(src), str(z)], check=True)
        w.gh.add(version, {f"Snip-macOS-v{version}.zip": z.read_bytes()}, sums=sums)
        w.ctrl.updater.check()
    w.publish = publish

    def quit_and_wait():
        w.ctrl.close()
        w.running.kill()
        w.running.wait()
        for _ in range(200):
            if not w.work.exists():
                return
            time.sleep(0.1)
        raise AssertionError((mac.log_dir() / "update.log").read_text())
    w.quit_and_wait = quit_and_wait
    yield w
    w.ctrl.close()
    w.running.kill()
    w.running.wait()
    w.gh.close()


def _mk(path: Path) -> Path:
    path.mkdir(mode=0o700)
    return path


def opened(w, n: int) -> list[str]:
    for _ in range(50):
        lines = w.log.read_text().split() if w.log.exists() else []
        if len(lines) >= n:
            return lines
        time.sleep(0.1)
    return lines


def test_update_replaces_the_app_and_keeps_the_data(world):
    w = world
    w.publish()
    before = snapshot(w.p)
    assert b"ads.example.com" in before["hosts"]
    w.ctrl.install_update(w.ctrl.available_update())
    time.sleep(0.6)
    assert version_of(w.app) == "1.5.0"  # nothing happens while Snip is running
    w.quit_and_wait()
    assert version_of(w.app) == "1.6.0" and opened(w, 1) == ["1.6.0"]
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(w.app)], check=True)
    assert [x.name for x in w.apps.iterdir()] == ["Snip.app"]
    # The new version's first start: the usual migrations, then the same data.
    ctrl = Controller()
    assert ctrl.stats.lifetime()["total_blocked"] == 12
    assert ctrl.status()["protected"]
    ctrl.close()
    assert U.mark_started(w.p.data_dir(), "1.6.0").startswith("Updated to 1.6.0")
    assert snapshot(w.p) == before
    saved = next(w.p.data_dir().glob("pre-update-1.5.0-to-1.6.0-*"))
    assert {"settings.json", "stats.db", "blocklist_cache.txt"} <= {x.name for x in saved.iterdir()}


def test_version_that_does_not_start_is_rolled_back(world):
    w = world
    w.publish(works=False)
    before = snapshot(w.p)
    w.ctrl.install_update(w.ctrl.available_update())
    w.quit_and_wait()
    assert version_of(w.app) == "1.5.0" and opened(w, 2) == ["1.6.0", "1.5.0"]
    assert "putting the old version back" in (w.p.log_dir() / "update.log").read_text()
    assert "didn't finish" in U.mark_started(w.p.data_dir(), "1.5.0")
    assert snapshot(w.p) == before


@pytest.mark.parametrize("case", ["checksum", "version", "signature", "no app"])
def test_bad_downloads_are_never_installed(world, case):
    w = world
    tamper = {"signature": lambda app: (app / "Contents/MacOS/Snip").write_text("#!/bin/sh\nevil\n"),
              "no app": lambda app: shutil.rmtree(app / "Contents")}.get(case)
    w.publish(sums="wrong" if case == "checksum" else "good", tamper=tamper,
              app_version="1.5.9" if case == "version" else None)
    before = snapshot(w.p)
    with pytest.raises(U.UpdateError):
        w.ctrl.install_update(w.ctrl.available_update())
    assert version_of(w.app) == "1.5.0" and not w.work.exists() and not w.log.exists()
    assert snapshot(w.p) == before and not (w.p.data_dir() / U.PENDING_FILE).exists()


def test_quarantine_is_cleared(world):
    w = world
    w.publish()
    w.ctrl.install_update(w.ctrl.available_update())
    new = w.work / "new" / "Snip.app"
    subprocess.run(["xattr", "-w", "com.apple.quarantine", "0081;0;Safari;", str(new)], check=True)
    w.quit_and_wait()
    names = subprocess.run(["xattr", str(w.app)], capture_output=True, text=True).stdout
    assert "com.apple.quarantine" not in names and version_of(w.app) == "1.6.0"


def test_asks_for_the_password_only_if_needed(world, monkeypatch):
    w = world
    w.publish()
    asked = []
    monkeypatch.setattr(pm, "run_as_admin", lambda script, prompt: asked.append((script, prompt)))
    assert w.p.can_swap(w.app)
    w.apps.chmod(0o555)
    try:
        assert not w.p.can_swap(w.app)
        w.ctrl.install_update(w.ctrl.available_update())
    finally:
        w.apps.chmod(0o755)
    script, prompt = asked[0]
    assert "1.6.0" in prompt and script.endswith("&")  # returns at once; Snip can quit
    # The quoting survives AppleScript and the shell: run the same text without root.
    subprocess.run(["osascript", "-e", f"do shell script {pm.applescript_string(script)}"], check=True)
    w.quit_and_wait()
    assert version_of(w.app) == "1.6.0"


def test_cancelled_password_changes_nothing(world, monkeypatch):
    w = world
    w.publish()

    def cancel(script, prompt):
        raise pm.PrivilegeCancelled("no")
    monkeypatch.setattr(pm, "run_as_admin", cancel)
    monkeypatch.setattr(w.p, "can_swap", lambda app: False)
    with pytest.raises(pm.PrivilegeCancelled):
        w.ctrl.install_update(w.ctrl.available_update())
    assert not w.work.exists() and version_of(w.app) == "1.5.0"


def test_dns_filter_is_restarted_from_the_new_app(world):
    w = world
    w.publish()
    exe = str(w.app / "Contents" / "MacOS" / "Snip")
    service = subprocess.Popen(["/bin/bash", "-c", 'exec -a "$0 --dns-service" sleep 600', exe])
    w.ctrl.install_update(w.ctrl.available_update())
    w.quit_and_wait()
    assert service.wait(timeout=5) == -15


def test_where_updating_is_not_possible(mac, monkeypatch):
    assert "source code" in mac.update_blocker()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(pm.platform, "machine", lambda: "arm64")
    for exe, word in (("/Applications/Snip.app/Contents/MacOS/Snip", None),
                      ("/private/var/folders/x/AppTranslocation/Y/d/Snip.app/Contents/MacOS/Snip", "Move Snip"),
                      ("/Volumes/Snip/Snip.app/Contents/MacOS/Snip", "Move Snip")):
        monkeypatch.setattr(sys, "executable", exe)
        assert (word in mac.update_blocker()) if word else mac.update_blocker() is None
    monkeypatch.setattr(sys, "executable", "/Applications/Snip.app/Contents/MacOS/Snip")
    monkeypatch.setattr(pm.platform, "machine", lambda: "x86_64")
    assert "Apple chip" in mac.update_blocker()
    assert os.path.basename(str(mac.extension_dir())) == "extension"
    assert mac.extension_dir().parent == Path.home() / "Library" / "Application Support" / "Snip"
