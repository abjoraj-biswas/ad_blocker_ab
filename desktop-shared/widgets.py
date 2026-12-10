"""
widgets.py: the app's own widgets. They replace the CustomTkinter ones that
have visible round corners, because Tk draws those with jagged edges. Every
curve here is a picture from render.py; straight parts and text are drawn by
Tk, so they stay sharp at any size.

macOS is the exception: on Retina screens Tk shows pictures at half
resolution, but its own canvas shapes and text are smooth and sharp. There
(fonts.SHAPES) cards are canvas shapes, and icons, the mark and discs are
characters of SnipShapes.ttf. Only the soft halo and the spinner are pictures.

All widgets follow light/dark mode and display scaling by themselves: they
redraw when CustomTkinter announces a change. Pictures are cached per size,
state and colour.
"""
from __future__ import annotations

import sys
import tkinter as tk
import tkinter.font as tkfont
from collections import OrderedDict
from typing import Callable

import customtkinter as ctk
from customtkinter.windows.widgets.core_widget_classes import CTkBaseClass
from PIL import ImageTk

import fonts
import platform_base
import render
import scrolling
import theme as T

A = T.APP
HAND = "pointinghand" if sys.platform == "darwin" else "hand2"


# ------------------------------------------------------------------ fonts

WEIGHTS = {"normal": T.FONT_WEIGHT["body"], "medium": T.FONT_WEIGHT["control"],
           "label": T.FONT_WEIGHT["label"], "bold": T.FONT_WEIGHT["strong"]}


def font(size: int = T.FONT_SIZE["body"], weight: str = "normal") -> ctk.CTkFont:
    """The body font. weight: normal, medium, bold, or label (uppercase labels
    only: its letter-spacing is built in, see design/build-fonts.py)."""
    family, style = fonts.face("body", WEIGHTS[weight])
    return ctk.CTkFont(family=family, size=size, weight=style)


def display_font(size: int, weight: str = "display") -> ctk.CTkFont:
    """The display font: wordmark, page and status titles, big numbers.
    weight: display, or hero for the all-time number."""
    family, style = fonts.face("display", T.FONT_WEIGHT[weight])
    return ctk.CTkFont(family=family, size=size, weight=style)


# ---------------------------------------------------------- picture cache

_photos: OrderedDict = OrderedDict()
MAX_PHOTOS = 600


def photo(key: tuple, make: Callable) -> ImageTk.PhotoImage:
    """The Tk picture for `key`; `make()` draws it the first time."""
    img = _photos.get(key)
    if img is None:
        img = _photos[key] = ImageTk.PhotoImage(make())
        if len(_photos) > MAX_PHOTOS:
            _photos.popitem(last=False)
    else:
        _photos.move_to_end(key)
    return img


def picture(c: tk.Canvas, x: int, y: int, key: tuple, make: Callable) -> None:
    img = photo(key, make)
    c.keep = getattr(c, "keep", [])
    c.keep.append(img)
    c.create_image(x, y, image=img, anchor="nw")


def shape(c: tk.Canvas, name: str, x: int, y: int, size: int, color: str) -> None:
    """An icon, the "mark" or a "disc" in a size x size square at (x, y)."""
    if fonts.SHAPES:
        c.create_text(x, y, text=render.GLYPHS[name], font=(render.SHAPES_FAMILY, -size), fill=color, anchor="nw")
        return
    draw = {"disc": lambda: render.rounded(size, size, size / 2, color),
            "mark": lambda: render.mark(size, color)}.get(name, lambda: render.icon(name, size, color))
    picture(c, x, y, (name, size, color), draw)


def reset_cache() -> None:
    """Pictures belong to one Tk window; forget them when a new one starts."""
    _photos.clear()


def round_rect(c: tk.Canvas, x0: int, y0: int, x1: int, y1: int, r: int, fill: str,
               border: str | None = None, bw: int = 0) -> None:
    """A smooth rounded rectangle: four corner pictures plus plain rectangles."""
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    r = max(1, min(r, w // 2, h // 2))
    if fonts.SHAPES:
        inset = bw if border else 0
        a, b, e, f, rad = x0 + inset, y0 + inset, x1 - inset, y1 - inset, max(1, r - inset)
        for ox in {a, e - 2 * rad}:
            for oy in {b, f - 2 * rad}:
                shape(c, "disc", ox, oy, 2 * rad, fill)
        if e - a > 2 * rad:
            c.create_rectangle(a + rad, b, e - rad, f, fill=fill, width=0)
        if f - b > 2 * rad:
            c.create_rectangle(a, b + rad, e, f - rad, fill=fill, width=0)
        if inset:
            lo, hi = bw // 2, (bw + 1) // 2  # Tk centres a line on its path
            for start, ax, ay in ((90, x0, y0), (0, x1 - 2 * r, y0), (180, x0, y1 - 2 * r), (270, x1 - 2 * r, y1 - 2 * r)):
                c.create_arc(ax + lo, ay + lo, ax + 2 * r - hi, ay + 2 * r - hi, start=start, extent=90,
                             style="arc", outline=border, width=bw)
            for q in ((x0 + r, y0, x1 - r, y0 + bw), (x0 + r, y1 - bw, x1 - r, y1),
                      (x0, y0 + r, x0 + bw, y1 - r), (x1 - bw, y0 + r, x1, y1 - r)):
                if q[2] > q[0] and q[3] > q[1]:
                    c.create_rectangle(*q, fill=border, width=0)
        return
    for part, x, y in (("nw", x0, y0), ("ne", x1 - r, y0), ("sw", x0, y1 - r), ("se", x1 - r, y1 - r)):
        left, top = (r if "e" in part else 0), (r if "s" in part else 0)
        picture(c, x, y, ("corner", part, r, fill, border, bw),
                lambda l=left, t=top: render.round_cap(r, fill, border, bw).crop((l, t, l + r, t + r)))

    def rect(a, b, e, f, color):
        if e > a and f > b:
            c.create_rectangle(a, b, e, f, fill=color, width=0)

    rect(x0 + r, y0, x1 - r, y1, fill)
    rect(x0, y0 + r, x1, y1 - r, fill)
    if border and bw:
        rect(x0 + r, y0, x1 - r, y0 + bw, border)
        rect(x0 + r, y1 - bw, x1 - r, y1, border)
        rect(x0, y0 + r, x0 + bw, y1 - r, border)
        rect(x1 - bw, y0 + r, x1, y1 - r, border)


# ------------------------------------------------------------------- base

class Drawn(CTkBaseClass):
    """A widget that paints itself on one canvas. Subclasses write paint()."""

    def __init__(self, master, width: int, height: int, **kw):
        super().__init__(master, width=width, height=height, **kw)
        self._canvas = tk.Canvas(self, highlightthickness=0, bd=0, width=1, height=1, takefocus=0)
        self._canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._ready = False

    def _start(self) -> None:
        """Call at the end of __init__: from now on paint() may run."""
        self._ready = True
        self._draw()

    def px(self, v: float) -> int:
        return round(self._apply_widget_scaling(v))

    def color(self, pair) -> str:
        return self._apply_appearance_mode(pair)

    @property
    def bg(self) -> str:
        return self.color(self._bg_color)

    def tkfont(self, size: int, weight: str = "normal") -> tuple:
        family, style = fonts.face("body", WEIGHTS[weight])
        return (family, -self.px(size), style)

    def tkdisplay(self, size: int) -> tuple:
        family, style = fonts.face("display", T.FONT_WEIGHT["display"])
        return (family, -self.px(size), style)

    def measure(self, text: str, f: tuple) -> int:
        return tkfont.Font(self, font=f).measure(text)

    def _set_scaling(self, *args, **kw):
        super()._set_scaling(*args, **kw)
        self.resized()
        self._draw()

    def resized(self) -> None:
        """Hook: recompute the wanted size after text or scaling changed."""

    def _draw(self, no_color_updates: bool = False):
        super()._draw(no_color_updates)
        if not self._ready or not self._canvas.winfo_exists():
            return
        self._canvas.delete("all")
        self._canvas.keep = []
        self._canvas.configure(bg=self.bg)
        self.paint(self._canvas, self.px(self._current_width), self.px(self._current_height))

    def paint(self, c: tk.Canvas, w: int, h: int) -> None:
        raise NotImplementedError

    def bind(self, sequence=None, command=None, add=True):
        self._canvas.bind(sequence, command, add="+")

    def focus_set(self):
        self._canvas.focus_set()


class Clickable(Drawn):
    """Hover, disabled state, keyboard (Tab, then Space or Enter)."""

    def __init__(self, master, width: int, height: int, command: Callable | None = None,
                 state: str = "normal", **kw):
        super().__init__(master, width, height, **kw)
        self._command, self._state = command, state
        self._hover = self._focus = False
        c = self._canvas
        c.bind("<Enter>", lambda e: self._set_flag("_hover", True))
        c.bind("<Leave>", lambda e: self._set_flag("_hover", False))
        c.bind("<FocusIn>", lambda e: self._set_flag("_focus", True))
        c.bind("<FocusOut>", lambda e: self._set_flag("_focus", False))
        c.bind("<ButtonRelease-1>", self._release)
        for key in ("<space>", "<Return>", "<KP_Enter>"):
            c.bind(key, lambda e: self.invoke())
        self._apply_state()

    def _apply_state(self):
        on = self._state == "normal"
        self._canvas.configure(cursor=HAND if on else "", takefocus=1 if on else 0)

    def _set_flag(self, name: str, value: bool):
        if getattr(self, name) != value:
            setattr(self, name, value)
            self._draw()

    def _release(self, e):
        if 0 <= e.x < self._canvas.winfo_width() and 0 <= e.y < self._canvas.winfo_height():
            self.click(e)

    def click(self, e):
        self.invoke()

    def invoke(self):
        if self._state == "normal" and self._command:
            self._command()

    def configure(self, require_redraw=False, **kw):
        if "state" in kw:
            self._state = kw.pop("state")
            self._apply_state()
            require_redraw = True
        if "command" in kw:
            self._command = kw.pop("command")
        super().configure(require_redraw=require_redraw, **kw)

    def cget(self, name):
        return self._state if name == "state" else super().cget(name)


# ------------------------------------------------------------------ cards

class Card(ctk.CTkFrame):
    """Rounded container with a 1px border."""

    def __init__(self, master, radius: int = A["radius_card"], fill=T.SURFACE, border=T.LINE, **kw):
        super().__init__(master, fg_color=fill, corner_radius=radius, border_width=1, border_color=border, **kw)

    def _draw(self, no_color_updates=False):
        c = self._canvas
        if not c.winfo_exists():
            return
        c.delete("all")
        c.keep = []
        c.configure(bg=self._apply_appearance_mode(self._bg_color))

        def px(v):
            return round(self._apply_widget_scaling(v))
        round_rect(c, 0, 0, px(self._current_width), px(self._current_height), px(self._corner_radius),
                   self._apply_appearance_mode(self._fg_color), self._apply_appearance_mode(self._border_color),
                   max(1, px(self._border_width)))


class Divider(ctk.CTkFrame):
    def __init__(self, master, width: int = 1, height: int = 1):
        super().__init__(master, width=width, height=height, corner_radius=0, fg_color=T.LINE)


class TextCard(Card):
    """A multi-line text box in a card; the border turns Signal on focus."""

    def __init__(self, master, text_font):
        super().__init__(master, radius=A["radius_input"])
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.box = ctk.CTkTextbox(self, fg_color=T.SURFACE, corner_radius=0, border_width=0, border_spacing=0,
                                  font=text_font, text_color=T.INK, activate_scrollbars=False, width=50, height=50)
        self.box.grid(row=0, column=0, sticky="nsew", padx=(14, 2), pady=12)
        bar = ThinScrollbar(self, self.box.yview)
        bar.grid(row=0, column=1, sticky="ns", padx=(0, 5), pady=12)
        self.box.configure(yscrollcommand=bar.set)
        self.box.bind("<FocusIn>", lambda e: self.configure(border_color=T.SIGNAL))
        self.box.bind("<FocusOut>", lambda e: self.configure(border_color=T.LINE))
        self.get, self.insert, self.delete = self.box.get, self.box.insert, self.box.delete


class EntryCard(Card):
    """A one-line input with the same focus border."""

    def __init__(self, master, placeholder: str = ""):
        super().__init__(master, radius=A["radius_input"])
        self.entry = ctk.CTkEntry(self, placeholder_text=placeholder, height=28, fg_color=T.SURFACE,
                                  corner_radius=0, border_width=0, text_color=T.INK, font=font())
        self.entry.pack(fill="x", padx=14, pady=7)
        self.entry.bind("<FocusIn>", lambda e: self.configure(border_color=T.SIGNAL))
        self.entry.bind("<FocusOut>", lambda e: self.configure(border_color=T.LINE))
        self.get = self.entry.get

    def focus_set(self):
        self.entry.focus_set()


class MarkImage(Drawn):
    """The Snip mark in Signal."""

    def __init__(self, master, size: int):
        super().__init__(master, size, size)
        self._start()

    def paint(self, c, w, h):
        shape(c, "mark", 0, 0, w, self.color(T.SIGNAL))


class IconImage(Drawn):
    def __init__(self, master, name: str, size: int, color):
        super().__init__(master, size, size)
        self._name, self._fg = name, color
        self._start()

    def paint(self, c, w, h):
        shape(c, self._name, 0, 0, w, self.color(self._fg))


# ------------------------------------------------------------------- text

class TrackedLabel(Drawn):
    """Small uppercase label with letter-spacing."""

    def __init__(self, master, text: str, size: int = A["font_stat_label"], text_color=T.INK_MUTED):
        super().__init__(master, 10, round(size * 1.35))
        self._text, self._size, self._fg = text, size, text_color
        self.resized()
        self._start()

    def resized(self):
        width = self.measure(self._text.upper(), self.tkfont(self._size, "label"))
        self.configure(width=round(self._reverse_widget_scaling(width)) + 2)

    def paint(self, c, w, h):
        c.create_text(w / 2, h / 2, text=self._text.upper(), font=self.tkfont(self._size, "label"),
                      fill=self.color(self._fg))


class Pill(Drawn):
    """Small rounded tag: optional dot, then text."""

    def __init__(self, master, height: int, pad: int, size: int, weight: str = "normal", gap: int = 8):
        super().__init__(master, 2 * pad, height)
        self._pad, self._size, self._weight, self._gap = pad, size, weight, gap
        self._text, self._dot, self._fill, self._border, self._fg = "", None, T.SURFACE, None, T.INK_MUTED
        self._start()

    def set(self, text: str, fill=T.SURFACE, fg=T.INK_MUTED, dot=None, border=None):
        new = (text, fill, fg, dot, border)
        if new == (self._text, self._fill, self._fg, self._dot, self._border):
            return
        self._text, self._fill, self._fg, self._dot, self._border = new
        self.resized()
        self._draw()

    def _dot_space(self) -> int:
        return self.px(6) + self.px(self._gap) if self._dot else 0

    def resized(self):
        w = self.measure(self._text, self.tkfont(self._size, self._weight)) + self._dot_space() + 2 * self.px(self._pad)
        self._current_width = self._reverse_widget_scaling(w)
        self.configure(width=self._current_width)

    def paint(self, c, w, h):
        if not self._text:
            return
        round_rect(c, 0, 0, w, h, h // 2, self.color(self._fill),
                   self.color(self._border) if self._border else None, self.px(1) if self._border else 0)
        x = self.px(self._pad)
        if self._dot:
            d = self.px(6)
            shape(c, "disc", x, (h - d + 1) // 2, d, self.color(self._dot))
        c.create_text(x + self._dot_space(), h / 2, text=self._text, anchor="w",
                      font=self.tkfont(self._size, self._weight), fill=self.color(self._fg))


# ---------------------------------------------------------------- buttons

class PillButton(Clickable):
    """Fully rounded button. kind: primary, outline, or text (no shape)."""

    def __init__(self, master, text: str, command: Callable, kind: str = "outline", icon: str | None = None,
                 width: int | None = None, height: int = A["button_height"], size: int = T.FONT_SIZE["body"], **kw):
        self._min = width if width is not None else A["button_min_width"]
        super().__init__(master, self._min or 10, height, command, **kw)
        self._text, self._kind, self._icon, self._size = text, kind, icon, size
        self._weight = "normal" if kind == "text" else "medium"
        self._pad = 8 if kind == "text" else A["button_pad"]
        self.resized()
        self._start()

    def set_text(self, text: str) -> None:
        self._text = text
        self.resized()
        self._draw()

    def _content(self) -> int:
        return (self.measure(self._text, self.tkfont(self._size, self._weight))
                + (self.px(18) + self.px(8) if self._icon else 0))

    def resized(self):
        want = self._reverse_widget_scaling(self._content()) + 2 * self._pad
        super().configure(width=max(self._min, round(want)))

    def _colors(self):
        off = self._state != "normal"
        if self._kind == "primary":
            if off:
                return T.SURFACE_HOVER, T.LINE, T.INK_MUTED
            return (T.SIGNAL_HOVER if self._hover else T.SIGNAL_STRONG), None, T.ON_SIGNAL
        if self._kind == "text":
            return None, None, T.INK if self._hover and not off else T.INK_MUTED
        return ((T.SURFACE_HOVER if self._hover and not off else self._bg_color),
                T.LINE if off else T.LINE_STRONG, T.INK_MUTED if off else T.INK)

    def paint(self, c, w, h):
        fill, border, fg = self._colors()
        bw = self.px(1)
        if self._focus:
            border, bw, fill = (T.INK if self._kind == "primary" else T.SIGNAL), self.px(2), fill or self._bg_color
        if fill is not None:
            round_rect(c, 0, 0, w, h, h // 2, self.color(fill), self.color(border) if border else None,
                       bw if border else 0)
        x = (w - self._content()) / 2
        if self._icon:
            s = self.px(18)
            shape(c, self._icon, round(x), (h - s) // 2, s, self.color(fg))
            x += s + self.px(8)
        c.create_text(round(x), h / 2, text=self._text, anchor="w",
                      font=self.tkfont(self._size, self._weight), fill=self.color(fg))


class NavItem(Clickable):
    def __init__(self, master, text: str, icon: str, command: Callable):
        super().__init__(master, A["sidebar"] - 29, A["nav_height"], command)
        self._text, self._icon, self._active = text, icon, False
        self._start()

    def set_active(self, active: bool):
        self._set_flag("_active", active)

    def paint(self, c, w, h):
        fg = T.SIGNAL_INK if self._active else (T.INK if self._hover else T.INK_MUTED)
        fill = T.SIGNAL_SOFT if self._active else (T.SURFACE_HOVER if self._hover else None)
        if fill or self._focus:
            round_rect(c, 0, 0, w, h, h // 2, self.color(fill or self._bg_color),
                       self.color(T.SIGNAL) if self._focus else None, self.px(2) if self._focus else 0)
        s = self.px(18)
        shape(c, self._icon, self.px(14), (h - s) // 2, s, self.color(fg))
        c.create_text(self.px(44), h / 2, text=self._text, anchor="w",
                      font=self.tkfont(T.FONT_SIZE["body"], "medium"), fill=self.color(fg))


class IconButton(Clickable):
    """A line icon on its own (quick panel)."""

    def __init__(self, master, icon: str, command: Callable):
        super().__init__(master, 28, 28, command)
        self._icon = icon
        self._start()

    def paint(self, c, w, h):
        if self._hover or self._focus:
            round_rect(c, 0, 0, w, h, h // 2, self.color(T.SURFACE_HOVER),
                       self.color(T.SIGNAL) if self._focus else None, self.px(2) if self._focus else 0)
        s = self.px(18)
        shape(c, self._icon, (w - s) // 2, (h - s) // 2, s, self.color(T.INK if self._hover else T.INK_MUTED))


class Toggle(Clickable):
    """48x28 switch: Signal when on, neutral when off, white knob."""

    def __init__(self, master, command: Callable | None = None, value: bool = False):
        super().__init__(master, A["toggle_width"], A["toggle_height"], command)
        self._on = bool(value)
        self._start()

    def get(self) -> bool:
        return self._on

    def select(self):
        self._set_flag("_on", True)

    def deselect(self):
        self._set_flag("_on", False)

    def invoke(self):
        if self._state == "normal":
            self._set_flag("_on", not self._on)
            super().invoke()

    def paint(self, c, w, h):
        track = self.color(T.SIGNAL if self._on else T.LINE_STRONG)
        if self._state != "normal":
            track = render.mix(track, self.bg, 0.45)
        knob = self.px(A["toggle_knob"])
        pad = (h - knob) // 2
        x = w - pad - knob if self._on else pad
        edge = (self.color(T.INK), self.px(2)) if self._focus else (None, 0)
        if fonts.SHAPES or self._focus:
            round_rect(c, 0, 0, w, h, h // 2, track, *edge)
            shape(c, "disc", x, pad + self.px(1), knob, render.mix(track, "#000000", 0.16))
            shape(c, "disc", x, pad, knob, "#FFFFFF")
        else:
            picture(c, 0, 0, ("toggle", w, h, self._on, track),
                    lambda: render.toggle(w, h, knob, float(self._on), track))


class Segmented(Clickable):
    """Rounded segmented control. The command gets the chosen label."""

    def __init__(self, master, values: list[str], command: Callable[[str], None], height: int = 34):
        super().__init__(master, 10, height, command)
        self._values, self._value, self._over = list(values), values[0], None
        self._canvas.bind("<Motion>", self._motion)
        self._canvas.bind("<Left>", lambda e: self._step(-1))
        self._canvas.bind("<Right>", lambda e: self._step(1))
        self.resized()
        self._start()

    def _font(self):
        return self.tkfont(T.FONT_SIZE["small"], "medium")

    def _cells(self) -> list[tuple[int, int]]:
        x, out = self.px(3), []
        for v in self._values:
            w = self.measure(v, self._font()) + 2 * self.px(14)
            out.append((x, x + w))
            x += w
        return out

    def resized(self):
        super().configure(width=self._reverse_widget_scaling(self._cells()[-1][1] + self.px(3)))

    def set(self, value: str):
        self._set_flag("_value", value)

    def get(self) -> str:
        return self._value

    def _at(self, x: int) -> str | None:
        return next((v for v, (a, b) in zip(self._values, self._cells()) if a <= x < b), None)

    def _motion(self, e):
        self._set_flag("_over", self._at(e.x))

    def click(self, e):
        self._choose(self._at(e.x))

    def invoke(self):
        pass  # the arrow keys choose

    def _step(self, d: int):
        i = self._values.index(self._value) + d
        if 0 <= i < len(self._values):
            self._choose(self._values[i])

    def _choose(self, value: str | None):
        if value and value != self._value and self._state == "normal":
            self.set(value)
            if self._command:
                self._command(value)

    def paint(self, c, w, h):
        pad, off = self.px(3), self._state != "normal"
        round_rect(c, 0, 0, w, h, h // 2, self.color(T.SURFACE_HOVER),
                   self.color(T.SIGNAL) if self._focus else None, self.px(2) if self._focus else 0)
        for v, (a, b) in zip(self._values, self._cells()):
            chosen = v == self._value
            fg = T.INK_MUTED
            if chosen:
                round_rect(c, a, pad, b, h - pad, (h - 2 * pad) // 2, self.color(T.LINE if off else T.SIGNAL_SOFT))
                fg = T.INK_MUTED if off else T.SIGNAL_INK
            elif self._hover and v == self._over and not off:
                fg = T.INK
            c.create_text((a + b) / 2, h / 2, text=v, font=self._font(), fill=self.color(fg))


# ------------------------------------------------- progress and scrolling

class ProgressBar(Drawn):
    """Thin rounded bar: Signal on Line."""

    def __init__(self, master, width: int = 100, height: int = 6):
        super().__init__(master, width, height)
        self._value = 0.0
        self._start()

    def set(self, value: float):
        value = max(0.0, min(1.0, value))
        if value != self._value:
            self._value = value
            self._draw()

    def get(self) -> float:
        return self._value

    def paint(self, c, w, h):
        round_rect(c, 0, 0, w, h, h // 2, self.color(T.LINE))
        if self._value > 0:
            round_rect(c, 0, 0, max(h, round(w * self._value)), h, h // 2, self.color(T.SIGNAL))


class ThinScrollbar(Drawn):
    """Rounded thumb without a track; invisible when everything fits."""

    def __init__(self, master, command: Callable):
        super().__init__(master, 8, 20)
        self._command, self._lo, self._hi, self._over, self._grab = command, 0.0, 1.0, False, 0.0
        c = self._canvas
        c.bind("<Enter>", lambda e: self._hover(True))
        c.bind("<Leave>", lambda e: self._hover(False))
        c.bind("<Button-1>", self._press)
        c.bind("<B1-Motion>", lambda e: self._command("moveto", e.y / max(1, c.winfo_height()) - self._grab))
        self._start()

    def _hover(self, on: bool):
        self._over = on
        self._draw()

    def _press(self, e):
        at = e.y / max(1, self._canvas.winfo_height())
        self._grab = at - self._lo if self._lo <= at <= self._hi else (self._hi - self._lo) / 2
        self._command("moveto", at - self._grab)

    def set(self, lo, hi):
        lo, hi = float(lo), float(hi)
        if (lo, hi) != (self._lo, self._hi):
            self._lo, self._hi = lo, hi
            self._draw()

    def paint(self, c, w, h):
        if self._hi - self._lo >= 0.999:
            return
        size = max(self.px(28), round((self._hi - self._lo) * h))
        gap = self.px(4)  # keep the thumb off the window edges
        size = min(size, h - 2 * gap)
        y = gap + round(self._lo / max(1e-6, 1 - (self._hi - self._lo)) * (h - size - 2 * gap))
        t = self.px(6)
        x = (w - t) // 2
        round_rect(c, x, y, x + t, y + size, t // 2, self.color(T.INK_MUTED if self._over else T.LINE_STRONG))


class ScrollPage(ctk.CTkScrollableFrame):
    """A scrolling page with the thin scrollbar in its right margin."""

    def _mouse_wheel_all(self, event):
        """CustomTkinter's own wheel handling is off: see scrolling.py."""

    def __init__(self, master, pad_left: int, pad_right: int):
        super().__init__(master, fg_color=T.BG, corner_radius=0, width=100, height=100)
        self._scrollbar.grid_forget()
        self.thin = ThinScrollbar(self._parent_frame, self._parent_canvas.yview)
        self.on_scroll: Callable[[], None] | None = None
        self._parent_canvas.configure(yscrollcommand=self._scrolled)
        self._parent_canvas.grid(row=1, column=0, sticky="nsew", pady=0,
                                 padx=(self._apply_widget_scaling(pad_left), self._apply_widget_scaling(pad_right)))
        self.thin.place(relx=1.0, rely=0.0, relheight=1.0, x=-4, anchor="ne")
        scrolling.scrolls(self._parent_frame, self._parent_canvas)

    def _scrolled(self, lo, hi):
        self.thin.set(lo, hi)
        if self.on_scroll:
            self.after_idle(self.on_scroll)


# ----------------------------------------------------------- power button

class PowerButton(Clickable):
    """The big round on/off button.

    Three layers on one canvas: the halos (a picture per step of the
    breathing loop), the disc, and the spinner while busy. The timer only
    runs while there is something to animate and the button can be seen.
    Where the system can animate the outer halo itself (macOS, see
    Platform.breathing_halo), the timer is only used for the spinner.
    """
    STEPS = 64       # pictures in one breathing loop (the second half mirrors the first)
    SPIN_STEPS = 24  # pictures in one turn of the spinner

    def __init__(self, master, command: Callable, size: str = "big", hidden: Callable[[], bool] | None = None):
        big = size == "big"
        self._dims = ((A["power"], A["power_inner"], A["power_disc"], A["power_mark"]) if big else
                      (A["panel_power"], A["panel_power_inner"], A["panel_disc"], A["panel_mark"]))
        super().__init__(master, self._dims[0], self._dims[0] + (6 if big else 4), command)
        self._on = self._busy = False
        self._shown = True                        # its page is the visible one
        self._hidden = hidden or (lambda: False)  # extra check, e.g. the app is hidden
        self._job, self._step, self._layer = None, 0, {}
        top = self.winfo_toplevel()
        self._halo = None        # the system's animation, while it runs
        self._no_halo = False    # the system has none: use the timer
        top.bind("<Map>", self._mapped, add="+")
        top.bind("<Unmap>", lambda e: self._drop_halo() if e.widget is top else None, add="+")
        self._canvas.bind("<Configure>", lambda e: self.follow(), add="+")
        self._start()
        self._wake()

    # ---- state ----
    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if self._halo:  # new colours
            self._drop_halo()
            self._wake()

    def set(self, on: bool, busy: bool = False):
        if (on, busy) == (self._on, self._busy):
            return
        self._on, self._busy = on, busy
        if not on:
            self._drop_halo()
        self._state = "disabled" if busy else "normal"
        self._apply_state()
        self._draw()
        self._wake()

    def set_shown(self, shown: bool):
        self._shown = shown
        if not shown:
            self._drop_halo()
        self._wake()

    @property
    def animating(self) -> bool:
        return self._job is not None or self._halo is not None

    def _mapped(self, e):
        if e.widget is self.winfo_toplevel():
            self._wake()

    def follow(self):
        """The button moved inside its window (resize, scroll)."""
        if self._halo:
            self._halo.place()

    def _drop_halo(self):
        if self._halo:
            self._halo.remove()
            self._halo = None
            self._draw()  # put the resting halo back into the picture

    # ---- drawing ----
    def _outer_image(self):
        box, inner, disc, _ = self._dims
        w, h = self.px(box), self.px(self._current_height)
        i = self._step % self.STEPS
        i = min(i, self.STEPS - i)
        if self._halo:
            i = -1  # the system draws the outer halo
        bg, soft, sig = self.bg, self.color(T.SIGNAL_SOFT), self.color(T.SIGNAL)
        return photo(("halo", w, h, i, bg, soft), lambda: render.halos(
            w, h, self.px(inner), self.px(disc), bg, soft, sig, *(render.breathe(i / self.STEPS) if i >= 0 else (1, 0))))

    def _spin_image(self):
        w, i, col = self.px(self._dims[0]), self._step % self.SPIN_STEPS, self.color(T.SIGNAL)
        r = self.px(self._dims[2]) / 2 + self._apply_widget_scaling(9)
        return photo(("spin", w, i, col), lambda: render.spinner(
            w, r, self._apply_widget_scaling(3), col, i / self.SPIN_STEPS))

    def paint(self, c, w, h):
        box, _, disc, mark = (self.px(v) for v in self._dims)
        if self._on:
            self._frame = self._outer_image()
            self._layer["halo"] = c.create_image(0, 0, image=self._frame, anchor="nw")
            fill, fg, border = self.color(T.SIGNAL), self.color(T.ON_SIGNAL), None
        else:
            fill, fg, border = self.color(T.SURFACE_HOVER), self.color(T.INK_MUTED), self.color(T.LINE)
        hover = self._hover and not self._busy
        if hover:
            fill = render.mix(fill, "#FFFFFF", 0.10 if self._on else 0.06)
        d = disc + (self.px(4) if hover else 0)
        at, inset = (box - d) // 2, self.px(1) if border else 0
        shape(c, "disc", at, at, d, border or fill)
        if border:
            shape(c, "disc", at + inset, at + inset, d - 2 * inset, fill)
        shape(c, "mark", (box - mark) // 2, (box - mark) // 2, mark, fg)
        if self._focus and not self._busy:
            ink, r, t = self.color(T.INK), disc // 2 + self.px(7), self.px(2)
            if fonts.SHAPES:
                c.create_oval(box / 2 - r, box / 2 - r, box / 2 + r, box / 2 + r, outline=ink, width=t)
            else:
                picture(c, 0, 0, ("ring", box, ink), lambda: render.ring(box, r, t, ink))
        if self._busy:
            self._spin = self._spin_image()
            self._layer["spin"] = c.create_image(0, 0, image=self._spin, anchor="nw")

    # ---- animation ----
    def _visible(self) -> bool:
        return self._shown and bool(self.winfo_viewable()) and not self._hidden()

    def _wake(self):
        if (self._job is None and self._ready and self._shown
                and (self._busy or (self._on and not self._halo))):
            self._job = self.after(A["frame_ms"], self._tick)

    def _tick(self):
        self._job = None
        if not (self._on or self._busy) or not self._shown or not self.winfo_exists():
            return
        top = self.winfo_toplevel()
        if top.state() in ("withdrawn", "iconic"):
            return  # <Map> wakes it up again
        if not self._visible():
            self._job = self.after(1000, self._tick)  # hidden some other way: just look again later
            return
        if self._on and not self._halo and not self._no_halo:
            box, inner = self.px(self._dims[0]), self.px(self._dims[1])
            self._halo = platform_base.current().breathing_halo(
                self._canvas, box, (box - inner) // 2, self.color(T.SIGNAL_SOFT), A["breathe_ms"])
            self._no_halo = self._halo is None
            self._draw()
        if self._halo and not self._busy:
            return  # nothing to do per frame
        self._step += 1
        if self._busy:
            spin = self._spin_image()
            self._canvas.itemconfigure(self._layer["spin"], image=spin)
            self._spin = spin  # keep the picture alive while it is on screen
        else:
            frame = self._outer_image()
            self._canvas.itemconfigure(self._layer["halo"], image=frame)
            self._frame = frame
        self._job = self.after(A["frame_ms"], self._tick)

    def destroy(self):
        if self._halo:
            self._halo.remove()
            self._halo = None
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        super().destroy()


# ------------------------------------------------------------- stats card

class StatsCard(Drawn):
    """One card split into equal parts: a big number over a small label."""

    def __init__(self, master, labels: list[str], number_size: int, pad_y: int, radius: int, width: int):
        self._labels, self._size, self._pad, self._radius = labels, number_size, pad_y, radius
        self._values = [("–", T.INK)] * len(labels)
        super().__init__(master, width, 2 * pad_y + number_size + 6 + 15 + 2)
        self._start()

    def set(self, i: int, text: str, color=T.INK):
        if self._values[i] != (text, color):
            self._values[i] = (text, color)
            self._draw()

    def paint(self, c, w, h):
        line = self.px(1)
        round_rect(c, 0, 0, w, h, self.px(self._radius), self.color(T.SURFACE), self.color(T.LINE), line)
        part = w / len(self._labels)
        y_num = self.px(1 + self._pad + self._size / 2)
        y_label = h - self.px(1 + self._pad + 7.5)
        size = self._size  # large numbers shrink, all together, to stay inside their part
        while size > 12 and any(self.measure(text, self.tkdisplay(size)) > part - self.px(24) for text, _ in self._values):
            size -= 1
        for i, (label, (text, color)) in enumerate(zip(self._labels, self._values)):
            if i:
                x, tall = round(part * i), self.px(44)
                c.create_rectangle(x, (h - tall) // 2, x + line, (h + tall) // 2, fill=self.color(T.LINE), width=0)
            cx = part * (i + 0.5)
            c.create_text(round(cx), y_num, text=text, font=self.tkdisplay(size), fill=self.color(color))
            c.create_text(round(cx), y_label, text=label.upper(), font=self.tkfont(A["font_stat_label"], "label"),
                          fill=self.color(T.INK_MUTED))


class WrapLabel(ctk.CTkLabel):
    """Muted text that wraps to whatever width it gets."""

    def __init__(self, master, text: str = "", size: int = T.FONT_SIZE["small"], text_color=T.INK_MUTED,
                 anchor: str = "w", weight: str = "normal"):
        super().__init__(master, text=text, font=font(size, weight), text_color=text_color, anchor=anchor,
                         justify="center" if anchor == "center" else "left", height=round(size * 1.35), width=10)
        self._wrapped = 0
        tk.Frame.bind(self, "<Configure>", self._fit, add="+")

    def _fit(self, e):
        w = int(self._reverse_widget_scaling(e.width))
        if w > 40 and w != self._wrapped:
            self._wrapped = w
            self.configure(wraplength=w)
