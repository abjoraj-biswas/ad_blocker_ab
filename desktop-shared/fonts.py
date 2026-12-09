"""
fonts.py: load the bundled fonts so Tk can use them.

There are two roles (names and files come from design/tokens.json):
  display  the "Snip" wordmark, page and status titles, big numbers
  body     everything else

Call `load()` once, BEFORE the Tk root window is created, and `verify()` right
after. `face(role, weight)` then gives the Tk family and style. A role whose
files can't be used falls back to a system font, so the app always looks
reasonable.

The actual registration is platform-specific and only visible to this
process: CoreText on macOS, AddFontResourceExW(FR_PRIVATE) on Windows
(see Platform.register_font).
"""
from __future__ import annotations

import logging
from pathlib import Path

import platform_base
import render
import theme

log = logging.getLogger(__name__)

FAMILIES = {"display": theme.FONT_DISPLAY, "body": theme.FONT_BODY}
LOADED = {"display": False, "body": False}
SHAPES = False  # the shape font is in use (macOS, see widgets.py)


def _bundled(role: str, weight: int) -> tuple[str, str]:
    """Tk only knows normal and bold, so the weights in between are families
    of their own, e.g. "<Family> SemiBold" (see design/build-fonts.py)."""
    files = theme.FONT_FILES[role]
    weight = min(files, key=lambda w: abs(w - weight))
    if weight == 700:
        return FAMILIES[role], "bold"
    if weight == 400:
        return FAMILIES[role], "normal"
    return f"{FAMILIES[role]} {Path(files[weight]).stem.split('-')[1]}", "normal"


def face(role: str, weight: int) -> tuple[str, str]:
    """(family, "normal" or "bold") for a role and a weight from 400 to 700."""
    if LOADED[role]:
        return _bundled(role, weight)
    p = platform_base.current()
    family = p.fallback_display_font if role == "display" else p.fallback_font
    heavy = family.endswith("Semibold")  # already heavy enough
    return family, "bold" if weight >= 600 and not heavy else "normal"


def _register(file: str) -> bool:
    p = platform_base.current()
    path = str(p.resource_path(f"assets/fonts/{file}"))
    try:
        return bool(p.register_font(path))
    except Exception:  # noqa: BLE001 (cosmetic: something else is used instead)
        log.warning("Could not load font %s", path, exc_info=True)
        return False


def load() -> None:
    """Register the bundled fonts."""
    global SHAPES
    for role, files in theme.FONT_FILES.items():
        LOADED[role] = all([_register(f) for f in files.values()])
    SHAPES = platform_base.current().smooth_canvas and _register(render.SHAPES_FILE)


def verify(root) -> None:
    """After Tk exists: check it really finds the fonts; fall back if not."""
    global SHAPES
    try:
        import tkinter.font as tkfont
        if SHAPES:
            # Every shape is exactly as wide as the font size. Anything else
            # means Tk picked another font: use pictures instead.
            f = tkfont.Font(root, family=render.SHAPES_FAMILY, size=-100)
            SHAPES = all(f.measure(ch) == 100 for ch in render.GLYPHS.values())
            if not SHAPES:
                log.warning("The shape font is not usable; showing pictures instead")
        available = set(tkfont.families(root))
        for role, files in theme.FONT_FILES.items():
            missing = {_bundled(role, w)[0] for w in files} - available
            if LOADED[role] and missing:
                LOADED[role] = False
                log.warning("%s not visible to Tk; using %s", sorted(missing), face(role, 400)[0])
    except Exception:  # noqa: BLE001
        log.debug("Could not check the fonts", exc_info=True)
