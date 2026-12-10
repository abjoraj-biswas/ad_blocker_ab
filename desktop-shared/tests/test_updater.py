"""Finding, downloading and checking updates (updater.py), against a fake GitHub."""
import json
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import platform_base
import settings
import stats
import updater as U
from controller import Controller
from fake_github import FakeGitHub

EXE, ZIP, EXT = "Snip-Setup-v1.6.0.exe", "Snip-macOS-v1.6.0.zip", "Snip-Chrome-extension-v1.6.0.zip"
FILES = {EXE: b"setup" * 50_000, ZIP: b"mac" * 1000, EXT: b"ext" * 1000}


@pytest.fixture
def gh():
    g = FakeGitHub()
    yield g
    g.close()


@pytest.fixture
def up(gh, tmp_path):
    clock = SimpleNamespace(t=1_800_000_000.0)
    u = U.Updater(tmp_path / "data", gh.source(), "1.5.0", now=lambda: clock.t, temp=tmp_path / "temp")
    u.clock, u.retry_wait = clock, 0
    return u


# ---- versions -------------------------------------------------------------------

def test_versions_compare_as_numbers_not_text():
    order = ["0.9.9", "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta.2", "1.0.0-beta.11",
             "1.0.0-rc.1", "1.0.0", "1.9.2", "1.10.0", "2.0.0"]
    assert sorted(reversed(order), key=U.version_key) == order
    assert U.is_newer("1.10.0", "1.9.2") and U.is_newer("v1.5.1", "1.5.0")
    assert not U.is_newer("1.5.0", "1.5.0") and not U.is_newer("1.4.9", "1.5.0")
    assert not U.is_newer("1.5.0-beta.1", "1.5.0")


@pytest.mark.parametrize("bad", ["", "pre", "1.5", "1.5.0.1", "01.2.3", "latest", "1.5.0\n../x", "1.5.0\n", None, 5, "v1.5.0/.."])
def test_not_a_version(bad):
    assert U.version_key(bad) is None and not U.is_newer(bad, "1.0.0")


def test_current_version_comes_from_the_version_script_constant(tmp_path):
    assert U.Updater(tmp_path).version == platform_base.APP_VERSION


# ---- choosing a file ---------------------------------------------------------------

def test_exact_asset_names(gh):
    r = U.parse_release(gh.add("1.6.0", {**FILES, "Snip-Windows-portable-v1.6.0.zip": b"p", "x.exe": b"x"}), gh.source())
    assert (r.asset("windows"), r.asset("macos"), r.asset("extension")) == (EXE, ZIP, EXT)


def test_names_match_the_release_workflow():
    from pathlib import Path
    flow = (Path(__file__).resolve().parents[2] / ".github/workflows/release.yml").read_text(encoding="utf-8")
    for name in U.ASSETS.values():
        assert name.replace("{version}", "$VERSION") in flow
    assert U.SUMS in flow


def test_missing_assets_are_explained(gh):
    r = U.parse_release(gh.add("1.6.0", {EXE: b"x"}), gh.source())
    with pytest.raises(U.NoDownload, match="no download for your system"):
        r.asset("macos")
    r = U.parse_release(gh.add("1.6.0", {EXE: b"x"}, sums=None), gh.source())
    with pytest.raises(U.ChecksumError):
        r.asset("windows")
    for assets in (None, [], [None, {}, {"name": EXE}]):
        assert U.parse_release({"tag_name": "v1.6.0", "assets": assets}).assets == {}


@pytest.mark.parametrize("url", [
    "https://evil.example/Snip-Setup-v1.6.0.exe",
    "http://github.com/abjoraj-biswas/snip/releases/download/v1.6.0/Snip-Setup-v1.6.0.exe",
    "https://github.com/someone/snip/releases/download/v1.6.0/Snip-Setup-v1.6.0.exe",
    "https://github.com/abjoraj-biswas/snip/releases/download/v1.5.0/Snip-Setup-v1.6.0.exe"])
def test_files_from_elsewhere_are_ignored(url):
    r = U.parse_release({"tag_name": "v1.6.0", "assets": [{"name": EXE, "size": 5, "browser_download_url": url}]})
    assert r.assets == {}


def test_only_githubs_servers_are_allowed():
    s = U.Source()
    assert s.allows("https://github.com/x") and s.allows("https://objects.githubusercontent.com/x?y")
    assert s.allows("https://release-assets.githubusercontent.com/x")
    for bad in ("http://github.com/x", "https://github.com.evil.example/", "https://raw.githubusercontent.com/x",
                "https://a@github.com/", "file:///etc/passwd", "https://evil.example/github.com"):
        assert not s.allows(bad)


# ---- checking ------------------------------------------------------------------------

def test_check_finds_the_newest_release(gh, up):
    gh.add("1.10.0", FILES)
    assert up.check().version == "1.10.0" and up.available().version == "1.10.0"
    path, headers = gh.requests[0]
    assert path.endswith("/releases/latest")
    assert headers["user-agent"] == "Snip/1.5.0" and headers["accept"] == "application/vnd.github+json"


def test_drafts_prereleases_and_odd_tags(gh, up):
    gh.add("1.6.0", FILES)
    gh.add("1.7.0-beta.1", FILES, prerelease=True)
    gh.add("1.9.0", FILES, draft=True)
    gh.add("1.8.0", FILES, tag_name="pre", prerelease=True)
    assert up.check().version == "1.6.0"
    assert up.check(beta=True).version == "1.7.0-beta.1"
    assert up.available() is None and up.available(beta=True)  # beta switched off again: not offered


def test_no_release_yet_and_same_version(gh, up):
    assert up.check() is None and up.available() is None and up.last_checked() == up.clock.t
    gh.add("1.5.0", FILES)
    assert up.check().version == "1.5.0" and up.available() is None


def test_etag_saves_the_answer(gh, up):
    gh.add("1.6.0", FILES)
    up.check()
    up.clock.t += 100
    assert up.check().version == "1.6.0"  # 304: from the cache
    assert "if-none-match" not in gh.requests[0][1] and gh.requests[1][1]["if-none-match"]
    assert up.last_checked() == up.clock.t
    up.check(beta=True)                   # another address: its own ETag
    assert "if-none-match" not in gh.requests[2][1]


def test_once_a_day_also_after_a_failure(gh, up):
    assert up.due()
    gh.fail = (500, {})
    with pytest.raises(U.UpdateError, match="error 500"):
        up.check()
    assert not up.due() and up.last_checked() is None
    up.clock.t += U.CHECK_SECONDS - 1
    assert not up.due()
    up.clock.t += 1
    assert up.due()
    up._save({"tried_at": up.clock.t + 10**7})  # the clock was wrong once
    assert up.due()


@pytest.mark.parametrize("code,headers,wait", [
    (429, {"Retry-After": "120"}, 120), (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000600"}, 600),
    (403, {}, 3600), (429, {"Retry-After": "999999999"}, U.CHECK_SECONDS), (403, {"X-RateLimit-Reset": "5"}, 60)])
def test_rate_limit(gh, up, code, headers, wait):
    gh.add("1.6.0", FILES)
    up.check()
    gh.fail = (code, headers)
    with pytest.raises(U.RateLimited, match="Try again in about"):
        up.check()
    n = len(gh.requests)
    with pytest.raises(U.RateLimited):
        up.check()
    assert len(gh.requests) == n              # GitHub isn't asked again before that
    assert up.available().version == "1.6.0"  # and what we knew is still there
    gh.fail = None
    up.clock.t += wait + 1
    assert up.check().version == "1.6.0"


def test_offline_and_garbage(gh, up, monkeypatch):
    class Garbage:
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n): return b"<html>login</html>"
    monkeypatch.setattr(up, "_open", lambda *a: Garbage())
    with pytest.raises(U.UpdateError, match="couldn't be read"):
        up.check()
    monkeypatch.undo()
    gh.close()
    with pytest.raises(U.UpdateError, match="internet connection"):
        up.check()
    gh.servers = []


def test_damaged_state_file_is_harmless(up):
    up.data_dir.mkdir()
    for text in ("", "[]", '{"release": 5, "checked_at": "x", "tried_at": "y"}'):
        (up.data_dir / U.STATE_FILE).write_text(text)
        assert up.known() is None and up.due() and up.last_checked() is None


# ---- downloading --------------------------------------------------------------------

def test_download_with_progress(gh, up):
    gh.add("1.6.0", FILES)
    seen = []
    path = up.fetch(up.check(), "windows", lambda f, m: seen.append(f))
    assert path.name == EXE and path.read_bytes() == FILES[EXE]
    assert seen == sorted(seen) and seen[-1] == 1.0 and len(seen) > 1
    assert not any("evil" in p for p, _ in gh.requests)
    up.cleanup()
    assert not up.temp.exists()


def test_wrong_checksum_is_refused_and_deleted(gh, up):
    gh.add("1.6.0", FILES, sums="wrong")
    with pytest.raises(U.ChecksumError, match="doesn't match"):
        up.fetch(up.check(), "windows")
    assert not list((up.temp / "v1.6.0").iterdir())


def test_missing_checksum_is_refused_before_downloading(gh, up):
    gh.add("1.6.0", FILES)
    gh.files["v1.6.0/SHA256SUMS.txt"] = b"0" * 64 + b"  other.zip\n"
    with pytest.raises(U.ChecksumError, match="isn't listed"):
        up.fetch(up.check(), "windows")
    assert not any(p.endswith(".exe") for p, _ in gh.requests)


def test_parse_sums():
    a, b = "a" * 64, "B" * 64
    assert U.parse_sums(f"{a}  x.zip\r\n{b} *y z.exe\nnonsense\n") == {"x.zip": a, "y z.exe": b.lower()}
    with pytest.raises(U.ChecksumError):
        U.parse_sums(f"{a}  x.zip\n{b}  x.zip\n")


def test_interrupted_download_continues(gh, up):
    gh.add("1.6.0", FILES)
    gh.cut_after = [100_000, 70_000]
    assert up.fetch(up.check(), "windows").read_bytes() == FILES[EXE]
    ranges = [h["range"] for p, h in gh.requests if p.startswith("/cdn/") and "range" in h]
    assert ranges == ["bytes=100000-", "bytes=170000-"]


def test_gives_up_then_continues_next_time(gh, up):
    gh.add("1.6.0", FILES)
    gh.cut_after = [1000] * U.ATTEMPTS
    r = up.check()
    with pytest.raises(U.UpdateError, match="continue"):
        up.fetch(r, "windows")
    assert (up.temp / "v1.6.0" / (EXE + ".part")).stat().st_size == 1000 * U.ATTEMPTS
    assert up.fetch(r, "windows").read_bytes() == FILES[EXE]


def test_server_without_ranges_starts_over(gh, up):
    gh.add("1.6.0", FILES)
    gh.cut_after, gh.ranges = [100_000], False
    assert up.fetch(up.check(), "windows").read_bytes() == FILES[EXE]


def test_too_large_and_redirected_downloads_are_stopped(gh, up):
    gh.add("1.6.0", FILES)
    r = up.check()
    gh.files[f"v1.6.0/{EXE}"] += b"more"
    with pytest.raises(U.ChecksumError, match="larger"):
        up.fetch(r, "windows")
    gh.redirect_to = "http://localhost:1/evil"
    with pytest.raises(U.UpdateError, match="isn't GitHub's"):
        up.fetch(r, "windows")


def test_older_downloads_are_removed(gh, up):
    (up.temp / "v1.5.5").mkdir(parents=True)
    gh.add("1.6.0", FILES)
    up.fetch(up.check(), "macos")
    assert [p.name for p in up.temp.iterdir()] == ["v1.6.0"]


# ---- release notes ---------------------------------------------------------------------

def test_notes_are_plain_text():
    md = ('**Snip** cuts &amp; more.\n\n<p>\n<img src="https://x/y.png">\n</p>\n\n## New\n- A [link](https://evil)\n'
          '* `code` and *this*\n\n| For | File |\n|---|---|\n| Mac | [zip](u) |\n<!-- checksums -->\n```\nabc\n```\n')
    assert U.plain_notes(md) == ("Snip cuts & more.\n\nNew\n• A link\n• code and this\n\nFor · File\nMac · zip\n\nabc")


# ---- the user's data ----------------------------------------------------------------------

def fill(p):
    s = settings.load()
    s.update(custom_block=["ads.example.com"], allowlist=["ok.example"], protection_enabled=True, theme="dark")
    settings.save(s)
    (p.data_dir() / "blocklist_cache.txt").write_text("a.example\nb.example\n")
    db = stats.open_db(p.data_dir())
    db.record(dns={"a.example": 5}, chrome={"b.example": 7}, protected_seconds=60)
    return db


def test_backup_has_everything_even_while_in_use(plat):
    db = fill(plat)  # open, with its newest rows still in the -wal file
    before = {p.name: p.read_bytes() for p in plat.data_dir().iterdir() if p.suffix in (".json", ".txt")}
    folder = U.backup_data(plat.data_dir(), "1.5.0", "1.6.0", datetime(2026, 12, 10, 9, 8, 7))
    assert folder.parent == plat.data_dir() and folder.name == "pre-update-1.5.0-to-1.6.0-20261210-090807"
    assert sorted(p.name for p in folder.iterdir()) == ["blocklist_cache.txt", "settings.json", "stats.db"]
    assert (folder / "settings.json").read_bytes() == before["settings.json"]
    assert (folder / "blocklist_cache.txt").read_bytes() == before["blocklist_cache.txt"]
    c = sqlite3.connect(folder / "stats.db")
    assert c.execute("SELECT total_blocked, protected_seconds FROM lifetime").fetchone() == (12, 60)
    c.close()
    assert db.lifetime()["total_blocked"] == 12
    db.close()


def test_keeps_the_last_three_backups(plat):
    db = fill(plat)
    t = datetime(2026, 12, 10)
    # 1.9 -> 1.10: the names don't sort by age, the times do
    for i, (a, b) in enumerate([("1.8.0", "1.9.0"), ("1.9.0", "1.10.0"), ("1.10.0", "1.11.0"), ("1.11.0", "1.12.0")]):
        U.backup_data(plat.data_dir(), a, b, t + timedelta(days=i))
    left = {p.name.split("-to-")[0] for p in plat.data_dir().glob("pre-update-*")}
    assert left == {"pre-update-1.9.0", "pre-update-1.10.0", "pre-update-1.11.0"}
    db.close()


def test_failed_backup_stops_the_update(gh, plat, monkeypatch):
    (plat.data_dir() / "stats.db").write_bytes(b"not a database at all" * 100)
    with pytest.raises(U.UpdateError, match="couldn't be backed up"):
        U.backup_data(plat.data_dir(), "1.5.0", "1.6.0")
    assert not [p for p in plat.data_dir().iterdir() if "pre-update" in p.name]


# ---- the whole flow, up to the platform -----------------------------------------------------

def controller(gh, plat, tmp_path, monkeypatch, install):
    gh.add("1.6.0", FILES)
    plat.update_kind = "windows"
    monkeypatch.setattr(plat, "install_update", install)
    ctrl = Controller()
    ctrl.updater = U.Updater(plat.data_dir(), gh.source(), "1.5.0", temp=tmp_path / "temp")
    ctrl.updater.check()
    return ctrl


def test_update_backs_up_before_installing(gh, plat, sandbox, tmp_path, monkeypatch):
    db = fill(plat)
    db.close()
    hosts = sandbox.read_bytes()
    seen = {}

    def install(path, version):
        seen.update(path=path.read_bytes(), version=version,
                    backups=len(list(plat.data_dir().glob("pre-update-1.5.0-to-1.6.0-*"))))
    ctrl = controller(gh, plat, tmp_path, monkeypatch, install)
    ctrl.install_update(ctrl.available_update())
    assert seen == {"path": FILES[EXE], "version": "1.6.0", "backups": 1}
    assert sandbox.read_bytes() == hosts
    note = U.mark_started(plat.data_dir(), "1.6.0")
    assert note.startswith("Updated to 1.6.0") and (plat.data_dir() / U.STARTED_FILE).read_text() == "1.6.0"
    assert U.mark_started(plat.data_dir(), "1.6.0") is None  # said once
    ctrl.close()


def test_failed_install_leaves_no_trace(gh, plat, sandbox, tmp_path, monkeypatch):
    def install(path, version):
        raise platform_base.PrivilegeCancelled("no")
    ctrl = controller(gh, plat, tmp_path, monkeypatch, install)
    with pytest.raises(platform_base.PrivilegeCancelled):
        ctrl.install_update(ctrl.available_update())
    assert U.mark_started(plat.data_dir(), "1.5.0") is None


def test_note_after_a_rollback(plat):
    U.set_pending(plat.data_dir(), "1.5.0", "1.6.0")
    assert "didn't finish" in U.mark_started(plat.data_dir(), "1.5.0")


def test_new_settings_have_defaults_and_old_ones_stay(plat):
    path = plat.data_dir() / "settings.json"
    path.write_text(json.dumps({"allowlist": ["x.example"], "theme": "dark"}))
    s = settings.load()
    assert (s["check_updates"], s["beta_updates"], s["update_later"]) == (True, False, None)
    assert s["allowlist"] == ["x.example"] and s["theme"] == "dark"
