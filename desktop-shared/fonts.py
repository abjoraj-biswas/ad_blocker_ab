"""
fonts.py: load the bundled DM Sans font so Tk can use it.

Call `load()` once, BEFORE the Tk root window is created. It returns the
font family to use: "DM Sans" if it could be registered, otherwise the
platform's UI font (so the app always looks reasonable).

The actual registration is platform-specific and only visible to this
process: CoreText on macOS, AddFontResourceExW(FR_PRIVATE) on Windows
(see Platform.register_font).
"""
from __future__ import annotations

import logging

import platform_base
import theme

log = logging.getLogger(__name__)

FAMILY = "Helvetica"


def load() -> str:
    """Register the bundled fonts. Returns the family name to use."""
    global FAMILY
    p = platform_base.current()
    ok = True
    for name in theme.FONT_FILES:
        path = str(p.resource_path(f"assets/fonts/{name}"))
        try:
            ok = p.register_font(path) and ok
        except Exception:  # noqa: BLE001 (cosmetic: fall back to the system font)
            log.warning("Could not load font %s", path, exc_info=True)
            ok = False
    FAMILY = theme.FONT_FAMILY if ok else p.fallback_font
    return FAMILY


def verify(root) -> str:
    """After Tk exists: check the family is really available; fall back if not."""
    global FAMILY
    try:
        import tkinter.font as tkfont
        if FAMILY == theme.FONT_FAMILY and theme.FONT_FAMILY not in tkfont.families(root):
            fallback = platform_base.current().fallback_font
            log.warning("%s not visible to Tk; using %s", theme.FONT_FAMILY, fallback)
            FAMILY = fallback
    except Exception:  # noqa: BLE001
        pass
    return FAMILY
