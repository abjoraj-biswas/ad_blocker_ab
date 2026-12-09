"""
dns_service.py: the long-running DNS filter process (`--dns-service`).

Started by the system, not by the window:
  macOS    a LaunchDaemon (/Library/LaunchDaemons/com.snip.dnsfilter.plist)
           that starts as root only to open port 53, then immediately drops
           to your user account (--run-as uid:gid).
  Windows  a scheduled task "Snip DNS" that runs as SYSTEM at boot.

Both are restarted automatically if the process stops.

Every few seconds it re-reads settings.json and the blocklist cache, so
changes made in the window (protection on/off, custom lists, updated
blocklists) apply within seconds, with no restart and no password prompt.
It writes blocked lookups and protected time to stats.db.
"""
from __future__ import annotations

import logging
import os
import signal
import threading
import time
from pathlib import Path

import dns_filter
import hosts_manager
import stats

log = logging.getLogger("dns-service")
RELOAD_SECONDS = 3
UPSTREAM_REFRESH_SECONDS = 30


def drop_privileges(run_as: str) -> None:
    """After binding port 53 as root: become the user for everything else."""
    uid, gid = (int(x) for x in run_as.split(":"))
    if os.getuid() != 0:
        return
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    if os.getuid() == 0:
        raise RuntimeError("could not drop root privileges")
    log.info("Running as uid %d", uid)


class Config:
    """Settings + blocklists from disk, reloaded when the files change."""

    def __init__(self, p) -> None:
        self.p = p
        self._stamp = None
        self.enabled = False
        self.domains: list[str] = []
        self.fallback: list[str] = []

    def _files(self) -> list[Path]:
        import blocklists
        import settings as settings_mod
        return [settings_mod.settings_path(), blocklists.cache_path()]

    def reload_if_changed(self) -> bool:
        stamp = tuple((f.stat().st_mtime_ns if f.exists() else 0) for f in self._files())
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        import blocklists
        import settings as settings_mod
        s = settings_mod.load()
        self.enabled = bool(s["protection_enabled"]) and s.get("blocking_method") == "dns"
        self.domains = hosts_manager.filter_domains(
            blocklists.load_cache() + list(s["custom_block"]), s["allowlist"])
        self.fallback = [x for x in s.get("dns_fallback", []) if isinstance(x, str)]
        log.info("Config loaded: protection %s, %d domains", "on" if self.enabled else "off",
                 len(self.domains))
        return True


class Upstreams:
    """The network's real DNS servers, refreshed every 30 s (Wi-Fi changes)."""

    def __init__(self, p, config: Config) -> None:
        self.p, self.config = p, config
        self._servers: list[str] = []
        self._at = 0.0
        self._lock = threading.Lock()

    def __call__(self) -> list[str]:
        with self._lock:
            if time.monotonic() - self._at > UPSTREAM_REFRESH_SECONDS or not self._servers:
                try:
                    found = [s for s in self.p.upstream_dns() if not dns_filter.is_loopback(s)]
                except Exception:  # noqa: BLE001
                    log.exception("Couldn't read the network's DNS servers")
                    found = []
                servers = found or self.config.fallback
                if servers != self._servers:
                    log.info("Upstream DNS: %s", ", ".join(servers) or "(none)")
                self._servers, self._at = servers, time.monotonic()
            return list(self._servers)


def run(p, run_as: str | None = None, port: int = 53) -> int:
    config = Config(p)
    filt = dns_filter.DnsFilter(upstreams=lambda: [])
    server = dns_filter.DnsServer(filt, port=port).bind()  # root needed on macOS
    if run_as:
        drop_privileges(run_as)

    config.reload_if_changed()
    filt.upstreams = Upstreams(p, config)
    db = stats.open_db(p.data_dir())
    recorder = stats.Recorder(db, interval=2.0, protected=lambda: filt.enabled).start()
    filt.on_blocked = recorder.add_dns
    filt.set_blocked(config.domains)
    filt.enabled = config.enabled
    server.start()
    log.info("DNS filter listening on 127.0.0.1:%d", server.port)

    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, lambda *_: stop.set())
        except (ValueError, OSError):
            pass
    try:
        while not stop.wait(RELOAD_SECONDS):
            try:
                if config.reload_if_changed():
                    filt.set_blocked(config.domains)
                    filt.enabled = config.enabled
            except Exception:  # noqa: BLE001 (keep serving with the last good config)
                log.exception("Reloading the configuration failed")
    finally:
        server.stop()
        recorder.stop()
        db.close()
        log.info("DNS filter stopped")
    return 0
