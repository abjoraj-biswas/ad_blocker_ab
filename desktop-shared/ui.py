"""
ui.py: the MyAdBlocker window (CustomTkinter).

Looks: colours, sizes and spacing come from theme.py, which is generated from
design/tokens.json (shared with the Chrome extension). Font: DM Sans (fonts.py).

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
import fonts
import theme as T
import hosts_manager
import platform_base
from controller import Controller

log = logging.getLogger(__name__)

# --- Colours: (light, dark) pairs from theme.py ------------------------------
BG = T.BG
SURFACE = T.SURFACE
SURFACE_2 = T.SURFACE_HOVER
BORDER = T.LINE
TEXT = T.INK
MUTED = T.INK_MUTED
ACCENT = T.SIGNAL_STRONG        # buttons, checkboxes (white text passes WCAG AA)
ACCENT_HOVER = T.SIGNAL_HOVER
OK = T.SUCCESS

APPEARANCE = {"system": "System", "light": "Light", "dark": "Dark"}


def font(size: int = T.FONT_SIZE["body"], weight: str = "normal") -> ctk.CTkFont:
    """DM Sans (or the fallback) at the given size."""
    return ctk.CTkFont(family=fonts.FAMILY, size=size, weight=weight)


def label_font() -> ctk.CTkFont:
    return font(T.FONT_SIZE["label"], "bold")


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
                "MyAdBlocker couldn't write the hosts file. It may be locked by security or "
                "antivirus software. Allow the change there and try again." + log_hint)
    if isinstance(exc, hosts_manager.HostsFormatError):
        return ("Hosts file needs attention",
                f"{exc}\n\nOpen {P.hosts_path()} and make sure there is exactly one "
                f"'{hosts_manager.MARK_START}' line and one '{hosts_manager.MARK_END}' line, "
                "or use 'Restore original hosts file' in Settings. Nothing was changed.")
    if isinstance(exc, FileNotFoundError) and "backup" in str(exc).lower():
        return ("No backup yet",
                "There's no backup to restore. MyAdBlocker makes one the first time it "
                "changes the hosts file, and it hasn't changed it yet.")
    if isinstance(exc, platform_base.HostsVerifyError):
        return ("Hosts file change was blocked",
                f"{exc}\n\nAllow MyAdBlocker (or the hosts file) in your security software, "
                "then try again." + log_hint)
    if isinstance(exc, platform_base.HostsWriteError):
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
        kw.setdefault("fg_color", SURFACE)
        super().__init__(master, corner_radius=T.RADIUS["md"], border_width=1,
                         border_color=BORDER, **kw)


def section_label(master, text: str) -> ctk.CTkLabel:
    """Small uppercase label (the 'Label' text style)."""
    spaced = " ".join(text.upper())  # Tk has no letter-spacing; thin spacing reads close enough
    return ctk.CTkLabel(master, text=spaced.replace("   ", "  "), font=label_font(),
                        text_color=MUTED, anchor="w")


class StatCard(Card):
    """Label on top, big number in Signal, caption below."""

    def __init__(self, master, label: str, caption: str = ""):
        super().__init__(master)
        section_label(self, label).pack(fill="x", padx=T.SPACE[4], pady=(T.SPACE[3], 0))
        self.value = ctk.CTkLabel(self, text="–", font=font(T.FONT_SIZE["display"], "bold"),
                                  text_color=T.SIGNAL, anchor="w")
        self.value.pack(fill="x", padx=T.SPACE[4])
        self.caption = ctk.CTkLabel(self, text=caption, font=font(T.FONT_SIZE["small"]),
                                    text_color=MUTED, anchor="w")
        self.caption.pack(fill="x", padx=T.SPACE[4], pady=(0, T.SPACE[4]))


class StatusPill(ctk.CTkLabel):
    """'Protected' (Signal soft) or 'Off' (neutral)."""

    def __init__(self, master):
        super().__init__(master, text="", height=26, corner_radius=T.RADIUS["pill"],
                         font=font(T.FONT_SIZE["small"], "bold"))

    def set(self, on: bool, text: str):
        self.configure(text=f"●  {text}", fg_color=T.SIGNAL_SOFT if on else SURFACE_2,
                       text_color=T.SIGNAL_INK if on else MUTED)


def heading(master, text: str, sub: str | None = None):
    ctk.CTkLabel(master, text=text, font=font(T.FONT_SIZE["title"] + 4, "bold"),
                 text_color=TEXT, anchor="w").pack(fill="x", pady=(0, 2))
    if sub:
        ctk.CTkLabel(master, text=sub, font=font(T.FONT_SIZE["body"]), text_color=MUTED,
                     anchor="w", justify="left", wraplength=560).pack(fill="x", pady=(0, T.SPACE[5]))


def primary_button(master, text, command, **kw):
    return ctk.CTkButton(master, text=text, command=command, fg_color=ACCENT,
                         hover_color=ACCENT_HOVER, text_color=T.ON_SIGNAL,
                         corner_radius=T.RADIUS["sm"], height=T.CONTROL_HEIGHT,
                         font=font(T.FONT_SIZE["body"], "bold"), **kw)


def secondary_button(master, text, command, **kw):
    return ctk.CTkButton(master, text=text, command=command, fg_color=SURFACE,
                         hover_color=SURFACE_2, border_width=1, border_color=BORDER,
                         corner_radius=T.RADIUS["sm"], height=T.CONTROL_HEIGHT, text_color=TEXT,
                         font=font(T.FONT_SIZE["body"]), **kw)


class Toggle(ctk.CTkSwitch):
    """Pill toggle: Signal when on, neutral when off, with the white knob inset
    inside the track (like the extension's toggle), so it stays visible on
    white cards. CustomTkinter draws the knob full-height; we shrink it after
    each redraw."""

    KNOB_SCALE = 0.74

    def _draw(self, no_color_updates=False):
        super()._draw(no_color_updates=False)
        # The whole track takes one colour: Signal when on, neutral when off.
        track = self._apply_appearance_mode(T.SIGNAL if self._check_state else T.LINE_STRONG)
        for tag in ("inner_parts", "progress_parts"):
            self._canvas.itemconfig(tag, fill=track, outline=track)
        box = self._canvas.bbox("slider_parts")
        if box:
            x0, y0, x1, y1 = box
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            self._canvas.scale("slider_parts", cx, cy, self.KNOB_SCALE, self.KNOB_SCALE)
            # keep the knob's outer edge the same distance from the track end
            shift = (x1 - x0) * (1 - self.KNOB_SCALE) / 2
            self._canvas.move("slider_parts", -shift if self._check_state else shift, 0)


def toggle(master, command, big: bool = False) -> ctk.CTkSwitch:
    w, h = (T.TOGGLE_WIDTH, T.TOGGLE_HEIGHT)
    if big:
        w, h = int(w * 1.6), int(h * 1.6)
    return Toggle(master, text="", command=command, switch_width=w, switch_height=h,
                  border_width=0, progress_color=T.SIGNAL, fg_color=T.LINE_STRONG,
                  button_color="#FFFFFF", button_hover_color="#FFFFFF")


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class App(ctk.CTk):
    PAGES = ("Dashboard", "Blocklists", "Custom", "Settings")

    def __init__(self, controller: Controller, start_hidden: bool = False):
        ctk.set_appearance_mode(APPEARANCE.get(controller.settings.get("theme", "system"), "System"))
        fonts.load()  # must happen before the Tk root exists
        super().__init__(fg_color=BG)
        fonts.verify(self)
        self.P = platform_base.current()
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
        self.P.setup_window(self)  # Dock handling on macOS, dark title bar on Windows

        self._start_menubar()
        if start_hidden and self.menubar:
            self.withdraw()

        self.after(100, self._poll_queue)
        self.after(4000, self._auto_update_check)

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
                on_quit=lambda: self._call_soon(self.quit_app),
            )
        except Exception:  # noqa: BLE001 (app still works without it)
            log.exception("Tray / menu bar icon unavailable; closing the window will quit")
            self.menubar = None

    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Sidebar ------------------------------------------------------------
        side = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=0, width=220)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        # 1px divider between sidebar and content
        ctk.CTkFrame(self, fg_color=BORDER, corner_radius=0, width=1).grid(row=0, column=0, sticky="nse")
        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=20, pady=(T.SPACE[5], T.SPACE[5]))
        self._logo = ctk.CTkImage(Image.open(self.P.resource_path("assets/mark.png")), size=(26, 26))
        ctk.CTkLabel(brand, image=self._logo, text="").pack(side="left")
        ctk.CTkLabel(brand, text="MyAdBlocker", font=font(16, "bold"),
                     text_color=TEXT).pack(side="left", padx=T.SPACE[2])

        self._nav = {}
        for name in self.PAGES:
            b = ctk.CTkButton(side, text=name, anchor="w", height=T.CONTROL_HEIGHT,
                              corner_radius=T.RADIUS["sm"], fg_color="transparent",
                              hover_color=SURFACE_2, text_color=MUTED,
                              font=font(T.FONT_SIZE["body"], "bold"),
                              command=lambda n=name: self.show_page(n))
            b.pack(fill="x", padx=12, pady=2)
            self._nav[name] = b

        ctk.CTkLabel(side, text="Version 1.0", font=font(T.FONT_SIZE["small"]),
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
            frame.grid(row=0, column=0, sticky="nsew", padx=T.SPACE[6], pady=(T.SPACE[6], T.SPACE[2]))
            builder(frame)
            self._pages[name] = frame

        bar = ctk.CTkFrame(right, fg_color="transparent", height=36)
        bar.grid(row=1, column=0, sticky="ew", padx=T.SPACE[6], pady=(0, T.SPACE[4]))
        self.progress = ctk.CTkProgressBar(bar, progress_color=T.SIGNAL, fg_color=BORDER, height=6)
        self.progress.set(0)
        self.status_label = ctk.CTkLabel(bar, text="", font=font(12), text_color=MUTED,
                                         anchor="w")
        self.status_label.pack(fill="x")

    def show_page(self, name: str):
        self._pages[name].tkraise()
        for n, b in self._nav.items():
            active = n == name
            b.configure(fg_color=T.SIGNAL_SOFT if active else "transparent",
                        text_color=T.SIGNAL_INK if active else MUTED)
        if name == "Custom":
            self._load_custom_text()

    # ------------------------------------------------------------ dashboard
    def _build_dashboard(self, page):
        heading(page, "Dashboard", f"System-wide ad blocking for every browser and app on {self.P.device_name}.")

        hero = Card(page)
        hero.pack(fill="x")
        hero.grid_columnconfigure(1, weight=1)
        mark = Image.open(self.P.resource_path("assets/mark.png")).convert("RGBA")
        self._hero_on = ctk.CTkImage(mark, size=(64, 64))
        grey = mark.convert("LA").convert("RGBA")
        grey.putalpha(mark.getchannel("A").point(lambda a: int(a * 0.35)))
        self._hero_off = ctk.CTkImage(grey, size=(64, 64))
        self.hero_icon = ctk.CTkLabel(hero, image=self._hero_on, text="")
        self.hero_icon.grid(row=0, column=0, rowspan=3, padx=(T.SPACE[5], T.SPACE[4]), pady=T.SPACE[5])
        self.status_pill = StatusPill(hero)
        self.status_pill.grid(row=0, column=1, sticky="sw", pady=(T.SPACE[5], T.SPACE[1]))
        self.status_title = ctk.CTkLabel(hero, text="", font=font(T.FONT_SIZE["title"] + 4, "bold"),
                                         text_color=TEXT, anchor="w")
        self.status_title.grid(row=1, column=1, sticky="w")
        self.status_sub = ctk.CTkLabel(hero, text="", font=font(T.FONT_SIZE["body"]), text_color=MUTED,
                                       anchor="w", justify="left", wraplength=420)
        self.status_sub.grid(row=2, column=1, sticky="nw", pady=(0, T.SPACE[5]))

        self.power = toggle(hero, self._on_power_toggle, big=True)
        self.power.grid(row=0, column=2, rowspan=3, padx=T.SPACE[5])
        self._busy_widgets.append(self.power)

        stats = ctk.CTkFrame(page, fg_color="transparent")
        stats.pack(fill="x", pady=T.SPACE[4])
        for i in range(3):
            stats.grid_columnconfigure(i, weight=1, uniform="s")
        self.stat_count = StatCard(stats, "Blocked", "domains in the hosts file")
        self.stat_update = StatCard(stats, "Last update", "of the blocklists")
        self.stat_hosts = StatCard(stats, "Hosts file", "managed section")
        for i, c in enumerate((self.stat_count, self.stat_update, self.stat_hosts)):
            c.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else T.SPACE[3], 0))
        for c in (self.stat_update, self.stat_hosts):
            c.value.configure(font=font(T.FONT_SIZE["title"], "bold"), text_color=TEXT,
                              height=int(T.FONT_SIZE["display"] * 1.4))

        self.warning = ctk.CTkLabel(page, text="", text_color=T.WARNING, anchor="w", justify="left",
                                    wraplength=560)
        self.warning.pack(fill="x")

    def refresh_status(self):
        st = self.ctrl.status()
        on = st["protected"]
        # The real hosts file is the source of truth.
        self.ctrl.settings["protection_enabled"] = on
        self.power.select() if on else self.power.deselect()
        self.hero_icon.configure(image=self._hero_on if on else self._hero_off)
        self.status_pill.set(on, "Protected" if on else "Off")
        self.status_title.configure(text="Ads are blocked" if on else "Protection is off")
        self.status_sub.configure(
            text=f"Covers every browser and app on {self.P.device_name}."
            if on else "Turn it on to block ads in every browser and app.")
        self.stat_count.value.configure(text=f"{st['blocked_count']:,}",
                                        text_color=T.SIGNAL if on else MUTED)
        self.stat_update.value.configure(text=relative_time(st["last_update"]))
        path = st["hosts_path"]
        self.stat_hosts.value.configure(text=path if len(path) <= 16 else "…" + path[-15:])
        self.warning.configure(text=st["error"] or "")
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
            card.pack(fill="x", pady=T.SPACE[1])
            var = ctk.BooleanVar(value=bool(self.ctrl.settings["sources"].get(src.id)))
            self.source_vars[src.id] = var
            cb = ctk.CTkCheckBox(card, text=src.name, variable=var, command=self._save_sources,
                                 fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=T.LINE_STRONG,
                                 corner_radius=6, checkmark_color=T.ON_SIGNAL,
                                 font=font(14, "bold"), text_color=TEXT)
            cb.pack(anchor="w", padx=T.SPACE[4], pady=(T.SPACE[3], 0))
            ctk.CTkLabel(card, text=src.description, text_color=MUTED, font=font(12),
                         anchor="w").pack(fill="x", padx=48, pady=(0, T.SPACE[3]))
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
        self.allow_text = self._domain_box(cols, 1, "Never block", "e.g. example.com")

        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x", pady=(14, 0))
        self.save_custom_btn = primary_button(row, "Save and apply", self.save_custom, width=150)
        self.save_custom_btn.pack(side="left")
        self._busy_widgets.append(self.save_custom_btn)
        self.custom_result = ctk.CTkLabel(row, text="", text_color=MUTED, anchor="w")
        self.custom_result.pack(side="left", padx=14)

    def _domain_box(self, parent, col, title, hint):
        section_label(parent, title).grid(row=0, column=col, sticky="ew",
                                          padx=(0 if col == 0 else T.SPACE[3], 0), pady=(0, T.SPACE[2]))
        box = ctk.CTkTextbox(parent, fg_color=SURFACE, border_color=BORDER, border_width=1,
                             corner_radius=T.RADIUS["md"], font=ctk.CTkFont(family=self.P.mono_font, size=13),
                             text_color=TEXT)
        box.grid(row=1, column=col, sticky="nsew", padx=(0 if col == 0 else T.SPACE[3], 0))
        ctk.CTkLabel(parent, text=hint, text_color=MUTED, font=font(11), anchor="w").grid(
            row=2, column=col, sticky="ew", padx=(0 if col == 0 else T.SPACE[3], 0), pady=(T.SPACE[1], 0))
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
            card, self.P.autostart_title, self.P.autostart_description,
            self.ctrl.settings["start_at_login"] and self.P.autostart_enabled(),
            self._on_login_toggle)
        self.auto_switch = self._setting_switch(
            card, "Update blocklists automatically",
            self.P.update_hint,
            self.ctrl.settings["auto_update"], self._on_auto_toggle)

        theme_row = ctk.CTkFrame(card, fg_color="transparent")
        theme_row.pack(fill="x", padx=18, pady=(10, 14))
        text = ctk.CTkFrame(theme_row, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(text, text="Appearance", font=font(14, "bold"), text_color=TEXT,
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(text, text="Match the system, or always use light or dark.", font=font(12),
                     text_color=MUTED, anchor="w").pack(fill="x")
        self.theme_seg = ctk.CTkSegmentedButton(
            theme_row, values=list(APPEARANCE.values()), command=self._on_theme,
            font=font(T.FONT_SIZE["small"], "bold"), height=32, corner_radius=T.RADIUS["sm"],
            fg_color=SURFACE_2, unselected_color=SURFACE_2, unselected_hover_color=BORDER,
            selected_color=ACCENT, selected_hover_color=ACCENT_HOVER, text_color=TEXT)
        self.theme_seg.set(APPEARANCE.get(self.ctrl.settings.get("theme", "system"), "System"))
        self.theme_seg.pack(side="right")

        card2 = Card(page)
        card2.pack(fill="x", pady=T.SPACE[4])
        ctk.CTkLabel(card2, text="Restore original hosts file", font=font(14, "bold"),
                     text_color=TEXT, anchor="w").pack(fill="x", padx=18, pady=(14, 0))
        ctk.CTkLabel(card2, text=f"Puts back the copy saved before MyAdBlocker's first change\n"
                                 f"({self.P.backup_path()}) and turns protection off.",
                     text_color=MUTED, font=font(12), anchor="w", justify="left",
                     wraplength=520).pack(fill="x", padx=18)
        self.restore_btn = secondary_button(card2, "Restore original", self.restore, width=170)
        self.restore_btn.pack(anchor="w", padx=18, pady=14)
        self._busy_widgets.append(self.restore_btn)

        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x")
        secondary_button(row, "Open logs folder",
                         lambda: self.P.open_path(self.P.log_dir()), width=160).pack(side="left")
        secondary_button(row, "Open settings folder",
                         lambda: self.P.open_path(self.P.data_dir()), width=170).pack(
            side="left", padx=10)

    def _setting_switch(self, parent, title, desc, value, command):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=10)
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(text, text=title, font=font(14, "bold"), text_color=TEXT,
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(text, text=desc, font=font(12), text_color=MUTED, anchor="w").pack(fill="x")
        sw = toggle(row, command)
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
        self.P.bring_to_front(self)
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
