"""Lifetime statistics (stats.py): layers, roll-up, durability, recovery,
backups, migrations, export/import/reset, milestones and the recorder."""
import json
import os
import random
import sqlite3
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import stats

SHARED = Path(__file__).resolve().parents[1]
T0 = datetime(2026, 12, 9, 14, 20)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def db(tmp_path, clock):
    d = stats.StatsDB(tmp_path / "stats.db", now=clock)
    yield d
    try:
        d.close()
    except sqlite3.ProgrammingError:
        pass


def daily_sums(d):
    return d.q("SELECT COALESCE(SUM(dns_blocked),0), COALESCE(SUM(chrome_blocked),0), "
               "COALESCE(SUM(protected_seconds),0) FROM daily")[0]


def life_tuple(d):
    life = d.lifetime()
    return life["dns_blocked"], life["chrome_blocked"], life["protected_seconds"]


def fill(d, days=200, seed=1):
    """Random activity over `days` days ending at the clock's time."""
    rnd = random.Random(seed)
    now = d.now()
    for h in range(days * 24, 0, -5):
        when = now - timedelta(hours=h)
        d.record(dns={f"ads{rnd.randint(1, 30)}.example": rnd.randint(1, 9)},
                 chrome={f"t{rnd.randint(1, 10)}.example": rnd.randint(0, 4)},
                 protected_seconds=rnd.randint(0, 3600), when=when)


# ---------------------------------------------------------------------------
# Layers and totals
# ---------------------------------------------------------------------------

def test_record_fills_every_layer_in_one_go(db):
    assert db.record(dns={"a.com": 3, "b.com": 1}, chrome={"a.com": 2}, protected_seconds=60)
    life = db.lifetime()
    assert life["total_blocked"] == 6 and life["dns_blocked"] == 4 and life["chrome_blocked"] == 2
    assert life["protected_seconds"] == 60 and life["days_used"] == 1
    assert life["first_use"] == T0.isoformat(timespec="seconds")
    assert db.q("SELECT day, dns_blocked, chrome_blocked FROM daily") == [("2026-12-09", 4, 2)]
    assert db.q("SELECT hour, dns_blocked, chrome_blocked FROM hourly") == [("2026-12-09 14", 4, 2)]
    assert db.top_domains("All time") == [("a.com", 5), ("b.com", 1)]


def test_one_row_per_domain_updated_in_place(db, clock):
    for i in range(5):
        clock.t = T0 + timedelta(days=i)
        db.record(dns={"a.com": 1})
    assert db.q("SELECT COUNT(*), SUM(dns_blocked) FROM domains") == [(1, 5)]
    assert db.q("SELECT COUNT(*) FROM daily")[0][0] == 5


def test_lifetime_equals_sum_of_daily_rows(db):
    fill(db)
    assert life_tuple(db) == daily_sums(db)
    assert db.check_totals()
    assert db.lifetime()["total_blocked"] == sum(daily_sums(db)[:2])


def test_mismatched_lifetime_is_repaired_on_open(tmp_path, clock):
    d = stats.StatsDB(tmp_path / "stats.db", now=clock)
    d.record(dns={"a.com": 5})
    with d.tx() as c:
        c.execute("UPDATE lifetime SET dns_blocked = 999, total_blocked = 999")
    d.close()
    d2 = stats.StatsDB(tmp_path / "stats.db", now=clock)
    assert d2.lifetime()["total_blocked"] == 5
    d2.close()


def test_blocklist_updates_counted(db):
    db.add_blocklist_update()
    db.add_blocklist_update()
    assert db.lifetime()["blocklist_updates"] == 2


# ---------------------------------------------------------------------------
# Roll-up: hourly -> daily never changes totals
# ---------------------------------------------------------------------------

def test_rollup_never_changes_totals(db, clock):
    fill(db, days=200)
    life_before, daily_before = db.lifetime(), daily_sums(db)
    per_day_before = dict((d, (a, b, s)) for d, a, b, s in db.q(
        "SELECT day, SUM(dns_blocked), SUM(chrome_blocked), SUM(protected_seconds) FROM daily GROUP BY day"))
    top_before = db.top_domains("All time", limit=50)

    removed = db.rollup()
    assert removed > 0
    assert db.lifetime() == life_before
    assert daily_sums(db) == daily_before
    per_day_after = dict((d, (a, b, s)) for d, a, b, s in db.q(
        "SELECT day, SUM(dns_blocked), SUM(chrome_blocked), SUM(protected_seconds) FROM daily GROUP BY day"))
    assert per_day_after == per_day_before
    assert db.top_domains("All time", limit=50) == top_before
    # only the last 90 days of hourly detail remain
    oldest = db.q("SELECT MIN(hour) FROM hourly")[0][0]
    assert oldest >= (T0 - timedelta(days=stats.DETAIL_DAYS)).strftime("%Y-%m-%d 00")
    assert db.rollup() == 0  # idempotent


def test_rollup_fills_a_missing_daily_row_from_hourly(db):
    """Even hourly rows without their daily row (e.g. from an import) are
    folded in before removal, so the total can't drop."""
    old = (T0 - timedelta(days=120)).strftime("%Y-%m-%d")
    with db.tx() as c:
        c.execute("INSERT INTO hourly VALUES (?, ?, 7, 3, 60)", (old + " 10", db.origin))
        c.execute("INSERT INTO hourly VALUES (?, ?, 1, 0, 0)", (old + " 11", db.origin))
    db.rollup()
    assert db.q("SELECT dns_blocked, chrome_blocked, protected_seconds FROM daily WHERE day = ?",
                (old,)) == [(8, 3, 60)]
    assert db.lifetime()["total_blocked"] == 11
    assert db.check_totals()


# ---------------------------------------------------------------------------
# Durability
# ---------------------------------------------------------------------------

def test_survives_close_and_reopen(tmp_path, clock):
    d = stats.StatsDB(tmp_path / "stats.db", now=clock)
    fill(d, days=10)
    before = d.lifetime()
    d.close()
    d2 = stats.StatsDB(tmp_path / "stats.db", now=clock)
    assert d2.lifetime() == before
    assert d2.q("PRAGMA journal_mode")[0][0] == "wal"
    d2.close()


def _run_child(code: str, tmp_path: Path) -> int:
    script = tmp_path / "child.py"
    script.write_text(textwrap.dedent(code))
    return subprocess.run([sys.executable, str(script)], cwd=SHARED,
                          env={**os.environ, "PYTHONPATH": str(SHARED)}).returncode


def test_crash_mid_write_loses_only_the_unfinished_transaction(tmp_path):
    path = tmp_path / "stats.db"
    rc = _run_child(f"""
        import os, stats
        db = stats.StatsDB({str(path)!r})
        db.record(dns={{"kept.com": 5}})            # committed
        db.conn.execute("BEGIN IMMEDIATE")          # a write that never finishes
        db.conn.execute("UPDATE lifetime SET total_blocked = total_blocked + 1000")
        db.conn.execute("INSERT INTO daily VALUES ('2026-12-10', 'x', 1000, 0, 0)")
        os._exit(9)                                 # crash: no commit, no close
    """, tmp_path)
    assert rc == 9
    d = stats.StatsDB(path)
    assert stats.is_healthy(path)
    assert d.lifetime()["total_blocked"] == 5
    assert d.check_totals()
    d.close()


def test_committed_counts_survive_a_crash_without_close(tmp_path):
    path = tmp_path / "stats.db"
    rc = _run_child(f"""
        import os, stats
        db = stats.StatsDB({str(path)!r})
        for i in range(50):
            db.record(dns={{"a.com": 1}}, chrome={{"b.com": 2}}, protected_seconds=2)
        os._exit(3)                                  # the WAL was never checkpointed
    """, tmp_path)
    assert rc == 3
    d = stats.StatsDB(path)
    life = d.lifetime()
    assert (life["dns_blocked"], life["chrome_blocked"], life["protected_seconds"]) == (50, 100, 100)
    d.close()


def test_recorder_saves_every_few_seconds_and_on_stop(db):
    rec = stats.Recorder(db, interval=0.05, protected=lambda: True)
    rec.start()
    rec.add_dns("a.com")
    rec.add_dns("a.com")
    rec.add_chrome("b.com", 3)
    import time
    deadline = time.time() + 3
    while db.lifetime()["total_blocked"] < 5 and time.time() < deadline:
        time.sleep(0.02)
    assert db.lifetime()["total_blocked"] == 5  # flushed by the timer, before stop()
    rec.add_dns("c.com")
    rec.stop()
    assert db.lifetime()["total_blocked"] == 6


def test_recorder_ignores_sleep_gaps(db, monkeypatch):
    rec = stats.Recorder(db, interval=2, protected=lambda: True)
    rec._last_tick = 100.0
    times = iter([102.0, 5000.0, 5002.0])
    monkeypatch.setattr(stats.time, "monotonic", lambda: next(times))
    assert rec._protected_seconds() == 2   # a normal tick
    assert rec._protected_seconds() == 7   # ~83 min gap = the computer slept: capped
    rec.protected = lambda: False
    assert rec._protected_seconds() == 0   # protection off: nothing counted


# ---------------------------------------------------------------------------
# Integrity check, recovery and backups
# ---------------------------------------------------------------------------

def test_corrupt_database_is_set_aside_and_user_told(tmp_path, clock):
    path = tmp_path / "stats.db"
    path.write_bytes(b"this is not a database" * 100)
    d = stats.StatsDB(path, now=clock)
    corrupt = list(tmp_path.glob("stats.corrupt-*.db"))
    assert len(corrupt) == 1 and corrupt[0].name == "stats.corrupt-2026-12-09-142000.db"
    assert corrupt[0].read_bytes().startswith(b"this is not a database")  # never deleted
    notice = d.take_notice()
    assert "damaged" in notice and corrupt[0].name in notice
    assert d.take_notice() is None  # shown once
    assert d.lifetime()["total_blocked"] == 0
    d.close()


def test_corrupt_database_continues_from_healthy_backup(tmp_path, clock):
    path = tmp_path / "stats.db"
    d = stats.StatsDB(path, now=clock)
    d.record(dns={"a.com": 40})
    d.backup_if_due()
    d.record(dns={"a.com": 2})  # after the backup: will be missing
    d.close()
    with open(path, "r+b") as f:  # damage a page in the middle of the file
        f.seek(4096 + 100)
        f.write(b"\xff" * 2000)
    for extra in ("-wal", "-shm"):
        Path(str(path) + extra).unlink(missing_ok=True)
    if stats.is_healthy(path):
        path.write_bytes(b"garbage" * 1000)
    d2 = stats.StatsDB(path, now=clock)
    assert d2.lifetime()["total_blocked"] == 40
    assert "backup" in d2.take_notice()
    assert list(tmp_path.glob("stats.corrupt-*.db"))
    d2.close()


def test_backup_once_a_day_and_usable(db, clock, tmp_path):
    db.record(dns={"a.com": 7})
    assert db.backup_if_due()
    assert not db.backup_if_due()  # same day
    assert stats.is_healthy(db.backup_path())
    b = sqlite3.connect(db.backup_path())
    assert b.execute("SELECT total_blocked FROM lifetime").fetchone() == (7,)
    b.close()
    clock.t = T0 + timedelta(days=1)
    assert db.backup_if_due()


def test_backup_while_another_connection_writes(db, tmp_path):
    other = stats.StatsDB(db.path, now=db.now)
    other.record(dns={"x.com": 3})
    assert db.backup_if_due(force=True)
    other.record(dns={"x.com": 3})
    assert stats.is_healthy(db.backup_path())
    other.close()


# ---------------------------------------------------------------------------
# Schema versions and migrations
# ---------------------------------------------------------------------------

def test_migration_from_schema_1_keeps_everything(tmp_path, clock):
    path = tmp_path / "stats.db"
    c = sqlite3.connect(path, isolation_level=None)
    assert stats.migrate(c, target=1) == 1  # an "old app" database
    c.execute("INSERT INTO meta VALUES ('db_id', 'old')")
    c.execute("INSERT INTO origins VALUES ('old', '2025-01-01T08:00:00', 3)")
    c.execute("INSERT INTO lifetime (id, total_blocked, dns_blocked, chrome_blocked, protected_seconds,"
              " first_use, blocklist_updates) VALUES (1, 15, 10, 5, 900, '2025-01-01T08:00:00', 3)")
    c.execute("INSERT INTO daily VALUES ('2025-01-01', 'old', 10, 5, 900)")
    c.execute("INSERT INTO domains VALUES ('a.com', 'old', 10, 5, '2025-01-01', '2025-01-01')")
    c.close()

    d = stats.StatsDB(path, now=clock)
    assert stats.schema_version(d.conn) == stats.SCHEMA_VERSION == 2
    life = d.lifetime()
    assert life["total_blocked"] == 15 and life["first_use"] == "2025-01-01T08:00:00"
    assert life["blocklist_updates"] == 3
    assert d.top_domains("All time") == [("a.com", 15)]
    d.record(dns={"a.com": 1})  # the new tables work
    assert d.q("SELECT COUNT(*) FROM domain_hourly")[0][0] == 1
    d.close()


def test_every_version_has_a_migration():
    assert sorted(stats.MIGRATIONS) == list(range(1, stats.SCHEMA_VERSION + 1))


def test_newer_schema_is_refused_not_wiped(tmp_path):
    path = tmp_path / "stats.db"
    c = sqlite3.connect(path, isolation_level=None)
    stats.migrate(c)
    c.execute("UPDATE schema_version SET version = 99")
    c.close()
    with pytest.raises(stats.StatsError, match="newer"):
        stats.StatsDB(path)
    c = sqlite3.connect(path)
    assert c.execute("SELECT version FROM schema_version").fetchone() == (99,)
    c.close()


# ---------------------------------------------------------------------------
# Export, import, reset
# ---------------------------------------------------------------------------

def test_export_reset_import_gives_back_the_same_totals(db, tmp_path):
    fill(db, days=120)
    db.add_blocklist_update()
    before = db.lifetime()
    top_before = db.top_domains("All time", limit=50)
    week_before = db.period_totals("7 days")
    files = db.export_files(tmp_path / "export")
    assert sorted(f.name for f in files) == ["daily.csv", "domains.csv", "statistics.json"]

    db.reset()
    assert db.lifetime()["total_blocked"] == 0

    data = json.loads((tmp_path / "export" / "statistics.json").read_text())
    result = db.import_data(data)
    after = db.lifetime()
    assert result["added"] == before["total_blocked"]
    for key in ("total_blocked", "dns_blocked", "chrome_blocked", "protected_seconds",
                "first_use", "blocklist_updates", "days_used"):
        assert after[key] == before[key], key
    assert db.top_domains("All time", limit=50) == top_before
    assert db.period_totals("7 days") == week_before
    assert db.check_totals()


def test_import_twice_never_double_counts(db, tmp_path):
    fill(db, days=20)
    data = db.export_data()
    total = db.lifetime()["total_blocked"]
    assert db.import_data(data)["added"] == 0  # its own export
    assert db.import_data(json.loads(json.dumps(data)))["added"] == 0
    assert db.lifetime()["total_blocked"] == total


def test_import_from_another_computer_adds_up(tmp_path, clock):
    a = stats.StatsDB(tmp_path / "a.db", now=clock)
    b = stats.StatsDB(tmp_path / "b.db", now=clock)
    a.record(dns={"x.com": 10})
    b.record(dns={"x.com": 4}, chrome={"y.com": 1})
    a.import_data(b.export_data())
    assert a.lifetime()["total_blocked"] == 15
    assert a.top_domains("All time") == [("x.com", 14), ("y.com", 1)]
    # Exported again from A and imported into B: B's own rows aren't counted twice.
    b.import_data(a.export_data())
    assert b.lifetime()["total_blocked"] == 15
    a.close()
    b.close()


def test_import_rejects_bad_files_without_changing_anything(db):
    db.record(dns={"a.com": 2})
    for bad in ({}, {"app": "Other"}, {"app": "Snip", "kind": "statistics", "format": 9},
                {"app": "Snip", "kind": "statistics", "format": 1,
                 "daily": [{"day": "2026-12-09", "origin": "o", "dns_blocked": -5,
                            "chrome_blocked": 0, "protected_seconds": 0}]},
                {"app": "Snip", "kind": "statistics", "format": 1,
                 "domains": [{"domain": "Bad Domain!", "origin": "o", "dns_blocked": 1,
                              "chrome_blocked": 0, "first_seen": "x", "last_seen": "x"}]}):
        with pytest.raises(ValueError):
            db.import_data(bad)
    assert db.lifetime()["total_blocked"] == 2


def test_csv_export_contents(db, tmp_path):
    db.record(dns={"a.com": 3}, chrome={"b.com": 1}, protected_seconds=7200)
    db.export_files(tmp_path)
    daily = (tmp_path / "daily.csv").read_text().splitlines()
    assert daily[0] == "day,blocked_total,blocked_dns_filter,blocked_chrome,protected_hours"
    assert daily[1] == "2026-12-09,4,3,1,2.0"
    domains = (tmp_path / "domains.csv").read_text().splitlines()
    assert domains[1].startswith("a.com,3,3,0,")


def test_reset_erases_everything_and_starts_fresh(db, clock):
    fill(db, days=5)
    old_origin = db.origin
    clock.t = T0 + timedelta(days=3)
    db.reset()
    life = db.lifetime()
    assert life["total_blocked"] == 0 and life["days_used"] == 0 and life["blocklist_updates"] == 0
    assert life["first_use"] == clock.t.isoformat(timespec="seconds")
    assert db.origin != old_origin
    assert db.top_domains("All time") == []


def test_chrome_batch_counted_once(db):
    assert db.record(chrome={"a.com": 4}, batch_id="batch-0001")
    assert not db.record(chrome={"a.com": 4}, batch_id="batch-0001")
    assert db.lifetime()["chrome_blocked"] == 4


# ---------------------------------------------------------------------------
# Periods, grouping, top domains, milestones
# ---------------------------------------------------------------------------

def test_periods_group_automatically(db, clock):
    fill(db, days=800)
    for period, bucket, max_bars in (("24 hours", "hour", 25), ("7 days", "day", 8),
                                     ("30 days", "day", 31), ("1 year", "week", 54),
                                     ("All time", "month", 30)):
        got, rows = db.series(period)
        assert got == bucket, period
        assert 0 < len(rows) <= max_bars, (period, len(rows))
    _, rows = db.series("All time")
    assert sum(a + b for _, a, b in rows) == db.lifetime()["total_blocked"]


def test_all_time_for_a_new_install_is_short(db):
    db.record(dns={"a.com": 1})
    bucket, rows = db.series("All time")
    assert bucket == "hour" and sum(r[1] for r in rows) == 1


def test_top_domains_all_time_uses_lifetime_counts(db, clock):
    clock.t = T0 - timedelta(days=200)
    db.record(dns={"old.com": 100})
    clock.t = T0
    db.record(dns={"new.com": 5})
    db.rollup()  # old hourly detail is gone...
    assert db.top_domains("24 hours") == [("new.com", 5)]
    assert db.top_domains("All time") == [("old.com", 100), ("new.com", 5)]  # ...lifetime isn't


def test_milestones_reported_once(db):
    db.record(dns={"a.com": 99})
    assert db.pending_milestone() is None
    db.record(dns={"a.com": 1})
    assert db.pending_milestone() == 100
    db.mark_milestones_shown()
    assert db.pending_milestone() is None
    db.record(dns={"a.com": 20_000})
    assert db.pending_milestone() == 10_000  # the highest new one
    db.mark_milestones_shown()
    db.record(dns={"a.com": 1})
    assert db.pending_milestone() is None


def test_imported_milestones_are_not_announced(db, tmp_path, clock):
    other = stats.StatsDB(tmp_path / "o.db", now=clock)
    other.record(dns={"a.com": 5000})
    db.import_data(other.export_data())
    assert db.pending_milestone() is None
    other.close()


def test_blocked_today_counts_only_today(db, clock):
    assert db.blocked_today() == 0
    clock.t = T0 - timedelta(days=1)
    db.record(dns={"a.com": 50})
    clock.t = T0
    db.record(dns={"a.com": 3}, chrome={"b.com": 4})
    assert db.blocked_today() == 7
