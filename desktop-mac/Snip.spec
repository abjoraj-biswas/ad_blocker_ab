# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Snip.app (macOS).
#
#   python -m PyInstaller --noconfirm --clean Snip.spec
#
# Bundles this folder's code + everything in ../desktop-shared (code and
# assets), so the .app is fully self-contained.
import os

HERE = os.path.abspath(SPECPATH)
SHARED = os.path.join(HERE, '..', 'desktop-shared')

a = Analysis(
    ['main.py'],
    pathex=[HERE, SHARED],
    binaries=[],
    datas=[
        (os.path.join(SHARED, 'assets'), 'assets'),   # fonts, mark.png, icon.png
        (os.path.join(HERE, 'assets'), 'assets'),     # menubar.png
    ],
    # Imported at runtime only: the pystray backend and the menu bar module.
    hiddenimports=['pystray._darwin', 'menubar', 'status_icon', 'stats', 'stats_ui', 'widgets', 'render', 'scrolling', 'quick_panel', 'legacy', 'migration',
                   'dns_filter', 'dns_service', 'native_host', 'sqlite3'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['platform_windows', 'tray'],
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
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[os.path.join(HERE, 'icon.icns')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Snip',
)
app = BUNDLE(
    coll,
    name='Snip.app',
    icon=os.path.join(HERE, 'icon.icns'),
    bundle_identifier='com.snip.desktop',
    info_plist={
        'CFBundleName': 'Snip',
        'CFBundleDisplayName': 'Snip',
        'CFBundleShortVersionString': '1.4.0',
        'CFBundleVersion': '1.4.0',
        'NSHumanReadableCopyright': 'Snip: cut out ads and trackers.',
        'NSHighResolutionCapable': True,
    },
)
