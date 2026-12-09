"""The Chrome statistics bridge (native_host.py)."""
import base64
import hashlib
import io
import json
import struct
from pathlib import Path

import pytest

import native_host as NH
import stats

EXTENSION = Path(__file__).resolve().parents[2] / "chrome-extension"


def frame(msg) -> bytes:
    data = json.dumps(msg).encode()
    return struct.pack("=I", len(data)) + data


def unframe_all(raw: bytes) -> list:
    out, i = [], 0
    while i < len(raw):
        (n,) = struct.unpack("=I", raw[i:i + 4])
        out.append(json.loads(raw[i + 4:i + 4 + n]))
        i += 4 + n
    return out


@pytest.fixture
def db(tmp_path):
    from datetime import datetime
    d = stats.StatsDB(tmp_path / "stats.db", now=lambda: datetime(2026, 12, 9, 15))
    yield d
    d.close()


def test_extension_id_matches_manifest_key():
    """The bridge only accepts the extension whose public key is in the manifest."""
    key = json.loads((EXTENSION / "manifest.json").read_text())["key"]
    digest = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in digest) == NH.EXTENSION_ID
    manifest = json.loads((EXTENSION / "manifest.json").read_text())
    assert "nativeMessaging" in manifest["permissions"]


def test_host_manifest():
    m = NH.manifest("/Applications/Snip.app/Contents/MacOS/Snip")
    assert m["name"] == "com.snip.stats" and m["type"] == "stdio"
    assert m["allowed_origins"] == [f"chrome-extension://{NH.EXTENSION_ID}/"]


def test_started_by_chrome_detection():
    assert NH.is_native_host_call(["Snip", f"chrome-extension://{NH.EXTENSION_ID}/"])
    assert NH.is_native_host_call(["x", "chrome-extension://abc/", "--parent-window=0"])
    assert NH.is_native_host_call(["main.py", "--native-host"])
    assert not NH.is_native_host_call(["Snip", "--background"])


def test_counts_recorded_once_per_batch(db):
    msgs = [{"type": "ping"},
            {"type": "counts", "batch_id": "3f2a9c1e-0000-4000-8000-000000000001",
             "hour": "2026-12-09 14", "domains": {"ads.example.com": 3, "t.example": 1}},
            {"type": "counts", "batch_id": "3f2a9c1e-0000-4000-8000-000000000001",
             "hour": "2026-12-09 14", "domains": {"ads.example.com": 3, "t.example": 1}}]
    out = io.BytesIO()
    assert NH.serve(db, io.BytesIO(b"".join(frame(m) for m in msgs)), out) == 0
    replies = unframe_all(out.getvalue())
    assert replies[0]["ok"] and replies[0]["app"] == "Snip"
    assert replies[1] == {"ok": True, "recorded": True}
    assert replies[2] == {"ok": True, "recorded": False}  # a retry: not counted twice
    life = db.lifetime()
    assert life["chrome_blocked"] == 4 and life["dns_blocked"] == 0
    assert db.q("SELECT hour FROM hourly") == [("2026-12-09 14",)]


def test_bad_messages_get_errors_and_change_nothing(db):
    bad = [{"type": "nope"},
           {"type": "counts", "batch_id": "x", "hour": "2026-12-09 14", "domains": {}},
           {"type": "counts", "batch_id": "abcdefgh", "hour": "yesterday", "domains": {}},
           {"type": "counts", "batch_id": "abcdefgh", "hour": "2030-01-01 00", "domains": {}}]
    out = io.BytesIO()
    NH.serve(db, io.BytesIO(b"".join(frame(m) for m in bad)), out)
    assert [r["ok"] for r in unframe_all(out.getvalue())] == [False] * 4
    assert db.lifetime()["total_blocked"] == 0


def test_junk_domains_and_counts_are_skipped(db):
    from datetime import datetime
    _, _, domains = NH.parse_counts(
        {"batch_id": "abcdefgh1", "hour": "2026-12-09 10",
         "domains": {"ok.com": 2, "Bad Name": 1, "neg.com": -1, "big.com": 10**9, "t.com": True}},
        datetime(2026, 12, 9, 12))
    assert domains == {"ok.com": 2}


def test_oversized_message_is_refused(db):
    out = io.BytesIO()
    assert NH.serve(db, io.BytesIO(struct.pack("=I", 50 * 1024 * 1024)), out) == 1
    assert unframe_all(out.getvalue())[0]["ok"] is False


def test_register_writes_manifests(plat, tmp_path, monkeypatch):
    dirs = [tmp_path / "Chrome" / "NativeMessagingHosts", tmp_path / "Edge" / "NativeMessagingHosts"]
    monkeypatch.setattr(plat, "native_host_manifest_dirs", lambda: dirs)
    written = plat.register_native_host()
    assert len(written) == 2
    m = json.loads(written[0].read_text())
    wrapper = Path(m["path"])
    assert wrapper.exists() and "--native-host" in wrapper.read_text()
    plat.unregister_native_host()
    assert not any(f.exists() for f in written)
