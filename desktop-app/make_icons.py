"""
make_icons.py: build the desktop app's icons from the logo in ../logo.

  python make_icons.py

Reads (the master artwork, see ../logo/brand-sheet.png):
  ../logo/png/app-icon/icon_<size>.png   app icon, 16-1024 px
  ../logo/png/logo-mark-512.png          the mark on its own (transparent)

Writes:
  icon.icns            macOS app icon (iconutil on macOS, Pillow elsewhere)
  icon.ico             Windows icon (for a future Windows build)
  assets/icon.png      512 px app icon, used for the window icon
  assets/mark.png      512 px mark, shown in the sidebar and dashboard
  assets/menubar.png   64 px mark with padding, for the menu bar / tray
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
LOGO = HERE.parent / "logo" / "png"
ICON_SIZES = (16, 32, 64, 128, 256, 512, 1024)


def app_icon(size: int) -> Image.Image:
    """The pre-rendered app icon at `size` (exact file if present, else resized)."""
    exact = LOGO / "app-icon" / f"icon_{size}.png"
    if exact.exists():
        return Image.open(exact).convert("RGBA")
    return Image.open(LOGO / "app-icon" / "icon_1024.png").convert("RGBA").resize(
        (size, size), Image.LANCZOS)


def make_icns() -> None:
    out = HERE / "icon.icns"
    if shutil.which("iconutil"):
        with tempfile.TemporaryDirectory() as tmp:
            iconset = Path(tmp) / "icon.iconset"
            iconset.mkdir()
            for base in (16, 32, 128, 256, 512):
                app_icon(base).save(iconset / f"icon_{base}x{base}.png")
                app_icon(base * 2).save(iconset / f"icon_{base}x{base}@2x.png")
            subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
    else:
        app_icon(1024).save(out, format="ICNS")
    print("Wrote icon.icns")


def make_ico() -> None:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    app_icon(256).save(HERE / "icon.ico", sizes=[(s, s) for s in sizes])
    print("Wrote icon.ico")


def make_assets() -> None:
    assets = HERE / "assets"
    assets.mkdir(exist_ok=True)
    app_icon(512).save(assets / "icon.png")
    mark = Image.open(LOGO / "logo-mark-512.png").convert("RGBA")
    mark.save(assets / "mark.png")
    # Menu bar: the mark with a little transparent padding so it doesn't
    # touch the edges of the status bar.
    menubar = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    menubar.paste(mark.resize((52, 52), Image.LANCZOS), (6, 6))
    menubar.save(assets / "menubar.png")
    print("Wrote assets/icon.png, assets/mark.png and assets/menubar.png")


if __name__ == "__main__":
    if not (LOGO / "app-icon" / "icon_1024.png").exists():
        sys.exit(f"Logo artwork not found in {LOGO}. Keep the 'logo' folder next to 'desktop-app'.")
    make_assets()
    make_ico()
    make_icns()
