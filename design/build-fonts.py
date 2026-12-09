#!/usr/bin/env python3
"""
build-fonts.py: make the desktop apps' fonts from the extension's variable ones.

    pip install fonttools && python design/build-fonts.py

Reads chrome-extension/fonts/ and the "font" part of tokens.json, and writes
one file per weight to desktop-shared/assets/fonts/. Tk can't do some things
CSS can, so they are built into the files:

* Weights: Tk only knows normal and bold. Medium and SemiBold are therefore
  families of their own ("<Family> SemiBold").
* Tabular digits (all equally wide, so counters don't jump) are the normal
  digits in the display font and in the heavy body weights, which show
  counters. Regular and Medium are for text, where they would leave gaps.
* Letter-spacing is part of the character widths: "display" in the display
  font, "label" in the body weight that is only used for uppercase labels.

Only needed again when a font, weight or the tracking changes.
"""
import json
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "chrome-extension" / "fonts"
OUT = ROOT / "desktop-shared" / "assets" / "fonts"


def tabular_digits(font) -> None:
    gsub = font["GSUB"].table
    swap = {}
    for rec in gsub.FeatureList.FeatureRecord:
        if rec.FeatureTag == "tnum":
            for i in rec.Feature.LookupListIndex:
                for sub in gsub.LookupList.Lookup[i].SubTable:
                    swap.update(getattr(sub, "ExtSubTable", sub).mapping)
    for table in font["cmap"].tables:
        for code in range(ord("0"), ord("9") + 1):
            if code in table.cmap:
                table.cmap[code] = swap.get(table.cmap[code], table.cmap[code])
    widths = {font["hmtx"][font.getBestCmap()[ord(d)]][0] for d in "0123456789"}
    assert len(widths) == 1, f"digits are not equally wide: {widths}"


def track(font, em: float) -> None:
    """Letter-spacing: change the space after every character, as CSS does."""
    delta = round(em * font["head"].unitsPerEm)
    for name, (width, lsb) in list(font["hmtx"].metrics.items()):
        if width > 0:  # 0: accents that combine with the letter before
            font["hmtx"][name] = (width + delta, lsb)


def rename(font, family: str, style: str) -> None:
    own_family = style not in ("Regular", "Bold")
    names = {1: f"{family} {style}" if own_family else family, 2: "Regular" if own_family else style,
             3: f"Snip;{family}-{style}", 4: f"{family} {style}", 6: f"{family}-{style}"}
    table = font["name"]
    for name_id in (1, 2, 3, 4, 6, 16, 17, 21, 22, 25):
        table.removeNames(nameID=name_id)
    for name_id, text in names.items():
        table.setName(text, name_id, 3, 1, 0x409)
        table.setName(text, name_id, 1, 0, 0)
    bold = style == "Bold"
    font["OS/2"].fsSelection = font["OS/2"].fsSelection & ~0b1100001 | (0x20 if bold else 0x40)
    font["head"].macStyle = 1 if bold else 0


def main() -> None:
    cfg = json.loads((ROOT / "design" / "tokens.json").read_text())["font"]
    for role, files in cfg["files"]["desktop"].items():
        for weight, file in files.items():
            font = TTFont(SRC / cfg["files"]["extension"][role]["file"])
            font = instantiateVariableFont(font, {"wght": int(weight)})
            if role == "display" or int(weight) >= 600:
                tabular_digits(font)
            if role == "display":
                track(font, cfg["tracking"]["display"])
            elif int(weight) == cfg["weight"]["label"]:
                track(font, cfg["tracking"]["label"])
            font["OS/2"].usWeightClass = int(weight)
            if "STAT" in font:
                del font["STAT"]
            rename(font, cfg[role], Path(file).stem.split("-")[1])
            font.save(OUT / file)
            print("wrote", file)


if __name__ == "__main__":
    main()
