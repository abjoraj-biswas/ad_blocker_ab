"""
stats.py: lifetime statistics, kept only on this computer in one SQLite file.

    <data dir>/stats.db           the statistics (never uploaded anywhere)
    <data dir>/stats.backup.db    automatic copy, refreshed once a day
    <data dir>/stats.corrupt-*.db a damaged database, set aside (never deleted)

Nothing is ever deleted automatically. To stay small forever, data is kept
in layers:

    lifetime       one row: totals since first use (a cache of the sums below,
                   updated in the SAME transaction as the detail rows)
    daily          one row per day: kept forever
    domains        one row per blocked domain: lifetime counts, kept forever
    hourly         per-hour detail for the last 90 days; older hours are rolled
    domain_hourly  up (see rollup()) and then removed, so no total is ever lost

Where the counts come from:
    dns      the local DNS filter: blocked DNS lookups from every app
    chrome   the Chrome extension, via native messaging: blocked requests
    protected_seconds: time protection was on while Snip was running

Every row also carries an `origin`: the id of the database that recorded it.
That makes import safe: rows are merged per (key, origin) with MAX, so
importing the same export twice, or an export of this same database, never
double-counts, while stats from another computer (another origin) add up.

Durability: WAL mode, synchronous=FULL, and every write is one transaction,
so counts survive the app being closed, crashing or the computer restarting.
Several processes (the app, the DNS filter service, the Chrome bridge) can
write at the same time; SQLite serialises them.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import legacy
from typing import Callable, Iterable, Iterator

log = logging.getLogger(__name__)

DB_NAME = "stats.db"
BACKUP_NAME = "stats.backup.db"
SCHEMA_VERSION = 2
EXPORT_FORMAT = 1
DETAIL_DAYS = 90  # hourly detail kept this long, then rolled up
MILESTONES = (100, 1_000, 10_000, 100_000, 250_000, 500_000, 1_000_000, 2_500_000,
              5_000_000, 10_000_000, 25_000_000, 50_000_000, 100_000_000, 1_000_000_000)

DAY_FMT = "%Y-%m-%d"
HOUR_FMT = "%Y-%m-%d %H"
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HOUR_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}$")
_DOMAIN_RE = re.compile(r"^[a-z0-9_.-]{1,253}$")

PERIODS = {  # label -> length (None = all time)
    "24 hours": timedelta(hours=24),
    "7 days": timedelta(days=7),
    "30 days": timedelta(days=30),
    "1 year": timedelta(days=365),
    "All time": None,
}


class StatsError(Exception):
    """A statistics file couldn't be used (shown to the user)."""


# ---------------------------------------------------------------------------
# Schema + migrations. Never edit an old migration: add a new one.
# ---------------------------------------------------------------------------

def _script(c: sqlite3.Connection, sql: str) -> None:
    """Run several statements inside the caller's transaction (executescript
    would commit it first)."""
    for stmt in sql.split(";"):
        if stmt.strip():
            c.execute(stmt)


def _migrate_1(c: sqlite3.Connection) -> None:
    _script(c, """
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS origins (
            origin TEXT PRIMARY KEY,
            first_use TEXT NOT NULL,
            blocklist_updates INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS lifetime (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            total_blocked INTEGER NOT NULL DEFAULT 0,
            dns_blocked INTEGER NOT NULL DEFAULT 0,
            chrome_blocked INTEGER NOT NULL DEFAULT 0,
            protected_seconds INTEGER NOT NULL DEFAULT 0,
            first_use TEXT,
            blocklist_updates INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS daily (
            day TEXT NOT NULL, origin TEXT NOT NULL,
            dns_blocked INTEGER NOT NULL DEFAULT 0,
            chrome_blocked INTEGER NOT NULL DEFAULT 0,
            protected_seconds INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, origin));
        CREATE TABLE IF NOT EXISTS hourly (
            hour TEXT NOT NULL, origin TEXT NOT NULL,
            dns_blocked INTEGER NOT NULL DEFAULT 0,
            chrome_blocked INTEGER NOT NULL DEFAULT 0,
            protected_seconds INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (hour, origin));
        CREATE TABLE IF NOT EXISTS domains (
            domain TEXT NOT NULL, origin TEXT NOT NULL,
            dns_blocked INTEGER NOT NULL DEFAULT 0,
            chrome_blocked INTEGER NOT NULL DEFAULT 0,
            first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
            PRIMARY KEY (domain, origin));
    """)


def _migrate_2(c: sqlite3.Connection) -> None:
    """Per-domain hourly detail (top domains for 24 h / 7 / 30 days),
    milestones, and the Chrome bridge's de-duplication table."""
    _script(c, """
        CREATE TABLE IF NOT EXISTS domain_hourly (
            hour TEXT NOT NULL, domain TEXT NOT NULL, origin TEXT NOT NULL,
            dns_blocked INTEGER NOT NULL DEFAULT 0,
            chrome_blocked INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (hour, domain, origin));
        CREATE INDEX IF NOT EXISTS domain_hourly_domain ON domain_hourly(domain);
        CREATE TABLE IF NOT EXISTS milestones (
            value INTEGER PRIMARY KEY, reached_at TEXT NOT NULL,
            shown INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS seen_batches (
            batch_id TEXT PRIMARY KEY, received_at TEXT NOT NULL);
    """)


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {1: _migrate_1, 2: _migrate_2}


def schema_version(c: sqlite3.Connection) -> int:
    c.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = c.execute("SELECT version FROM schema_version").fetchone()
    return row[0] if row else 0


def migrate(c: sqlite3.Connection, target: int = SCHEMA_VERSION) -> int:
    """Bring the schema up to `target`, one migration per transaction.
    Existing rows are never dropped. Returns the version reached."""
    version = schema_version(c)
    if version > SCHEMA_VERSION:
        raise StatsError(
            f"stats.db was written by a newer Snip (schema {version}). "
            "Update the app; the file was left untouched.")
    while version < target:
        nxt = version + 1
        c.execute("BEGIN IMMEDIATE")
        try:
            MIGRATIONS[nxt](c)
            c.execute("DELETE FROM schema_version")
            c.execute("INSERT INTO schema_version (version) VALUES (?)", (nxt,))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        log.info("stats.db migrated to schema %d", nxt)
        version = nxt
    return version


# ---------------------------------------------------------------------------
# Opening, integrity check, recovery
# ---------------------------------------------------------------------------

def _connect(path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(path), timeout=15, isolation_level=None, check_same_thread=False)
    c.execute("PRAGMA busy_timeout = 15000")
    return c


def is_healthy(path: Path) -> bool:
    """PRAGMA integrity_check == ok (False for damaged or non-database files)."""
    try:
        c = _connect(path)
        try:
            rows = c.execute("PRAGMA integrity_check").fetchall()
            return rows == [("ok",)]
        finally:
            c.close()
    except sqlite3.DatabaseError:
        return False


def _db_files(path: Path) -> list[Path]:
    return [path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")]


def _set_aside(path: Path, now: datetime) -> Path:
    """Rename a damaged stats.db (and its WAL files) to stats.corrupt-<date>.db."""
    stamp = now.strftime("%Y-%m-%d-%H%M%S")
    target = path.with_name(f"stats.corrupt-{stamp}.db")
    n = 1
    while target.exists():
        target = path.with_name(f"stats.corrupt-{stamp}-{n}.db")
        n += 1
    for src in _db_files(path):
        if src.exists():
            os.replace(src, target.with_name(target.name + src.name[len(path.name):]))
    return target


def recover_if_damaged(path: Path, now: datetime | None = None) -> str | None:
    """Run the startup integrity check. If stats.db is damaged, set it aside
    (renamed, never deleted), then continue from the daily backup if that
    one is healthy, otherwise start a fresh database. Returns a message for
    the user, or None if everything was fine."""
    now = now or datetime.now()
    if not path.exists() or is_healthy(path):
        return None
    log.error("stats.db failed its integrity check; setting it aside")
    kept = _set_aside(path, now)
    backup = path.with_name(BACKUP_NAME)
    if backup.exists() and is_healthy(backup):
        shutil.copy2(backup, path)
        when = datetime.fromtimestamp(backup.stat().st_mtime).strftime("%d %b %Y %H:%M")
        return (f"The statistics file was damaged, so Snip continued from the automatic "
                f"backup made on {when}. Counts since then are missing. The damaged file was "
                f"kept as {kept.name} in the statistics folder.")
    return (f"The statistics file was damaged and there was no usable backup, so Snip "
            f"started a new one. The damaged file was kept as {kept.name} in the statistics "
            f"folder; nothing was deleted.")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _nonneg_int(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise ValueError(f"expected a whole number ≥ 0, got {v!r}")
    return v


def _bucket_start(d: date, bucket: str) -> date:
    if bucket == "week":
        return d - timedelta(days=d.weekday())  # Monday
    if bucket == "month":
        return d.replace(day=1)
    return d


def choose_bucket(span: timedelta) -> str:
    """Bar size that keeps a chart readable (about 60 bars at most)."""
    if span <= timedelta(days=2):
        return "hour"
    if span <= timedelta(days=62):
        return "day"
    if span <= timedelta(days=400):
        return "week"
    return "month"


# ---------------------------------------------------------------------------
# The database
# ---------------------------------------------------------------------------

class StatsDB:
    def __init__(self, path: Path | str, now: Callable[[], datetime] = datetime.now,
                 check: bool = True) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.now = now
        self._lock = threading.RLock()
        notice = recover_if_damaged(self.path, now()) if check else None
        self.conn = _connect(self.path)
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = FULL")
        migrate(self.conn)
        self._init_rows()
        if notice:
            self.set_meta("notice", notice)
        self.check_totals(repair=True)

    # ---- plumbing ---------------------------------------------------------
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction (BEGIN IMMEDIATE ... COMMIT)."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def q(self, sql: str, args: Iterable = ()) -> list[tuple]:
        with self._lock:
            return self.conn.execute(sql, tuple(args)).fetchall()

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.DatabaseError:
                pass
            self.conn.close()

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.q("SELECT value FROM meta WHERE key = ?", (key,))
        return row[0][0] if row else default

    def set_meta(self, key: str, value: str | None) -> None:
        with self.tx() as c:
            if value is None:
                c.execute("DELETE FROM meta WHERE key = ?", (key,))
            else:
                c.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def _init_rows(self) -> None:
        with self.tx() as c:
            if not c.execute("SELECT 1 FROM meta WHERE key = 'db_id'").fetchone():
                c.execute("INSERT INTO meta VALUES ('db_id', ?)", (uuid.uuid4().hex,))
                c.execute("INSERT OR IGNORE INTO meta VALUES ('created', ?)",
                          (self.now().isoformat(timespec="seconds"),))
            origin = c.execute("SELECT value FROM meta WHERE key = 'db_id'").fetchone()[0]
            c.execute("INSERT OR IGNORE INTO origins (origin, first_use) VALUES (?, ?)",
                      (origin, self.now().isoformat(timespec="seconds")))
            c.execute("INSERT OR IGNORE INTO lifetime (id) VALUES (1)")
            self._refresh_lifetime(c)
        self.origin = origin

    # ---- writing ----------------------------------------------------------
    def record(self, dns: dict[str, int] | None = None, chrome: dict[str, int] | None = None,
               protected_seconds: int = 0, when: datetime | None = None,
               batch_id: str | None = None) -> bool:
        """Add counts in ONE transaction (detail rows + lifetime totals).

        dns / chrome: {domain: blocked count}. Returns False (and changes
        nothing) if `batch_id` was already recorded, so a retried delivery
        from the Chrome extension is never counted twice.
        """
        dns = {d: int(n) for d, n in (dns or {}).items() if int(n) > 0}
        chrome = {d: int(n) for d, n in (chrome or {}).items() if int(n) > 0}
        protected_seconds = max(0, int(protected_seconds))
        when = when or self.now()
        day, hour, stamp = when.strftime(DAY_FMT), when.strftime(HOUR_FMT), when.isoformat(timespec="seconds")
        n_dns, n_chrome = sum(dns.values()), sum(chrome.values())
        o = self.origin
        with self.tx() as c:
            if batch_id is not None:
                if c.execute("SELECT 1 FROM seen_batches WHERE batch_id = ?", (batch_id,)).fetchone():
                    return False
                c.execute("INSERT INTO seen_batches VALUES (?, ?)", (batch_id, stamp))
            add = (n_dns, n_chrome, protected_seconds)
            for table, key in (("hourly", hour), ("daily", day)):
                col = "hour" if table == "hourly" else "day"
                c.execute(
                    f"INSERT INTO {table} ({col}, origin, dns_blocked, chrome_blocked, protected_seconds) "
                    f"VALUES (?, ?, ?, ?, ?) ON CONFLICT({col}, origin) DO UPDATE SET "
                    "dns_blocked = dns_blocked + excluded.dns_blocked, "
                    "chrome_blocked = chrome_blocked + excluded.chrome_blocked, "
                    "protected_seconds = protected_seconds + excluded.protected_seconds",
                    (key, o, *add))
            for d in set(dns) | set(chrome):
                a, b = dns.get(d, 0), chrome.get(d, 0)
                c.execute(
                    "INSERT INTO domains VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(domain, origin) "
                    "DO UPDATE SET dns_blocked = dns_blocked + excluded.dns_blocked, "
                    "chrome_blocked = chrome_blocked + excluded.chrome_blocked, "
                    "last_seen = excluded.last_seen", (d, o, a, b, stamp, stamp))
                c.execute(
                    "INSERT INTO domain_hourly VALUES (?, ?, ?, ?, ?) ON CONFLICT(hour, domain, origin) "
                    "DO UPDATE SET dns_blocked = dns_blocked + excluded.dns_blocked, "
                    "chrome_blocked = chrome_blocked + excluded.chrome_blocked", (hour, d, o, a, b))
            c.execute("UPDATE lifetime SET total_blocked = total_blocked + ?, dns_blocked = dns_blocked + ?, "
                      "chrome_blocked = chrome_blocked + ?, protected_seconds = protected_seconds + ? "
                      "WHERE id = 1", (n_dns + n_chrome, n_dns, n_chrome, protected_seconds))
            self._note_milestones(c, stamp)
        return True

    def add_blocklist_update(self) -> None:
        with self.tx() as c:
            c.execute("UPDATE origins SET blocklist_updates = blocklist_updates + 1 WHERE origin = ?",
                      (self.origin,))
            c.execute("UPDATE lifetime SET blocklist_updates = blocklist_updates + 1 WHERE id = 1")

    def _note_milestones(self, c: sqlite3.Connection, stamp: str, shown: int = 0) -> None:
        total = c.execute("SELECT total_blocked FROM lifetime WHERE id = 1").fetchone()[0]
        for m in MILESTONES:
            if total >= m:
                c.execute("INSERT OR IGNORE INTO milestones VALUES (?, ?, ?)", (m, stamp, shown))

    @staticmethod
    def _refresh_lifetime(c: sqlite3.Connection) -> None:
        """Recompute the lifetime row from the detail tables (after import/reset)."""
        dns, chrome, prot = c.execute(
            "SELECT COALESCE(SUM(dns_blocked),0), COALESCE(SUM(chrome_blocked),0), "
            "COALESCE(SUM(protected_seconds),0) FROM daily").fetchone()
        first, updates = c.execute(
            "SELECT MIN(first_use), COALESCE(SUM(blocklist_updates),0) FROM origins").fetchone()
        c.execute("UPDATE lifetime SET total_blocked = ?, dns_blocked = ?, chrome_blocked = ?, "
                  "protected_seconds = ?, first_use = ?, blocklist_updates = ? WHERE id = 1",
                  (dns + chrome, dns, chrome, prot, first, updates))

    def check_totals(self, repair: bool = False) -> bool:
        """True if the lifetime row equals the sum of the daily rows."""
        with self._lock:
            life = self.conn.execute(
                "SELECT dns_blocked, chrome_blocked, protected_seconds FROM lifetime").fetchone()
            sums = self.conn.execute(
                "SELECT COALESCE(SUM(dns_blocked),0), COALESCE(SUM(chrome_blocked),0), "
                "COALESCE(SUM(protected_seconds),0) FROM daily").fetchone()
        ok = tuple(life) == tuple(sums)
        if not ok and repair:
            log.warning("Lifetime totals %s didn't match the daily rows %s; repaired", life, sums)
            with self.tx() as c:
                self._refresh_lifetime(c)
        return ok

    # ---- roll-up of old detail ----------------------------------------------
    def rollup(self, now: datetime | None = None) -> int:
        """Fold hourly detail older than DETAIL_DAYS into the daily table, then
        remove it. Daily rows are written together with the hourly ones, so
        normally they already hold these counts; the roll-up still takes the
        larger of the two per day, so no total can ever go down. Per-domain
        lifetime counts are in `domains` already. Returns hours removed."""
        now = now or self.now()
        cutoff = (now - timedelta(days=DETAIL_DAYS)).strftime(DAY_FMT) + " 00"
        with self.tx() as c:
            c.execute(
                "INSERT INTO daily (day, origin, dns_blocked, chrome_blocked, protected_seconds) "
                "SELECT substr(hour, 1, 10), origin, SUM(dns_blocked), SUM(chrome_blocked), "
                "SUM(protected_seconds) FROM hourly WHERE hour < ? GROUP BY substr(hour, 1, 10), origin "
                "ON CONFLICT(day, origin) DO UPDATE SET "
                "dns_blocked = MAX(dns_blocked, excluded.dns_blocked), "
                "chrome_blocked = MAX(chrome_blocked, excluded.chrome_blocked), "
                "protected_seconds = MAX(protected_seconds, excluded.protected_seconds)", (cutoff,))
            removed = c.execute("DELETE FROM hourly WHERE hour < ?", (cutoff,)).rowcount
            c.execute("DELETE FROM domain_hourly WHERE hour < ?", (cutoff,))
            old = (now - timedelta(days=30)).isoformat(timespec="seconds")
            c.execute("DELETE FROM seen_batches WHERE received_at < ?", (old,))
            self._refresh_lifetime(c)
        return removed

    # ---- backups ------------------------------------------------------------
    def backup_path(self) -> Path:
        return self.path.with_name(BACKUP_NAME)

    def backup_if_due(self, force: bool = False) -> bool:
        """Copy stats.db to stats.backup.db once a day (SQLite backup API,
        safe while other processes are writing)."""
        today = self.now().strftime(DAY_FMT)
        if not force and self.get_meta("last_backup") == today and self.backup_path().exists():
            return False
        tmp = self.path.with_name(BACKUP_NAME + ".tmp")
        tmp.unlink(missing_ok=True)
        dest = sqlite3.connect(str(tmp))
        try:
            with self._lock:
                self.conn.backup(dest)
            dest.execute("PRAGMA journal_mode = DELETE")
        finally:
            dest.close()
        os.replace(tmp, self.backup_path())
        self.set_meta("last_backup", today)
        log.info("Statistics backed up to %s", self.backup_path())
        return True

    def maintenance(self) -> None:
        """Daily housekeeping: roll-up + backup. Safe to call often."""
        self.rollup()
        self.backup_if_due()

    # ---- reading ------------------------------------------------------------
    def lifetime(self) -> dict:
        total, dns, chrome, prot, first, updates = self.q(
            "SELECT total_blocked, dns_blocked, chrome_blocked, protected_seconds, first_use, "
            "blocklist_updates FROM lifetime WHERE id = 1")[0]
        days = self.q("SELECT COUNT(DISTINCT day) FROM daily WHERE "
                      "dns_blocked + chrome_blocked + protected_seconds > 0")[0][0]
        return {"total_blocked": total, "dns_blocked": dns, "chrome_blocked": chrome,
                "protected_seconds": prot, "first_use": first, "blocklist_updates": updates,
                "days_used": days}

    def blocked_today(self) -> int:
        return self.q("SELECT COALESCE(SUM(dns_blocked + chrome_blocked), 0) FROM daily WHERE day = ?",
                      (self.now().strftime(DAY_FMT),))[0][0]

    def series(self, period: str, now: datetime | None = None) -> tuple[str, list[tuple[datetime, int, int]]]:
        """Chart data for a period: (bucket, [(bucket start, dns, chrome)]).

        Hours come from the hourly detail; days/weeks/months from the daily
        table. Buckets with no data are included as zeros."""
        now = now or self.now()
        length = PERIODS[period]
        if length is None:
            first = self.lifetime()["first_use"]
            start = datetime.fromisoformat(first) if first else now
            first_day = self.q("SELECT MIN(day) FROM daily")[0][0]
            if first_day:
                start = min(start, datetime.strptime(first_day, DAY_FMT))
            # Start the day before the first data, so the first day is included.
            start = datetime.combine(start.date(), datetime.min.time()) - timedelta(days=1)
            length = max(now - start, timedelta(days=1))
        start = now - length
        bucket = choose_bucket(length)
        if bucket == "hour":
            rows = self.q("SELECT hour, SUM(dns_blocked), SUM(chrome_blocked) FROM hourly "
                          "WHERE hour >= ? GROUP BY hour", (start.strftime(HOUR_FMT),))
            have = {datetime.strptime(h, HOUR_FMT): (a, b) for h, a, b in rows}
            t = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            out = []
            while t <= now:
                a, b = have.get(t, (0, 0))
                out.append((t, a, b))
                t += timedelta(hours=1)
            return bucket, out
        rows = self.q("SELECT day, SUM(dns_blocked), SUM(chrome_blocked) FROM daily "
                      "WHERE day > ? GROUP BY day", (start.strftime(DAY_FMT),))
        sums: dict[date, list[int]] = {}
        for day_s, a, b in rows:
            k = _bucket_start(datetime.strptime(day_s, DAY_FMT).date(), bucket)
            s = sums.setdefault(k, [0, 0])
            s[0] += a
            s[1] += b
        out = []
        k = _bucket_start((start + timedelta(days=1)).date(), bucket)
        while k <= now.date():
            a, b = sums.get(k, (0, 0))
            out.append((datetime.combine(k, datetime.min.time()), a, b))
            if bucket == "day":
                k += timedelta(days=1)
            elif bucket == "week":
                k += timedelta(days=7)
            else:
                k = (k.replace(day=28) + timedelta(days=4)).replace(day=1)
        return bucket, out

    def period_totals(self, period: str, now: datetime | None = None) -> tuple[int, int]:
        _, rows = self.series(period, now)
        return sum(r[1] for r in rows), sum(r[2] for r in rows)

    def top_domains(self, period: str, limit: int = 10, now: datetime | None = None) -> list[tuple[str, int]]:
        """Most-blocked domains. "All time" uses the lifetime per-domain
        counts; shorter periods use the hourly detail (last 90 days)."""
        now = now or self.now()
        length = PERIODS.get(period)
        if length is None or length > timedelta(days=DETAIL_DAYS):
            rows = self.q("SELECT domain, SUM(dns_blocked + chrome_blocked) AS n FROM domains "
                          "GROUP BY domain ORDER BY n DESC, domain LIMIT ?", (limit,))
        else:
            rows = self.q("SELECT domain, SUM(dns_blocked + chrome_blocked) AS n FROM domain_hourly "
                          "WHERE hour >= ? GROUP BY domain ORDER BY n DESC, domain LIMIT ?",
                          ((now - length).strftime(HOUR_FMT), limit))
        return [(d, n) for d, n in rows if n > 0]

    # ---- milestones -----------------------------------------------------------
    def pending_milestone(self) -> int | None:
        row = self.q("SELECT MAX(value) FROM milestones WHERE shown = 0")
        return row[0][0] if row and row[0][0] else None

    def mark_milestones_shown(self) -> None:
        with self.tx() as c:
            c.execute("UPDATE milestones SET shown = 1")

    # ---- export / import / reset -------------------------------------------------
    TABLE_COLUMNS = {
        "origins": ("origin", "first_use", "blocklist_updates"),
        "daily": ("day", "origin", "dns_blocked", "chrome_blocked", "protected_seconds"),
        "hourly": ("hour", "origin", "dns_blocked", "chrome_blocked", "protected_seconds"),
        "domains": ("domain", "origin", "dns_blocked", "chrome_blocked", "first_seen", "last_seen"),
        "domain_hourly": ("hour", "domain", "origin", "dns_blocked", "chrome_blocked"),
    }

    def export_data(self) -> dict:
        data = {
            "app": "Snip", "kind": "statistics", "format": EXPORT_FORMAT,
            "schema_version": SCHEMA_VERSION,
            "exported_at": self.now().isoformat(timespec="seconds"),
            "db_id": self.origin, "lifetime": self.lifetime(),
        }
        for table, cols in self.TABLE_COLUMNS.items():
            data[table] = [dict(zip(cols, r)) for r in
                           self.q(f"SELECT {', '.join(cols)} FROM {table} ORDER BY {cols[0]}")]
        return data

    def export_files(self, folder: Path | str) -> list[Path]:
        """Write daily.csv, domains.csv and statistics.json into `folder`."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        data = self.export_data()
        out = []
        p = folder / "statistics.json"
        p.write_text(json.dumps(data, indent=1), encoding="utf-8")
        out.append(p)
        p = folder / "daily.csv"
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["day", "blocked_total", "blocked_dns_filter", "blocked_chrome", "protected_hours"])
            for day, a, b, s in self.q(
                    "SELECT day, SUM(dns_blocked), SUM(chrome_blocked), SUM(protected_seconds) "
                    "FROM daily GROUP BY day ORDER BY day"):
                w.writerow([day, a + b, a, b, round(s / 3600, 2)])
        out.append(p)
        p = folder / "domains.csv"
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["domain", "blocked_total", "blocked_dns_filter", "blocked_chrome",
                        "first_seen", "last_seen"])
            for d, a, b, fs, ls in self.q(
                    "SELECT domain, SUM(dns_blocked), SUM(chrome_blocked), MIN(first_seen), "
                    "MAX(last_seen) FROM domains GROUP BY domain "
                    "ORDER BY SUM(dns_blocked + chrome_blocked) DESC, domain"):
                w.writerow([d, a + b, a, b, fs, ls])
        out.append(p)
        return out

    @classmethod
    def _validated(cls, data) -> dict[str, list[tuple]]:
        """Check an export file thoroughly before touching the database."""
        # Exports made before the rename say "MyAdBlocker"; they're still accepted.
        if (not isinstance(data, dict) or data.get("app") not in ("Snip", legacy.OLD_NAME)
                or data.get("kind") != "statistics"):
            raise ValueError("This isn't a Snip statistics export (statistics.json).")
        if data.get("format") != EXPORT_FORMAT:
            raise ValueError(f"Unsupported statistics file format: {data.get('format')!r}.")
        checks = {"day": _DAY_RE, "hour": _HOUR_RE, "domain": _DOMAIN_RE}
        out: dict[str, list[tuple]] = {}
        for table, cols in cls.TABLE_COLUMNS.items():
            rows = data.get(table, [])
            if not isinstance(rows, list):
                raise ValueError(f"'{table}' must be a list.")
            clean = []
            for r in rows:
                if not isinstance(r, dict):
                    raise ValueError(f"Bad row in '{table}'.")
                vals = []
                for col in cols:
                    v = r.get(col)
                    if col in checks:
                        if not isinstance(v, str) or not checks[col].match(v):
                            raise ValueError(f"Bad {col} {v!r} in '{table}'.")
                    elif col in ("origin", "first_use", "first_seen", "last_seen"):
                        if not isinstance(v, str) or not 0 < len(v) <= 64:
                            raise ValueError(f"Bad {col} {v!r} in '{table}'.")
                    else:
                        v = _nonneg_int(v)
                    vals.append(v)
                clean.append(tuple(vals))
            out[table] = clean
        return out

    def import_data(self, data: dict) -> dict:
        """Merge an export into this database without double-counting.

        Rows are matched on (key, origin) and merged with MAX, so importing
        the same file twice, or an older export of this database, changes
        nothing, while another computer's statistics add up. Lifetime totals
        are then recomputed from the rows in the same transaction."""
        rows = self._validated(data)
        before = self.lifetime()["total_blocked"]
        counts = ("dns_blocked", "chrome_blocked", "protected_seconds")
        with self.tx() as c:
            for r in rows["origins"]:
                c.execute("INSERT INTO origins VALUES (?, ?, ?) ON CONFLICT(origin) DO UPDATE SET "
                          "first_use = MIN(first_use, excluded.first_use), "
                          "blocklist_updates = MAX(blocklist_updates, excluded.blocklist_updates)", r)
            for table, key in (("daily", "day"), ("hourly", "hour")):
                sets = ", ".join(f"{k} = MAX({k}, excluded.{k})" for k in counts)
                c.executemany(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?) "
                              f"ON CONFLICT({key}, origin) DO UPDATE SET {sets}", rows[table])
            c.executemany(
                "INSERT INTO domains VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(domain, origin) DO UPDATE SET "
                "dns_blocked = MAX(dns_blocked, excluded.dns_blocked), "
                "chrome_blocked = MAX(chrome_blocked, excluded.chrome_blocked), "
                "first_seen = MIN(first_seen, excluded.first_seen), "
                "last_seen = MAX(last_seen, excluded.last_seen)", rows["domains"])
            c.executemany(
                "INSERT INTO domain_hourly VALUES (?, ?, ?, ?, ?) ON CONFLICT(hour, domain, origin) "
                "DO UPDATE SET dns_blocked = MAX(dns_blocked, excluded.dns_blocked), "
                "chrome_blocked = MAX(chrome_blocked, excluded.chrome_blocked)", rows["domain_hourly"])
            self._refresh_lifetime(c)
            # Imported milestones were already celebrated: don't announce them again.
            self._note_milestones(c, self.now().isoformat(timespec="seconds"), shown=1)
        after = self.lifetime()["total_blocked"]
        return {"before": before, "after": after, "added": after - before}

    def reset(self) -> None:
        """Erase all statistics (the user typed RESET). Starts a new origin id,
        so a later import of an old export adds back exactly what it held."""
        now = self.now().isoformat(timespec="seconds")
        new_origin = uuid.uuid4().hex
        with self.tx() as c:
            for table in ("daily", "hourly", "domains", "domain_hourly", "milestones",
                          "seen_batches", "origins"):
                c.execute(f"DELETE FROM {table}")
            c.execute("UPDATE meta SET value = ? WHERE key = 'db_id'", (new_origin,))
            c.execute("INSERT INTO origins (origin, first_use) VALUES (?, ?)", (new_origin, now))
            self._refresh_lifetime(c)
        self.origin = new_origin
        log.warning("All statistics were reset by the user")

    def take_notice(self) -> str | None:
        """A pending message for the user (e.g. recovery from a damaged file)."""
        msg = self.get_meta("notice")
        if msg:
            self.set_meta("notice", None)
        return msg


# ---------------------------------------------------------------------------
# Buffered recorder: count in memory, save every few seconds
# ---------------------------------------------------------------------------

class Recorder:
    """Collects counts in memory and writes them to stats.db every
    `interval` seconds (and on stop()). Used by the DNS filter, which can
    see hundreds of lookups a second, and for protected time."""

    def __init__(self, db: StatsDB, interval: float = 2.0,
                 protected: Callable[[], bool] | None = None) -> None:
        self.db = db
        self.interval = interval
        self.protected = protected  # returns True while protection is on
        self._dns: dict[str, int] = {}
        self._chrome: dict[str, int] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_tick = time.monotonic()
        self._last_maint = 0.0

    def add_dns(self, domain: str, n: int = 1) -> None:
        with self._lock:
            self._dns[domain] = self._dns.get(domain, 0) + n

    def add_chrome(self, domain: str, n: int = 1) -> None:
        with self._lock:
            self._chrome[domain] = self._chrome.get(domain, 0) + n

    def _protected_seconds(self) -> int:
        now = time.monotonic()
        elapsed, self._last_tick = now - self._last_tick, now
        if self.protected is None or not self.protected():
            return 0
        # A long gap means the computer slept; don't count the sleep.
        return int(round(min(elapsed, self.interval * 3 + 1)))

    def flush(self) -> None:
        with self._lock:
            dns, chrome = self._dns, self._chrome
            self._dns, self._chrome = {}, {}
        secs = self._protected_seconds()
        if not (dns or chrome or secs):
            return
        try:
            self.db.record(dns=dns, chrome=chrome, protected_seconds=secs)
        except sqlite3.Error:
            log.exception("Could not save statistics; keeping them for the next try")
            with self._lock:
                for d, n in dns.items():
                    self._dns[d] = self._dns.get(d, 0) + n
                for d, n in chrome.items():
                    self._chrome[d] = self._chrome.get(d, 0) + n

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.flush()
            if time.monotonic() - self._last_maint > 3600:
                self._last_maint = time.monotonic()
                try:
                    self.db.maintenance()
                except Exception:  # noqa: BLE001 (housekeeping must never stop counting)
                    log.exception("Statistics maintenance failed")

    def start(self) -> "Recorder":
        self._last_tick = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="stats-recorder", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.flush()


def db_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / DB_NAME


def open_db(data_dir: Path | str) -> StatsDB:
    return StatsDB(db_path(data_dir))
