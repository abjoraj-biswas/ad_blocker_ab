"""
iconkit.py: build-time helpers for app icons, shared by
desktop-mac/make_icons.py and desktop-windows/make_icons.py.

Master artwork: ../logo/png (see ../logo/brand-sheet.png)
  logo/png/app-icon/icon_<size>.png   app icon, 16-1024 px
  logo/png/logo-mark-512.png          the mark on its own (transparent)
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

SHARED_DIR = Path(__file__).resolve().parent
LOGO = SHARED_DIR.parent / "logo" / "png"


def check_logo() -> None:
    if not (LOGO / "app-icon" / "icon_1024.png").exists():
        raise SystemExit(f"Logo artwork not found in {LOGO}. Keep the 'logo' folder in adblocker/.")


def app_icon(size: int) -> Image.Image:
    """The pre-rendered app icon at `size` (exact file if present, else resized)."""
    exact = LOGO / "app-icon" / f"icon_{size}.png"
    if exact.exists():
        return Image.open(exact).convert("RGBA")
    return Image.open(LOGO / "app-icon" / "icon_1024.png").convert("RGBA").resize(
        (size, size), Image.LANCZOS)


def mark() -> Image.Image:
    return Image.open(LOGO / "logo-mark-512.png").convert("RGBA")


def padded_mark(size: int = 64, pad: int = 6) -> Image.Image:
    """The mark with transparent padding, for the menu bar / tray."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    inner = size - 2 * pad
    img.paste(mark().resize((inner, inner), Image.LANCZOS), (pad, pad))
    return img


def make_shared_assets() -> None:
    """desktop-shared/assets/icon.png (window icon) and mark.png (sidebar)."""
    assets = SHARED_DIR / "assets"
    assets.mkdir(exist_ok=True)
    app_icon(512).save(assets / "icon.png")
    mark().save(assets / "mark.png")
    print("Wrote desktop-shared/assets/icon.png and mark.png")
