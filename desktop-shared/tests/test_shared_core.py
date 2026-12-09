"""Tests for the shared, OS-independent code: safe hosts writing through the
platform interface, the controller, blocklist parsing/merging, settings and
the single-instance helper. Everything runs against temp files."""
import os
import sys

import pytest

import blocklists
import hosts_manager as hm
import platform_base
import settings as settings_mod
import single_instance
from conftest import ORIGINAL, TempPlatform


# ---------------------------------------------------------------------------
# Writing the hosts file through the platform interface
# ---------------------------------------------------------------------------

def test_write_creates_backup_once_and_restore(plat, sandbox):
    new, _ = hm.compute_new_hosts(ORIGINAL, ["ads.com"], [], True)
    plat.write_hosts(new)
    assert sandbox.read_text() == new
    bk = plat.backup_path()
    assert bk.name == "hosts.myadblocker.bak" and bk.read_text() == ORIGINAL

    # A second write must NOT overwrite the original backup.
    new2, _ = hm.compute_new_hosts(new, ["other.com"], [], True)
    plat.write_hosts(new2)
    assert bk.read_text() == ORIGINAL

    plat.restore_backup()
    assert sandbox.read_text() == ORIGINAL
    # no temp files left behind
    assert sorted(p.name for p in sandbox.parent.iterdir()) == ["hosts", "hosts.myadblocker.bak"]


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX permission bits")
def test_write_keeps_permissions(plat, sandbox):
    os.chmod(sandbox, 0o640)
    plat.write_hosts(ORIGINAL + "# x\n")
    assert (os.stat(sandbox).st_mode & 0o777) == 0o640


def test_odd_bytes_survive_round_trip(plat, sandbox):
    raw = b"127.0.0.1 localhost\n# caf\xe9 latin-1 comment\n"
    sandbox.write_bytes(raw)
    new, _ = hm.compute_new_hosts(plat.read_hosts(), ["ads.com"], [], True)
    plat.write_hosts(new)
    off, _ = hm.compute_new_hosts(plat.read_hosts(), [], [], False)
    plat.write_hosts(off)
    assert sandbox.read_bytes() == raw


def test_restore_without_backup_raises(plat, sandbox):
    with pytest.raises(FileNotFoundError):
        plat.restore_backup()


def test_reverted_write_is_detected(plat, sandbox, monkeypatch):
    """If security software puts the old file back, we must not claim success."""
    real = plat.direct_write

    def write_then_revert(path, data):
        real(path, data)
        path.write_text(ORIGINAL)  # "antivirus" restores the old content

    monkeypatch.setattr(plat, "direct_write", write_then_revert)
    with pytest.raises(platform_base.HostsVerifyError):
        plat.write_hosts(ORIGINAL + "0.0.0.0 ads.com\n")


def test_failed_replace_leaves_hosts_untouched(plat, sandbox, monkeypatch):
    monkeypatch.setattr(plat, "replace_with_retry",
                        lambda *a, **k: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(PermissionError):
        plat.write_hosts(ORIGINAL + "0.0.0.0 ads.com\n")
    assert sandbox.read_text() == ORIGINAL
    assert not [p for p in sandbox.parent.iterdir() if p.name.startswith("myadblocker-")]


def test_resource_path_prefers_app_dir_then_shared(tmp_path):
    app = tmp_path / "app"
    (app / "assets").mkdir(parents=True)
    (app / "assets" / "only-in-app.png").write_bytes(b"x")
    p = platform_base.Platform(app_dir=app)
    assert p.resource_path("assets/only-in-app.png") == app / "assets" / "only-in-app.png"
    assert p.resource_path("assets/mark.png") == platform_base.SHARED_DIR / "assets" / "mark.png"


def test_current_requires_install():
    platform_base._current = None
    with pytest.raises(RuntimeError):
        platform_base.current()


# ---------------------------------------------------------------------------
# Controller (end to end with a temp hosts file + temp settings)
# ---------------------------------------------------------------------------

def test_controller_enable_disable_allowlist(plat, sandbox, monkeypatch):
    from controller import Controller

    blocklists.save_cache(["ads.example.com", "tracker.net", "cdn.good.org"])
    ctrl = Controller()
    ctrl.settings["allowlist"] = ["good.org"]
    ctrl.settings["custom_block"] = ["mine.example"]

    assert ctrl.apply(True) == 3
    text = sandbox.read_text()
    assert text.startswith(ORIGINAL)
    assert hm.section_domains(text) == ["ads.example.com", "mine.example", "tracker.net"]
    assert ctrl.status()["protected"] and ctrl.status()["blocked_count"] == 3

    # Re-applying the same state must not rewrite (no extra password/UAC prompt).
    calls = []
    real_write = plat.write_hosts
    monkeypatch.setattr(plat, "write_hosts", lambda c: (calls.append(c), real_write(c)))
    ctrl.apply(True)
    assert calls == []

    ctrl.apply(False)
    assert len(calls) == 1
    assert sandbox.read_text() == ORIGINAL
    assert not ctrl.status()["protected"]


def test_controller_refuses_broken_markers(plat, sandbox):
    from controller import Controller

    broken = ORIGINAL + hm.MARK_START + "\n0.0.0.0 x.com\n"  # no END marker
    sandbox.write_text(broken)
    with pytest.raises(hm.HostsFormatError):
        Controller().apply(True)
    assert sandbox.read_text() == broken  # untouched


def test_uninstall_cleanup_removes_section_keeps_user_edits(plat, sandbox):
    from controller import Controller

    blocklists.save_cache(["ads.example.com"])
    ctrl = Controller()
    ctrl.apply(True)
    # The user adds a line of their own after installing.
    sandbox.write_text(sandbox.read_text() + "10.0.0.9 later.lan\n")
    done = ctrl.uninstall_cleanup()
    assert "removed the MyAdBlocker section from the hosts file" in done
    assert sandbox.read_text() == ORIGINAL + "10.0.0.9 later.lan\n"


def test_uninstall_cleanup_falls_back_to_backup(plat, sandbox):
    from controller import Controller

    ctrl = Controller()
    blocklists.save_cache(["ads.example.com"])
    ctrl.apply(True)  # creates the backup
    sandbox.write_text(ORIGINAL + hm.MARK_START + "\n")  # damaged markers
    done = ctrl.uninstall_cleanup()
    assert done == ["restored the original hosts file from the backup"]
    assert sandbox.read_text() == ORIGINAL


# ---------------------------------------------------------------------------
# Blocklists: parsing and merging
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


def test_update_merges_dedupes_and_survives_one_failure(monkeypatch):
    lists = {
        blocklists.SOURCES_BY_ID["stevenblack"].url: "0.0.0.0 a.com\n0.0.0.0 shared.com\n",
        blocklists.SOURCES_BY_ID["adguard"].url: "||b.com^\n||shared.com^\n",
    }

    def fake_download(url, progress=None):
        if url not in lists:
            raise OSError("network down")
        return lists[url]

    monkeypatch.setattr(blocklists, "download", fake_download)
    seen = []
    r = blocklists.update(["stevenblack", "adguard", "oisd_small"],
                          progress=lambda f, m: seen.append(f))
    assert r.domains == {"a.com", "b.com", "shared.com"}
    assert r.per_source == {"stevenblack": 2, "adguard": 2}
    assert set(r.errors) == {"oisd_small"}
    assert seen[-1] == 1.0


def test_update_raises_when_every_source_fails(monkeypatch):
    monkeypatch.setattr(blocklists, "download",
                        lambda url, progress=None: (_ for _ in ()).throw(OSError("offline")))
    with pytest.raises(OSError):
        blocklists.update(["stevenblack"])


def test_cache_round_trip(plat):
    blocklists.save_cache(["b.com", "a.com"])
    assert blocklists.load_cache() == ["a.com", "b.com"]


# ---------------------------------------------------------------------------
# Settings and single instance
# ---------------------------------------------------------------------------

def test_settings_defaults_and_corrupt_file(plat):
    assert settings_mod.load()["sources"]["stevenblack"] is True
    path = settings_mod.settings_path()
    path.write_text("{not json")
    data = settings_mod.load()
    assert data == settings_mod.DEFAULTS
    assert path.with_suffix(".corrupt.json").exists()


def test_settings_save_load(plat):
    data = settings_mod.load()
    data["allowlist"] = ["example.com"]
    settings_mod.save(data)
    assert settings_mod.load()["allowlist"] == ["example.com"]


def test_instance_lock_is_exclusive(tmp_path):
    first = TempPlatform(tmp_path)
    second = TempPlatform(tmp_path)
    assert first.acquire_instance_lock()
    assert not second.acquire_instance_lock()


def test_second_copy_asks_first_to_show(tmp_path):
    import threading
    shown = threading.Event()
    server = single_instance.InstanceServer(tmp_path)
    server.start(shown.set)
    try:
        assert single_instance.notify_running(tmp_path)
        assert shown.wait(3)
    finally:
        server.close()
    assert not single_instance.notify_running(tmp_path)  # nobody listening now
