"""
blocklists.py: download, parse and merge public ad/tracker blocklists.

Supported line formats (all three appear in the public lists):
  hosts:   0.0.0.0 ads.example.com      127.0.0.1 tracker.net
  ABP/DNS: ||ads.example.com^           ||tracker.net^$important
  plain:   ads.example.com              *.tracker.net
Comments (#, !), exceptions (@@), regexes and wildcards in the middle of
a name are skipped, since a hosts file cannot express them.
"""
from __future__ import annotations

import logging
import os
import re
import ssl
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import platform_base
from hosts_manager import normalize_domain

log = logging.getLogger(__name__)

USER_AGENT = "MyAdBlocker/1.0 (+personal hosts-file ad blocker)"
TIMEOUT = 30  # seconds per connection attempt


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    description: str


SOURCES: list[Source] = [
    Source("stevenblack", "StevenBlack Unified hosts",
           "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts",
           "Adware + malware, ~85k domains. A safe, popular default."),
    Source("adguard", "AdGuard DNS filter",
           "https://adguardteam.github.io/AdGuardSDNSFilter/Filters/filter.txt",
           "AdGuard's DNS-level ad & tracker list, ~200k domains."),
    Source("oisd_small", "OISD small",
           "https://small.oisd.nl/domainswild2",
           "Tuned to avoid false positives, ~65k domains."),
]
SOURCES_BY_ID = {s.id: s for s in SOURCES}

_ABP_RE = re.compile(r"^\|\|([a-z0-9._-]+)\^(?:\$(.*))?$", re.I)
# ABP options that still mean "block this whole domain" for DNS lists.
_OK_ABP_OPTIONS = {"", "important", "third-party", "3p", "all", "doc", "document"}
_IP_RE = re.compile(r"^(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f:]*:[0-9a-f:.]*)$", re.I)


def parse_list(text: str) -> set[str]:
    """Extract blockable domains from a list in hosts, ABP or plain format."""
    out: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#!" or line.startswith("@@") or line.startswith("["):
            continue

        m = _ABP_RE.match(line)
        if m:
            options = (m.group(2) or "").lower()
            if all(o.strip() in _OK_ABP_OPTIONS for o in options.split(",")):
                d = normalize_domain(m.group(1))
                if d:
                    out.add(d)
            continue
        if line[0] in "|/" or "*" in line.removeprefix("*."):
            continue  # regexes, URL patterns, mid-name wildcards

        line = line.split("#", 1)[0].strip()  # inline comment
        tokens = line.split()
        if not tokens:
            continue
        if _IP_RE.match(tokens[0]):  # hosts format: IP name [name ...]
            candidates = tokens[1:]
        elif len(tokens) == 1:  # plain domain list
            candidates = tokens
        else:
            continue
        for c in candidates:
            d = normalize_domain(c)
            if d:
                out.add(d)
    return out


def _ssl_context() -> ssl.SSLContext:
    # python.org builds on macOS have no system CA bundle; certifi fixes that.
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def download(url: str, progress: Callable[[float], None] | None = None) -> str:
    """Download a text file, reporting progress 0..1 when the size is known."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=_ssl_context()) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        chunks, got = [], 0
        while True:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
            if progress and total:
                progress(min(got / total, 1.0))
    if progress:
        progress(1.0)
    return b"".join(chunks).decode("utf-8", errors="replace")


@dataclass
class UpdateResult:
    domains: set[str]
    per_source: dict[str, int]
    errors: dict[str, str]


def update(source_ids: Iterable[str],
           progress: Callable[[float, str], None] | None = None) -> UpdateResult:
    """Download and merge the selected sources.

    `progress(fraction, message)` is called from the worker thread. A
    failed source is reported in `errors` while the others still count. If
    every source fails, the first error is raised.
    """
    ids = [i for i in source_ids if i in SOURCES_BY_ID]
    if not ids:
        raise ValueError("Select at least one blocklist source.")
    merged: set[str] = set()
    per_source: dict[str, int] = {}
    errors: dict[str, str] = {}
    first_exc: Exception | None = None

    for n, sid in enumerate(ids):
        src = SOURCES_BY_ID[sid]
        base = n / len(ids)

        def report(frac: float, _base=base, _name=src.name):
            if progress:
                progress(_base + frac / len(ids), f"Downloading {_name}…")

        report(0.0)
        try:
            domains = parse_list(download(src.url, report))
            if not domains:
                raise ValueError("the list was empty or in an unknown format")
            per_source[sid] = len(domains)
            merged |= domains
            log.info("%s: %d domains", src.name, len(domains))
        except Exception as exc:  # noqa: BLE001 (keep going with other sources)
            log.warning("Failed to download %s: %s", src.url, exc)
            errors[sid] = str(exc)
            first_exc = first_exc or exc

    if not per_source and first_exc:
        raise first_exc
    if progress:
        progress(1.0, f"Merged {len(merged):,} unique domains")
    return UpdateResult(merged, per_source, errors)


# ---------------------------------------------------------------------------
# Local cache (so turning protection on/off doesn't need the internet)
# ---------------------------------------------------------------------------

def cache_path() -> Path:
    return platform_base.current().data_dir() / "blocklist_cache.txt"


def save_cache(domains: Iterable[str]) -> None:
    path = cache_path()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="cache-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(domains)))
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_cache() -> list[str]:
    path = cache_path()
    if not path.exists():
        return []
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln]
