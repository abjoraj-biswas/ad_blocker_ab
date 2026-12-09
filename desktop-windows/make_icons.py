"""
make_icons.py: build the Windows app's icons from the logo in ..\\logo.

  python make_icons.py

Writes:
  icon.ico                          app/installer icon with every size 16-256 px,
                                    from logo/png/app-icon/
  assets/tray.png                   64 px mark with padding, for the system tray
  ../desktop-shared/assets/icon.png 512 px app icon (window icon)
  ../desktop-shared/assets/mark.png the mark, shown in the sidebar and dashboard
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "desktop-shared"))

import iconkit  # noqa: E402

ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]


def make_ico() -> None:
    # Use the pre-rendered artwork for each size (crisper than downscaling one image).
    images = [iconkit.app_icon(s) if (iconkit.LOGO / "app-icon" / f"icon_{s}.png").exists()
              else iconkit.app_icon(256).resize((s, s), resample=3) for s in ICO_SIZES]
    big = images[-1]
    big.save(HERE / "icon.ico", format="ICO", sizes=[(s, s) for s in ICO_SIZES],
             append_images=images[:-1])
    print(f"Wrote icon.ico ({', '.join(map(str, ICO_SIZES))} px)")


def make_tray() -> None:
    (HERE / "assets").mkdir(exist_ok=True)
    iconkit.padded_mark(64, 4).save(HERE / "assets" / "tray.png")
    print("Wrote assets/tray.png")


if __name__ == "__main__":
    iconkit.check_logo()
    iconkit.make_shared_assets()
    make_tray()
    make_ico()
