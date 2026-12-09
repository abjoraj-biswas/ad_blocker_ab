"""
scrolling.py: mouse wheel and trackpad scrolling for the whole app.

`install(root)` once, then `scrolls(region, canvas)` for every scrolling area:
wheel events from any widget inside `region` (cards, labels, the chart, empty
space) scroll `canvas`, pixel by pixel. Text boxes need no registration: they
scroll themselves, and pass the event on when they are at the top or bottom.

Why not CustomTkinter's own handling: it remembers "Shift is held" in a flag.
When Shift is pressed here and released in another app, the flag stays set and
the wheel only scrolls sideways, which looks like no scrolling at all. Here,
every event says itself whether it is horizontal (<Shift-MouseWheel>).
"""
from __future__ import annotations

import tkinter as tk

import platform_base

NOTCH = 120       # one step of a mouse wheel on Windows, and everywhere in Tk 9
NOTCH_PX = 80     # how far that scrolls
MAC_LINE_PX = 16  # macOS with Tk 8.6: a mouse wheel counts in (accelerated) lines


def touchpad_dy(delta: int) -> int:
    """Tk 9's <TouchpadScroll> packs two signed 16-bit numbers: x high, y low
    (the same as tk::PreciseScrollDeltas)."""
    low = delta & 0xFFFF
    return low - 0x10000 if low >= 0x8000 else low


def wheel_pixels(delta: int, mac_lines: bool, scale: float = 1.0) -> float:
    """How far a <MouseWheel> event scrolls; not rounded, so small steps count."""
    return delta * MAC_LINE_PX if mac_lines else delta / NOTCH * NOTCH_PX * scale


def scrolls(region: tk.Misc, canvas: tk.Canvas) -> None:
    """Wheel events anywhere in `region` scroll `canvas`."""
    canvas.configure(yscrollincrement=1)  # 1 unit = 1 pixel
    region.scroll_view = canvas


def _scroll(view, pixels: float) -> bool:
    """Scroll a canvas or text box down (pixels < 0: up). False if it can't."""
    lo, hi = view.yview()
    if (hi >= 1.0 if pixels > 0 else lo <= 0.0):
        view.scroll_rest = 0.0
        return False
    total = getattr(view, "scroll_rest", 0.0) + pixels
    whole = int(total)
    view.scroll_rest = total - whole  # the fraction counts next time
    if whole:
        view.yview("scroll", whole, "pixels" if isinstance(view, tk.Text) else "units")
    return True


def route(widget, pixels: float) -> bool:
    """Scroll the innermost area around `widget` that can move that way."""
    while widget is not None and pixels:
        view = widget if isinstance(widget, tk.Text) else getattr(widget, "scroll_view", None)
        if view is not None and _scroll(view, pixels):
            return True
        if isinstance(widget, (tk.Tk, tk.Toplevel)):
            return False
        widget = widget.master
    return False


def install(root: tk.Tk) -> None:
    system = root.tk.call("tk", "windowingsystem")
    tk9 = tk.TkVersion >= 9
    p = platform_base.current()
    p.watch_scrolling()

    def handle(event, pixels: float) -> str:
        widget = event.widget
        if isinstance(widget, str):  # a widget Tk made itself, unknown to tkinter
            widget = root.winfo_containing(event.x_root, event.y_root)
        route(widget, -pixels)
        return "break"

    def wheel(event):
        exact = p.scrolled_pixels()
        if exact is None:
            scale = 1.0 if system == "aqua" else root.winfo_fpixels("1i") / 96
            exact = wheel_pixels(event.delta, system == "aqua" and not tk9, scale)
        return handle(event, exact)

    bindings = {"<MouseWheel>": wheel, "<Shift-MouseWheel>": lambda e: "break"}  # pages don't scroll sideways
    if tk9:
        bindings["<TouchpadScroll>"] = lambda e: handle(e, touchpad_dy(e.delta))
        bindings["<Shift-TouchpadScroll>"] = lambda e: "break"
    if system == "x11":  # elsewhere, buttons 4 and 5 are the side buttons of a mouse
        bindings["<Button-4>"] = lambda e: handle(e, NOTCH_PX)
        bindings["<Button-5>"] = lambda e: handle(e, -NOTCH_PX)
    for sequence, command in bindings.items():
        root.bind_all(sequence, command)
        if not sequence.startswith("<Shift"):
            root.bind_class("Text", sequence, command)  # in place of Tk's own scrolling
