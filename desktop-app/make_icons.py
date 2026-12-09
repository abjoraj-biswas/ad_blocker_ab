"""
make_icons.py: generate the app icons from icon_art.py.

  python make_icons.py

Creates:
  icon.icns           macOS app icon (via the built-in `iconutil`)
  icon.ico            Windows icon (for a future Windows build)
  assets/icon.png     512px, used for the window icon
  assets/menubar.png  small icon for the macOS menu bar / Windows tray
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from icon_art import render_icon

HERE = Path(__file__).resolve().parent


def make_icns() -> None:
    if not shutil.which("iconutil"):
        print("iconutil not found (not macOS?), skipping icon.icns")
        return
    iconset = HERE / "icon.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir()
    for base in (16, 32, 128, 256, 512):
        render_icon(base).save(iconset / f"icon_{base}x{base}.png")
        render_icon(base * 2).save(iconset / f"icon_{base}x{base}@2x.png")
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(HERE / "icon.icns")], check=True)
    shutil.rmtree(iconset)
    print("Wrote icon.icns")


def make_ico() -> None:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    big = render_icon(256)
    # Pillow builds each size from `big`; pass sharper hand-rendered small sizes too.
    big.save(HERE / "icon.ico", sizes=[(s, s) for s in sizes],
             append_images=[render_icon(s) for s in sizes[:-1]])
    print("Wrote icon.ico")


def make_assets() -> None:
    assets = HERE / "assets"
    assets.mkdir(exist_ok=True)
    render_icon(512).save(assets / "icon.png")
    # Menu bar version: a little transparent padding so it doesn't touch the
    # edges of the status bar.
    from PIL import Image
    menubar = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    menubar.paste(render_icon(52), (6, 6))
    menubar.save(assets / "menubar.png")
    print("Wrote assets/icon.png and assets/menubar.png")


if __name__ == "__main__":
    make_assets()
    make_ico()
    if sys.platform == "darwin":
        make_icns()
