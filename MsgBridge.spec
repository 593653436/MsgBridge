# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = ['olefile', 'fastmsg', 'fastrtf', 'rtf_lz', 'msg2eml2', 'msgbridge', 'tray', 'watchdog']

# 仅保留极端边角 RTF 兜底用的轻量包（主路径纯 olefile + fastrtf + rtf_lz，零重依赖）
tmp_ret = collect_all('RTFDE')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('compressed_rtf')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# v1.2.0 深度瘦身：不再需要 extract_msg / lxml (6.6MB) / tzdata (604个文件!) / rich / pygments / bs4 / ssl 等
# 注意：保留 urllib（email.utils 依赖 urllib.parse）
EXCLUDES = [
    'extract_msg', 'lxml', 'bs4', 'soupsieve', 'tzdata', 'tzlocal', 'ebcdic',
    'msoffcrypto', 'red_black_tree_mod', 'charset_normalizer', 'chardet', 'imapclient',
    'rich', 'pygments', 'markdown_it', 'colorama',
    'numpy', 'pandas', 'matplotlib', 'scipy', 'sympy',
    'PIL', 'IPython', 'jupyter', 'notebook', 'nbformat',
    'tkinter', 'test', 'unittest', 'pydoc_data', 'doctest',
    'psutil', 'yaml', 'setuptools', 'pkg_resources', 'pip', 'wheel',
    'win32', 'win32api', 'win32con', 'win32evtlog', 'pywintypes', 'pythoncom',
    'ssl', '_ssl', 'http', 'ftplib', 'xmlrpc', 'smtplib', 'poplib', 'imaplib',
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
