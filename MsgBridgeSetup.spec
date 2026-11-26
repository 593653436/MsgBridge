# -*- mode: python ; coding: utf-8 -*-
import os


_icon = os.environ.get('MSGBRIDGE_ICON') or os.path.join(SPECPATH, 'app.ico')

a = Analysis(
    ['setup_ui.py'],
    pathex=[],
    binaries=[],
    datas=[(os.path.join(SPECPATH, 'payload.zip'), '.'), (os.path.join(SPECPATH, 'app.ico'), '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='MsgBridgeSetup',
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
    icon=[_icon],
)
