"""
fonts.py: load the bundled DM Sans font so Tk can use it.

Call `load()` once, BEFORE the Tk root window is created. It returns the
font family to use: "DM Sans" if it could be registered, otherwise the
system UI font (so the app always looks reasonable).

- macOS: registers the .ttf files for this process with CoreText (via
  ctypes, no extra dependencies).
- Windows/Linux: uses CustomTkinter's FontManager.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import logging
import sys

import platform_ops
import theme

log = logging.getLogger(__name__)

FALLBACK = {"darwin": "Helvetica Neue", "win32": "Segoe UI"}.get(sys.platform, "DejaVu Sans")
FAMILY = FALLBACK


def _register_mac(path: str) -> bool:
    cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
    ct = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreText"))
    cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
    ct.CTFontManagerRegisterFontsForURL.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    raw = path.encode("utf-8")
    url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
    if not url:
        return False
    try:
        # 1 = kCTFontManagerScopeProcess: only this app sees the font.
        # Returns False if it's already registered, which is fine too.
        ct.CTFontManagerRegisterFontsForURL(url, 1, None)
        return True
    finally:
        cf.CFRelease(url)


def load() -> str:
    """Register the bundled fonts. Returns the family name to use."""
    global FAMILY
    ok = True
    for name in theme.FONT_FILES:
        path = str(platform_ops.resource_path(f"assets/fonts/{name}"))
        try:
            if sys.platform == "darwin":
                ok = _register_mac(path) and ok
            else:
                import customtkinter as ctk
                ok = bool(ctk.FontManager.load_font(path)) and ok
        except Exception:  # noqa: BLE001 (cosmetic: fall back to the system font)
            log.warning("Could not load font %s", path, exc_info=True)
            ok = False
    FAMILY = theme.FONT_FAMILY if ok else FALLBACK
    return FAMILY


def verify(root) -> str:
    """After Tk exists: check the family is really available; fall back if not."""
    global FAMILY
    try:
        import tkinter.font as tkfont
        if FAMILY == theme.FONT_FAMILY and theme.FONT_FAMILY not in tkfont.families(root):
            log.warning("%s not visible to Tk; using %s", theme.FONT_FAMILY, FALLBACK)
            FAMILY = FALLBACK
    except Exception:  # noqa: BLE001
        pass
    return FAMILY
