"""
migration.py: carry everything over from MyAdBlocker (the name before v1.1.0).

Runs at every start and does nothing once there is nothing left to migrate:

* data folder: if MyAdBlocker's folder exists and Snip's has no settings or
  statistics yet, copy settings.json, stats.db (+ its backup), the blocklist
  cache and the saved DNS settings. The old folder is left exactly as it was.
* start at login: MyAdBlocker's LaunchAgent / scheduled task is replaced by
  Snip's (only if it existed, i.e. start at login was on).
* an old copy still running: the caller asks the user to quit it first.
* the old app bundle still installed: a one-time note in the window.

The hosts file (old markers, old backup name) is handled where it's written:
hosts_manager.py and Platform.ensure_backup/existing_backup.
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
from pathlib import Path

import legacy

log = logging.getLogger(__name__)

# Files worth keeping, in the order they're copied.
PLAIN_FILES = ("settings.json", "blocklist_cache.txt", "dns_original.json")
DATABASES = ("stats.db", "stats.backup.db")
MARKER = "migrated-from-MyAdBlocker.txt"


def _copy_database(src: Path, dst: Path) -> None:
    """Copy an SQLite file, including anything still in its -wal file (an
    app that was killed hasn't moved it into the main file yet).

    The old files are first copied to a temporary folder and only that copy
    is opened, because opening a WAL database (even read-only) creates -wal
    and -shm files next to it: the old folder must stay exactly as it was.
    The result is written with the backup API, then renamed into place, so
    a half-copied file is never left behind.
    """
    import tempfile
    with tempfile.TemporaryDirectory(prefix="snip-migrate-") as tmpdir:
        work = Path(tmpdir) / "stats.db"
        shutil.copy2(src, work)
        wal = src.with_name(src.name + "-wal")
        if wal.is_file():
            shutil.copy2(wal, work.with_name(work.name + "-wal"))
        tmp = dst.with_name(dst.name + ".migrating")
        tmp.unlink(missing_ok=True)
        source = sqlite3.connect(work)
        try:
            if source.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("integrity check failed")
            target = sqlite3.connect(tmp)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        tmp.replace(dst)


def migrate_data_dir(old: Path, new: Path) -> list[str]:
    """Copy MyAdBlocker's data into Snip's folder. Returns what was copied
    (empty if there was nothing to do). Never deletes or changes `old`."""
    if not old.is_dir():
        return []
    if any((new / name).exists() for name in ("settings.json", "stats.db")) or (new / MARKER).exists():
        return []  # Snip already has its own data: never overwrite it
    new.mkdir(parents=True, exist_ok=True)
    done = []
    for name in PLAIN_FILES:
        src = old / name
        if src.is_file():
            shutil.copy2(src, new / name)
            done.append(name)
    for name in DATABASES:
        src = old / name
        if src.is_file():
            try:
                _copy_database(src, new / name)
            except sqlite3.Error:
                # Damaged? Copy the raw file; Snip's own check will set it aside.
                log.warning("Couldn't open %s for copying; copying the file as is", src)
                shutil.copy2(src, new / name)
            done.append(name)
    if done:
        (new / MARKER).write_text(
            f"Copied from {old} when Snip first started:\n" + "\n".join(done) + "\n"
            f"The {legacy.OLD_NAME} folder was left as it was; you can delete it.\n",
            encoding="utf-8")
    return done


def migrate_data(p) -> list[str]:
    """Log-ready messages about the data folder migration (call before
    anything creates files in Snip's data folder)."""
    import os
    if os.environ.get("SNIP_DATA_DIR"):
        return []  # the DNS service uses whatever folder it was given
    import platform_base
    old, new = p.legacy_data_dir(), p.config_base() / platform_base.APP_NAME
    try:
        copied = migrate_data_dir(old, new)
    except OSError as exc:
        return [f"Could not copy settings from {old}: {exc}"]
    if not copied:
        return []
    return [f"Upgraded from {legacy.OLD_NAME}: copied {', '.join(copied)} from {old} to {new} "
            f"(the old folder was kept)"]


def migrate_autostart(p, settings: dict) -> bool:
    """Replace the old start-at-login entry. True if settings changed."""
    try:
        if p.migrate_legacy_autostart():
            log.info("Replaced %s's start-at-login entry with Snip's", legacy.OLD_NAME)
            if not settings.get("start_at_login"):
                settings["start_at_login"] = True
                return True
    except Exception:  # noqa: BLE001 (never block startup)
        log.exception("Could not migrate start at login")
    return False


def old_app_message(p, settings: dict) -> str | None:
    """The one-time "you can delete the old app" note, or None."""
    if settings.get("legacy_app_notice_shown"):
        return None
    paths = [x for x in p.legacy_app_paths() if x.exists()]
    if not paths:
        return None
    where = "\n".join(str(x) for x in paths)
    return (f"MyAdBlocker is now called Snip.\n\nYour settings, lists and statistics were "
            f"copied to Snip, so the old app isn't needed any more. You can move it to the "
            f"Bin:\n\n{where}")


OLD_RUNNING_MESSAGE = (
    "The old MyAdBlocker app (Snip's previous name) is still running.\n\n"
    "Quit it first: click its icon in the menu bar or system tray and choose Quit. "
    "Then open Snip again. Your settings and statistics carry over.")
