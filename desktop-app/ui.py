"""
ui.py: the MyAdBlocker window (CustomTkinter, dark theme, red accent).

Pages: Dashboard · Blocklists · Custom · Settings

Threading model: anything slow (downloads, the admin password prompt)
runs in a worker thread via `run_task`. Workers never touch Tk; they post
messages to `self._queue`, and `_poll_queue` handles them on the Tk thread
every 100 ms, so the window never freezes.
"""
from __future__ import annotations

import logging
import queue
import ssl
import threading
import urllib.error
from datetime import datetime
from tkinter import messagebox
from typing import Any, Callable

import customtkinter as ctk
from PIL import Image

import blocklists
import hosts_manager
import platform_ops
from controller import Controller

log = logging.getLogger(__name__)

# --- Palette (matches the Chrome extension) ---------------------------------
BG = "#0f1115"
SURFACE = "#171a21"
SURFACE_2 = "#1f232c"
BORDER = "#2a2f3a"
TEXT = "#e8eaef"
MUTED = "#8b93a3"
ACCENT = "#e5383b"
ACCENT_HOVER = "#c62c2f"
OK = "#2fbf71"

AUTO_UPDATE_CHECK_MS = 6 * 60 * 60 * 1000  # re-check every 6 hours


# ---------------------------------------------------------------------------
# Friendly error messages
# ---------------------------------------------------------------------------

def friendly_error(exc: BaseException) -> tuple[str, str]:
    """Map an exception to (title, message) a normal person can act on."""
    log_hint = f"\n\nDetails are in the log:\n{platform_ops.log_dir() / 'myadblocker.log'}"
    if isinstance(exc, platform_ops.PrivilegeCancelled):
        return "Cancelled", "The password prompt was cancelled. Nothing was changed."
    if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError)):
        return ("No internet connection",
                "Couldn't download the blocklists. Check your internet connection and try again.\n"
                f"({getattr(exc, 'reason', exc)})")
    if isinstance(exc, PermissionError):
        return ("Permission denied",
                "MyAdBlocker couldn't write the hosts file. It may be locked by security or "
                "antivirus software. Allow the change there and try again." + log_hint)
    if isinstance(exc, hosts_manager.HostsFormatError):
        return ("Hosts file needs attention",
                f"{exc}\n\nOpen {platform_ops.hosts_path()} and make sure there is exactly one "
                f"'{hosts_manager.MARK_START}' line and one '{hosts_manager.MARK_END}' line, "
                "or use 'Restore original hosts file' in Settings. Nothing was changed.")
    if isinstance(exc, FileNotFoundError) and "backup" in str(exc).lower():
        return ("No backup yet",
                "There's no backup to restore. MyAdBlocker makes one the first time it "
                "changes the hosts file, and it hasn't changed it yet.")
    if isinstance(exc, platform_ops.HostsWriteError):
        return "Couldn't update the hosts file", f"{exc}\n\nThe hosts file was not changed." + log_hint
    if isinstance(exc, ValueError):
        return "Check your input", str(exc)
    return "Something went wrong", f"{type(exc).__name__}: {exc}" + log_hint


def relative_time(iso: str | None) -> str:
    if not iso:
        return "Never"
    try:
        then = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    secs = (datetime.now() - then).total_seconds()
    if secs < 90:
        return "Just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        return f"{int(secs // 3600)} h ago"
    days = int(secs // 86400)
    return "Yesterday" if days == 1 else f"{days} days ago"


# ---------------------------------------------------------------------------
# Small reusable widgets
# ---------------------------------------------------------------------------

class Card(ctk.CTkFrame):
    def __init__(self, master, **kw):
        super().__init__(master, fg_color=SURFACE, corner_radius=14, border_width=1,
                         border_color=BORDER, **kw)


class StatCard(Card):
    def __init__(self, master, label: str):
        super().__init__(master)
        self.value = ctk.CTkLabel(self, text="–", font=ctk.CTkFont(size=24, weight="bold"),
                                  text_color=TEXT, anchor="w")
        self.value.pack(fill="x", padx=16, pady=(14, 0))
        ctk.CTkLabel(self, text=label, font=ctk.CTkFont(size=12), text_color=MUTED,
                     anchor="w").pack(fill="x", padx=16, pady=(0, 14))


def heading(master, text: str, sub: str | None = None):
    ctk.CTkLabel(master, text=text, font=ctk.CTkFont(size=22, weight="bold"),
                 text_color=TEXT, anchor="w").pack(fill="x", pady=(0, 2))
    if sub:
        ctk.CTkLabel(master, text=sub, font=ctk.CTkFont(size=13), text_color=MUTED,
                     anchor="w", justify="left", wraplength=560).pack(fill="x", pady=(0, 16))


def primary_button(master, text, command, **kw):
    return ctk.CTkButton(master, text=text, command=command, fg_color=ACCENT,
                         hover_color=ACCENT_HOVER, corner_radius=10, height=36,
                         font=ctk.CTkFont(size=13, weight="bold"), **kw)


def secondary_button(master, text, command, **kw):
    return ctk.CTkButton(master, text=text, command=command, fg_color=SURFACE_2,
                         hover_color=BORDER, border_width=1, border_color=BORDER,
                         corner_radius=10, height=36, text_color=TEXT,
                         font=ctk.CTkFont(size=13), **kw)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class App(ctk.CTk):
    PAGES = ("Dashboard", "Blocklists", "Custom", "Settings")

    def __init__(self, controller: Controller, start_hidden: bool = False):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.ctrl = controller
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._busy_widgets: list = []
        self.menubar = None

        self.title("MyAdBlocker")
        self.geometry("860x580")
        self.minsize(760, 520)
        self._set_window_icon()

        self._build_layout()
        self.show_page("Dashboard")
        self.refresh_status()

        self.protocol("WM_DELETE_WINDOW", self.hide_window)
        if platform_ops.IS_MAC:
            # Clicking the Dock icon re-opens the window; Cmd+Q really quits.
            self.createcommand("tk::mac::ReopenApplication", self.show_window)
            self.createcommand("tk::mac::Quit", self.quit_app)

        self._start_menubar()
        if start_hidden and self.menubar:
            self.withdraw()

        self.after(100, self._poll_queue)
        self.after(4000, self._auto_update_check)

    # ----------------------------------------------------------------- setup
    def _set_window_icon(self):
        try:
            from PIL import ImageTk
            self._icon_photo = ImageTk.PhotoImage(
                Image.open(platform_ops.resource_path("assets/icon.png")).resize((256, 256)))
            self.iconphoto(True, self._icon_photo)
        except Exception:  # noqa: BLE001 (cosmetic)
            log.debug("could not set window icon", exc_info=True)

    def _start_menubar(self):
        try:
            from menubar import MenuBar
            self.menubar = MenuBar(
                is_enabled=lambda: bool(self.ctrl.settings["protection_enabled"]),
                on_enable=lambda: self._call_soon(self.set_protection, True),
                on_disable=lambda: self._call_soon(self.set_protection, False),
                on_open=lambda: self._call_soon(self.show_window),
                on_quit=lambda: self._call_soon(self.quit_app),
            )
            self.menubar.start()
        except Exception:  # noqa: BLE001 (app still works without it)
            log.exception("Menu bar icon unavailable; closing the window will quit")
            self.menubar = None

    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar ------------------------------------------------------------
        side = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=0, width=210)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=18, pady=(22, 26))
        self._logo = ctk.CTkImage(Image.open(platform_ops.resource_path("assets/icon.png")), size=(30, 30))
        ctk.CTkLabel(brand, image=self._logo, text="").pack(side="left")
        ctk.CTkLabel(brand, text="MyAdBlocker", font=ctk.CTkFont(size=17, weight="bold"),
                     text_color=TEXT).pack(side="left", padx=10)

        self._nav = {}
        for name in self.PAGES:
            b = ctk.CTkButton(side, text=name, anchor="w", height=38, corner_radius=10,
                              fg_color="transparent", hover_color=SURFACE_2, text_color=MUTED,
                              font=ctk.CTkFont(size=14), command=lambda n=name: self.show_page(n))
            b.pack(fill="x", padx=12, pady=2)
            self._nav[name] = b

        ctk.CTkLabel(side, text="v1.0 · hosts-file blocking", font=ctk.CTkFont(size=11),
                     text_color=MUTED).pack(side="bottom", pady=16)

        # Content area + status bar -------------------------------------------
        right = ctk.CTkFrame(self, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)

        self._pages = {}
        for name, builder in zip(self.PAGES, (self._build_dashboard, self._build_sources,
                                              self._build_custom, self._build_settings)):
            frame = ctk.CTkFrame(right, fg_color="transparent")
            frame.grid(row=0, column=0, sticky="nsew", padx=32, pady=(28, 8))
            builder(frame)
            self._pages[name] = frame

        bar = ctk.CTkFrame(right, fg_color="transparent", height=36)
        bar.grid(row=1, column=0, sticky="ew", padx=32, pady=(0, 14))
        self.progress = ctk.CTkProgressBar(bar, progress_color=ACCENT, fg_color=SURFACE_2, height=6)
        self.progress.set(0)
        self.status_label = ctk.CTkLabel(bar, text="", font=ctk.CTkFont(size=12), text_color=MUTED,
                                         anchor="w")
        self.status_label.pack(fill="x")

    def show_page(self, name: str):
        self._pages[name].tkraise()
        for n, b in self._nav.items():
            active = n == name
            b.configure(fg_color="#2a1a1d" if active else "transparent",
                        text_color=TEXT if active else MUTED)
        if name == "Custom":
            self._load_custom_text()

    # ------------------------------------------------------------ dashboard
    def _build_dashboard(self, page):
        heading(page, "Dashboard", "System-wide ad blocking for every browser and app on this Mac.")

        hero = Card(page)
        hero.pack(fill="x")
        hero.grid_columnconfigure(1, weight=1)
        icon_src = Image.open(platform_ops.resource_path("assets/icon.png"))
        self._hero_on = ctk.CTkImage(icon_src, size=(84, 84))
        grey = icon_src.convert("LA").convert("RGBA")
        self._hero_off = ctk.CTkImage(grey, size=(84, 84))
        self.hero_icon = ctk.CTkLabel(hero, image=self._hero_on, text="")
        self.hero_icon.grid(row=0, column=0, rowspan=2, padx=(24, 18), pady=24)
        self.status_title = ctk.CTkLabel(hero, text="", font=ctk.CTkFont(size=26, weight="bold"),
                                         anchor="w")
        self.status_title.grid(row=0, column=1, sticky="sw")
        self.status_sub = ctk.CTkLabel(hero, text="", font=ctk.CTkFont(size=13), text_color=MUTED,
                                       anchor="w", justify="left", wraplength=330)
        self.status_sub.grid(row=1, column=1, sticky="nw")

        self.power = ctk.CTkSwitch(hero, text="", command=self._on_power_toggle,
                                   switch_width=92, switch_height=46, progress_color=ACCENT,
                                   button_color="#ffffff", button_hover_color="#f1f1f1",
                                   fg_color=SURFACE_2)
        self.power.grid(row=0, column=2, rowspan=2, padx=24)
        self._busy_widgets.append(self.power)

        stats = ctk.CTkFrame(page, fg_color="transparent")
        stats.pack(fill="x", pady=16)
        for i in range(3):
            stats.grid_columnconfigure(i, weight=1, uniform="s")
        self.stat_count = StatCard(stats, "Domains blocked")
        self.stat_update = StatCard(stats, "Last blocklist update")
        self.stat_hosts = StatCard(stats, "Hosts file")
        for i, c in enumerate((self.stat_count, self.stat_update, self.stat_hosts)):
            c.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))
        self.stat_hosts.value.configure(font=ctk.CTkFont(size=15, weight="bold"))

        self.warning = ctk.CTkLabel(page, text="", text_color="#ff8a8c", anchor="w", justify="left",
                                    wraplength=560)
        self.warning.pack(fill="x")

    def refresh_status(self):
        st = self.ctrl.status()
        on = st["protected"]
        # The real hosts file is the source of truth.
        self.ctrl.settings["protection_enabled"] = on
        self.power.select() if on else self.power.deselect()
        self.hero_icon.configure(image=self._hero_on if on else self._hero_off)
        self.status_title.configure(text="Protected" if on else "Not protected",
                                    text_color=OK if on else MUTED)
        self.status_sub.configure(
            text="Ads and trackers are blocked for every browser and app."
            if on else "Turn protection on to block ads system-wide.")
        self.stat_count.value.configure(text=f"{st['blocked_count']:,}")
        self.stat_update.value.configure(text=relative_time(st["last_update"]))
        path = st["hosts_path"]
        self.stat_hosts.value.configure(text=path if len(path) <= 24 else "…" + path[-23:])
        self.warning.configure(text=f"⚠ {st['error']}" if st["error"] else "")
        if self.menubar:
            self.menubar.refresh()

    def _on_power_toggle(self):
        want = bool(self.power.get())
        # Show the real state until the change succeeds.
        self.power.select() if not want else self.power.deselect()
        self.set_protection(want)

    def set_protection(self, enabled: bool):
        label = "Turning protection on…" if enabled else "Turning protection off…"
        self.run_task(label, lambda progress: self.ctrl.set_protection(enabled, progress),
                      on_success=lambda n: self._done(
                          f"Protection on: {n:,} domains blocked." if enabled else "Protection off."))

    # --------------------------------------------------------------- sources
    def _build_sources(self, page):
        heading(page, "Blocklists",
                "Public lists of ad, tracker and malware domains. They're merged, de-duplicated "
                "and written to the hosts file as 0.0.0.0 entries.")
        self.source_vars: dict[str, ctk.BooleanVar] = {}
        for src in blocklists.SOURCES:
            card = Card(page)
            card.pack(fill="x", pady=4)
            var = ctk.BooleanVar(value=bool(self.ctrl.settings["sources"].get(src.id)))
            self.source_vars[src.id] = var
            cb = ctk.CTkCheckBox(card, text=src.name, variable=var, command=self._save_sources,
                                 fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=MUTED,
                                 font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXT)
            cb.pack(anchor="w", padx=16, pady=(12, 0))
            ctk.CTkLabel(card, text=src.description, text_color=MUTED, font=ctk.CTkFont(size=12),
                         anchor="w").pack(fill="x", padx=48, pady=(0, 12))
            self._busy_widgets.append(cb)

        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x", pady=(14, 0))
        self.update_btn = primary_button(row, "Update now", self.update_lists, width=140)
        self.update_btn.pack(side="left")
        self._busy_widgets.append(self.update_btn)
        self.source_result = ctk.CTkLabel(row, text="", text_color=MUTED, anchor="w", justify="left")
        self.source_result.pack(side="left", padx=14)

    def _save_sources(self):
        self.ctrl.settings["sources"] = {k: bool(v.get()) for k, v in self.source_vars.items()}
        self.ctrl.save_settings()

    def update_lists(self, quiet: bool = False):
        self._save_sources()

        def done(result: blocklists.UpdateResult):
            parts = [f"{blocklists.SOURCES_BY_ID[k].name}: {v:,}" for k, v in result.per_source.items()]
            msg = f"{len(result.domains):,} unique domains  ·  " + "  ·  ".join(parts)
            if result.errors:
                failed = ", ".join(blocklists.SOURCES_BY_ID[k].name for k in result.errors)
                msg += f"\nCouldn't download: {failed} (kept the others)"
            self.source_result.configure(text=msg)
            self._done("Blocklists updated.")

        self.run_task("Updating blocklists…", lambda p: self.ctrl.update_blocklists(p),
                      on_success=done, quiet=quiet)

    def _auto_update_check(self):
        if self.ctrl.update_due() and not self._busy:
            log.info("Automatic blocklist update")
            self.update_lists(quiet=True)
        self.after(AUTO_UPDATE_CHECK_MS, self._auto_update_check)

    # ---------------------------------------------------------------- custom
    def _build_custom(self, page):
        heading(page, "Custom rules",
                "One domain per line. The allowlist always wins: a domain listed there is never "
                "blocked, even if a blocklist or your block list contains it. Subdomains are included.")
        cols = ctk.CTkFrame(page, fg_color="transparent")
        cols.pack(fill="both", expand=True)
        cols.grid_columnconfigure((0, 1), weight=1, uniform="c")
        cols.grid_rowconfigure(1, weight=1)
        self.block_text = self._domain_box(cols, 0, "Always block", "e.g. ads.example.com")
        self.allow_text = self._domain_box(cols, 1, "Never block (allowlist)", "e.g. example.com")

        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x", pady=(14, 0))
        self.save_custom_btn = primary_button(row, "Save & apply", self.save_custom, width=140)
        self.save_custom_btn.pack(side="left")
        self._busy_widgets.append(self.save_custom_btn)
        self.custom_result = ctk.CTkLabel(row, text="", text_color=MUTED, anchor="w")
        self.custom_result.pack(side="left", padx=14)

    def _domain_box(self, parent, col, title, hint):
        ctk.CTkLabel(parent, text=title, font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXT,
                     anchor="w").grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 8, 0),
                                      pady=(0, 6))
        box = ctk.CTkTextbox(parent, fg_color=SURFACE, border_color=BORDER, border_width=1,
                             corner_radius=12, font=ctk.CTkFont(family="Menlo", size=13),
                             text_color=TEXT)
        box.grid(row=1, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
        ctk.CTkLabel(parent, text=hint, text_color=MUTED, font=ctk.CTkFont(size=11), anchor="w").grid(
            row=2, column=col, sticky="ew", padx=(0 if col == 0 else 8, 0))
        return box

    def _load_custom_text(self):
        for box, key in ((self.block_text, "custom_block"), (self.allow_text, "allowlist")):
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(self.ctrl.settings[key]))

    def save_custom(self):
        block, bad1 = Controller.parse_domain_text(self.block_text.get("1.0", "end"))
        allow, bad2 = Controller.parse_domain_text(self.allow_text.get("1.0", "end"))
        bad = bad1 + bad2
        if bad:
            messagebox.showwarning("Some lines were skipped",
                                   "These aren't valid domains and were ignored:\n\n" + "\n".join(bad[:15]))

        def done(count):
            self._load_custom_text()
            self.custom_result.configure(
                text=f"Saved. {len(block)} blocked, {len(allow)} allowed."
                + (f" Hosts file now blocks {count:,} domains." if count is not None else
                   " Turn protection on to apply."))
            self._done("Custom rules saved.")

        self.run_task("Saving custom rules…", lambda p: self.ctrl.set_custom_lists(block, allow),
                      on_success=done)

    # -------------------------------------------------------------- settings
    def _build_settings(self, page):
        heading(page, "Settings", "Startup, automatic updates and recovery.")
        card = Card(page)
        card.pack(fill="x")
        self.login_switch = self._setting_switch(
            card, "Start at login",
            "Open MyAdBlocker in the menu bar when you log in (adds a LaunchAgent).",
            self.ctrl.settings["start_at_login"] and platform_ops.autostart_enabled(),
            self._on_login_toggle)
        self.auto_switch = self._setting_switch(
            card, "Update blocklists automatically",
            "Download fresh lists every 7 days. Applying them asks for your password.",
            self.ctrl.settings["auto_update"], self._on_auto_toggle)

        card2 = Card(page)
        card2.pack(fill="x", pady=16)
        ctk.CTkLabel(card2, text="Restore original hosts file", font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=TEXT, anchor="w").pack(fill="x", padx=18, pady=(14, 0))
        ctk.CTkLabel(card2, text=f"Puts back the copy saved before MyAdBlocker's first change\n"
                                 f"({platform_ops.backup_path()}) and turns protection off.",
                     text_color=MUTED, font=ctk.CTkFont(size=12), anchor="w", justify="left",
                     wraplength=520).pack(fill="x", padx=18)
        self.restore_btn = secondary_button(card2, "Restore original…", self.restore, width=170)
        self.restore_btn.pack(anchor="w", padx=18, pady=14)
        self._busy_widgets.append(self.restore_btn)

        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x")
        secondary_button(row, "Open logs folder",
                         lambda: platform_ops.open_path(platform_ops.log_dir()), width=160).pack(side="left")
        secondary_button(row, "Open settings folder",
                         lambda: platform_ops.open_path(platform_ops.data_dir()), width=170).pack(
            side="left", padx=10)

    def _setting_switch(self, parent, title, desc, value, command):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=10)
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(text, text=title, font=ctk.CTkFont(size=14, weight="bold"), text_color=TEXT,
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(text, text=desc, font=ctk.CTkFont(size=12), text_color=MUTED, anchor="w").pack(fill="x")
        sw = ctk.CTkSwitch(row, text="", command=command, progress_color=ACCENT, fg_color=SURFACE_2)
        sw.pack(side="right")
        sw.select() if value else sw.deselect()
        return sw

    def _on_login_toggle(self):
        want = bool(self.login_switch.get())
        try:
            self.ctrl.set_autostart(want)
            self._done("MyAdBlocker will start at login." if want else "Start at login turned off.")
        except Exception as exc:  # noqa: BLE001
            log.exception("autostart change failed")
            self.login_switch.select() if not want else self.login_switch.deselect()
            messagebox.showerror(*friendly_error(exc))

    def _on_auto_toggle(self):
        self.ctrl.settings["auto_update"] = bool(self.auto_switch.get())
        self.ctrl.save_settings()

    def restore(self):
        if not platform_ops.has_backup():
            messagebox.showinfo(*friendly_error(FileNotFoundError("no backup")))
            return
        if not messagebox.askyesno("Restore original hosts file?",
                                   "This replaces the hosts file with the backup made before "
                                   "MyAdBlocker's first change, and turns protection off.\n\nContinue?"):
            return
        self.run_task("Restoring original hosts file…", lambda p: self.ctrl.restore_original(),
                      on_success=lambda _: self._done("Original hosts file restored."))

    # ---------------------------------------------------------- task runner
    def run_task(self, label: str, fn: Callable[[Callable[[float, str], None]], Any],
                 on_success: Callable[[Any], None] | None = None, quiet: bool = False):
        """Run `fn(progress)` in a worker thread and report back on the Tk thread."""
        if self._busy:
            self.status_label.configure(text="Please wait for the current task to finish…")
            return
        self._set_busy(True, label)

        def progress(frac: float, msg: str = ""):
            self._queue.put(("progress", frac, msg))

        def worker():
            try:
                result = fn(progress)
                self._queue.put(("done", on_success, result))
            except Exception as exc:  # noqa: BLE001 (reported to the user)
                log.exception("Task failed: %s", label)
                self._queue.put(("error", exc, quiet))

        threading.Thread(target=worker, daemon=True).start()

    def _call_soon(self, fn, *args):
        """Thread-safe: schedule fn(*args) on the Tk thread (used by the menu bar)."""
        self._queue.put(("call", fn, args))

    def _poll_queue(self):
        try:
            while True:
                item = self._queue.get_nowait()
                kind = item[0]
                if kind == "progress":
                    _, frac, msg = item
                    self.progress.set(max(0.0, min(1.0, frac)))
                    if msg:
                        self.status_label.configure(text=msg)
                elif kind == "done":
                    _, cb, result = item
                    self._set_busy(False)
                    self.refresh_status()
                    if cb:
                        cb(result)
                elif kind == "error":
                    _, exc, quiet = item
                    self._set_busy(False)
                    self.refresh_status()
                    title, msg = friendly_error(exc)
                    self.status_label.configure(text=f"{title}. {msg.splitlines()[0]}")
                    if not quiet and not isinstance(exc, platform_ops.PrivilegeCancelled):
                        messagebox.showerror(title, msg, parent=self)
                elif kind == "call":
                    _, fn, args = item
                    fn(*args)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _set_busy(self, busy: bool, label: str = ""):
        self._busy = busy
        state = "disabled" if busy else "normal"
        for w in self._busy_widgets:
            w.configure(state=state)
        if busy:
            self.progress.set(0)
            self.progress.pack(fill="x", pady=(0, 6), before=self.status_label)
            self.status_label.configure(text=label)
        else:
            self.progress.pack_forget()

    def _done(self, msg: str):
        self.status_label.configure(text=msg)

    # ------------------------------------------------------- window control
    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        self.refresh_status()

    def hide_window(self):
        if self.menubar:
            self.withdraw()
        else:
            self.quit_app()

    def quit_app(self):
        if self._busy and not messagebox.askyesno(
                "Quit MyAdBlocker?", "A task is still running. Quit anyway? "
                                     "(The hosts file is only replaced in one atomic step, so it "
                                     "won't be left half-written.)"):
            return
        if self.menubar:
            self.menubar.stop()
        self.destroy()
