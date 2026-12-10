"""
extension_files.py: the Chrome extension's permanent folder, and backups of
its data.

Chrome runs an unpacked extension straight from a folder and an extension
can't change its own files, so the app keeps an installed copy:

    Platform.extension_dir()           the folder to load in chrome://extensions
    …/snip-installed.json              marks it as the app's copy. Its token lets
                                       the extension see that it runs from here
    <data dir>/extension-backups/      copies of chrome.storage (*.json) and of
                                       replaced extension files (files-…/)

The extension asks for all of this over the Chrome bridge (native_host.py).
A folder that belongs to a git project is never changed.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

import updater
from updater import UpdateError

EXTENSION_ID = "jejkcfepcpnlbioppnkpbcbdplpndlef"  # from the "key" in manifest.json
MARK = "snip-installed.json"
KEEP_FILES = {"_metadata"}                 # written by Chrome itself
NOT_SHIPPED = {"scripts", "package.json", "_metadata", "node_modules", ".DS_Store", MARK}
MAX_UNPACKED = 200 * 1024 * 1024
BACKUPS = "extension-backups"
FILES_PREFIX = "files-"
KEEP_STORAGE = 10
PART_BYTES = 450_000        # base64 of one part stays below Chrome's 1 MB per message
MAX_PARTS = 200
_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}\Z", re.ASCII)


class GitFolder(UpdateError):
    """The folder is somebody's project, not an installed copy."""


# ---------------------------------------------------------------------------
# Reading a copy of the extension
# ---------------------------------------------------------------------------

def shipped_files(root: Path) -> list[str]:
    """The files of the extension in `root` that belong in a release (the same
    ones as build-extension.yml zips), as paths with forward slashes."""
    out = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_file() and not path.is_symlink() and rel.parts[0] not in NOT_SHIPPED and rel.name != ".DS_Store":
            out.append(rel.as_posix())
    return out


def read_manifest(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def extension_id(manifest: dict) -> str | None:
    try:
        digest = hashlib.sha256(base64.b64decode(manifest["key"], validate=True)).hexdigest()[:32]
    except (KeyError, TypeError, ValueError, binascii.Error):
        return None
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def check_copy(folder: Path, version: str) -> None:
    """Refuse anything that isn't exactly this version of the Snip extension.
    (Another key would give it another ID, and Chrome would lose its data.)"""
    m = read_manifest(folder)
    if not m or extension_id(m) != EXTENSION_ID:
        raise UpdateError("That isn't the Snip extension. Nothing was changed.")
    if m.get("version") != version:
        raise UpdateError(f"The files are version {m.get('version')}, not {version}. Nothing was changed.")


def bundled_dir(p) -> Path:
    """The extension that comes with the app (from source: the project's)."""
    packed = p.resource_path("chrome-extension")
    return packed if packed.is_dir() else Path(__file__).resolve().parent.parent / "chrome-extension"


# ---------------------------------------------------------------------------
# The installed copy
# ---------------------------------------------------------------------------

def refuse_git(folder: Path, data_root: Path) -> None:
    """Raise GitFolder if `folder` is in a git working copy. Links are followed.
    Folders above the app's own data folder don't count (some people keep
    their whole home folder in git)."""
    real, root = folder.resolve(), data_root.resolve()
    places = [real, *real.parents]
    if root in places:
        places = places[:places.index(root) + 1]
    for place in places:
        if (place / ".git").exists():
            raise GitFolder(f"{folder} is a git project, so Snip doesn't change its files. "
                            "Update it with git, or load Snip from its permanent folder.")


class InstalledExtension:
    def __init__(self, p) -> None:
        self.p = p
        self.folder: Path = p.extension_dir()
        self.backups: Path = p.data_dir() / BACKUPS

    def info(self) -> dict:
        m = read_manifest(self.folder)
        return {"path": str(self.folder), "installed": bool(m), "version": m.get("version") if m else None,
                "token": self._token()}

    def _token(self) -> str | None:
        try:
            token = json.loads((self.folder / MARK).read_text(encoding="utf-8"))["token"]
            return token if isinstance(token, str) else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def install_bundled(self, at_least: str | None = None) -> dict:
        """Make sure the folder has a copy: the app's own, unless the folder
        already has the same or a newer version."""
        source = bundled_dir(self.p)
        version = (read_manifest(source) or {}).get("version")
        if not version:
            raise UpdateError("This copy of the app doesn't include the Chrome extension.")
        have = self.info()["version"]
        best = have if have and not updater.is_newer(version, have) else version
        if at_least and updater.is_newer(at_least, best):
            raise UpdateError(f"The Snip app has version {best} of the extension, and Chrome already runs "
                              f"{at_least}. Update the Snip app first.")
        if best != have:
            self._replace(source, version)
        elif not self._token():  # the files were put there by hand
            refuse_git(self.folder, self.p.data_dir())
            check_copy(self.folder, have)
            self._mark(uuid.uuid4().hex)
        return self.info()

    def _mark(self, token: str) -> None:
        updater._write_json(self.folder / MARK, {"token": token, "about":
                            "Snip's app looks after this folder. Chrome runs the extension from here."})

    def update(self, up: updater.Updater, version: str, progress: updater.Progress | None = None) -> dict:
        """Bring the folder to `version`, the newest release."""
        if updater.version_key(version) is None:
            raise UpdateError("That isn't a version number.")
        refuse_git(self.folder, self.p.data_dir())
        info = self.info()
        if not info["installed"] or not info["token"]:
            raise UpdateError("The extension isn't in its permanent folder yet.")
        if info["version"] == version:
            return info  # an earlier try got this far; Chrome only has to reload
        if not updater.is_newer(version, info["version"]):
            raise UpdateError(f"The permanent folder already has version {info['version']}.")
        release = up.known()
        if not release or release.version != version:
            release = up.check()
        if not release or release.version != version:
            raise UpdateError(f"Snip {version} isn't the newest release any more. Check for updates again.")
        archive = up.fetch(release, "extension", progress)
        with tempfile.TemporaryDirectory(prefix="snip-extension-") as tmp:
            unpack(archive, Path(tmp))
            self._replace(Path(tmp), version)
        up.cleanup()
        return self.info()

    def _replace(self, source: Path, version: str) -> None:
        """Put the files of `source` into the folder. The old files are copied
        first and come back if anything fails. manifest.json is written last,
        so a half-finished copy never claims to be the new version."""
        refuse_git(self.folder, self.p.data_dir())
        check_copy(source, version)
        self.folder.mkdir(parents=True, exist_ok=True)
        if any(self.folder.iterdir()) and extension_id(read_manifest(self.folder) or {}) != EXTENSION_ID:
            raise UpdateError(f"{self.folder} has other files in it. Move them away and try again.")
        saved = self._backup_files()
        token = self._token() or uuid.uuid4().hex
        try:
            self._copy(source, shipped_files(source))
            self._mark(token)
            check_copy(self.folder, version)
        except BaseException as exc:
            if saved:
                self._copy(saved, shipped_files(saved))
            if isinstance(exc, OSError):
                raise UpdateError(f"The extension's files couldn't be replaced, so the old ones were put back. "
                                  f"({exc})") from exc
            raise

    def _copy(self, source: Path, files: list[str]) -> None:
        for rel in sorted(files, key=lambda f: f == "manifest.json"):
            target = self.folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".snip-new")
            shutil.copyfile(source / rel, tmp)
            self.p.replace_with_retry(str(tmp), target)
        wanted = set(files)
        for path in sorted(self.folder.rglob("*"), reverse=True):  # files before their folders
            rel = path.relative_to(self.folder)
            if rel.parts[0] in KEEP_FILES or rel.as_posix() in wanted or rel.as_posix() == MARK:
                continue
            if path.is_dir() and not path.is_symlink():
                if not any(path.iterdir()):
                    path.rmdir()
            else:
                path.unlink()

    def _backup_files(self) -> Path | None:
        m = read_manifest(self.folder)
        if not m:
            return None
        target = self.backups / f"{FILES_PREFIX}{m.get('version', 'unknown')}-{datetime.now():%Y%m%d-%H%M%S}"
        shutil.rmtree(target, ignore_errors=True)
        for rel in shipped_files(self.folder):
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.folder / rel, target / rel)
        updater.prune_backups(self.backups, FILES_PREFIX)
        return target


def unpack(archive: Path, target: Path) -> None:
    """Unzip, refusing names that point outside `target`, links and zip bombs."""
    try:
        with zipfile.ZipFile(archive) as z:
            entries = z.infolist()
            if sum(e.file_size for e in entries) > MAX_UNPACKED:
                raise UpdateError("The download is too large to be the Snip extension.")
            for e in entries:
                name = PurePosixPath(e.filename)
                link = (e.external_attr >> 16) & 0o170000 == 0o120000
                if link or name.is_absolute() or ".." in name.parts or "\\" in e.filename or ":" in e.filename:
                    raise UpdateError("The download has unexpected files in it. Nothing was changed.")
            z.extractall(target)
    except (zipfile.BadZipFile, OSError) as exc:
        raise UpdateError(f"The download couldn't be unpacked. Nothing was changed. ({exc})") from exc


# ---------------------------------------------------------------------------
# Backups of chrome.storage
# ---------------------------------------------------------------------------

class StorageBackups:
    """Full copies of the extension's data, sent in parts (Chrome limits the
    size of a message). `claimed` ones have done their job: the data arrived.
    A fresh extension only takes over a copy nobody has claimed."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)

    def _incoming(self, backup_id: str) -> Path:
        return self.folder / f".incoming-{backup_id}"

    def put(self, msg: dict) -> dict:
        backup_id, part, parts = msg.get("id"), msg.get("part"), msg.get("parts")
        if not isinstance(backup_id, str) or not _ID_RE.match(backup_id):
            raise ValueError("bad id")
        if not (type(part) is int and type(parts) is int and 0 <= part < parts <= MAX_PARTS):
            raise ValueError("bad part")
        try:
            data = base64.b64decode(msg.get("data"), validate=True)
        except (TypeError, ValueError) as exc:
            raise ValueError("bad data") from exc
        work = self._incoming(backup_id)
        work.mkdir(parents=True, exist_ok=True)
        (work / str(part)).write_bytes(data)
        if part < parts - 1:
            return {"saved": False}
        try:
            raw = b"".join((work / str(i)).read_bytes() for i in range(parts))
        except OSError as exc:
            raise ValueError("a part is missing") from exc
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if hashlib.sha256(raw).hexdigest() != msg.get("sha256"):
            raise ValueError("the backup arrived damaged")
        content = json.loads(raw)
        if not isinstance(content, dict) or not isinstance(content.get("installId"), str):
            raise ValueError("not a Snip backup")
        updater._write_json(self._path(backup_id), {"id": backup_id, "claimed": False,
                                                    "savedAt": datetime.now().isoformat(), "content": content})
        self._prune()
        return {"saved": True, "file": str(self._path(backup_id))}

    def _path(self, backup_id: str) -> Path:
        return self.folder / f"storage-{backup_id}.json"

    def _all(self) -> list[Path]:
        """Newest first."""
        return sorted(self.folder.glob("storage-*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)

    def _prune(self) -> None:
        for path in self._all()[KEEP_STORAGE:]:
            path.unlink(missing_ok=True)
        for work in self.folder.glob(".incoming-*"):
            shutil.rmtree(work, ignore_errors=True)

    def get(self, msg: dict) -> dict:
        """One part of a backup: the one with `id`, or the newest unclaimed."""
        want, part = msg.get("id"), msg.get("part", 0)
        if want is not None and (not isinstance(want, str) or not _ID_RE.match(want)):
            raise ValueError("bad id")
        for path in [self._path(want)] if want else self._all():
            data = updater._read_json(path)
            if "content" not in data or (not want and data.get("claimed")):
                continue
            raw = json.dumps(data["content"], ensure_ascii=False).encode("utf-8")
            parts = max(1, -(-len(raw) // PART_BYTES))
            if type(part) is not int or not 0 <= part < parts:
                raise ValueError("bad part")
            chunk = raw[part * PART_BYTES:(part + 1) * PART_BYTES]
            return {"found": True, "id": data["id"], "part": part, "parts": parts,
                    "data": base64.b64encode(chunk).decode("ascii")}
        return {"found": False}

    def claim(self, msg: dict) -> dict:
        """The data of this backup (and so of every older one) has arrived."""
        want = msg.get("id")
        if not isinstance(want, str) or not _ID_RE.match(want):
            raise ValueError("bad id")
        paths = self._all()
        mine = self._path(want)
        if mine not in paths:
            return {"claimed": False}
        for path in paths[paths.index(mine):]:
            data = updater._read_json(path)
            if data and not data.get("claimed"):
                times = path.stat()
                updater._write_json(path, {**data, "claimed": True})
                os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))  # keeps its place in the order
        return {"claimed": True}
