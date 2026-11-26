# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = []
tmp_ret = collect_all('extract_msg')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('RTFDE')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('compressed_rtf')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# 依赖树里被 PyInstaller 顺带收进来的重量级包：运行期一个都不 import
# （extract_msg 只需要 olefile / RTFDE / lark / bs4 / chardet / lxml / regex）。
# 砍掉能把安装体积从 ~88 MB 降到 ~45 MB，双击时杀软扫描的文件也少一半。
EXCLUDES = [
    'numpy', 'pandas', 'matplotlib', 'scipy', 'sympy',
    'PIL', 'IPython', 'jupyter', 'notebook', 'nbformat',
    'tkinter', 'test', 'unittest', 'pydoc_data',
    'psutil', 'yaml', 'setuptools', 'pkg_resources', 'pip', 'wheel',
    'win32', 'win32api', 'win32con', 'pywintypes', 'pythoncom',
]

_icon = os.environ.get('MSGBRIDGE_ICON') or os.path.join(SPECPATH, 'app.ico')

a = Analysis(
    ['app_entry.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MsgBridge',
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
    icon=[_icon],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='MsgBridge',
)