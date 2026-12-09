"""
native_host.py: the Chrome bridge. Chrome starts this program (it's
Snip itself, in "native messaging host" mode) whenever the extension
sends its blocked-request counts, and the counts go straight into stats.db.

Protocol (Chrome native messaging): each message is 4 bytes of length
(native byte order) followed by UTF-8 JSON, on stdin; replies go to stdout
the same way. Nothing ever leaves this computer.

    {"type": "ping"}                                   -> {"ok": true, ...}
    {"type": "counts", "batch_id": "<uuid>",
     "hour": "2026-12-09 14", "domains": {"ads.example.com": 3, ...}}
                                                       -> {"ok": true, "recorded": true}

A batch id that was already recorded is acknowledged but not counted again
("recorded": false), so the extension can safely retry.

Registration: Platform.register_native_host() writes the host manifest
(com.snip.stats.json) where Chrome, Edge, Brave and Chromium look for
it. Only the Snip extension (EXTENSION_ID) is allowed to connect.
"""
from __future__ import annotations

import json
import logging
import re
import struct
import sys
from datetime import datetime, timedelta
from typing import BinaryIO

HOST_NAME = "com.snip.stats"
# Fixed by the "key" in chrome-extension/manifest.json (only the public key
# is in the repo). tests/test_native_host.py checks the two stay in sync.
EXTENSION_ID = "jejkcfepcpnlbioppnkpbcbdplpndlef"
ALLOWED_ORIGINS = [f"chrome-extension://{EXTENSION_ID}/"]
MAX_MESSAGE = 1024 * 1024  # Chrome's limit for messages sent to a host
MAX_COUNT = 1_000_000      # per domain per batch: anything above is nonsense

_DOMAIN_RE = re.compile(r"^[a-z0-9_.-]{1,253}$")
_HOUR_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}$")
_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")

log = logging.getLogger(__name__)


def is_native_host_call(argv: list[str]) -> bool:
    """Chrome starts the host with the caller's origin as an argument."""
    return any(a.startswith("chrome-extension://") for a in argv[1:]) or "--native-host" in argv


def manifest(path: str) -> dict:
    return {"name": HOST_NAME, "description": "Snip statistics (this computer only)",
            "path": path, "type": "stdio", "allowed_origins": ALLOWED_ORIGINS}


# ---- wire format -------------------------------------------------------------

def read_message(stream: BinaryIO) -> dict | None:
    """One message from Chrome, or None at end of input."""
    head = stream.read(4)
    if len(head) < 4:
        return None
    (length,) = struct.unpack("=I", head)
    if length > MAX_MESSAGE:
        raise ValueError("message too large")
    body = stream.read(length)
    if len(body) < length:
        return None
    return json.loads(body.decode("utf-8"))


def write_message(stream: BinaryIO, msg: dict) -> None:
    data = json.dumps(msg, separators=(",", ":")).encode("utf-8")
    stream.write(struct.pack("=I", len(data)) + data)
    stream.flush()


# ---- handling ------------------------------------------------------------------

def parse_counts(msg: dict, now: datetime) -> tuple[str, datetime, dict[str, int]]:
    """Validate a "counts" message. Returns (batch_id, when, domains)."""
    batch_id = msg.get("batch_id")
    if not isinstance(batch_id, str) or not _ID_RE.match(batch_id):
        raise ValueError("bad batch_id")
    hour = msg.get("hour")
    if not isinstance(hour, str) or not _HOUR_RE.match(hour):
        raise ValueError("bad hour")
    when = datetime.strptime(hour, "%Y-%m-%d %H")
    if when > now + timedelta(days=1):
        raise ValueError("hour is in the future")
    domains = msg.get("domains")
    if not isinstance(domains, dict):
        raise ValueError("bad domains")
    clean: dict[str, int] = {}
    for d, n in domains.items():
        if not isinstance(d, str) or not _DOMAIN_RE.match(d):
            continue  # skip junk, keep the rest
        if isinstance(n, bool) or not isinstance(n, int) or not 0 < n <= MAX_COUNT:
            continue
        clean[d] = n
    return batch_id, when.replace(minute=30), clean


def handle(msg: dict, db) -> dict:
    kind = msg.get("type") if isinstance(msg, dict) else None
    if kind == "ping":
        return {"ok": True, "app": "Snip", "total_blocked": db.lifetime()["total_blocked"]}
    if kind == "counts":
        batch_id, when, domains = parse_counts(msg, db.now())
        recorded = db.record(chrome=domains, when=when, batch_id=batch_id)
        return {"ok": True, "recorded": recorded}
    return {"ok": False, "error": f"unknown message type {kind!r}"}


def serve(db, stdin: BinaryIO, stdout: BinaryIO) -> int:
    """Answer messages until Chrome closes the pipe."""
    while True:
        try:
            msg = read_message(stdin)
        except (ValueError, UnicodeDecodeError) as exc:
            write_message(stdout, {"ok": False, "error": str(exc)})
            return 1
        if msg is None:
            return 0
        try:
            reply = handle(msg, db)
        except ValueError as exc:
            reply = {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 (report, never crash silently)
            log.exception("Native host failed")
            reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        write_message(stdout, reply)


def main(p) -> int:
    """Entry point used by app_main when Chrome starts us."""
    import stats
    db = stats.open_db(p.data_dir())
    try:
        return serve(db, sys.stdin.buffer, sys.stdout.buffer)
    finally:
        db.close()
