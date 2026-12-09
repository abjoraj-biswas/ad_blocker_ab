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
import hosts_manager
import platform_ops
import settings as settings_mod

log = logging.getLogger(__name__)


class Controller:
    def __init__(self) -> None:
        self.settings = settings_mod.load()
        self._lock = threading.Lock()  # one hosts operation at a time

    # ---------------------------------------------------------------- status
    def status(self) -> dict:
        """Current state, read from the real hosts file."""
        try:
            text = platform_ops.read_hosts()
            domains = hosts_manager.section_domains(text)
            error = None
        except hosts_manager.HostsFormatError as exc:
            domains, error = None, str(exc)
        except OSError as exc:
            domains, error = None, f"Cannot read hosts file: {exc}"
        return {
            "protected": domains is not None,
            "blocked_count": len(domains) if domains else 0,
            "last_update": self.settings.get("last_update"),
            "hosts_path": str(platform_ops.hosts_path()),
            "has_backup": platform_ops.has_backup(),
            "error": error,
        }

    def save_settings(self) -> None:
        settings_mod.save(self.settings)

    # ----------------------------------------------------------------- apply
    def _wanted_domains(self) -> list[str]:
        return blocklists.load_cache() + list(self.settings["custom_block"])

    def apply(self, enabled: bool | None = None) -> int:
        """Write (or remove) our hosts section to match the settings.

        Returns the number of blocked domains. Skips the write (and so the
        password prompt) if the hosts file already has exactly this content.
        """
        if enabled is None:
            enabled = bool(self.settings["protection_enabled"])
        with self._lock:
            current = platform_ops.read_hosts()
            new_text, count = hosts_manager.compute_new_hosts(
                current, self._wanted_domains(), self.settings["allowlist"], enabled)
            if self._same_block_state(current, new_text):
                log.info("Hosts file already up to date (%d domains)", count)
            else:
                platform_ops.write_hosts(new_text)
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
        self.settings["last_update"] = datetime.now().isoformat(timespec="seconds")
        self.save_settings()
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

    # ---------------------------------------------------------------- restore
    def restore_original(self) -> None:
        with self._lock:
            platform_ops.restore_backup()
        self.settings["protection_enabled"] = False
        self.settings["last_blocked_count"] = 0
        self.save_settings()

    # -------------------------------------------------------------- autostart
    def set_autostart(self, enabled: bool) -> None:
        platform_ops.set_autostart(enabled)
        self.settings["start_at_login"] = enabled
        self.save_settings()
