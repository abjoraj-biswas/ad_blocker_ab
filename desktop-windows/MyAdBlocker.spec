# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for MyAdBlocker (Windows).
#
#   python -m PyInstaller --noconfirm --clean MyAdBlocker.spec
#
# Output: dist\MyAdBlocker\MyAdBlocker.exe (a folder, not one file: it starts
# faster and antivirus programs flag it less often).
# Bundles this folder's code + everything in ..\desktop-shared (code and
# assets), so the app is fully self-contained.
import os

HERE = os.path.abspath(SPECPATH)
SHARED = os.path.join(HERE, '..', 'desktop-shared')

a = Analysis(
    ['main.py'],
    pathex=[HERE, SHARED],
    binaries=[],
    datas=[
        (os.path.join(SHARED, 'assets'), 'assets'),   # fonts, mark.png, icon.png
        (os.path.join(HERE, 'assets'), 'assets'),     # tray.png
        (os.path.join(HERE, 'icon.ico'), '.'),        # window/taskbar icon
    ],
    hiddenimports=['pystray._win32', 'tray', 'status_icon'],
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
    name='MyAdBlocker',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,        # --windowed
    uac_admin=True,       # --uac-admin: Windows asks for admin rights at launch
    disable_windowed_traceback=False,
    icon=[os.path.join(HERE, 'icon.ico')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='MyAdBlocker',
)
