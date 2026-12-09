"""
stats_ui.py: the Statistics page, its bar chart, and the "Reset all
statistics" dialog. Used by ui.py. All numbers come from stats.StatsDB.
"""
from __future__ import annotations

import time
import tkinter as tk
from datetime import datetime
from typing import Callable

import customtkinter as ctk

import fonts
import render
import stats as stats_mod
import theme as T
import widgets as W
from widgets import Card, PillButton, WrapLabel, display_font, font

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


def axis_ticks(biggest: int) -> list[int]:
    """Round axis values from 0 to at least `biggest`: 0, 500, 1000, 1500, 2000."""
    biggest = max(4, biggest)
    power = 1
    while True:
        for step in (power, 2 * power, 5 * power):
            if biggest <= 5 * step:
                return list(range(0, biggest + step, step))[:-(-biggest // step) + 1]
        power *= 10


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


# ---------------------------------------------------------------------------
# Bar chart (stacked: DNS filter + Chrome)
# ---------------------------------------------------------------------------

DNS_COLOR, CHROME_COLOR = T.SIGNAL, T.SIGNAL_TINT  # bars and legend


class BarChart(W.Drawn):
    PAD_L, PAD_R, PAD_T, PAD_B = 40, 0, 10, 24

    def __init__(self, master, on_hover: Callable[[str], None]):
        super().__init__(master, 200, 200)
        self.on_hover = on_hover
        self.bucket = "day"
        self.rows: list[tuple[datetime, int, int]] = []
        self._bars: list[tuple[float, float]] = []
        self._scrolled_at = 0.0
        self._canvas.bind("<Motion>", self._motion)
        self._canvas.bind("<Leave>", lambda e: self.on_hover(""))
        self._start()

    def set_data(self, bucket: str, rows) -> None:
        if (bucket, rows) != (self.bucket, self.rows):
            self.bucket, self.rows = bucket, rows
            self._draw()

    def paint(self, c, w, h) -> None:
        if w < 50 or not self.rows:
            return
        line, ink = self.color(T.LINE), self.color(T.INK_MUTED)
        small = self.tkfont(T.APP["font_stat_label"])
        ticks = axis_ticks(max(a + b for _, a, b in self.rows))
        scale_max = ticks[-1]
        x0, x1 = self.px(self.PAD_L), w - self.px(self.PAD_R)
        y0, y1 = self.px(self.PAD_T), h - self.px(self.PAD_B)
        for tick in ticks:  # grid lines with values
            y = round(y1 - (y1 - y0) * tick / scale_max)
            c.create_rectangle(x0, y, x1, y + self.px(1), fill=line, width=0)
            c.create_text(x0 - self.px(8), y, text=compact(tick), anchor="e", fill=ink, font=small)
        n = len(self.rows)
        slot = (x1 - x0) / n
        bar = max(2, min(self.px(44), round(slot * 0.68)))
        self._bars = []
        for i, (_start, dns, chrome) in enumerate(self.rows):
            self._bars.append((x0 + i * slot, x0 + (i + 1) * slot))
            x = round(x0 + (i + 0.5) * slot - bar / 2)
            yd = round(y1 - (y1 - y0) * dns / scale_max)
            yc = round(yd - (y1 - y0) * chrome / scale_max)
            if dns + chrome and yc > y1 - 2:
                yc = y1 - 2  # a tiny count is still visible
            parts = [p for p in ((yd, y1, DNS_COLOR), (yc, min(yd, y1), CHROME_COLOR)) if p[1] > p[0]]
            for k, (top, bottom, pair) in enumerate(parts):
                self._bar(c, x, top, x + bar, bottom, self.color(pair), rounded=k == len(parts) - 1)
        for i in sorted({0, n // 2, n - 1}):  # first, middle and last labels
            cx = x0 + (i + 0.5) * slot
            text = axis_label(self.rows[i][0], self.bucket)
            half = self.measure(text, small) / 2
            c.create_text(min(max(cx, x0 + half), x1 - half), y1 + self.px(14), text=text, fill=ink, font=small)

    def _bar(self, c, x0, y0, x1, y1, color, rounded: bool) -> None:
        if rounded:
            width = x1 - x0
            r = min(self.px(6), width // 2, (y1 - y0) // 2)
            if r >= 1:
                if fonts.SHAPES:
                    W.round_rect(c, x0, y0, x1, y0 + 2 * r, r, color)
                else:
                    W.picture(c, x0, y0, ("bar", width, r, color), lambda: render.bar_top(width, r, color))
                y0 += r
        if y1 > y0:
            c.create_rectangle(x0, y0, x1, y1, fill=color, width=0)

    def scrolled(self) -> None:
        """The page moved under the pointer: no details until it stands still."""
        self._scrolled_at = time.monotonic()
        self.on_hover("")

    def _motion(self, event) -> None:
        if time.monotonic() - self._scrolled_at < 0.15:
            return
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
        from ui import heading  # avoid an import cycle
        self.app, self.ctrl, self.P = app, app.ctrl, app.P
        self.period = "7 days"
        self.domain_period = "All time"

        heading(page, "Statistics",
                f"Kept for the lifetime of the app, only on {self.P.device_name}. Nothing is ever uploaded.")

        # ---- Lifetime card: one big centred number --------------------------
        life = Card(page)
        life.pack(fill="x")
        W.TrackedLabel(life, "Ads and trackers blocked").pack(pady=(24, 0))
        self.total = ctk.CTkLabel(life, text="0", font=display_font(T.APP["font_total"], "hero"), text_color=T.SIGNAL,
                                  height=62)
        self.total.pack()
        self.total_caption = WrapLabel(life, size=T.FONT_SIZE["body"], anchor="center")
        self.total_caption.pack(fill="x", padx=20)
        W.Divider(life).pack(fill="x", padx=20, pady=(20, 0))
        minis = ctk.CTkFrame(life, fg_color="transparent")
        minis.pack(fill="x", padx=20, pady=(16, 0))
        self.mini = {}
        for i, key in enumerate(("Protected time", "Days used", "Blocklist updates")):
            minis.grid_columnconfigure(2 * i, weight=1, uniform="m")
            if i:
                W.Divider(minis, 1, 40).grid(row=0, column=2 * i - 1, rowspan=2)
            self.mini[key] = ctk.CTkLabel(minis, text="–", font=display_font(T.FONT_SIZE["title"]),
                                          text_color=T.INK, height=26)
            self.mini[key].grid(row=0, column=2 * i)
            ctk.CTkLabel(minis, text=key, font=font(T.FONT_SIZE["small"]), text_color=T.INK_MUTED,
                         height=16).grid(row=1, column=2 * i, pady=(2, 0))
        self.sources = WrapLabel(life, anchor="center")
        self.sources.pack(fill="x", padx=20, pady=(16, 20))

        # ---- Period chart ---------------------------------------------------
        chart_card = Card(page)
        chart_card.pack(fill="x", pady=14)
        self.period_seg = W.Segmented(chart_card, list(stats_mod.PERIODS), self._on_period)
        self.period_seg.set(self.period)
        self.period_seg.pack(pady=(20, 0))
        self.period_total = WrapLabel(chart_card, size=T.FONT_SIZE["body"], text_color=T.INK, anchor="center",
                                      weight="medium")
        self.period_total.pack(fill="x", padx=20, pady=(14, 8))
        self.chart = BarChart(chart_card, on_hover=self._hover)
        self.chart.pack(fill="x", padx=20)
        self.hover = ctk.CTkLabel(chart_card, text="", text_color=T.INK, font=font(T.FONT_SIZE["small"]), height=16)
        self.hover.pack(fill="x", padx=20, pady=(8, 0))
        legend = ctk.CTkFrame(chart_card, fg_color="transparent")
        legend.pack(pady=(8, 20))
        for text, color in (("DNS filter (every app)", DNS_COLOR), ("Chrome extension", CHROME_COLOR)):
            key = W.Pill(legend, height=16, pad=10, size=T.FONT_SIZE["small"], gap=6)
            key.set(text, dot=color)
            key.pack(side="left")

        # ---- Top domains ------------------------------------------------------
        dom = Card(page)
        dom.pack(fill="x")
        ctk.CTkLabel(dom, text="Top blocked domains", font=font(14, "bold"), text_color=T.INK,
                     height=18).pack(pady=(20, 12))
        self.domain_seg = W.Segmented(dom, list(DOMAIN_PERIODS), self._on_domain_period)
        self.domain_seg.set(self.domain_period)
        self.domain_seg.pack(pady=(0, 12))
        self.domain_rows = []
        for _ in range(10):
            r = ctk.CTkFrame(dom, fg_color="transparent", height=26)
            count = ctk.CTkLabel(r, text="", font=font(T.FONT_SIZE["small"], "bold"),
                                 text_color=T.INK, anchor="e", width=70)
            count.pack(side="right")
            bar = W.ProgressBar(r, width=140)
            bar.pack(side="right", padx=12)
            name = ctk.CTkLabel(r, text="", font=ctk.CTkFont(family=self.P.mono_font, size=12),
                                text_color=T.INK, anchor="w")
            name.pack(side="left")
            self.domain_rows.append((r, name, count, bar))
        self.domain_empty = WrapLabel(dom, anchor="center")
        self.domain_empty.pack(fill="x", padx=20, pady=(0, 16))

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
        self.total_caption.configure(text=format_since(life["first_use"]))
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
                r.pack(fill="x", padx=20, pady=1, before=self.domain_empty)
            else:
                r.pack_forget()
        self.domain_empty.configure(text="" if top else "Nothing blocked in this period yet.")


# ---------------------------------------------------------------------------
# "Reset all statistics" confirmation
# ---------------------------------------------------------------------------

class ResetDialog(ctk.CTkToplevel):
    """Shows what will be erased; the button only works after typing RESET."""

    def __init__(self, master, lifetime: dict, on_confirm: Callable[[], None]):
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
        self.entry = W.EntryCard(self, "RESET")
        self.entry.pack(fill="x", padx=S[5], pady=S[4])
        self.entry.entry.bind("<KeyRelease>", lambda e: self._check())
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(pady=(0, S[5]))
        PillButton(row, "Cancel", self.destroy, width=150).pack(side="left", padx=(0, S[3]))
        self.erase = PillButton(row, "Erase statistics", self._confirm, kind="primary", width=150, state="disabled")
        self.erase.pack(side="left")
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
