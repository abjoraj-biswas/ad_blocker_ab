"""
updater.py: finds, downloads and checks new versions of Snip.

Updates come from one place: the GitHub releases of REPO. The steps are

    check()        ask the GitHub API for the newest release (at most once a
                   day by itself, with an ETag so an unchanged answer is free)
    fetch()        download one file of that release to a temp folder and
                   compare its SHA-256 with the release's SHA256SUMS.txt
    backup_data()  copy settings and statistics to pre-update-… in the data
                   folder, before anything is installed

Installing is up to the platform (Platform.install_update); the Chrome
extension's files are handled by extension_files.py.

What is trusted: only https download addresses of this repository's release,
built here from its version number (never taken from the release text), and
only redirects to GitHub's own file servers. A file whose checksum is missing
or different is deleted and never used.

No Tk and no platform code in here, so it runs in the app, in the Chrome
bridge and in the tests (which pass a Source for a fake GitHub server).
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import platform_base

log = logging.getLogger(__name__)

REPO = "abjoraj-biswas/snip"
CHECK_SECONDS = 24 * 3600
TIMEOUT = 30
CHUNK = 64 * 1024
MAX_JSON = 4 * 1024 * 1024
MAX_SUMS = 64 * 1024
MAX_DOWNLOAD = 500 * 1024 * 1024
ATTEMPTS = 4                     # per download; each one continues the last
STATE_FILE = "updates.json"      # what the last check found (safe to delete)
PENDING_FILE = "update-pending.json"  # an update was started; read at the next start
STARTED_FILE = "update-started"  # written once the new version runs
BACKUP_PREFIX = "pre-update-"
KEEP_BACKUPS = 3
SUMS = "SHA256SUMS.txt"

# The file names made by .github/workflows/release.yml.
ASSETS = {
    "macos": "Snip-macOS-v{version}.zip",
    "windows": "Snip-Setup-v{version}.exe",
    "extension": "Snip-Chrome-extension-v{version}.zip",
}

Progress = Callable[[float, str], None]


class UpdateError(Exception):
    """Something about updating failed (the text is shown to the user).
    Nothing was installed."""


class ChecksumError(UpdateError):
    """The download isn't the file the release describes."""


class NoDownload(UpdateError):
    """The release has no file for this system."""


class RateLimited(UpdateError):
    """GitHub asked us to wait."""


@dataclass(frozen=True)
class Source:
    """Where releases come from. Only the tests use another one."""
    api: str = f"https://api.github.com/repos/{REPO}"
    web: str = f"https://github.com/{REPO}"
    # GitHub redirects downloads to one of its file servers.
    hosts: frozenset = frozenset({"github.com", "objects.githubusercontent.com",
                                  "release-assets.githubusercontent.com"})
    schemes: frozenset = frozenset({"https"})

    def page(self, version: str) -> str:
        return f"{self.web}/releases/tag/v{version}"

    def download(self, version: str, name: str) -> str:
        return f"{self.web}/releases/download/v{version}/{name}"

    def allows(self, url: str) -> bool:
        u = urllib.parse.urlsplit(url)
        return u.scheme in self.schemes and (u.hostname or "") in self.hosts and not u.username


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------

_VERSION_RE = re.compile(r"^v?(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})"
                         r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?\Z", re.ASCII)


def version_key(text: str) -> tuple | None:
    """A sortable key for "1.10.0", "v1.10.0" or "1.10.0-beta.2" (semver
    order); None if it isn't a version."""
    m = _VERSION_RE.match(text) if isinstance(text, str) else None
    if not m:
        return None
    core = tuple(int(x) for x in m.group(1, 2, 3))
    if not m.group(4):
        return core + ((1,),)  # a release comes after its own prereleases
    pre = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in m.group(4).split("."))
    return core + ((0, pre),)


def is_newer(candidate: str, current: str) -> bool:
    a, b = version_key(candidate), version_key(current)
    return a is not None and b is not None and a > b


# ---------------------------------------------------------------------------
# Releases
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Release:
    version: str
    notes: str = ""
    prerelease: bool = False
    assets: dict = field(default_factory=dict)  # name -> size in bytes

    def asset(self, kind: str) -> str:
        """The exact file name for "macos", "windows" or "extension"."""
        name = ASSETS[kind].format(version=self.version) if kind in ASSETS else ""
        if name not in self.assets:
            raise NoDownload(f"Snip {self.version} is out, but this release has no download for your system.")
        if SUMS not in self.assets:
            raise ChecksumError(f"Snip {self.version} can't be checked, because {SUMS} is missing from the "
                                "release. Nothing was downloaded.")
        return name

    def has(self, kind: str) -> bool:
        try:
            return bool(self.asset(kind))
        except UpdateError:
            return False


def parse_release(data, source: Source = Source()) -> Release | None:
    """One release from the API. None for drafts, tags that aren't versions,
    and anything malformed. Files with an unexpected address are left out."""
    if not isinstance(data, dict) or data.get("draft"):
        return None
    tag = data.get("tag_name")
    if version_key(tag) is None or not tag.startswith("v"):
        return None
    version = tag[1:]
    assets = {}
    for a in data.get("assets") or []:
        if not isinstance(a, dict) or a.get("state", "uploaded") != "uploaded":
            continue
        name, size = a.get("name"), a.get("size")
        if (isinstance(name, str) and isinstance(size, int) and 0 < size <= MAX_DOWNLOAD
                and a.get("browser_download_url") == source.download(version, name)):
            assets[name] = size
    notes = data.get("body")
    return Release(version, notes if isinstance(notes, str) else "",
                   bool(data.get("prerelease")) or "-" in version, assets)


def newest(releases: list, source: Source = Source(), beta: bool = False) -> Release | None:
    found = [r for r in (parse_release(d, source) for d in releases) if r and (beta or not r.prerelease)]
    return max(found, key=lambda r: version_key(r.version), default=None)


def plain_notes(markdown: str) -> str:
    """Release notes as plain text: no HTML, pictures, tables or link addresses."""
    text = re.sub(r"<!--.*?-->", "", markdown.replace("\r\n", "\n"), flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"</?[A-Za-z][^>]*>", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    out = []
    for line in text.split("\n"):
        line = line.rstrip()
        if re.match(r"^\s*(```|\|?\s*:?-{3,})", line):
            continue
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^(\s*)[-*+]\s+", r"\1• ", line)
        if line.startswith("|"):
            line = " · ".join(c.strip() for c in line.strip("|").split("|") if c.strip())
        line = re.sub(r"(\*\*|__|`)", "", line)
        line = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", line)
        out.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", html.unescape("\n".join(out))).strip()


# ---------------------------------------------------------------------------
# Checksums
# ---------------------------------------------------------------------------

def parse_sums(text: str) -> dict[str, str]:
    """`sha256sum` output -> {file name: checksum}."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64}) [ *](\S.*)$", line.rstrip())
        if not m:
            continue
        digest, name = m.group(1).lower(), m.group(2)
        if out.get(name, digest) != digest:
            raise ChecksumError(f"{SUMS} lists {name} twice with different checksums. Nothing was installed.")
        out[name] = digest
    return out


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def verify_file(path: Path, sums: dict[str, str], name: str) -> str:
    """The file's checksum, if it is the one in SHA256SUMS.txt."""
    want = sums.get(name)
    if not want:
        raise ChecksumError(f"{name} isn't listed in {SUMS}, so it can't be checked. Nothing was installed.")
    if sha256(path) != want:
        raise ChecksumError(f"The downloaded file {name} doesn't match its checksum, so it was deleted. "
                            "Nothing was installed. Try again later.")
    return want


# ---------------------------------------------------------------------------
# Checking and downloading
# ---------------------------------------------------------------------------

class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, source: Source) -> None:
        self.source = source

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.source.allows(newurl):
            raise UpdateError("The download was redirected to a server that isn't GitHub's. Nothing was downloaded.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.stem + "-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Updater:
    def __init__(self, data_dir: Path, source: Source | None = None, version: str | None = None,
                 now: Callable[[], float] = time.time, temp: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.source = source or Source()
        self.version = version or platform_base.APP_VERSION
        self.now = now
        self.temp = Path(temp or Path(tempfile.gettempdir()) / "snip-update")
        self.retry_wait = 1.0

    # ---- what the last check found -----------------------------------------
    @property
    def _state_path(self) -> Path:
        return self.data_dir / STATE_FILE

    def state(self) -> dict:
        return _read_json(self._state_path)

    def last_checked(self) -> float | None:
        at = self.state().get("checked_at")
        return at if isinstance(at, (int, float)) and at <= self.now() + 60 else None

    def due(self) -> bool:
        """At most one automatic try a day, also when the last one failed."""
        tried = self.state().get("tried_at")
        return not isinstance(tried, (int, float)) or not 0 <= self.now() - tried < CHECK_SECONDS

    def known(self, beta: bool = False) -> Release | None:
        """The release found by the last check, without using the network."""
        data = self.state().get("release")
        if not isinstance(data, dict):
            return None
        r = parse_release(data, self.source)
        return r if r and (beta or not r.prerelease) else None

    def available(self, beta: bool = False) -> Release | None:
        r = self.known(beta)
        return r if r and is_newer(r.version, self.version) else None

    # ---- asking GitHub -----------------------------------------------------
    def _open(self, url: str, headers: dict | None = None):
        import blocklists
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=blocklists._ssl_context()), _SafeRedirects(self.source))
        return opener.open(urllib.request.Request(url, headers={
            "User-Agent": f"Snip/{self.version}", **(headers or {})}), timeout=TIMEOUT)

    def check(self, beta: bool = False) -> Release | None:
        """Ask GitHub for the newest release and remember the answer. Returns
        it (whether or not it's newer than this version), None if there is none."""
        state, now = self.state(), self.now()
        wait = state.get("blocked_until")
        if isinstance(wait, (int, float)) and now < wait <= now + 2 * CHECK_SECONDS:
            raise RateLimited(self._wait_text(wait))
        url = self.source.api + ("/releases?per_page=30" if beta else "/releases/latest")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if state.get("etag") and state.get("url") == url:
            headers["If-None-Match"] = state["etag"]
        state["tried_at"] = now
        state.pop("blocked_until", None)
        try:
            with self._open(url, headers) as resp:
                raw = resp.read(MAX_JSON + 1)
                etag = resp.headers.get("ETag")
            if len(raw) > MAX_JSON:
                raise ValueError("answer too large")
            data = json.loads(raw)
            releases = data if isinstance(data, list) else [data]
            found = newest(releases, self.source, beta)
            keep = next((d for d in releases if found and d.get("tag_name") == f"v{found.version}"), None)
            state.update(url=url, etag=etag, checked_at=now, release=keep and {
                k: keep.get(k) for k in ("tag_name", "draft", "prerelease", "body")} | {
                "assets": [{k: a.get(k) for k in ("name", "size", "browser_download_url")}
                           for a in keep.get("assets") or [] if isinstance(a, dict)]})
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 304:  # nothing new since the last check
                state["checked_at"] = now
            elif exc.code == 404:  # no published release (yet)
                state.update(url=url, etag=None, checked_at=now, release=None)
            elif exc.code in (403, 429):
                state["blocked_until"] = until = self._blocked_until(exc.headers, now)
                self._save(state)
                raise RateLimited(self._wait_text(until)) from exc
            else:
                self._save(state)
                raise UpdateError(f"GitHub couldn't answer (error {exc.code}). Try again later.") from exc
        except UpdateError:
            self._save(state)
            raise
        except (OSError, ValueError, AttributeError) as exc:
            self._save(state)
            if isinstance(exc, OSError):
                raise UpdateError("Couldn't reach GitHub. Check your internet connection and try again.") from exc
            raise UpdateError("GitHub's answer couldn't be read. Try again later.") from exc
        self._save(state)
        return self.known(beta)

    def _save(self, state: dict) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        _write_json(self._state_path, state)

    @staticmethod
    def _blocked_until(headers, now: float) -> float:
        """Retry-After (seconds), else X-RateLimit-Reset, else an hour."""
        def number(name):
            try:
                return float(headers.get(name))
            except (TypeError, ValueError):
                return None
        after, reset = number("Retry-After"), number("X-RateLimit-Reset")
        until = now + after if after is not None else reset
        if until is None or not now < until:
            until = now + (60 if until is not None else 3600)
        return min(until, now + CHECK_SECONDS)

    def _wait_text(self, until: float) -> str:
        minutes = max(1, round((until - self.now()) / 60))
        return (f"GitHub allows only a limited number of checks. Try again in about {minutes} "
                f"minute{'' if minutes == 1 else 's'}.")

    # ---- downloading -------------------------------------------------------
    def fetch(self, release: Release, kind: str, progress: Progress | None = None) -> Path:
        """Download a file of `release` and check it. An interrupted download
        is kept and continued the next time. Call cleanup() when done."""
        name = release.asset(kind)
        folder = self._folder(release)
        sums_url = self.source.download(release.version, SUMS)
        try:
            with self._open(sums_url) as resp:
                raw = resp.read(MAX_SUMS + 1)
        except UpdateError:
            raise
        except OSError as exc:
            raise UpdateError("The download failed. Check your internet connection and try again.") from exc
        sums = parse_sums(raw.decode("utf-8", errors="replace")) if len(raw) <= MAX_SUMS else {}
        if name not in sums:
            raise ChecksumError(f"{name} isn't listed in {SUMS}, so it can't be checked. Nothing was downloaded.")
        path, part = folder / name, folder / (name + ".part")
        if not path.exists():
            self._download(self.source.download(release.version, name), part, release.assets[name],
                           lambda f: progress and progress(f, f"Downloading Snip {release.version}…"))
            os.replace(part, path)
        try:
            verify_file(path, sums, name)
        except ChecksumError:
            path.unlink(missing_ok=True)
            raise
        return path

    def _folder(self, release: Release) -> Path:
        """<temp>/snip-update/v1.6.0, private to this user. Other versions go."""
        if self.temp.is_symlink() or (self.temp.exists() and hasattr(os, "getuid")
                                      and self.temp.stat().st_uid != os.getuid()):
            raise UpdateError(f"The temporary folder {self.temp} belongs to someone else.")
        self.temp.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = self.temp / f"v{release.version}"
        for old in self.temp.iterdir():
            if old != folder:
                shutil.rmtree(old, ignore_errors=True)
        folder.mkdir(mode=0o700, exist_ok=True)
        return folder

    def _download(self, url: str, part: Path, size: int, report: Callable[[float], object]) -> None:
        last: Exception | None = None
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(self.retry_wait * attempt)
            have = part.stat().st_size if part.exists() else 0
            if have > size:
                part.unlink()
                have = 0
            if have == size:
                return
            try:
                with self._open(url, {"Range": f"bytes={have}-"} if have else None) as resp:
                    if have and not (resp.status == 206 and
                                     (resp.headers.get("Content-Range") or "").startswith(f"bytes {have}-")):
                        have = 0  # the server sends the whole file again
                    with open(part, "ab" if have else "wb") as f:
                        while chunk := resp.read(CHUNK):
                            have += len(chunk)
                            if have > size:
                                raise ChecksumError("The download is larger than the release says, so it was "
                                                    "stopped. Nothing was installed.")
                            f.write(chunk)
                            report(have / size)
                if have == size:
                    return
                last = UpdateError("the connection was closed")
            except ChecksumError:
                part.unlink(missing_ok=True)
                raise
            except UpdateError:
                raise
            except urllib.error.HTTPError as exc:
                exc.close()
                last = exc
                if exc.code == 416:
                    part.unlink(missing_ok=True)
                elif exc.code < 500:
                    break
            except Exception as exc:  # noqa: BLE001 (OSError, http.client errors)
                last = exc
            log.warning("Download interrupted: %s", last)
        raise UpdateError("The download was interrupted. Choose “Update now” again to continue it.") from last

    def cleanup(self) -> None:
        shutil.rmtree(self.temp, ignore_errors=True)


# ---------------------------------------------------------------------------
# The user's data
# ---------------------------------------------------------------------------

DATA_FILES = ("settings.json", "blocklist_cache.txt", "dns_original.json")


def copy_database(src: Path, dst: Path) -> None:
    """SQLite's backup API: complete and consistent, also while in use."""
    source = sqlite3.connect(str(src), timeout=15)
    try:
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target)
            target.execute("PRAGMA journal_mode = DELETE")
            if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("the copy failed its integrity check")
        finally:
            target.close()
    finally:
        source.close()


def backup_data(data_dir: Path, old: str, new: str, now: datetime | None = None) -> Path:
    """Copy the user's data to <data dir>/pre-update-<old>-to-<new>-<time>.
    The data itself is only read. Keeps the last KEEP_BACKUPS copies."""
    stamp = f"{now or datetime.now():%Y%m%d-%H%M%S}"
    target = data_dir / f"{BACKUP_PREFIX}{old}-to-{new}-{stamp}"
    work = data_dir / f".{target.name}.partial"
    shutil.rmtree(work, ignore_errors=True)
    try:
        work.mkdir(parents=True)
        for name in DATA_FILES:
            if (data_dir / name).is_file():
                shutil.copy2(data_dir / name, work / name)
        if (data_dir / "stats.db").is_file():
            copy_database(data_dir / "stats.db", work / "stats.db")
        shutil.rmtree(target, ignore_errors=True)
        os.replace(work, target)
    except (OSError, sqlite3.Error) as exc:
        shutil.rmtree(work, ignore_errors=True)
        raise UpdateError(f"Your data couldn't be backed up, so the update was not installed. ({exc})") from exc
    prune_backups(data_dir)
    return target


def prune_backups(folder: Path, prefix: str = BACKUP_PREFIX, keep: int = KEEP_BACKUPS) -> None:
    """Delete all but the newest copies (by the time in their name)."""
    found = [p for p in folder.glob(prefix + "*") if re.search(r"-\d{8}-\d{6}$", p.name) and p.is_dir()]
    for p in sorted(found, key=lambda p: p.name[-15:])[:-keep]:
        shutil.rmtree(p, ignore_errors=True)


# ---------------------------------------------------------------------------
# Across the restart
# ---------------------------------------------------------------------------

def set_pending(data_dir: Path, old: str, new: str) -> None:
    (data_dir / STARTED_FILE).unlink(missing_ok=True)
    _write_json(data_dir / PENDING_FILE, {"from": old, "to": new})


def clear_pending(data_dir: Path) -> None:
    (data_dir / PENDING_FILE).unlink(missing_ok=True)


def mark_started(data_dir: Path, version: str | None = None) -> str | None:
    """Called once the window runs. If an update was under way, tells the
    installer's helper that this version works, and returns a note to show."""
    version = version or platform_base.APP_VERSION
    path = data_dir / PENDING_FILE
    if not path.exists():
        return None
    pending = _read_json(path)
    tmp = data_dir / (STARTED_FILE + ".tmp")
    tmp.write_text(version, encoding="ascii")
    os.replace(tmp, data_dir / STARTED_FILE)
    path.unlink(missing_ok=True)
    if pending.get("to") == version:
        return f"Updated to {version}. Your settings and statistics were kept."
    return (f"The update to {pending.get('to', 'the new version')} didn't finish, so you still have Snip {version}. "
            "Your settings and statistics weren't changed.")
