#!/usr/bin/env python3
"""
build-website-fonts.py: make the website's self-hosted fonts.

    curl -fsSLO "https://raw.githubusercontent.com/google/fonts/main/ofl/unbounded/Unbounded%5Bwght%5D.ttf"
    curl -fsSLO "https://raw.githubusercontent.com/google/fonts/main/ofl/manrope/Manrope%5Bwght%5D.ttf"
    pip install fonttools brotli
    python design/build-website-fonts.py <folder with the two .ttf files>

Writes website/fonts/Unbounded.woff2 and Manrope.woff2: still variable fonts,
but only the weights and characters the site uses (Latin), so the page
downloads ~60 KB of fonts instead of ~1 MB. The OFL licences sit next to them
(website/fonts/*-OFL.txt). Only needed again when a font or weight changes.
"""
import io
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "website" / "fonts"

# Google Fonts' "latin" range, plus a few signs the site uses (·, −, →).
LATIN = ("U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,"
         "U+0329,U+2000-206F,U+20AC,U+2122,U+2190-2193,U+2212,U+2215,U+FEFF,U+FFFD")

FONTS = {  # family: (source file, weight range kept)
    "Unbounded": ("Unbounded[wght].ttf", (500, 700)),
    "Manrope": ("Manrope[wght].ttf", (400, 700)),
}


def build(src: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for family, (name, (lo, hi)) in FONTS.items():
        font = TTFont(src / name)
        font = instantiateVariableFont(font, {"wght": (lo, hi)})
        buf = io.BytesIO()  # round trip, so the subsetter sees plain tables
        font.save(buf)
        buf.seek(0)
        font = TTFont(buf, lazy=False)
        opts = subset.Options()
        opts.flavor = "woff2"
        opts.layout_features = ["*"]  # keep kerning, tabular digits, ligatures
        opts.name_IDs = ["*"]
        opts.notdef_outline = True
        sub = subset.Subsetter(opts)
        sub.populate(unicodes=subset.parse_unicodes(LATIN))
        sub.subset(font)
        out = OUT / f"{family}.woff2"
        subset.save_font(font, str(out), opts)
        print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size // 1024} KB, wght {lo}-{hi})")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    build(Path(sys.argv[1]))
