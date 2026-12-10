"""
controller.py: the app's actions, independent of any UI.

The window, the menu bar icon and the smoke tests all go through this
class. Methods may block (downloads, the password prompt), so the UI calls
them from a worker thread.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Callable

import blocklists
import dns_filter
import extension_files
import hosts_manager
import platform_base
import settings as settings_mod
import stats as stats_mod
import updater

log = logging.getLogger(__name__)


class Controller:
    def __init__(self) -> None:
        self.platform = platform_base.current()
        self.settings = settings_mod.load()
        self._lock = threading.Lock()  # one hosts operation at a time
        self._stats: stats_mod.StatsDB | None = None
        self.stats_error: str | None = None
        self.updater = updater.Updater(self.platform.data_dir())
        self.extension = extension_files.InstalledExtension(self.platform)

    # ------------------------------------------------------------ statistics
    @property
    def stats(self) -> stats_mod.StatsDB | None:
        """The lifetime statistics database (None if it couldn't be opened;
        the reason is in stats_error). Blocking never depends on it."""
        if self._stats is None and self.stats_error is None:
            try:
                self._stats = stats_mod.open_db(self.platform.data_dir())
            except Exception as exc:  # noqa: BLE001
                log.exception("Statistics unavailable")
                self.stats_error = str(exc)
        return self._stats

    def close(self) -> None:
        if self._stats:
            self._stats.close()
            self._stats = None

    @property
    def method(self) -> str:
        return "dns" if self.settings.get("blocking_method") == "dns" else "hosts"

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        """Current state: from the real hosts file, or (DNS filter) from the
        settings plus a live check that the filter answers."""
        if self.method == "dns":
            dns_ok = dns_filter.health_check(timeout=0.4)
            on = bool(self.settings["protection_enabled"]) and dns_ok
            return {
                "protected": on, "method": "dns", "dns_ok": dns_ok,
                "blocked_count": len(self._final_domains()) if on else 0,
                "last_update": self.settings.get("last_update"),
                "hosts_path": str(self.platform.hosts_path()),
                "has_backup": self.platform.has_backup(),
                "error": None if dns_ok else (
                    "The DNS filter isn't answering, so websites may not load. Use Settings → "
                    "Blocking method → Hosts file to restore your normal DNS settings."),
            }
        try:
            text = self.platform.read_hosts()
            domains = hosts_manager.section_domains(text)
            error = None
        except hosts_manager.HostsFormatError as exc:
            domains, error = None, str(exc)
        except OSError as exc:
            domains, error = None, f"Cannot read hosts file: {exc}"
        return {
            "protected": domains is not None, "method": "hosts", "dns_ok": None,
            "blocked_count": len(domains) if domains else 0,
            "last_update": self.settings.get("last_update"),
            "hosts_path": str(self.platform.hosts_path()),
            "has_backup": self.platform.has_backup(),
            "error": error,
        }

    def save_settings(self) -> None:
        settings_mod.save(self.settings)

    # ----------------------------------------------------------------- apply
    def _wanted_domains(self) -> list[str]:
        return blocklists.load_cache() + list(self.settings["custom_block"])

    def _final_domains(self) -> list[str]:
        return hosts_manager.filter_domains(self._wanted_domains(), self.settings["allowlist"])

    def apply(self, enabled: bool | None = None) -> int:
        """Write (or remove) our hosts section to match the settings.

        Returns the number of blocked domains. Skips the write (and so the
        password prompt) if the hosts file already has exactly this content.
        """
        if enabled is None:
            enabled = bool(self.settings["protection_enabled"])
        if self.method == "dns":
            # The DNS filter service re-reads settings.json within seconds:
            # no hosts write, no password prompt.
            count = len(self._final_domains()) if enabled else 0
            self.settings["protection_enabled"] = enabled
            self.settings["last_blocked_count"] = count
            self.save_settings()
            return count
        with self._lock:
            current = self.platform.read_hosts()
            new_text, count = hosts_manager.compute_new_hosts(
                current, self._wanted_domains(), self.settings["allowlist"], enabled)
            if self._same_block_state(current, new_text):
                log.info("Hosts file already up to date (%d domains)", count)
            else:
                self.platform.write_hosts(new_text)
                log.info("Hosts file written: protection=%s, %d domains", enabled, count)
        # Only remember the new state once the write succeeded.
        self.settings["protection_enabled"] = enabled
        self.settings["last_blocked_count"] = count
        self.save_settings()
        return count

    @staticmethod
    def _same_block_state(old: str, new: str) -> bool:
        """True if old and new block exactly the same domains (ignoring our
        comment lines) and the user's lines are identical."""
        if old == new:
            return True
        try:
            return (hosts_manager.section_domains(old) == hosts_manager.section_domains(new)
                    and hosts_manager.replace_section(old, None) == hosts_manager.replace_section(new, None))
        except hosts_manager.HostsFormatError:
            return False

    def set_protection(self, enabled: bool,
                       progress: Callable[[float, str], None] | None = None) -> int:
        """Turn protection on/off. Downloads the lists first if none are cached."""
        if enabled and not blocklists.load_cache() and not self.settings["custom_block"]:
            self.update_blocklists(progress, apply_after=False)
        return self.apply(enabled)

    # ------------------------------------------------------------- blocklists
    def update_blocklists(self, progress: Callable[[float, str], None] | None = None,
                          apply_after: bool = True) -> blocklists.UpdateResult:
        selected = [sid for sid, on in self.settings["sources"].items() if on]
        result = blocklists.update(selected, progress)
        blocklists.save_cache(result.domains)
        self.settings["source_counts"].update(result.per_source)
        self.settings["last_update"] = datetime.now().isoformat(timespec="seconds")
        self.save_settings()
        if self.stats:
            try:
                self.stats.add_blocklist_update()
            except Exception:  # noqa: BLE001 (statistics must never break updates)
                log.exception("Couldn't count the blocklist update")
        if apply_after and self.settings["protection_enabled"]:
            self.apply(True)
        return result

    def update_due(self) -> bool:
        if not self.settings.get("auto_update"):
            return False
        last = self.settings.get("last_update")
        if not last:
            return bool(self.settings["protection_enabled"])
        try:
            age = datetime.now() - datetime.fromisoformat(last)
        except ValueError:
            return True
        return age >= timedelta(days=settings_mod.UPDATE_INTERVAL_DAYS)

    # ---------------------------------------------------------- custom lists
    @staticmethod
    def parse_domain_text(text: str) -> tuple[list[str], list[str]]:
        """Split a textbox into (valid domains, invalid lines)."""
        good, bad = [], []
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            d = hosts_manager.normalize_domain(line)
            (good if d else bad).append(d or line)
        return sorted(set(good)), bad

    def set_custom_lists(self, block: list[str], allow: list[str]) -> int | None:
        self.settings["custom_block"] = block
        self.settings["allowlist"] = allow
        self.save_settings()
        if self.settings["protection_enabled"]:
            return self.apply(True)
        return None

    # -------------------------------------------------------- blocking method
    def set_blocking_method(self, method: str) -> None:
        """Switch between the hosts file and the DNS filter.

        hosts -> dns: install + start the filter, point the system DNS at it,
                      and take our section out of the hosts file (otherwise
                      the hosts file would answer first and nothing would be
                      counted). One password prompt on macOS.
        dns -> hosts: restore the original DNS settings, remove the filter,
                      and write the hosts section back if protection is on.
        """
        if method not in ("hosts", "dns"):
            raise ValueError(f"Unknown blocking method {method!r}")
        installed = self.platform.dns_filter_installed()
        if method == self.method and (installed == (method == "dns")):
            return
        enabled = bool(self.settings["protection_enabled"])
        previous = self.method
        with self._lock:
            current = self.platform.read_hosts()
            if method == "dns":
                new_hosts, _ = hosts_manager.compute_new_hosts(current, [], [], False)
                # Save first, so the service blocks from its first second.
                self.settings["blocking_method"] = "dns"
                self.save_settings()
                try:
                    self.platform.enable_dns_filter(None if new_hosts == current else new_hosts)
                except BaseException:
                    self.settings["blocking_method"] = previous
                    self.save_settings()
                    raise
            else:
                new_hosts, _ = hosts_manager.compute_new_hosts(
                    current, self._wanted_domains(), self.settings["allowlist"], enabled)
                same = self._same_block_state(current, new_hosts)
                self.platform.disable_dns_filter(None if same else new_hosts)
                self.settings["blocking_method"] = "hosts"
                self.save_settings()
        log.info("Blocking method: %s", method)

    # ---------------------------------------------------------------- restore
    def restore_original(self) -> None:
        with self._lock:
            self.platform.restore_backup()
        self.settings["protection_enabled"] = False
        self.settings["last_blocked_count"] = 0
        self.save_settings()

    # -------------------------------------------------------------- autostart
    def set_autostart(self, enabled: bool) -> None:
        self.platform.set_autostart(enabled)
        self.settings["start_at_login"] = enabled
        self.save_settings()

    # ---------------------------------------------------------------- updates
    def available_update(self) -> updater.Release | None:
        """The newer version found by the last check, if any (no network)."""
        return self.updater.available(bool(self.settings["beta_updates"]))

    def show_update_again(self) -> None:
        if self.settings["update_later"]:
            self.settings["update_later"] = None
            self.save_settings()

    def install_update(self, release: updater.Release,
                       progress: Callable[[float, str], None] | None = None) -> None:
        """Download, check, back up the user's data, then start the installer.
        It waits for Snip to quit, so the caller must quit the app now. If
        this raises, nothing was installed and Snip just keeps running.

        The hosts file and the DNS settings aren't touched: protection stays
        as it is, also while the app is being replaced."""
        data_dir, kind = self.platform.data_dir(), self.platform.update_kind
        report = progress or (lambda frac, msg="": None)
        download = self.updater.fetch(release, kind, lambda f, msg: report(f * 0.9, msg))
        report(0.92, "Backing up your settings and statistics…")
        saved = updater.backup_data(data_dir, self.updater.version, release.version)
        log.info("Data backed up to %s", saved)
        report(0.95, f"Installing Snip {release.version}…")
        updater.set_pending(data_dir, self.updater.version, release.version)
        try:
            self.platform.install_update(download, release.version)
        except BaseException:
            updater.clear_pending(data_dir)
            raise
        log.info("The installer for %s is waiting for Snip to quit", release.version)
        report(1.0, "Snip closes now and opens again in a moment…")

    # -------------------------------------------------------------- uninstall
    def uninstall_cleanup(self) -> list[str]:
        """Undo everything Snip changed on this computer (used by the
        Windows uninstaller). Returns a list of what was done.

        The hosts file goes back to its original content by removing only
        our section, which also keeps any lines the user added since. If our
        markers are damaged, the original backup is restored instead.
        """
        done: list[str] = []
        try:
            if self.platform.dns_filter_installed():
                self.settings["protection_enabled"] = False
                self.set_blocking_method("hosts")
                done.append("switched the DNS filter off and restored the original DNS settings")
        except Exception:  # noqa: BLE001 (keep going)
            log.exception("Could not remove the DNS filter during cleanup")
        self.settings["blocking_method"] = "hosts"
        try:
            self.apply(False)
            done.append("removed the Snip section from the hosts file")
        except hosts_manager.HostsFormatError:
            if self.platform.has_backup():
                self.platform.restore_backup()
                done.append("restored the original hosts file from the backup")
        try:
            if self.platform.autostart_enabled():
                self.platform.set_autostart(False)
                done.append("removed the start-at-login task")
        except Exception:  # noqa: BLE001 (keep going; uninstall must not get stuck)
            log.exception("Could not remove start-at-login during cleanup")
        try:
            self.platform.unregister_native_host()
            done.append("removed the Chrome statistics bridge")
        except Exception:  # noqa: BLE001
            log.exception("Could not remove the Chrome bridge registration")
        # stats.db is deliberately kept: a reinstall continues the same lifetime stats.
        return done
