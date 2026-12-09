"""
render.py: every round shape in the app, drawn with Pillow.

Tk draws circles and rounded corners without anti-aliasing. Here each shape
is drawn several times larger and scaled down, so its edges are smooth. The
functions are pure (no Tk): sizes are real pixels, colours are "#RRGGBB".
widgets.py shows the results and caches them per size, state and colour.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter

SS = 4         # supersampling for big shapes
SS_SMALL = 8   # for icons, corners and other small shapes


def rgb(color: str) -> tuple[int, int, int]:
    return ImageColor.getrgb(color)[:3]


def mix(a: str, b: str, t: float) -> str:
    """Colour `a` with a share `t` (0..1) of `b`."""
    return "#%02X%02X%02X" % tuple(round(x + (y - x) * t) for x, y in zip(rgb(a), rgb(b)))


def _fade(mask: Image.Image, alpha: float) -> Image.Image:
    return mask if alpha >= 1 else mask.point(lambda v: round(v * alpha))


def _solid(mask: Image.Image, color: str) -> Image.Image:
    """`color` with `mask` as its alpha channel."""
    img = Image.new("RGBA", mask.size, rgb(color) + (0,))
    img.putalpha(mask)
    return img


# ------------------------------------------------------------------ masks

def disc_mask(w: int, h: int, cx: float, cy: float, r: float, ss: int = SS) -> Image.Image:
    m = Image.new("L", (w * ss, h * ss), 0)
    if r > 0:
        ImageDraw.Draw(m).ellipse(((cx - r) * ss, (cy - r) * ss, (cx + r) * ss - 1, (cy + r) * ss - 1), fill=255)
    return m.reduce(ss)


@lru_cache(maxsize=64)
def mark_mask(size: int) -> Image.Image:
    """The Snip mark: a circle cut along its diagonal, the halves slid apart.
    Same geometry as chrome-extension/icons/logo-mark.svg."""
    ss = SS_SMALL
    big = size * ss
    k = big / 664  # viewBox "180 180 664 664"
    out = Image.new("L", (big, big), 0)
    for shift, half in ((20, ((-512, -562.91), (1536, 1485.09), (1536, -1000))),
                        (-20, ((-512, -461.09), (1536, 1586.91), (-1000, 2000)))):
        def pt(x, y, s=shift):
            return (x + s - 180) * k, (y + s - 180) * k
        circle, clip = Image.new("L", out.size, 0), Image.new("L", out.size, 0)
        ImageDraw.Draw(circle).ellipse((*pt(212, 212), *pt(812, 812)), fill=255)
        ImageDraw.Draw(clip).polygon([pt(x, y) for x, y in half], fill=255)
        out = ImageChops.lighter(out, ImageChops.multiply(circle, clip))
    return out.reduce(ss)


def mark(size: int, color: str) -> Image.Image:
    return _solid(mark_mask(size), color)


# ------------------------------------------------------------- line icons
# Same paths as the mockup, on a 24x24 grid: polylines and circles (cx, cy, r).

def _arc(cx, cy, r, start, end, steps=48):
    return [(cx + r * math.cos(math.radians(start + (end - start) * i / steps)),
             cy + r * math.sin(math.radians(start + (end - start) * i / steps))) for i in range(steps + 1)]


ICONS: dict[str, tuple[list, list]] = {
    "dashboard": ([[(12, 7), (12, 12)]], [(12, 12, 8)]),
    "statistics": ([[(6, 19), (6, 13)], [(12, 19), (12, 5)], [(18, 19), (18, 10)]], []),
    "blocklists": ([[(12, 4), (20, 8), (12, 12), (4, 8), (12, 4)],
                    [(4, 12), (12, 16), (20, 12)], [(4, 16), (12, 20), (20, 16)]], []),
    "custom": ([[(6.5, 6.5), (17.5, 17.5)]], [(12, 12, 8)]),
    "settings": ([[(4, 7), (14, 7)], [(18, 7), (20, 7)], [(4, 17), (8, 17)], [(12, 17), (20, 17)]],
                 [(16, 7, 2), (10, 17, 2)]),
    "refresh": ([_arc(12, 12, 8, 0, 315), [(20, 4), (20, 8), (16, 8)]], []),
    "warning": ([[(12, 4), (21, 19.5), (3, 19.5), (12, 4)], [(12, 10), (12, 14)], [(12, 16.8), (12, 16.9)]], []),
}

# The same shapes as characters of SnipShapes.ttf (made by
# design/build-shapes-font.py), for the Mac app.
SHAPES_FAMILY = "Snip Shapes"
SHAPES_FILE = "SnipShapes.ttf"
GLYPHS = {name: chr(0xE000 + i) for i, name in enumerate(["disc", "mark", *ICONS])}


def icon(name: str, size: int, color: str, stroke: float = 1.6) -> Image.Image:
    ss = SS_SMALL
    k = size * ss / 24
    m = Image.new("L", (size * ss, size * ss), 0)
    d = ImageDraw.Draw(m)
    half = stroke * k / 2
    lines, circles = ICONS[name]
    for pts in lines:
        pts = [(x * k, y * k) for x, y in pts]
        d.line(pts, fill=255, width=max(1, round(2 * half)))
        for x, y in pts:  # round caps and joins
            d.ellipse((x - half, y - half, x + half, y + half), fill=255)
    for cx, cy, r in circles:
        ring = Image.new("L", m.size, 0)
        rd = ImageDraw.Draw(ring)
        for rad, v in ((r * k + half, 255), (r * k - half, 0)):
            rd.ellipse((cx * k - rad, cy * k - rad, cx * k + rad, cy * k + rad), fill=v)
        m = ImageChops.lighter(m, ring)
        d = ImageDraw.Draw(m)
    return _solid(m.reduce(ss), color)


# ---------------------------------------------------- rounded rectangles

def round_cap(radius: int, fill: str, border: str | None = None, border_width: int = 0) -> Image.Image:
    """A 2r x 2r disc (with an optional border): its four quarters are the
    corners of a card, its two halves are the ends of a pill."""
    size = 2 * radius
    out = _solid(disc_mask(size, size, radius, radius, radius, SS_SMALL), border or fill)
    if border and border_width:
        inner = disc_mask(size, size, radius, radius, radius - border_width, SS_SMALL)
        out.paste(Image.new("RGBA", out.size, rgb(fill) + (255,)), (0, 0), inner)
    return out


def rounded(w: int, h: int, radius: float, fill: str, ss: int = SS_SMALL) -> Image.Image:
    m = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), radius * ss, fill=255)
    return _solid(m.reduce(ss), fill)


def bar_top(w: int, radius: float, fill: str) -> Image.Image:
    """The rounded top of a chart bar (the rest is a plain rectangle)."""
    r = max(1, math.ceil(radius))
    return rounded(w, r * 2, min(radius, w / 2), fill).crop((0, 0, w, r))


def toggle(w: int, h: int, knob: int, on: float, track: str, knob_color: str = "#FFFFFF") -> Image.Image:
    """`on` runs from 0 (knob left) to 1 (knob right)."""
    out = rounded(w, h, h / 2, track)
    pad = (h - knob) / 2
    cx = pad + knob / 2 + (w - 2 * pad - knob) * on
    shadow = disc_mask(w, h, cx, h / 2 + max(1, h / 28), knob / 2, SS_SMALL)
    shadow = _fade(shadow.filter(ImageFilter.GaussianBlur(h / 28)), 0.25)
    out.alpha_composite(_solid(ImageChops.multiply(shadow, out.getchannel("A")), "#000000"))
    out.alpha_composite(_solid(disc_mask(w, h, cx, h / 2, knob / 2, SS_SMALL), knob_color))
    return out


# ----------------------------------------------------------- power button

def breathe(t: float) -> tuple[float, float]:
    """(scale, opacity) of the outer halo at `t` (0..1) of the loop; the same
    movement as the extension popup."""
    wave = (1 - math.cos(2 * math.pi * t)) / 2
    return 1 - 0.06 * wave, 0.55 - 0.30 * wave


@lru_cache(maxsize=8)
def _halo_base(w: int, h: int, inner: int, disc: int, soft: str, signal: str):
    """The parts of the halo picture that don't move."""
    cx = cy = w / 2
    k = disc / 168
    inner_mask = _fade(disc_mask(w, h, cx, cy, inner / 2), 0.90)
    # CSS: box-shadow 0 14px 40px -12px rgba(signal, .6)
    glow = disc_mask(w, h, cx, cy + 14 * k, disc / 2 - 12 * k)
    glow = _fade(glow.filter(ImageFilter.GaussianBlur(20 * k)), 0.60)
    return _solid(inner_mask, soft), _solid(glow, signal)


def halos(w: int, h: int, inner: int, disc: int, bg: str, soft: str, signal: str,
          scale: float = 1.0, opacity: float = 0.55) -> Image.Image:
    """Both halos and the glow, mixed with `bg`. The outer halo is `w` wide.

    Where there is only `bg` the picture is see-through: macOS shows the same
    colour slightly differently in a picture, which would give a faint square.
    """
    out = Image.new("RGBA", (w, h), rgb(bg) + (255,))
    out.alpha_composite(_solid(_fade(disc_mask(w, h, w / 2, w / 2, w / 2 * scale), opacity), soft))
    for layer in _halo_base(w, h, inner, disc, soft, signal):
        out.alpha_composite(layer)
    flat = out.convert("RGB")
    r, g, b = ImageChops.difference(flat, Image.new("RGB", (w, h), rgb(bg))).split()
    used = ImageChops.lighter(ImageChops.lighter(r, g), b)
    out.putalpha(used.point(lambda v: 255 if v else 0))
    return out


def spinner(box: int, radius: float, width: float, color: str, turn: float) -> Image.Image:
    """A ring segment around the disc, fading towards its tail."""
    big = box * SS
    m = Image.new("L", (big, big), 0)
    d = ImageDraw.Draw(m)
    c, r = big / 2, radius * SS
    start, steps, sweep = turn * 360 - 90, 50, 250
    frame = (c - r, c - r, c + r, c + r)
    for i in range(steps):
        a = start - sweep + sweep * i / steps
        d.arc(frame, a, a + sweep / steps + 0.6, fill=round(255 * (i + 1) / steps), width=round(width * SS))
    mid = r - width * SS / 2
    hx, hy = c + mid * math.cos(math.radians(start)), c + mid * math.sin(math.radians(start))
    cap = width * SS / 2
    d.ellipse((hx - cap, hy - cap, hx + cap, hy + cap), fill=255)
    return _solid(m.reduce(SS), color)


def ring(box: int, radius: float, width: float, color: str) -> Image.Image:
    """A thin full ring (keyboard focus)."""
    outer = disc_mask(box, box, box / 2, box / 2, radius)
    inner = disc_mask(box, box, box / 2, box / 2, radius - width)
    return _solid(ImageChops.subtract(outer, inner), color)
