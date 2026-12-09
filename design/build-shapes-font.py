#!/usr/bin/env python3
"""
build-shapes-font.py: make SnipShapes.ttf from the shapes in render.py.

    pip install fonttools && python design/build-shapes-font.py

Why a font: on Retina Macs, Tk shows pictures at half resolution but draws
text at full resolution. The Mac app therefore draws its icons, the Snip mark
and discs as characters of this font (see widgets.py). Windows shows the
pictures from render.py. Only needed again when a shape changes.
"""
import math
import sys
from pathlib import Path

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

SHARED = Path(__file__).resolve().parent.parent / "desktop-shared"
sys.path.insert(0, str(SHARED))
import render  # noqa: E402

EM = 2048


def circle(cx, cy, r, hole=False, n=90):
    pts = [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    return pts[::-1] if hole else pts


def capsule(a, b, half):
    """A line from a to b with round ends."""
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    n = 24
    return ([(b[0] + half * math.cos(ang - math.pi / 2 + math.pi * i / n),
              b[1] + half * math.sin(ang - math.pi / 2 + math.pi * i / n)) for i in range(n + 1)]
            + [(a[0] + half * math.cos(ang + math.pi / 2 + math.pi * i / n),
                a[1] + half * math.sin(ang + math.pi / 2 + math.pi * i / n)) for i in range(n + 1)])


def icon(name, stroke=1.6):
    lines, circles = render.ICONS[name]
    out = []
    for pts in lines:
        out += [capsule(a, b, stroke / 2) for a, b in zip(pts, pts[1:])]
    for cx, cy, r in circles:
        out += [circle(cx, cy, r + stroke / 2), circle(cx, cy, r - stroke / 2, hole=True)]
    return out, 24


def mark():
    """Two circle segments; the cut runs along y = x - 50.91 (and its mirror)."""
    out = []
    half = math.degrees(math.acos(50.91 / math.sqrt(2) / 300))
    for shift, middle in ((20, -45), (-20, 135)):
        c = 512 + shift - 180
        out.append([(c + 300 * math.cos(math.radians(middle - half + 2 * half * i / 160)),
                     c + 300 * math.sin(math.radians(middle - half + 2 * half * i / 160))) for i in range(161)])
    return out, 664


shapes = {"disc": ([circle(0.5, 0.5, 0.5, n=240)], 1), "mark": mark(), **{n: icon(n) for n in render.ICONS}}
glyphs, cmap = {}, {}
for name in [".notdef", *shapes]:
    pen = TTGlyphPen(None)
    if name != ".notdef":
        cmap[ord(render.GLYPHS[name])] = name
        contours, box = shapes[name]
        for pts in contours:
            pts = [(round(x * EM / box), round(EM - y * EM / box)) for x, y in pts]
            pen.moveTo(pts[0])
            for p in pts[1:]:
                pen.lineTo(p)
            pen.closePath()
    glyphs[name] = pen.glyph()

fb = FontBuilder(EM, isTTF=True)
fb.setupGlyphOrder(list(glyphs))
fb.setupCharacterMap(cmap)
fb.setupGlyf(glyphs)
fb.setupHorizontalMetrics({n: (EM, getattr(glyphs[n], "xMin", 0) or 0) for n in glyphs})
fb.setupHorizontalHeader(ascent=EM, descent=0)
# macOS needs the PostScript name to find the font reliably.
fb.setupNameTable({"familyName": render.SHAPES_FAMILY, "styleName": "Regular", "fullName": render.SHAPES_FAMILY,
                   "psName": "SnipShapes-Regular", "uniqueFontIdentifier": "SnipShapes-Regular-1.0",
                   "version": "Version 1.0"})
fb.setupOS2(sTypoAscender=EM, sTypoDescender=0, sTypoLineGap=0, usWinAscent=EM, usWinDescent=0)
fb.setupPost()
path = SHARED / "assets" / "fonts" / "SnipShapes.ttf"
fb.save(path)
print("wrote", path, path.stat().st_size, "bytes")
