# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ['soda', 'sync_server', 'winmedia', 'psutil']
hiddenimports += collect_submodules('pycaw')
hiddenimports += collect_submodules('uiautomation')
hiddenimports += collect_submodules('comtypes')
hiddenimports += collect_submodules('pystray')


a = Analysis(
    ['app/client/tongpin.py'],
    pathex=['app/client'],
    binaries=[],
    datas=[('app/web', 'web'), ('app/icon.ico', '.')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'unittest', 'test'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='同频听',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app/icon.ico'],
)
