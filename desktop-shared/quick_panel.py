"""
quick_panel.py: the small window opened from the menu bar / tray icon.

No title bar, rounded corners where the system allows it, and it closes as
soon as it loses the focus (or with Esc). It shows the same state as the
main window and uses the same actions.
"""
from __future__ import annotations

import time
import tkinter as tk

import customtkinter as ctk

import theme as T
import widgets as W
from update_ui import UpdateBanner
from widgets import display_font

A = T.APP


class QuickPanel(tk.Toplevel):
    def __init__(self, app) -> None:
        super().__init__(app)
        self.withdraw()
        self.app, self.P = app, app.P
        self.title("Snip quick panel")
        self._closed_at = 0.0
        self._watch = None
        corner = self.P.style_panel(self)
        self.card = W.Card(self, radius=A["radius_panel"] if corner else 0, fill=T.BG, border=T.LINE,
                           bg_color=corner or T.BG, width=A["panel_width"])
        self.card.pack(fill="both", expand=True)
        self._build(self.card)
        self.bind("<Escape>", lambda e: self.close())
        self.bind("<FocusOut>", self._focus_out)

    # CustomTkinter calls these on its own windows when the display scaling changes.
    def block_update_dimensions_event(self):
        pass

    def unblock_update_dimensions_event(self):
        pass

    def _build(self, card) -> None:
        inner = A["panel_width"] - 42
        top = ctk.CTkFrame(card, fg_color="transparent", width=inner, height=28)
        top.pack(padx=21, pady=(13, 0))
        W.IconButton(top, "statistics", lambda: self._go("Statistics")).place(x=-5, y=0)
        ctk.CTkLabel(top, text="Snip", font=display_font(A["font_brand"]), text_color=T.INK, height=20).place(
            relx=0.5, rely=0.5, anchor="center")
        W.IconButton(top, "settings", lambda: self._go("Settings")).place(x=inner + 5, y=0, anchor="ne")

        self.banner = UpdateBanner(card, self.app.updates, narrow=True)
        self.power = W.PowerButton(card, self.app._on_power, size="panel", hidden=self.P.app_hidden)
        self.power.pack(pady=(9, 0))
        self.title_label = ctk.CTkLabel(card, text="", font=display_font(A["font_panel_status"]), height=29)
        self.title_label.pack()
        self.pill = W.Pill(card, height=31, pad=15, size=A["font_pill"])
        self.pill.pack(pady=(8, 16))
        self.stats = W.StatsCard(card, ["Today", "All time"], A["font_panel_stat"], 16, A["radius_card"], width=inner)
        self.stats.pack()
        W.PillButton(card, "Open Snip", lambda: self._go(None), kind="text", width=0, height=24,
                     size=12).pack(pady=(10, 16))

    def refresh(self) -> None:
        if self.state() == "withdrawn":
            return
        on = self.app._protected
        self._show_banner()
        self.power.set(on, self.app._busy)
        self.title_label.configure(text="Protected" if on else "Protection off",
                                   text_color=T.INK if on else T.INK_MUTED)
        device = self.P.device_name
        self.pill.set(device[:1].upper() + device[1:] if on else "Ads are not blocked",
                      dot=T.SIGNAL if on else T.LINE_STRONG, border=T.LINE)
        db = self.app.ctrl.stats
        self.stats.set(0, f"{db.blocked_today():,}" if db else "–", T.SIGNAL if on else T.INK)
        self.stats.set(1, f"{db.lifetime()['total_blocked']:,}" if db else "–")

    def _show_banner(self) -> None:
        release = self.app.updates.shown_release()
        if release:
            self.banner.set(release.version, self.app._busy)
        if bool(release) == bool(self.banner.winfo_manager()):
            return
        if release:
            self.banner.pack(padx=21, pady=(12, 0), fill="x", before=self.power)
        else:
            self.banner.pack_forget()
        self._fit()

    # ---- open / close -----------------------------------------------------
    def toggle(self) -> None:
        if self.state() != "withdrawn":
            self.close()
        elif time.monotonic() - self._closed_at > 0.4:
            # (Clicking the tray icon takes the focus first, which closes the
            # panel; that same click must not open it again.)
            self.open()

    def _fit(self) -> None:
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x, y = self.P.panel_position(self.app, w, h)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def open(self) -> None:
        self._show_banner()
        self._fit()
        self.deiconify()
        self.app.refresh_status()
        self.refresh()
        self.lift()
        self.P.focus_panel(self)
        if self._watch is None:
            self._watch = self.after(600, self._check_focus)

    def close(self) -> None:
        if self._watch is not None:
            self.after_cancel(self._watch)
            self._watch = None
        if self.state() != "withdrawn":
            self._closed_at = time.monotonic()
            self.withdraw()

    def _focus_out(self, _event) -> None:
        self.after(60, self._close_if_unfocused)

    def _close_if_unfocused(self) -> None:
        # Stay open while a password prompt has the focus.
        if self.state() != "withdrawn" and not self.app._busy and not self.P.panel_has_focus(self):
            self.close()

    def _check_focus(self) -> None:
        """Some systems don't report every focus change to a window without a
        title bar, so also look now and then while the panel is open."""
        self._watch = self.after(400, self._check_focus)
        self._close_if_unfocused()

    def _go(self, page: str | None) -> None:
        self.close()
        self.app.open_page(page or self.app.current_page)
