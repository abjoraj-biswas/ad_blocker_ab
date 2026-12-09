"""
make_icons.py: build the macOS app's icons from the logo in ../logo.

  python make_icons.py

Writes:
  icon.icns                         macOS app icon (iconutil on macOS, Pillow elsewhere)
  assets/menubar.png                64 px mark with padding, for the menu bar
  ../desktop-shared/assets/icon.png 512 px app icon (window icon)
  ../desktop-shared/assets/mark.png the mark, shown in the sidebar and dashboard
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "desktop-shared"))

import iconkit  # noqa: E402


def make_icns() -> None:
    out = HERE / "icon.icns"
    if shutil.which("iconutil"):
        with tempfile.TemporaryDirectory() as tmp:
            iconset = Path(tmp) / "icon.iconset"
            iconset.mkdir()
            for base in (16, 32, 128, 256, 512):
                iconkit.app_icon(base).save(iconset / f"icon_{base}x{base}.png")
                iconkit.app_icon(base * 2).save(iconset / f"icon_{base}x{base}@2x.png")
            subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
    else:
        iconkit.app_icon(1024).save(out, format="ICNS")
    print("Wrote icon.icns")


def make_menubar() -> None:
    (HERE / "assets").mkdir(exist_ok=True)
    iconkit.padded_mark(64, 6).save(HERE / "assets" / "menubar.png")
    print("Wrote assets/menubar.png")


if __name__ == "__main__":
    iconkit.check_logo()
    iconkit.make_shared_assets()
    make_menubar()
    make_icns()
