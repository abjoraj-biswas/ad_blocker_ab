"""
icon_art.py: draws the MyAdBlocker icon with Pillow: a red stop-sign
octagon with a white bar, the same design as the Chrome extension icons
(chrome-extension/scripts/generate-icons.js).

Used at runtime (menu bar / tray icon) and by make_icons.py (icns/ico).
"""
from __future__ import annotations

import math

from PIL import Image, ImageChops, ImageDraw

TOP = (255, 77, 79)
BOTTOM = (193, 18, 31)
EDGE = (120, 8, 16)
WHITE = (255, 255, 255)
SUPERSAMPLE = 4


def _octagon(draw: ImageDraw.ImageDraw, c: float, apothem: float, fill) -> None:
    """Regular octagon with flat top/sides (stop-sign orientation)."""
    radius = apothem / math.cos(math.pi / 8)
    pts = [(c + radius * math.cos(math.radians(22.5 + 45 * k)),
            c + radius * math.sin(math.radians(22.5 + 45 * k))) for k in range(8)]
    draw.polygon(pts, fill=fill)


def _mask(size: int, c: float, apothem: float) -> Image.Image:
    m = Image.new("L", (size, size), 0)
    _octagon(ImageDraw.Draw(m), c, apothem, 255)
    return m


def render_icon(size: int) -> Image.Image:
    """Return a size x size RGBA image of the app icon."""
    S = size * SUPERSAMPLE
    c = S / 2
    unit = S / 2  # 1.0 in the JS version's normalised coordinates

    # Vertical gradient layer.
    grad = Image.new("RGB", (1, S))
    for y in range(S):
        t = y / (S - 1)
        grad.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    grad = grad.resize((S, S))

    R = 0.94 * unit
    edge_w = max(0.06, 2 / size) * unit
    outer = _mask(S, c, R)
    inner = _mask(S, c, R - edge_w)

    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(EDGE, (0, 0), outer)
    img.paste(grad, (0, 0), inner)

    if size >= 32:  # white inner ring
        ring_outer = R - 0.12 * unit
        ring = ImageChops.subtract(_mask(S, c, ring_outer), _mask(S, c, ring_outer - 0.055 * unit))
        img.paste(WHITE, (0, 0), ring)

    # White horizontal bar.
    bar_h = (0.19 if size <= 16 else 0.15) * unit
    bar_w = 0.56 * unit
    ImageDraw.Draw(img).rounded_rectangle(
        (c - bar_w, c - bar_h, c + bar_w, c + bar_h), radius=bar_h * 0.6, fill=WHITE + (255,))

    return img.resize((size, size), Image.LANCZOS)
