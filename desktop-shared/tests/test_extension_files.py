"""The extension's permanent folder and the backups of its data."""
import base64
import hashlib
import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest

import extension_files as E
import native_host as NH
import stats
import updater as U
from fake_github import FakeGitHub

EXTENSION = Path(__file__).resolve().parents[2] / "chrome-extension"
KEY = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))["key"]


def tree(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def make(root: Path, version: str, **files) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps({"version": version, "key": KEY}))
    for name, text in files.items():
        f = root / name.replace("__", "/")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return root


def zipped(root: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in tree(root).items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
def env(plat, tmp_path, monkeypatch):
    """A bundled 1.5.0 and a published 1.6.0."""
    gh = FakeGitHub()
    monkeypatch.setattr(E, "bundled_dir", lambda p: make(tmp_path / "bundled", "1.5.0", background="old", lib__gone="x"))
    monkeypatch.setattr(NH, "make_updater", lambda p: U.Updater(p.data_dir() / E.BACKUPS, gh.source(), "1.5.0",
                                                                temp=tmp_path / "temp"))
    new = make(tmp_path / "new", "1.6.0", background="new", lib__added="y")
    gh.publish = lambda sums="good", data=None: gh.add("1.6.0", {"Snip-Chrome-extension-v1.6.0.zip": data or zipped(new)}, sums=sums)
    yield gh
    gh.close()


def ask(plat, kind, **kw):
    """One message through the real message loop; returns (progress…, reply)."""
    db = stats.StatsDB(plat.data_dir() / "stats.db")
    out = io.BytesIO()
    from test_native_host import frame, unframe_all
    NH.serve(db, io.BytesIO(frame({"type": kind, **kw})), out)
    db.close()
    return unframe_all(out.getvalue())


def test_the_real_extension_can_be_installed(plat):
    info = E.InstalledExtension(plat).install_bundled()
    folder = Path(info["path"])
    assert folder == plat.data_dir() / "extension" and info["token"]
    assert info["version"] == json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))["version"]
    names = set(tree(folder))
    assert {"background.js", "rules/rules.json", E.MARK} <= names
    assert not any(n.startswith(("scripts", "_metadata")) or n == "package.json" for n in names)


def test_install_keeps_newer_files_and_the_token(plat, env):
    ext = E.InstalledExtension(plat)
    first = ext.install_bundled()
    assert ext.install_bundled() == first
    make(ext.folder, "1.7.0")
    assert ext.install_bundled()["version"] == "1.7.0"
    (ext.folder / E.MARK).unlink()  # replaced by hand
    again = ext.install_bundled(at_least="1.7.0")
    assert again["version"] == "1.7.0" and again["token"]


def test_install_never_downgrades_a_running_extension(plat, env):
    with pytest.raises(U.UpdateError, match="Update the Snip app first"):
        E.InstalledExtension(plat).install_bundled(at_least="1.6.0")
    assert not E.InstalledExtension(plat).info()["installed"]


def test_update_through_the_bridge(plat, env):
    env.publish()
    token = ask(plat, "extension_install", version="1.5.0")[-1]["extension"]["token"]
    folder = plat.data_dir() / "extension"
    (folder / "_metadata").mkdir()
    (folder / "_metadata" / "chrome").write_text("Chrome's own")
    *progress, reply = ask(plat, "extension_update", version="1.6.0")
    assert reply["ok"] and reply["extension"]["version"] == "1.6.0" and reply["extension"]["token"] == token
    assert progress and progress[-1] == {"progress": 1.0}
    files = tree(folder)
    assert files["background"] == b"new" and "lib/added" in files and "lib/gone" not in files
    assert files["_metadata/chrome"] == b"Chrome's own"
    saved = next((plat.data_dir() / E.BACKUPS).glob("files-1.5.0-*"))
    assert tree(saved)["background"] == b"old"
    n = len(env.requests)
    assert ask(plat, "extension_update", version="1.6.0")[-1]["ok"]  # again: only a reload is needed
    assert len(env.requests) == n


@pytest.mark.parametrize("case", ["wrong checksum", "no checksum", "other key", "other version", "path outside"])
def test_bad_downloads_change_nothing(plat, env, tmp_path, case):
    bad = make(tmp_path / "bad", "1.6.1" if case == "other version" else "1.6.0", background="evil")
    if case == "other key":
        (bad / "manifest.json").write_text(json.dumps({"version": "1.6.0", "key": base64.b64encode(b"x").decode()}))
    data = zipped(bad)
    if case == "path outside":
        buf = io.BytesIO(data)
        with zipfile.ZipFile(buf, "a") as z:
            z.writestr("../evil.txt", "x")
        data = buf.getvalue()
    env.publish({"wrong checksum": "wrong", "no checksum": None}.get(case, "good"), data)
    ask(plat, "extension_install")
    before = tree(plat.data_dir() / "extension")
    reply = ask(plat, "extension_update", version="1.6.0")[-1]
    assert reply["ok"] is False and reply["error"]
    assert tree(plat.data_dir() / "extension") == before
    assert not list(plat.data_dir().rglob("evil*"))


def test_failed_replacement_puts_the_old_files_back(plat, env, monkeypatch):
    env.publish()
    ask(plat, "extension_install")
    before = tree(plat.data_dir() / "extension")
    real, calls = plat.replace_with_retry, []

    def flaky(src, dst, *a, **k):
        calls.append(dst)
        if len(calls) == 2:
            raise PermissionError("in use")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(plat, "replace_with_retry", flaky)
    assert "put back" in ask(plat, "extension_update", version="1.6.0")[-1]["error"]
    assert tree(plat.data_dir() / "extension") == before


def test_git_folders_are_refused(plat, env, tmp_path):
    env.publish()
    ext = E.InstalledExtension(plat)
    ext.install_bundled()
    # .git in the folder itself (a folder, or a file as in git worktrees)
    (ext.folder / ".git").write_text("gitdir: elsewhere")
    before = tree(ext.folder)
    assert "git project" in ask(plat, "extension_update", version="1.6.0")[-1]["error"]
    assert tree(ext.folder) == before
    # a link into a project
    project = tmp_path / "project"
    make(project / "chrome-extension", "1.5.0", background="my work")
    (project / ".git").mkdir()
    shutil.rmtree(ext.folder)
    try:
        ext.folder.symlink_to(project / "chrome-extension", target_is_directory=True)
    except OSError:
        pytest.skip("no permission to make links")
    before = tree(project)
    for kind in ("extension_update", "extension_install"):
        assert "git project" in ask(plat, kind, version="1.5.0" if "install" in kind else "1.6.0")[-1]["error"]
    assert tree(project) == before


def test_a_home_folder_in_git_is_fine(plat, env, tmp_path):
    (tmp_path / ".git").mkdir()
    env.publish()
    ask(plat, "extension_install")
    assert ask(plat, "extension_update", version="1.6.0")[-1]["ok"]


def test_other_peoples_files_are_left_alone(plat, env):
    folder = plat.data_dir() / "extension"
    folder.mkdir()
    (folder / "thesis.txt").write_text("important")
    assert "other files" in ask(plat, "extension_install")[-1]["error"]
    assert tree(folder) == {"thesis.txt": b"important"}


# ---- backups of chrome.storage -----------------------------------------------------------

def put(plat, content, backup_id="backup-0001", size=400_000):
    raw = json.dumps(content, ensure_ascii=False).encode()
    parts = [raw[i:i + size] for i in range(0, len(raw), size)]
    for i, part in enumerate(parts):
        reply = ask(plat, "backup_put", id=backup_id, part=i, parts=len(parts),
                    data=base64.b64encode(part).decode(), sha256=hashlib.sha256(raw).hexdigest())[-1]
    return reply


def get(plat, **kw):
    raw, part = b"", 0
    while True:
        r = ask(plat, "backup_get", part=part, **kw)[-1]
        if not r.get("found"):
            return None
        raw += base64.b64decode(r["data"])
        part += 1
        if part == r["parts"]:
            return json.loads(raw)


def test_storage_backup_round_trip_in_parts(plat):
    content = {"installId": "me", "storage": {"big": "é€😀\"" * 300_000}}
    assert put(plat, content)["saved"]
    assert get(plat) == content and get(plat, id="backup-0001") == content


def test_claimed_backups_are_not_offered_again(plat):
    put(plat, {"installId": "a"}, "backup-0001")
    put(plat, {"installId": "b"}, "backup-0002")
    assert get(plat) == {"installId": "b"}
    assert ask(plat, "backup_claim", id="backup-0002")[-1]["claimed"]
    assert get(plat) is None                                        # the older one is out of date too
    assert get(plat, id="backup-0001") == {"installId": "a"}        # but nothing was deleted
    put(plat, {"installId": "c"}, "backup-0003")
    assert get(plat) == {"installId": "c"}


def test_bad_backups_are_refused(plat):
    ok = {"id": "backup-0001", "part": 0, "parts": 1, "data": base64.b64encode(b'{"installId":"x"}').decode()}
    for change in ({"id": "../../x/y/z"}, {"part": 1}, {"parts": 10**9}, {"data": "%%"}, {"sha256": "0" * 64}):
        assert ask(plat, "backup_put", **{**ok, **change})[-1]["ok"] is False
    assert get(plat) is None


def test_old_storage_backups_are_pruned(plat):
    for i in range(E.KEEP_STORAGE + 3):
        put(plat, {"installId": str(i)}, f"backup-{i:04}")
    assert len(list((plat.data_dir() / E.BACKUPS).glob("storage-*"))) == E.KEEP_STORAGE
