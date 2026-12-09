"""Upgrading from MyAdBlocker (the name before v1.1.0) to Snip: nothing may be
lost and the hosts file must never end up with two sections."""
import fcntl
import hashlib
import json
from pathlib import Path

import pytest

import hosts_manager as hm
import legacy
import migration
import settings as settings_mod
import stats
from conftest import ORIGINAL

OLD_SECTION = ("# >>> MyAdBlocker START\n"
               "# Managed by MyAdBlocker. Do not edit by hand; changes are overwritten.\n"
               "# 2 domains blocked\n"
               "0.0.0.0 old-ads.example.com\n"
               "0.0.0.0 old-tracker.example.net\n"
               "# >>> MyAdBlocker END\n")
OLD_HOSTS = ORIGINAL + OLD_SECTION
USER_LINE_AFTER = "192.168.1.5 printer.home\n"


def sections(text):
    return hm.find_sections(hm.split_lines(text))


# ---------------------------------------------------------------------------
# Hosts file markers
# ---------------------------------------------------------------------------

def test_old_section_is_recognised_as_ours():
    assert hm.is_protection_active(OLD_HOSTS)
    assert hm.has_legacy_section(OLD_HOSTS)
    assert hm.section_domains(OLD_HOSTS) == ["old-ads.example.com", "old-tracker.example.net"]


def test_old_section_replaced_by_one_new_section_in_place():
    text = OLD_HOSTS + USER_LINE_AFTER
    new, count = hm.compute_new_hosts(text, ["ads.example.com"], [], enabled=True)
    assert count == 1
    assert "MyAdBlocker" not in new
    assert new.count(hm.MARK_START) == 1 and new.count(hm.MARK_END) == 1
    assert len(sections(new)) == 1
    # user lines before and after are untouched, and the section sits where the old one was
    assert new.startswith(ORIGINAL + hm.MARK_START)
    assert new.endswith(hm.MARK_END + "\n" + USER_LINE_AFTER)
    assert hm.section_domains(new) == ["ads.example.com"]


def test_old_and_new_sections_together_become_one():
    both = OLD_HOSTS + hm.build_section(["x.example.com"])[0] + USER_LINE_AFTER
    assert len(sections(both)) == 2
    new, _ = hm.compute_new_hosts(both, ["ads.example.com"], [], enabled=True)
    assert len(sections(new)) == 1 and "MyAdBlocker" not in new
    assert new == ORIGINAL + hm.build_section(["ads.example.com"])[0] + USER_LINE_AFTER
    off, _ = hm.compute_new_hosts(both, [], [], enabled=False)
    assert off == ORIGINAL + USER_LINE_AFTER


def test_turning_off_removes_old_section_exactly():
    off, count = hm.compute_new_hosts(OLD_HOSTS + USER_LINE_AFTER, [], [], enabled=False)
    assert count == 0 and off == ORIGINAL + USER_LINE_AFTER


def test_old_section_with_crlf():
    crlf = (ORIGINAL + OLD_SECTION).replace("\n", "\r\n")
    new, _ = hm.compute_new_hosts(crlf, ["ads.example.com"], [], enabled=True)
    assert "\r\n" in new and "\n" not in new.replace("\r\n", "") and "MyAdBlocker" not in new


@pytest.mark.parametrize("broken", [
    ORIGINAL + "# >>> MyAdBlocker START\n0.0.0.0 a.com\n",                        # no END
    ORIGINAL + "# >>> MyAdBlocker END\n0.0.0.0 a.com\n# >>> MyAdBlocker START\n",  # END first
    OLD_HOSTS + OLD_SECTION,                                                       # two old sections
    ORIGINAL + "# >>> MyAdBlocker START\n# >>> Snip START\n# >>> Snip END\n# >>> MyAdBlocker END\n",
])
def test_damaged_old_markers_are_refused(broken):
    with pytest.raises(hm.HostsFormatError):
        hm.compute_new_hosts(broken, ["a.com"], [], enabled=True)


# ---------------------------------------------------------------------------
# Through the controller: on, off, restore, uninstall
# ---------------------------------------------------------------------------

@pytest.fixture
def old_install(plat, sandbox):
    """A hosts file and backup exactly as MyAdBlocker 1.0 left them."""
    sandbox.with_name("hosts.myadblocker.bak").write_text(ORIGINAL)
    sandbox.write_text(OLD_HOSTS + USER_LINE_AFTER)
    import blocklists
    blocklists.save_cache(["ads.example.com"])
    return sandbox


def test_enable_replaces_old_section_and_adopts_old_backup(plat, old_install):
    from controller import Controller
    Controller().apply(True)
    text = old_install.read_text()
    assert len(sections(text)) == 1 and "MyAdBlocker" not in text
    new_bk, old_bk = old_install.with_name("hosts.snip.bak"), old_install.with_name("hosts.myadblocker.bak")
    assert new_bk.read_text() == ORIGINAL  # the TRUE original, not the file with the old section
    assert old_bk.read_text() == ORIGINAL  # old backup kept


def test_disable_removes_old_section(plat, old_install):
    from controller import Controller
    Controller().apply(False)
    assert old_install.read_text() == ORIGINAL + USER_LINE_AFTER


def test_restore_uses_old_backup_when_it_is_the_only_one(plat, old_install):
    from controller import Controller
    ctrl = Controller()
    assert plat.has_backup() and not plat.backup_path().exists()
    ctrl.restore_original()
    assert old_install.read_text() == ORIGINAL


def test_uninstall_removes_old_section(plat, old_install):
    from controller import Controller
    done = Controller().uninstall_cleanup()
    assert "removed the Snip section from the hosts file" in done
    assert old_install.read_text() == ORIGINAL + USER_LINE_AFTER


def test_uninstall_with_damaged_old_markers_restores_old_backup(plat, old_install):
    from controller import Controller
    old_install.write_text(ORIGINAL + "# >>> MyAdBlocker START\n0.0.0.0 a.com\n")
    Controller().uninstall_cleanup()
    assert old_install.read_text() == ORIGINAL


def test_new_backup_preferred_over_old(plat, sandbox):
    sandbox.with_name("hosts.myadblocker.bak").write_text("OLD\n")
    sandbox.with_name("hosts.snip.bak").write_text("NEW\n")
    assert plat.existing_backup().name == "hosts.snip.bak"
    plat.write_hosts("x\n")
    assert sandbox.with_name("hosts.snip.bak").read_text() == "NEW\n"


def test_fresh_install_backs_up_current_file(plat, sandbox):
    plat.write_hosts("x\n")
    assert plat.backup_path().read_text() == ORIGINAL
    assert not plat.legacy_backup_path().exists()


def test_old_hosts_env_var_still_works(plat, tmp_path, monkeypatch):
    monkeypatch.delenv("SNIP_HOSTS", raising=False)
    monkeypatch.setenv("MYADBLOCKER_HOSTS", str(tmp_path / "old-env-hosts"))
    assert plat.hosts_path() == tmp_path / "old-env-hosts"
    monkeypatch.setenv("SNIP_HOSTS", str(tmp_path / "new-env-hosts"))
    assert plat.hosts_path() == tmp_path / "new-env-hosts"  # the new name wins


# ---------------------------------------------------------------------------
# Data folder
# ---------------------------------------------------------------------------

def _digest(folder: Path) -> dict:
    """Every file's content. (-shm is SQLite's shared-memory index, rebuilt
    from the -wal file; it isn't data, so only its existence is compared.)"""
    return {p.name: "shm" if p.name.endswith("-shm") else hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.iterdir()) if p.is_file()}


@pytest.fixture
def old_data(plat):
    """MyAdBlocker's folder with settings, statistics (some still in the WAL),
    a backup of the statistics and the blocklist cache."""
    old = plat.legacy_data_dir()
    old.mkdir(parents=True)
    (old / "settings.json").write_text(json.dumps({
        "protection_enabled": True, "allowlist": ["keep.example.org"], "theme": "dark",
        "sources": {"stevenblack": True, "adguard": True, "oisd_small": False}}))
    (old / "blocklist_cache.txt").write_text("ads.example.com\ntracker.example.net\n")
    db = stats.StatsDB(old / "stats.db")
    db.record(dns={"a.com": 40}, chrome={"b.com": 2}, protected_seconds=3600)
    db.add_blocklist_update()
    db.backup_if_due(force=True)
    db.conn.execute("PRAGMA wal_autocheckpoint=0")
    db.record(dns={"a.com": 5})       # committed, but only in stats.db-wal so far
    life = db.lifetime()
    assert (old / "stats.db-wal").stat().st_size > 0
    yield old, life                   # left open, like an app that was killed
    db.conn.close()


def test_data_folder_copied_and_totals_unchanged(plat, old_data):
    old, life = old_data
    before = _digest(old)
    messages = migration.migrate_data(plat)
    new = plat.data_dir()
    assert new.name == "Snip" and new != old
    assert len(messages) == 1 and "settings.json" in messages[0] and "stats.db" in messages[0]

    s = settings_mod.load()
    assert s["allowlist"] == ["keep.example.org"] and s["theme"] == "dark" and s["protection_enabled"]
    assert s["sources"]["adguard"] is True
    assert (new / "blocklist_cache.txt").read_text() == (old / "blocklist_cache.txt").read_text()
    db = stats.open_db(new)
    assert db.lifetime() == life        # every count, including the ones only in the WAL
    assert db.check_totals()
    db.close()
    assert (new / "stats.backup.db").exists() and stats.is_healthy(new / "stats.backup.db")
    assert (new / migration.MARKER).exists()

    # The old folder is left exactly as it was (no -wal/-shm created either).
    assert _digest(old) == before


def test_data_migration_runs_once_and_never_overwrites(plat, old_data):
    old, _ = old_data
    migration.migrate_data(plat)
    new = plat.data_dir()
    s = settings_mod.load()
    s["theme"] = "light"
    settings_mod.save(s)
    (old / "settings.json").write_text(json.dumps({"theme": "dark", "allowlist": ["changed.org"]}))
    assert migration.migrate_data(plat) == []
    assert settings_mod.load()["theme"] == "light"


def test_cleanly_closed_old_database_gets_no_new_files(plat, tmp_path):
    old = plat.legacy_data_dir()
    old.mkdir(parents=True)
    db = stats.StatsDB(old / "stats.db")
    db.record(dns={"a.com": 3})
    db.close()                        # a clean quit: no -wal/-shm left
    before = sorted(p.name for p in old.iterdir())
    migration.migrate_data(plat)
    assert sorted(p.name for p in old.iterdir()) == before
    new_db = stats.open_db(plat.data_dir())
    assert new_db.lifetime()["total_blocked"] == 3
    new_db.close()


def test_no_old_folder_means_nothing_to_do(plat):
    assert migration.migrate_data(plat) == []
    assert not plat.legacy_data_dir().exists()


def test_new_folder_with_own_data_is_left_alone(plat, old_data):
    new = plat.data_dir()
    (new / "settings.json").write_text(json.dumps({"theme": "light"}))
    assert migration.migrate_data(plat) == []
    assert not (new / "stats.db").exists()


def test_service_with_its_own_data_dir_skips_migration(plat, old_data, monkeypatch, tmp_path):
    monkeypatch.setenv("SNIP_DATA_DIR", str(tmp_path / "service"))
    assert migration.migrate_data(plat) == []


def test_damaged_old_stats_copied_raw_and_set_aside_by_snip(plat, old_data):
    old, _ = old_data
    (old / "stats.db").write_bytes(b"garbage" * 500)
    (old / "stats.db-wal").write_bytes(b"")
    migration.migrate_data(plat)
    db = stats.open_db(plat.data_dir())  # recovered from the copied backup
    assert "damaged" in db.take_notice()
    assert db.lifetime()["total_blocked"] == 42
    db.close()


# ---------------------------------------------------------------------------
# Old instance, old app, start at login, old exports
# ---------------------------------------------------------------------------

def test_running_old_copy_is_detected(plat):
    old = plat.legacy_data_dir()
    assert not plat.legacy_instance_running()      # no old folder at all
    old.mkdir(parents=True)
    lock = open(old / "app.lock", "a+")
    assert not plat.legacy_instance_running()      # lock file, nobody holding it
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert plat.legacy_instance_running()          # the old app holds it
    lock.close()
    assert not plat.legacy_instance_running()


def test_old_app_note_shown_once(plat, tmp_path, monkeypatch):
    app = tmp_path / "Applications" / "MyAdBlocker.app"
    monkeypatch.setattr(plat, "legacy_app_paths", lambda: [app])
    s = {"legacy_app_notice_shown": False}
    assert migration.old_app_message(plat, s) is None  # not installed
    app.mkdir(parents=True)
    msg = migration.old_app_message(plat, s)
    assert "Snip" in msg and str(app) in msg and "Bin" in msg
    s["legacy_app_notice_shown"] = True
    assert migration.old_app_message(plat, s) is None


def test_autostart_migration_turns_setting_on(plat, monkeypatch):
    s = {"start_at_login": False}
    monkeypatch.setattr(plat, "migrate_legacy_autostart", lambda: True)
    assert migration.migrate_autostart(plat, s) and s["start_at_login"]
    monkeypatch.setattr(plat, "migrate_legacy_autostart", lambda: False)
    s = {"start_at_login": False}
    assert not migration.migrate_autostart(plat, s) and not s["start_at_login"]


def test_autostart_migration_failure_never_blocks_startup(plat, monkeypatch):
    def boom():
        raise RuntimeError("launchctl exploded")
    monkeypatch.setattr(plat, "migrate_legacy_autostart", boom)
    assert migration.migrate_autostart(plat, {}) is False


def test_old_statistics_export_still_imports(tmp_path):
    db = stats.StatsDB(tmp_path / "a.db")
    db.record(dns={"a.com": 7})
    data = db.export_data()
    assert data["app"] == "Snip"
    data["app"] = legacy.OLD_NAME  # as exported by MyAdBlocker
    other = stats.StatsDB(tmp_path / "b.db")
    assert other.import_data(data)["added"] == 7
    db.close()
    other.close()


def test_legacy_names_live_in_one_module():
    """Only legacy.py (plus comments) should carry the old identifiers."""
    shared = Path(__file__).resolve().parents[1]
    for path in shared.glob("*.py"):
        if path.name == "legacy.py":
            continue
        code = [ln.split("#", 1)[0] for ln in path.read_text().splitlines()]
        for ln in code:
            for old in ("com.myadblocker", "myadblocker.bak", '"MYADBLOCKER_'):
                assert old not in ln, f"{path.name}: {ln.strip()}"
