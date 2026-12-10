"""
ui.py: the Snip window (CustomTkinter).

Looks: colours, sizes and spacing come from theme.py, which is generated from
design/tokens.json (shared with the Chrome extension). Fonts: see fonts.py.
Round shapes are drawn smoothly by widgets.py + render.py. The layout follows
design/mockups/app-mockup.html.

Pages: Dashboard · Statistics · Blocklists · Custom · Settings

Threading model: anything slow (downloads, the admin password prompt)
runs in a worker thread via `run_task`. Workers never touch Tk; they post
messages to `self._queue`, and `_poll_queue` handles them on the Tk thread
every 100 ms, so the window never freezes.
"""
from __future__ import annotations

import json
import logging
import queue
import ssl
import threading
import urllib.error
from datetime import datetime
from tkinter import filedialog, messagebox
from typing import Any, Callable

import customtkinter as ctk

import blocklists
import fonts
import scrolling
import stats as stats_mod
import stats_ui
import theme as T
import hosts_manager
import migration
import platform_base
import updater
import widgets as W
from controller import Controller
from quick_panel import QuickPanel
from update_ui import Updates
from widgets import Card, PillButton, WrapLabel, display_font, font

log = logging.getLogger(__name__)

A = T.APP
APPEARANCE = {"system": "System", "light": "Light", "dark": "Dark"}


AUTO_UPDATE_CHECK_MS = 6 * 60 * 60 * 1000  # re-check every 6 hours


# ---------------------------------------------------------------------------
# Friendly error messages
# ---------------------------------------------------------------------------

def friendly_error(exc: BaseException) -> tuple[str, str]:
    """Map an exception to (title, message) a normal person can act on.

    The platform gets the first say (e.g. Windows Defender advice), then the
    generic messages below apply.
    """
    P = platform_base.current()
    log_hint = f"\n\nDetails are in the log:\n{P.log_file()}"
    if isinstance(exc, platform_base.PrivilegeCancelled):
        return "Cancelled", P.cancelled_message
    if isinstance(exc, updater.UpdateError):
        return "Snip wasn't updated", str(exc)
    specific = P.friendly_error(exc)
    if specific:
        title, msg = specific
        return title, msg + log_hint
    if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError)):
        return ("No internet connection",
                "Couldn't download the blocklists. Check your internet connection and try again.\n"
                f"({getattr(exc, 'reason', exc)})")
    if isinstance(exc, PermissionError):
        return ("Permission denied",
                "Snip couldn't write the hosts file. It may be locked by security or "
                "antivirus software. Allow the change there and try again." + log_hint)
    if isinstance(exc, hosts_manager.HostsFormatError):
        return ("Hosts file needs attention",
                f"{exc}\n\nOpen {P.hosts_path()} and make sure there is exactly one "
                f"'{hosts_manager.MARK_START}' line and one '{hosts_manager.MARK_END}' line, "
                "or use 'Restore original hosts file' in Settings. Nothing was changed.")
    if isinstance(exc, FileNotFoundError) and "backup" in str(exc).lower():
        return ("No backup yet",
                "There's no backup to restore. Snip makes one the first time it "
                "changes the hosts file, and it hasn't changed it yet.")
    if isinstance(exc, platform_base.HostsVerifyError):
        return ("Hosts file change was blocked",
                f"{exc}\n\nAllow Snip (or the hosts file) in your security software, "
                "then try again." + log_hint)
    if isinstance(exc, platform_base.HostsWriteError):
        return "Couldn't update the hosts file", f"{exc}\n\nThe hosts file was not changed." + log_hint
    if isinstance(exc, platform_base.DnsFilterError):
        return "DNS filter", str(exc) + log_hint
    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        return "Couldn't read that file", "It isn't a Snip statistics export (statistics.json)."
    if isinstance(exc, stats_mod.StatsError):
        return "Statistics", str(exc)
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
# Small building blocks
# ---------------------------------------------------------------------------

def heading(master, text: str, sub: str):
    """Page title plus one line of description."""
    ctk.CTkLabel(master, text=text, font=display_font(A["font_page"]), text_color=T.INK, anchor="w",
                 height=31).pack(fill="x")
    WrapLabel(master, sub, T.FONT_SIZE["body"]).pack(fill="x", pady=(4, 20))


def primary_button(master, text, command, **kw):
    return PillButton(master, text, command, kind="primary", **kw)


def small_button(master, text, command):
    """The outline button at the right of a settings row."""
    return PillButton(master, text, command, width=104, height=36, size=13)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class App(ctk.CTk):
    PAGES = ("Dashboard", "Statistics", "Blocklists", "Custom", "Settings")
    ICONS = ("dashboard", "statistics", "blocklists", "custom", "settings")
    SCROLLING = ("Dashboard", "Statistics", "Settings")
    STATS_REFRESH_MS = 5000

    def __init__(self, controller: Controller, start_hidden: bool = False):
        ctk.set_appearance_mode(APPEARANCE.get(controller.settings.get("theme", "system"), "System"))
        fonts.load()  # must happen before the Tk root exists
        super().__init__(fg_color=T.BG)
        fonts.verify(self)
        scrolling.install(self)
        W.reset_cache()
        self.P = platform_base.current()
        self.ctrl = controller
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._busy_widgets: list = []
        self._protected = False
        self._say_job = None
        self.menubar = None
        self.panel: QuickPanel | None = None
        self.current_page = "Dashboard"
        self.milestone_text = ""
        self.recorder = None
        self.updates = Updates(self)

        self.title("Snip")
        self.geometry(f"{A['window_width']}x{A['window_height']}")
        self.minsize(A["window_min_width"], A["window_min_height"])
        self._set_window_icon()

        self._build_layout()
        self.show_page("Dashboard")
        self.refresh_status()

        self.protocol("WM_DELETE_WINDOW", self.hide_window)
        self.P.setup_window(self)  # Dock handling on macOS, dark title bar on Windows

        self._start_menubar()
        if start_hidden and self.menubar:
            self.withdraw()

        self.after(100, self._poll_queue)
        self.after(4000, self._auto_update_check)
        self._start_statistics()
        self.updates.start()
        if not start_hidden:
            self.after(900, self._old_app_notice)

    def _old_app_notice(self):
        """Once: the old MyAdBlocker app is still installed and can go."""
        msg = migration.old_app_message(self.P, self.ctrl.settings)
        if msg:
            self.ctrl.settings["legacy_app_notice_shown"] = True
            self.ctrl.save_settings()
            messagebox.showinfo("MyAdBlocker is now Snip", msg, parent=self)

    # ------------------------------------------------------------ statistics
    def _start_statistics(self):
        """Protected time (hosts-file method), the Chrome bridge registration,
        housekeeping, and any message about a repaired statistics file."""
        try:
            self.P.register_native_host()
        except Exception:  # noqa: BLE001 (Chrome counts just won't arrive)
            log.exception("Couldn't register the Chrome statistics bridge")
        db = self.ctrl.stats
        if db is None:
            self._say(f"Statistics unavailable: {self.ctrl.stats_error}")
            return
        # With the DNS filter, its service counts protected time instead.
        self.recorder = stats_mod.Recorder(
            db, interval=5.0,
            protected=lambda: self.ctrl.method == "hosts" and bool(self.ctrl.settings["protection_enabled"]),
        ).start()
        self._update_milestone()
        notice = db.take_notice()
        if notice:
            self.after(600, lambda: messagebox.showwarning("Statistics file was repaired", notice, parent=self))
        self.after(self.STATS_REFRESH_MS, self._stats_tick)

    def _stats_tick(self):
        if self.current_page == "Statistics" and self.state() != "withdrawn":
            self.stats_page.refresh()
        self._update_counts()
        self._update_milestone()
        self.after(self.STATS_REFRESH_MS, self._stats_tick)

    def _update_milestone(self):
        """A quiet line on the Dashboard, once per milestone."""
        db = self.ctrl.stats
        if not db:
            return
        m = db.pending_milestone()
        if m:
            since = stats_ui.format_since(db.lifetime()["first_use"])
            self.milestone_text = f"Milestone: {m:,} ads and trackers blocked {since}."
            db.mark_milestones_shown()
        self._show_milestone()

    def _show_milestone(self):
        self.milestone.configure(text=self.milestone_text)
        if self.milestone_text:
            self.milestone.pack(fill="x", pady=(16, 0))
        else:
            self.milestone.pack_forget()

    def _update_counts(self):
        """'Blocked today' on the Dashboard and the numbers in the quick panel."""
        db = self.ctrl.stats
        color = T.SIGNAL if self._protected else T.INK
        self.stats_card.set(0, f"{db.blocked_today():,}" if db else "–", color)
        if self.panel:
            self.panel.refresh()

    # ----------------------------------------------------------------- setup
    def _set_window_icon(self):
        try:
            self.P.set_window_icon(self)
        except Exception:  # noqa: BLE001 (cosmetic)
            log.debug("could not set window icon", exc_info=True)

    def _start_menubar(self):
        # Menu bar icon (macOS) / system tray icon (Windows). Its callbacks may
        # run on another thread, so they only queue work for the Tk thread.
        try:
            self.menubar = self.P.create_tray(
                is_enabled=lambda: bool(self.ctrl.settings["protection_enabled"]),
                on_enable=lambda: self._call_soon(self.set_protection, True),
                on_disable=lambda: self._call_soon(self.set_protection, False),
                on_open=lambda: self._call_soon(self.show_window),
                on_panel=lambda: self._call_soon(self.toggle_panel),
                on_quit=lambda: self._call_soon(self.quit_app),
            )
        except Exception:  # noqa: BLE001 (app still works without it)
            log.exception("Tray / menu bar icon unavailable; closing the window will quit")
            self.menubar = None

    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar ------------------------------------------------------------
        side = ctk.CTkFrame(self, fg_color=T.SURFACE, corner_radius=0, width=A["sidebar"])
        side.grid(row=0, column=0, sticky="nsw")
        side.pack_propagate(False)
        W.Divider(side).place(relx=1.0, rely=0, relheight=1.0, anchor="ne")
        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=24, pady=(26, 22))
        W.MarkImage(brand, 26).pack(side="left")
        ctk.CTkLabel(brand, text="Snip", font=display_font(A["font_brand"]), text_color=T.INK,
                     height=26).pack(side="left", padx=(10, 0))

        self._nav = {}
        for name, icon in zip(self.PAGES, self.ICONS):
            b = W.NavItem(side, name, icon, command=lambda n=name: self.show_page(n))
            b.pack(padx=(14, 15), pady=(0, 4))
            self._nav[name] = b

        ctk.CTkLabel(side, text=f"Version {platform_base.APP_VERSION.rsplit('.', 1)[0]}",
                     font=font(T.FONT_SIZE["small"]), text_color=T.INK_MUTED, height=16).pack(side="bottom", pady=(8, 21))
        self.side_pill = W.Pill(side, height=24, pad=12, size=12, weight="medium", gap=6)
        self.side_pill.pack(side="bottom")

        # Content area + status bar -------------------------------------------
        right = self._right = ctk.CTkFrame(self, fg_color=T.BG, corner_radius=0)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)

        self._pages = {}
        self._scrollers = {}
        pad = A["page_pad_x"]
        for name, builder in zip(self.PAGES, (self._build_dashboard, self._build_statistics,
                                              self._build_sources, self._build_custom,
                                              self._build_settings)):
            holder = ctk.CTkFrame(right, fg_color=T.BG, corner_radius=0)
            if name in self.SCROLLING:
                scroller = W.ScrollPage(holder, pad, pad)
                scroller.pack(fill="both", expand=True)
                self._scrollers[name] = scroller
                frame = ctk.CTkFrame(scroller, fg_color="transparent")
                frame.pack(fill="x", pady=(A["page_pad_top"], 0 if name == "Dashboard" else A["page_pad_bottom"]))
            else:
                frame = ctk.CTkFrame(holder, fg_color="transparent")
                frame.pack(fill="both", expand=True, padx=pad, pady=(A["page_pad_top"], A["page_pad_bottom"]))
            builder(frame)
            self._pages[name] = holder
        self._scrollers["Dashboard"].on_scroll = self.power.follow
        self._scrollers["Statistics"].on_scroll = self.stats_page.chart.scrolled

        # Progress and messages. Takes no space while there is nothing to say.
        self._bar = ctk.CTkFrame(right, fg_color="transparent")
        self.progress = W.ProgressBar(self._bar)
        self.status_label = WrapLabel(self._bar)
        self.status_label.pack(fill="x")

    MESSAGE_MS = 8000

    def _say(self, text: str, brief: bool = False):
        """The message line at the bottom of every page. `brief` ones go away."""
        if self._say_job:
            self.after_cancel(self._say_job)
            self._say_job = None
        if brief:
            self._say_job = self.after(self.MESSAGE_MS, self._say, "")
        self.status_label.configure(text=text)
        if text or self._busy:
            self._bar.grid(row=1, column=0, sticky="ew", padx=A["page_pad_x"], pady=(8, A["page_pad_bottom"]))
        else:
            self._bar.grid_remove()

    def show_page(self, name: str):
        self.current_page = name
        # The pages are stacked and stay mapped: on macOS, Tk shows a scrolling
        # page blank when it is taken out of the layout and put back.
        holder = self._pages[name]
        if not holder.winfo_manager():
            for page in self._pages.values():
                page.grid(row=0, column=0, sticky="nsew")
        holder.tkraise()
        self.power.set_shown(name == "Dashboard")
        # The Dashboard is centred, the other pages start at the left.
        self.status_label.configure(anchor="center" if name == "Dashboard" else "w",
                                    justify="center" if name == "Dashboard" else "left")
        if name == "Statistics":
            self.stats_page.refresh()
        for n, b in self._nav.items():
            b.set_active(n == name)
        if name == "Custom":
            self._load_custom_text()
        self.update_idletasks()  # paint the page before a task can change the layout

    # ------------------------------------------------------------ dashboard
    def _build_dashboard(self, page):
        self._dash = page
        self.power = W.PowerButton(page, self._on_power, hidden=self.P.app_hidden)
        self.power.pack()
        self.updates.build_banner(page, before=self.power)
        self.status_title = ctk.CTkLabel(page, text="", font=display_font(A["font_status"]), height=36)
        self.status_title.pack()
        self.status_pill = W.Pill(page, height=31, pad=15, size=A["font_pill"])
        self.status_pill.pack(pady=(8, 26))

        self.warning = Card(page, fill=T.WARNING_SOFT, border=T.WARNING_SOFT)
        W.IconImage(self.warning, "warning", 20, T.WARNING).pack(side="left", padx=(18, 0), pady=14)
        self.warning_text = WrapLabel(self.warning, size=13, text_color=T.WARNING)
        self.warning_text.pack(side="left", fill="x", expand=True, padx=(12, 18), pady=14)

        self.stats_card = W.StatsCard(page, ["Blocked today", "Domains blocked", "Last update"],
                                      A["font_stat"], 22, A["radius_stats"], width=560)
        self.stats_card.pack()

        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(pady=(20, 0))
        self.dash_update = PillButton(row, "Update blocklists", self.update_lists, icon="refresh")
        self.dash_update.pack(side="left")
        PillButton(row, "Statistics", lambda: self.show_page("Statistics"), icon="statistics",
                   width=self.dash_update.cget("width")).pack(side="left", padx=(12, 0))
        self._busy_widgets.append(self.dash_update)

        # Milestone notes: plain text, shown once, no pop-up.
        self.milestone = WrapLabel(page, text_color=T.SIGNAL_INK, anchor="center", weight="medium")
        self._right.bind("<Configure>", self._fit_dashboard)

    def _fit_dashboard(self, event):
        """Cards are at most 560 wide; extra window height is shared above and below."""
        scale = self.stats_card._reverse_widget_scaling
        width = min(560, int(scale(event.width)) - 2 * A["page_pad_x"])
        if width > 100 and width != self.stats_card.cget("width"):
            self.stats_card.configure(width=width)
            if self.warning_text.cget("text"):
                self._show_warning(self.warning_text.cget("text"))
        extra = max(0, int(scale(event.height)) - A["window_height"]) // 2
        self._dash.pack_configure(pady=self.stats_card.px(A["page_pad_top"] + extra))
        self.after_idle(self.power.follow)

    def _show_warning(self, text: str):
        self.warning_text.configure(text=text)
        if text:
            side = max(0, (self._dash.winfo_width() - self.stats_card.px(self.stats_card.cget("width"))) // 2)
            side = int(self.stats_card._reverse_widget_scaling(side))
            self.warning.pack(fill="x", padx=side, pady=(0, 14), before=self.stats_card)
        else:
            self.warning.pack_forget()

    def _build_statistics(self, page):
        self.stats_page = stats_ui.StatisticsPage(self, page)

    def refresh_status(self):
        st = self.ctrl.status()
        on = self._protected = st["protected"]
        # The real hosts file is the source of truth.
        self.ctrl.settings["protection_enabled"] = on
        self.power.set(on, self._busy)
        self.status_title.configure(text="Protected" if on else "Protection off",
                                    text_color=T.INK if on else T.INK_MUTED)
        self.status_pill.set(f"Every browser and app on {self.P.device_name}" if on
                             else "Turn it on to block ads everywhere",
                             dot=T.SIGNAL if on else T.LINE_STRONG, border=T.LINE)
        if on:
            self.side_pill.set("Protected", fill=T.SIGNAL_SOFT, fg=T.SIGNAL_INK, dot=T.SIGNAL_INK)
        else:
            self.side_pill.set("Off", fill=T.SURFACE_HOVER, fg=T.INK_MUTED, dot=T.INK_MUTED)
        self.stats_card.set(1, f"{st['blocked_count']:,}")
        self.stats_card.set(2, relative_time(st["last_update"]))
        self._show_warning(st["error"] or "")
        self.updates.refresh()
        self._update_counts()
        if self.menubar:
            self.menubar.refresh()

    def _on_power(self):
        # The button keeps showing the real state until the change succeeds.
        self.set_protection(not self._protected)

    def set_protection(self, enabled: bool):
        label = "Turning protection on…" if enabled else "Turning protection off…"
        self.run_task(label, lambda progress: self.ctrl.set_protection(enabled, progress),
                      on_success=lambda n: self._done(
                          f"Protection on: {n:,} domains blocked." if enabled else "Protection off."))

    # --------------------------------------------------------------- sources
    def _build_sources(self, page):
        heading(page, "Blocklists", "Public lists of ad, tracker and malware domains, merged and de-duplicated.")
        self.source_toggles: dict[str, W.Toggle] = {}
        self.source_counts: dict[str, W.Pill] = {}
        for src in blocklists.SOURCES:
            card = Card(page)
            card.pack(fill="x", pady=(0, 10))
            sw = W.Toggle(card, self._save_sources, bool(self.ctrl.settings["sources"].get(src.id)))
            sw.pack(side="right", padx=(14, 21))
            count = W.Pill(card, height=24, pad=10, size=12)
            count.pack(side="right")
            text = ctk.CTkFrame(card, fg_color="transparent")
            text.pack(side="left", fill="x", expand=True, padx=(21, 14), pady=17)
            ctk.CTkLabel(text, text=src.name, font=font(14, "bold"), text_color=T.INK, anchor="w",
                         height=18).pack(fill="x")
            WrapLabel(text, src.description).pack(fill="x", pady=(2, 0))
            self.source_toggles[src.id], self.source_counts[src.id] = sw, count
            self._busy_widgets.append(sw)
        self._show_source_counts()

        self.update_btn = primary_button(page, "Update now", self.update_lists)
        self.update_btn.pack(pady=(10, 0))
        self._busy_widgets.append(self.update_btn)
        self.source_result = WrapLabel(page, anchor="center")
        self.source_result.pack(fill="x", pady=(14, 0))

    def _show_source_counts(self):
        """Domains per list, known once a list has been downloaded."""
        for sid, pill in self.source_counts.items():
            n = self.ctrl.settings["source_counts"].get(sid)
            if n:
                pill.set(f"{n:,}", fill=T.SURFACE_HOVER)

    def _save_sources(self):
        self.ctrl.settings["sources"] = {k: bool(v.get()) for k, v in self.source_toggles.items()}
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
            self._show_source_counts()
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
        heading(page, "Custom rules", "One domain per line, subdomains included. “Never block” always wins.")
        # Packed from the bottom, so the text boxes take what is left.
        self.custom_result = WrapLabel(page, anchor="center")
        self.custom_result.pack(side="bottom", fill="x")
        self.save_custom_btn = primary_button(page, "Save and apply", self.save_custom)
        self.save_custom_btn.pack(side="bottom", pady=(20, 10))
        self._busy_widgets.append(self.save_custom_btn)
        cols = ctk.CTkFrame(page, fg_color="transparent")
        cols.pack(fill="both", expand=True)
        cols.grid_columnconfigure((0, 1), weight=1, uniform="c")
        cols.grid_rowconfigure(0, weight=1)
        self.block_text = self._domain_box(cols, 0, "Always block", "e.g. ads.example.com")
        self.allow_text = self._domain_box(cols, 1, "Never block", "e.g. example.com")

    def _domain_box(self, parent, col, title, hint):
        card = Card(parent)
        card.grid(row=0, column=col, sticky="nsew", padx=(0, 7) if col == 0 else (7, 0))
        ctk.CTkLabel(card, text=title, font=font(14, "bold"), text_color=T.INK, anchor="w",
                     height=18).pack(fill="x", padx=20, pady=(18, 0))
        WrapLabel(card, hint).pack(fill="x", padx=20, pady=(2, 12))
        box = W.TextCard(card, ctk.CTkFont(family=self.P.mono_font, size=13))
        box.pack(fill="both", expand=True, padx=20, pady=(0, 20))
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
        heading(page, "Settings", "Startup, updates, blocking method, statistics and recovery.")
        s = self.ctrl.settings
        card = self._group(page, "General", first=True)
        self.login_switch = self._row(
            card, self.P.autostart_title, self.P.autostart_description,
            lambda m: W.Toggle(m, self._on_login_toggle, s["start_at_login"] and self.P.autostart_enabled()))
        self.auto_switch = self._row(card, "Update blocklists automatically", self.P.update_hint,
                                     lambda m: W.Toggle(m, self._on_auto_toggle, s["auto_update"]))
        self.theme_seg = self._row(card, "Appearance", "Match the system, or always use light or dark.",
                                   lambda m: W.Segmented(m, list(APPEARANCE.values()), self._on_theme))
        self.theme_seg.set(APPEARANCE.get(s.get("theme", "system"), "System"))

        self.updates.build_settings(page)

        card = self._group(page, "Blocking")
        self.method_seg = self._row(card, "Blocking method", "",
                                    lambda m: W.Segmented(m, list(self.METHODS), self._on_method))
        self.method_desc = self._row_desc
        self._busy_widgets.append(self.method_seg)
        self._show_method()
        if not self.P.supports_dns_filter:
            self.method_seg.configure(state="disabled")

        card = self._group(page, "Statistics")
        self._row(card, "Export all statistics", "Totals per day and per domain (CSV), plus a full copy for Import.",
                  lambda m: small_button(m, "Export…", self.export_stats))
        self._row(card, "Import statistics", "Adds a statistics.json export. Nothing is counted twice.",
                  lambda m: small_button(m, "Import…", self.import_stats))
        path = stats_mod.db_path(self.P.data_dir())
        self._row(card, "Statistics folder",
                  f"Kept for the lifetime of the app, only on {self.P.device_name}, in {path}. Backed up once a day "
                  "(stats.backup.db). Kept if you uninstall, so a reinstall continues the same totals.",
                  lambda m: small_button(m, "Open", lambda: self.P.open_path(self.P.data_dir())))
        self._row(card, "Reset all statistics", "Erases every count. You confirm by typing RESET.",
                  lambda m: small_button(m, "Reset…", self.reset_stats))

        card = self._group(page, "Files and recovery")
        backup = self.P.existing_backup() or self.P.backup_path()
        # Only users upgrading from MyAdBlocker still have just its backup.
        who = "MyAdBlocker's" if backup == self.P.legacy_backup_path() else "Snip's"
        self.restore_btn = self._row(
            card, "Restore original hosts file",
            f"Puts back the copy saved before {who} first change ({backup}) and turns protection off.",
            lambda m: small_button(m, "Restore…", self.restore))
        self._busy_widgets.append(self.restore_btn)
        self._row(card, "Logs folder", "Useful when something goes wrong.",
                  lambda m: small_button(m, "Open", lambda: self.P.open_path(self.P.log_dir())))
        self._row(card, "Settings folder", "Your settings and the downloaded blocklists.",
                  lambda m: small_button(m, "Open", lambda: self.P.open_path(self.P.data_dir())))

    def _group(self, page, title: str, first: bool = False) -> Card:
        W.TrackedLabel(page, title).pack(anchor="w", padx=20, pady=(0 if first else 22, 8))
        card = Card(page)
        card.pack(fill="x")
        return card

    def _row(self, card, title: str, desc: str, make: Callable):
        """One settings row: title and description left, control right."""
        if card.winfo_children():
            W.Divider(card).pack(fill="x", padx=20)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=16)
        control = make(row)
        control.pack(side="right", padx=(20, 0))
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(text, text=title, font=font(14, "bold"), text_color=T.INK, anchor="w", height=18).pack(fill="x")
        self._row_desc = WrapLabel(text, desc)
        self._row_desc.pack(fill="x", pady=(2, 0))
        return control

    # ---- Settings → Blocking method --------------------------------------
    METHODS = {"Hosts file": "hosts", "DNS filter": "dns"}

    def _show_method(self):
        method = self.ctrl.method
        self.method_seg.set(next(k for k, v in self.METHODS.items() if v == method))
        if method == "dns":
            text = (f"A small DNS server on {self.P.device_name} answers lookups for blocked domains "
                    "and counts every one, from every browser and app. It runs as a system service "
                    "and restarts by itself. Switch back to “Hosts file” to restore your normal "
                    "DNS settings.")
        else:
            text = ("Blocks through the hosts file. Only blocks made by the Chrome extension can be "
                    "counted. Choose “DNS filter” to count every blocked lookup from every app.")
        note = self.P.dns_prompt_note
        self.method_desc.configure(text=text + (f" {note}" if note else ""))

    def _on_method(self, label: str):
        method = self.METHODS[label]
        if method == self.ctrl.method and self.P.dns_filter_installed() == (method == "dns"):
            return
        if method == "dns":
            ok = messagebox.askyesno(
                "Switch to the DNS filter?",
                f"Snip will run a small DNS server on {self.P.device_name} and point your "
                "network's DNS settings at it, so it can count every blocked ad and tracker.\n\n"
                "• Your original DNS settings are saved and restored when you switch back.\n"
                "• VPN apps and “Secure DNS” in browsers can bypass it (they also bypass the hosts file).\n"
                "• Before uninstalling Snip, switch back to “Hosts file”.\n\nContinue?",
                parent=self)
        else:
            ok = messagebox.askyesno(
                "Switch back to the hosts file?",
                "Your original DNS settings will be restored and the DNS filter removed. "
                "From then on only the Chrome extension's blocks are counted.\n\nContinue?", parent=self)
        if not ok:
            self._show_method()
            return

        def done(_):
            self._show_method()
            self._done("DNS filter on: every blocked lookup is counted." if method == "dns"
                       else "Back to the hosts file; original DNS settings restored.")

        def work(_progress):
            try:
                self.ctrl.set_blocking_method(method)
            finally:
                self._call_soon(self._show_method)

        self.run_task("Switching blocking method…", work, on_success=done)

    # ---- Settings → Statistics ---------------------------------------------
    def _need_stats(self):
        db = self.ctrl.stats
        if db is None:
            messagebox.showerror("Statistics unavailable", str(self.ctrl.stats_error), parent=self)
        return db

    def export_stats(self):
        db = self._need_stats()
        if not db:
            return
        parent = filedialog.askdirectory(parent=self, title="Choose where to save the statistics")
        if not parent:
            return
        from pathlib import Path
        folder = Path(parent) / f"Snip statistics {datetime.now():%Y-%m-%d %H%M}"
        try:
            db.export_files(folder)
        except Exception as exc:  # noqa: BLE001
            log.exception("Export failed")
            messagebox.showerror(*friendly_error(exc), parent=self)
            return
        self._done(f"Statistics exported to {folder}")
        messagebox.showinfo("Statistics exported",
                            f"Saved in:\n{folder}\n\n• daily.csv: totals per day\n"
                            "• domains.csv: lifetime count per domain\n"
                            "• statistics.json: everything (use this for Import)", parent=self)
        self.P.open_path(folder)

    def import_stats(self):
        db = self._need_stats()
        if not db:
            return
        name = filedialog.askopenfilename(parent=self, title="Choose statistics.json",
                                          filetypes=[("Statistics export", "*.json")])
        if not name:
            return
        try:
            with open(name, encoding="utf-8") as f:
                result = db.import_data(json.load(f))
        except Exception as exc:  # noqa: BLE001
            log.exception("Import failed")
            messagebox.showerror(*friendly_error(exc), parent=self)
            return
        msg = (f"Lifetime total: {result['before']:,} → {result['after']:,} "
               f"(+{result['added']:,}).")
        if not result["added"]:
            msg += "\n\nEverything in that file was already counted, so nothing was added twice."
        self.stats_page.refresh()
        messagebox.showinfo("Statistics imported", msg, parent=self)

    def reset_stats(self):
        db = self._need_stats()
        if not db:
            return

        def confirmed():
            db.reset()
            self.milestone_text = ""
            self._show_milestone()
            self._update_counts()
            self.stats_page.refresh()
            self._done("All statistics were erased.")

        stats_ui.ResetDialog(self, db.lifetime(), confirmed)

    def _on_login_toggle(self):
        want = bool(self.login_switch.get())
        try:
            self.ctrl.set_autostart(want)
            self._done("Snip will start at login." if want else "Start at login turned off.")
        except Exception as exc:  # noqa: BLE001
            log.exception("autostart change failed")
            self.login_switch.select() if not want else self.login_switch.deselect()
            messagebox.showerror(*friendly_error(exc))

    def _on_theme(self, label: str):
        key = next(k for k, v in APPEARANCE.items() if v == label)
        self.ctrl.settings["theme"] = key
        self.ctrl.save_settings()
        ctk.set_appearance_mode(label)
        self.P.on_appearance_changed(self, ctk.get_appearance_mode() == "Dark")

    def _on_auto_toggle(self):
        self.ctrl.settings["auto_update"] = bool(self.auto_switch.get())
        self.ctrl.save_settings()

    def restore(self):
        if not self.P.has_backup():
            messagebox.showinfo(*friendly_error(FileNotFoundError("no backup")))
            return
        if not messagebox.askyesno("Restore original hosts file?",
                                   "This replaces the hosts file with the backup made before "
                                   "Snip's first change, and turns protection off.\n\nContinue?"):
            return
        self.run_task("Restoring original hosts file…", lambda p: self.ctrl.restore_original(),
                      on_success=lambda _: self._done("Original hosts file restored."))

    # ---------------------------------------------------------- task runner
    def run_task(self, label: str, fn: Callable[[Callable[[float, str], None]], Any],
                 on_success: Callable[[Any], None] | None = None, quiet: bool = False):
        """Run `fn(progress)` in a worker thread and report back on the Tk thread."""
        if self._busy:
            self._say("Please wait for the current task to finish…")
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
                        self._say(msg)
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
                    self._say(f"{title}. {msg.splitlines()[0]}")
                    if not quiet and not isinstance(exc, platform_base.PrivilegeCancelled):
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
        if not busy and not self.P.supports_dns_filter:
            self.method_seg.configure(state="disabled")
        self.power.set(self._protected, busy)
        if busy:
            self.progress.set(0)
            self.progress.pack(fill="x", pady=(0, 8), before=self.status_label)
            self._say(label)
        else:
            self.progress.pack_forget()
        self.updates.refresh()

    def _done(self, msg: str):
        self._say(msg, brief=True)

    # ------------------------------------------------------- window control
    def show_window(self):
        self.deiconify()
        self.P.bring_to_front(self)
        self.refresh_status()

    def open_page(self, name: str):
        self.show_window()
        self.show_page(name)

    def toggle_panel(self):
        """The small window under the menu bar icon / above the tray."""
        if self.panel is None:
            self.panel = QuickPanel(self)
        self.panel.toggle()

    def hide_window(self):
        if self.menubar:
            self.withdraw()
        else:
            self.quit_app()

    def quit_app(self, force: bool = False):
        if self._busy and not force and not messagebox.askyesno(
                "Quit Snip?", "A task is still running. Quit anyway? "
                                     "(The hosts file is only replaced in one atomic step, so it "
                                     "won't be left half-written.)"):
            return
        if self.menubar:
            self.menubar.stop()
        if self.recorder:
            self.recorder.stop()  # saves the last few seconds
        self.ctrl.close()
        self.destroy()
