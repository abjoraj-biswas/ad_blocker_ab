# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Snip (Windows).
#
#   python -m PyInstaller --noconfirm --clean Snip.spec
#
# Output: dist\Snip\ with two programs sharing one set of files:
#   Snip.exe             the app (asks for administrator rights at launch)
#   SnipHost.exe         the Chrome statistics bridge. Chrome starts it as the
#                        signed-in user, so it must not ask for admin rights.
# (A folder, not one file: it starts faster and antivirus programs flag it less.)
# Bundles this folder's code + everything in ..\desktop-shared (code and
# assets), so the app is fully self-contained.
import os
import sys
from pathlib import Path

HERE = os.path.abspath(SPECPATH)
SHARED = os.path.join(HERE, '..', 'desktop-shared')
EXTENSION = os.path.join(HERE, '..', 'chrome-extension')

# The Chrome extension, for "Install" in Settings → Updates.
sys.path.insert(0, SHARED)
from extension_files import shipped_files
extension = [(os.path.join(EXTENSION, f), os.path.join('chrome-extension', os.path.dirname(f)))
             for f in shipped_files(Path(EXTENSION))]

a = Analysis(
    ['main.py'],
    pathex=[HERE, SHARED],
    binaries=[],
    datas=[
        (os.path.join(SHARED, 'assets'), 'assets'),   # fonts, mark.png, icon.png
        (os.path.join(HERE, 'assets'), 'assets'),     # tray.png
        (os.path.join(HERE, 'icon.ico'), '.'),        # window/taskbar icon
    ] + extension,
    hiddenimports=['pystray._win32', 'tray', 'status_icon', 'stats', 'stats_ui', 'widgets', 'render', 'scrolling', 'quick_panel',
                   'dns_filter', 'dns_service', 'native_host', 'sqlite3', 'updater', 'update_ui', 'extension_files', 'certifi',
                   'legacy', 'migration'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['platform_mac', 'menubar'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Snip',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,        # --windowed
    uac_admin=True,       # --uac-admin: Windows asks for admin rights at launch
    disable_windowed_traceback=False,
    icon=[os.path.join(HERE, 'icon.ico')],
)
host = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SnipHost',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,         # Chrome talks to it over stdin/stdout
    uac_admin=False,
    icon=[os.path.join(HERE, 'icon.ico')],
)
coll = COLLECT(
    exe,
    host,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Snip',
)
