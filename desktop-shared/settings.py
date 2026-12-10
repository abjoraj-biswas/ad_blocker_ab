"""settings.py: load/save settings.json in the app's data folder."""
from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
from pathlib import Path

import platform_base

log = logging.getLogger(__name__)

DEFAULTS: dict = {
    "protection_enabled": False,
    # Which public blocklists to use (ids from blocklists.SOURCES).
    "sources": {"stevenblack": True, "adguard": False, "oisd_small": False},
    "source_counts": {},  # domains per list at its last download
    "custom_block": [],  # extra domains to block
    "allowlist": [],  # domains that must never be blocked (wins over everything)
    "start_at_login": False,
    "auto_update": True,  # refresh blocklists every UPDATE_INTERVAL_DAYS
    "last_update": None,  # ISO timestamp of the last successful download
    "last_blocked_count": 0,
    "theme": "system",  # window appearance: "system", "light" or "dark"
    "check_updates": True,  # look for a new version of Snip once a day
    "beta_updates": False,  # also offer prereleases
    "update_later": None,  # the version "Later" was chosen for: no banner until the next one
    # "hosts": block via the hosts file (nothing to count except Chrome).
    # "dns": block via the local DNS filter, which counts every blocked lookup.
    "blocking_method": "hosts",
    # Used by the DNS filter only if the network's own DNS servers can't be found.
    "dns_fallback": ["1.1.1.1", "9.9.9.9"],
    # The one-time "you can delete the old MyAdBlocker app" note was shown.
    "legacy_app_notice_shown": False,
}
UPDATE_INTERVAL_DAYS = 7


def settings_path() -> Path:
    return platform_base.current().data_dir() / "settings.json"


def load() -> dict:
    """Load settings, filling in defaults. A corrupt file is set aside, not lost."""
    data = copy.deepcopy(DEFAULTS)
    path = settings_path()
    if not path.exists():
        return data
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(stored, dict):
            raise ValueError("settings.json is not an object")
    except (OSError, ValueError) as exc:
        log.error("Could not read %s (%s); using defaults", path, exc)
        try:
            path.replace(path.with_suffix(".corrupt.json"))
        except OSError:
            pass
        return data
    for key, value in stored.items():
        if key in data and isinstance(data[key], dict) and isinstance(value, dict):
            data[key].update(value)
        elif key in data:
            data[key] = value
    return data


def save(data: dict) -> None:
    """Write settings atomically (temp file + rename)."""
    path = settings_path()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
