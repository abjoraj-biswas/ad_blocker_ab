"""
stats_ui.py: the Statistics page, its bar chart, and the "Reset all
statistics" dialog. Used by ui.py. All numbers come from stats.StatsDB.
"""
from __future__ import annotations

import tkinter as tk
from datetime import datetime
from typing import Callable

import customtkinter as ctk

import fonts
import stats as stats_mod
import theme as T

# The domain list has its own switch: per-domain detail exists for 90 days,
# and for everything older there are the lifetime per-domain counts.
DOMAIN_PERIODS = ("24 hours", "7 days", "30 days", "All time")


# ---------------------------------------------------------------------------
# Formatting (plain functions, tested)
# ---------------------------------------------------------------------------

def format_since(iso: str | None) -> str:
    """'2026-12-09T10:00:00' -> 'since 9 Dec 2026'."""
    if not iso:
        return ""
    d = datetime.fromisoformat(iso)
    return f"since {d.day} {d:%b %Y}"


def format_duration(seconds: int) -> str:
    """Protected time, short: '45 min', '3.5 h', '312 h', '1,204 h'."""
    if seconds < 3600:
        return f"{seconds // 60} min"
    hours = seconds / 3600
    if hours < 10:
        return f"{hours:.1f} h"
    return f"{int(hours):,} h"


def compact(n: int) -> str:
    """Axis labels: 950, 1.2k, 34k, 1.5M."""
    if n < 1000:
        return str(n)
    for div, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k")):
        if n >= div:
            v = n / div
            return f"{v:.1f}{suffix}".replace(".0", "") if v < 10 else f"{int(v)}{suffix}"
    return str(n)


def bucket_label(start: datetime, bucket: str) -> str:
    if bucket == "hour":
        return f"{start:%H}:00"
    if bucket == "day":
        return f"{start.day} {start:%b}"
    if bucket == "week":
        return f"week of {start.day} {start:%b}"
    return f"{start:%b %Y}"


def axis_label(start: datetime, bucket: str) -> str:
    return bucket_label(start, bucket).replace("week of ", "")


def _c(pair) -> str:
    """A (light, dark) colour for plain Tk widgets."""
    return pair[1] if ctk.get_appearance_mode() == "Dark" else pair[0]


# ---------------------------------------------------------------------------
# Bar chart (stacked: DNS filter + Chrome)
# ---------------------------------------------------------------------------

class BarChart(tk.Canvas):
    HEIGHT = 190
    PAD_L, PAD_R, PAD_T, PAD_B = 44, 8, 10, 24

    def __init__(self, master, on_hover: Callable[[str], None], font_family: str):
        super().__init__(master, height=self.HEIGHT, highlightthickness=0, bd=0)
        self.on_hover = on_hover
        self.family = font_family
        self.bucket = "day"
        self.rows: list[tuple[datetime, int, int]] = []
        self._bars: list[tuple[float, float]] = []
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self.on_hover(""))

    def set_data(self, bucket: str, rows) -> None:
        self.bucket, self.rows = bucket, rows
        self.draw()

    def draw(self) -> None:
        self.delete("all")
        self.configure(bg=_c(T.SURFACE))
        w, h = self.winfo_width(), self.HEIGHT
        if w < 50 or not self.rows:
            return
        top = max((a + b for _, a, b in self.rows), default=0)
        scale_max = max(top, 4)
        x0, x1 = self.PAD_L, w - self.PAD_R
        y0, y1 = self.PAD_T, h - self.PAD_B
        small = (self.family, 10)
        for frac in (0, 0.5, 1):  # grid lines with values
            y = y1 - (y1 - y0) * frac
            self.create_line(x0, y, x1, y, fill=_c(T.LINE))
            self.create_text(x0 - 6, y, text=compact(int(scale_max * frac)), anchor="e",
                             fill=_c(T.INK_MUTED), font=small)
        n = len(self.rows)
        slot = (x1 - x0) / n
        gap = min(4, slot * 0.25)
        self._bars = []
        for i, (_start, dns, chrome) in enumerate(self.rows):
            bx0, bx1 = x0 + i * slot + gap / 2, x0 + (i + 1) * slot - gap / 2
            self._bars.append((bx0 - gap / 2, bx1 + gap / 2))
            yd = y1 - (y1 - y0) * dns / scale_max
            yc = yd - (y1 - y0) * chrome / scale_max
            if dns:
                self.create_rectangle(bx0, yd, bx1, y1, fill=_c(T.SIGNAL), width=0)
            if chrome:
                self.create_rectangle(bx0, yc, bx1, yd, fill=_c(T.SIGNAL_INK), width=0)
        for i in sorted({0, n // 2, n - 1}):  # first, middle and last labels
            cx = x0 + (i + 0.5) * slot
            anchor = "w" if i == 0 else ("e" if i == n - 1 else "center")
            if anchor == "w":
                cx = x0
            elif anchor == "e":
                cx = x1
            self.create_text(cx, y1 + 12, text=axis_label(self.rows[i][0], self.bucket),
                             anchor=anchor, fill=_c(T.INK_MUTED), font=small)

    def _motion(self, event) -> None:
        for (a, b), (start, dns, chrome) in zip(self._bars, self.rows):
            if a <= event.x < b:
                text = f"{bucket_label(start, self.bucket)}: {dns + chrome:,} blocked"
                if dns and chrome:
                    text += f"  (DNS filter {dns:,} · Chrome {chrome:,})"
                self.on_hover(text)
                return
        self.on_hover("")


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

class StatisticsPage:
    """Builds the Statistics page into `page` (a scrollable frame)."""

    def __init__(self, app, page) -> None:
        from ui import Card, font, section_label, heading  # avoid an import cycle
        self.app, self.ctrl, self.P = app, app.ctrl, app.P
        self.period = "7 days"
        self.domain_period = "All time"
        S = T.SPACE

        heading(page, "Statistics",
                f"Kept for the lifetime of the app, only on {self.P.device_name}. "
                "Nothing is ever uploaded.")

        # ---- Lifetime card -------------------------------------------------
        life = Card(page)
        life.pack(fill="x")
        section_label(life, "Lifetime").pack(fill="x", padx=S[5], pady=(S[4], 0))
        row = ctk.CTkFrame(life, fg_color="transparent")
        row.pack(fill="x", padx=S[5])
        self.total = ctk.CTkLabel(row, text="0", font=font(44, "bold"), text_color=T.SIGNAL, anchor="w")
        self.total.pack(side="left")
        self.total_caption = ctk.CTkLabel(row, text="", font=font(T.FONT_SIZE["body"]),
                                          text_color=T.INK_MUTED, anchor="w", justify="left")
        self.total_caption.pack(side="left", padx=S[3], pady=(S[3], 0))
        minis = ctk.CTkFrame(life, fg_color="transparent")
        minis.pack(fill="x", padx=S[5], pady=(S[2], S[1]))
        self.mini = {}
        for i, key in enumerate(("Protected time", "Days used", "Blocklist updates")):
            minis.grid_columnconfigure(i, weight=1, uniform="m")
            box = ctk.CTkFrame(minis, fg_color="transparent")
            box.grid(row=0, column=i, sticky="w")
            ctk.CTkLabel(box, text=key, font=font(T.FONT_SIZE["small"]), text_color=T.INK_MUTED,
                         anchor="w").pack(fill="x")
            self.mini[key] = ctk.CTkLabel(box, text="–", font=font(T.FONT_SIZE["title"], "bold"),
                                          text_color=T.INK, anchor="w")
            self.mini[key].pack(fill="x")
        self.sources = ctk.CTkLabel(life, text="", font=font(T.FONT_SIZE["small"]),
                                    text_color=T.INK_MUTED, anchor="w", justify="left", wraplength=560)
        self.sources.pack(fill="x", padx=S[5], pady=(S[2], S[4]))

        # ---- Period chart ---------------------------------------------------
        chart_card = Card(page)
        chart_card.pack(fill="x", pady=S[4])
        head = ctk.CTkFrame(chart_card, fg_color="transparent")
        head.pack(fill="x", padx=S[5], pady=(S[4], 0))
        self.period_seg = self._segmented(head, list(stats_mod.PERIODS), self._on_period)
        self.period_seg.set(self.period)
        self.period_seg.pack(side="left")
        self.period_total = ctk.CTkLabel(chart_card, text="", font=font(T.FONT_SIZE["body"], "bold"),
                                         text_color=T.INK, anchor="w")
        self.period_total.pack(fill="x", padx=S[5], pady=(S[3], 0))
        self.chart = BarChart(chart_card, on_hover=self._hover, font_family=fonts.FAMILY)
        self.chart.pack(fill="x", padx=S[4], pady=(S[2], 0))
        legend = ctk.CTkFrame(chart_card, fg_color="transparent")
        legend.pack(fill="x", padx=S[5], pady=(S[1], S[4]))
        for text, color in (("DNS filter (every app)", T.SIGNAL), ("Chrome extension", T.SIGNAL_INK)):
            ctk.CTkLabel(legend, text="■", text_color=color, font=font(14)).pack(side="left")
            ctk.CTkLabel(legend, text=text, text_color=T.INK_MUTED,
                         font=font(T.FONT_SIZE["small"])).pack(side="left", padx=(2, S[4]))
        self.hover = ctk.CTkLabel(legend, text="", text_color=T.INK, font=font(T.FONT_SIZE["small"]),
                                  anchor="e")
        self.hover.pack(side="right")

        # ---- Top domains ------------------------------------------------------
        dom = Card(page)
        dom.pack(fill="x")
        head = ctk.CTkFrame(dom, fg_color="transparent")
        head.pack(fill="x", padx=S[5], pady=(S[4], S[2]))
        section_label(head, "Top blocked domains").pack(side="left")
        self.domain_seg = self._segmented(head, list(DOMAIN_PERIODS), self._on_domain_period)
        self.domain_seg.set(self.domain_period)
        self.domain_seg.pack(side="right")
        self.domain_rows = []
        for _ in range(10):
            r = ctk.CTkFrame(dom, fg_color="transparent", height=26)
            name = ctk.CTkLabel(r, text="", font=ctk.CTkFont(family=self.P.mono_font, size=12),
                                text_color=T.INK, anchor="w")
            name.pack(side="left")
            count = ctk.CTkLabel(r, text="", font=font(T.FONT_SIZE["small"], "bold"),
                                 text_color=T.INK, anchor="e", width=80)
            count.pack(side="right")
            bar = ctk.CTkProgressBar(r, width=140, height=6, progress_color=T.SIGNAL, fg_color=T.LINE)
            bar.pack(side="right", padx=S[3])
            self.domain_rows.append((r, name, count, bar))
        self.domain_empty = ctk.CTkLabel(dom, text="", text_color=T.INK_MUTED, font=font(12),
                                         anchor="w", justify="left", wraplength=560)
        self.domain_empty.pack(fill="x", padx=S[5], pady=(0, S[4]))

    def _segmented(self, master, values, command):
        from ui import font
        return ctk.CTkSegmentedButton(
            master, values=values, command=command, font=font(T.FONT_SIZE["small"], "bold"),
            height=30, corner_radius=T.RADIUS["sm"], fg_color=T.SURFACE_HOVER,
            unselected_color=T.SURFACE_HOVER, unselected_hover_color=T.LINE,
            selected_color=T.SIGNAL_STRONG, selected_hover_color=T.SIGNAL_HOVER, text_color=T.INK)

    def _hover(self, text: str) -> None:
        self.hover.configure(text=text)

    def _on_period(self, value: str) -> None:
        self.period = value
        self.refresh()

    def _on_domain_period(self, value: str) -> None:
        self.domain_period = value
        self.refresh()

    # ---- data -----------------------------------------------------------------
    def refresh(self) -> None:
        db = self.ctrl.stats
        if db is None:
            self.total.configure(text="–")
            self.total_caption.configure(text="Statistics are unavailable.")
            self.sources.configure(text=f"{self.ctrl.stats_error}\nBlocking still works normally.")
            return
        life = db.lifetime()
        self.total.configure(text=f"{life['total_blocked']:,}")
        self.total_caption.configure(text=f"ads and trackers blocked\n{format_since(life['first_use'])}")
        self.mini["Protected time"].configure(text=format_duration(life["protected_seconds"]))
        self.mini["Days used"].configure(text=f"{life['days_used']:,}")
        self.mini["Blocklist updates"].configure(text=f"{life['blocklist_updates']:,}")
        src = f"DNS filter {life['dns_blocked']:,} · Chrome extension {life['chrome_blocked']:,}"
        if self.ctrl.method != "dns":
            src += ("\nWith the hosts-file method only the Chrome extension's blocks can be counted. "
                    "Switch to the DNS filter in Settings → Blocking method to count every app.")
        self.sources.configure(text=src)

        bucket, rows = db.series(self.period)
        self.chart.set_data(bucket, rows)
        total = sum(a + b for _, a, b in rows)
        where = "since first use" if self.period == "All time" else f"in the last {self.period}"
        per = {"hour": "per hour", "day": "per day", "week": "per week", "month": "per month"}[bucket]
        self.period_total.configure(text=f"{total:,} blocked {where}  ·  {per}")

        top = db.top_domains(self.domain_period, limit=10)
        biggest = top[0][1] if top else 1
        for i, (r, name, count, bar) in enumerate(self.domain_rows):
            if i < len(top):
                d, n = top[i]
                name.configure(text=d)
                count.configure(text=f"{n:,}")
                bar.set(n / biggest)
                r.pack(fill="x", padx=T.SPACE[5], pady=1, before=self.domain_empty)
            else:
                r.pack_forget()
        self.domain_empty.configure(text="" if top else "Nothing blocked in this period yet.")

    def redraw(self) -> None:
        self.chart.draw()


# ---------------------------------------------------------------------------
# "Reset all statistics" confirmation
# ---------------------------------------------------------------------------

class ResetDialog(ctk.CTkToplevel):
    """Shows what will be erased; the button only works after typing RESET."""

    def __init__(self, master, lifetime: dict, on_confirm: Callable[[], None]):
        from ui import font, primary_button, secondary_button
        super().__init__(master, fg_color=T.BG)
        self.title("Reset all statistics?")
        self.resizable(False, False)
        self.transient(master)
        self.on_confirm = on_confirm
        S = T.SPACE
        ctk.CTkLabel(self, text="Reset all statistics?", font=font(T.FONT_SIZE["title"], "bold"),
                     text_color=T.INK, anchor="w").pack(fill="x", padx=S[5], pady=(S[5], S[2]))
        since = format_since(lifetime.get("first_use"))
        msg = (f"This permanently erases {lifetime['total_blocked']:,} ads and trackers blocked "
               f"{since}, {format_duration(lifetime['protected_seconds'])} of protected time and "
               f"{lifetime['days_used']:,} days of history.\n\n"
               "It can't be undone. Use “Export all statistics” first if you might want them back.\n\n"
               "Type RESET to confirm.")
        ctk.CTkLabel(self, text=msg, font=font(T.FONT_SIZE["body"]), text_color=T.INK, anchor="w",
                     justify="left", wraplength=420).pack(fill="x", padx=S[5])
        self.entry = ctk.CTkEntry(self, placeholder_text="RESET", height=T.CONTROL_HEIGHT,
                                  fg_color=T.SURFACE, border_color=T.LINE_STRONG, text_color=T.INK,
                                  font=font(T.FONT_SIZE["body"]))
        self.entry.pack(fill="x", padx=S[5], pady=S[4])
        self.entry.bind("<KeyRelease>", lambda e: self._check())
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=S[5], pady=(0, S[5]))
        self.erase = primary_button(row, "Erase statistics", self._confirm, width=150, state="disabled")
        self.erase.pack(side="right")
        secondary_button(row, "Cancel", self.destroy, width=100).pack(side="right", padx=S[2])
        self.after(50, self._grab)

    def _grab(self):
        try:
            self.grab_set()
            self.entry.focus_set()
        except tk.TclError:
            pass

    def _check(self) -> None:
        self.erase.configure(state="normal" if self.entry.get().strip() == "RESET" else "disabled")

    def _confirm(self) -> None:
        if self.entry.get().strip() != "RESET":
            return
        self.destroy()
        self.on_confirm()
