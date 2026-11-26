# -*- coding: utf-8 -*-
"""
package.py — 生成两个交付物：

1. payload.zip                 安装器内置的载荷（dist/MsgBridge + 图标）
2. MsgBridge-<版本>-更新包.zip  给已经装过老版本的机器做原地升级
                               （新 app/ 目录 + 更新脚本，旧目录改名保留，不删）

用法：python package.py
"""
import os
import shutil
import sys
import zipfile

CHR_NL = chr(10)
CHR_CRNL = chr(13) + chr(10)

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, 'dist', 'MsgBridge')
VERSION = '1.1.1'
ICO = os.environ.get('MSGBRIDGE_ICON') or os.path.join(HERE, 'app.ico')
PAYLOAD = os.path.join(HERE, 'payload.zip')
UPDATE = os.path.join(HERE, 'MsgBridge-%s-更新包.zip' % VERSION)

UPDATE_CMD = r'''@echo off
setlocal
chcp 936 >nul
set "BASE=%LOCALAPPDATA%\MsgBridge"
set "NEWAPP=%~dp0app"
set "TS="

echo ============================================
echo  MsgBridge 升级到 @VER@
echo ============================================
echo.

if not exist "%BASE%" (
  echo 没找到已安装的 MsgBridge，请改运行 MsgBridgeSetup.exe 全新安装。
  pause
  exit /b 1
)

echo [1/4] 停止正在运行的 MsgBridge...
taskkill /F /IM MsgBridge.exe >nul 2>&1
ping -n 2 127.0.0.1 >nul

echo [2/4] 备份旧版本...
set "TS=manual"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss" 2^>nul') do set "TS=%%i"
if exist "%BASE%\app" (
  move "%BASE%\app" "%BASE%\app.bak-%TS%" >nul
  if errorlevel 1 (
    echo.
    echo 备份失败：旧程序目录还被占用。请右键托盘图标退出后再运行本脚本。
    pause
    exit /b 1
  )
  echo     旧版本已保留：%BASE%\app.bak-%TS%
)

echo [3/4] 释放新版本文件...
xcopy "%NEWAPP%" "%BASE%\app\" /E /I /H /Y >nul
if errorlevel 1 (
  echo.
  echo 复制失败。请检查磁盘空间或杀毒软件是否拦截。
  pause
  exit /b 1
)

echo [4/4] 启动托盘...
start "" "%BASE%\app\MsgBridge.exe" --watch

echo.
echo 已升级到 @VER@。双击任意 .msg 文件即可验证。
echo 旧版本目录（app.bak-*）确认没问题后可自行删除。
echo.
pause
'''


def _walk_files(root):
    out = []
    for dirpath, _dirs, names in os.walk(root):
        for n in names:
            full = os.path.join(dirpath, n)
            rel = os.path.relpath(full, root).replace('\\', '/')
            out.append((full, rel))
    out.sort(key=lambda x: x[1])
    return out


def build_payload():
    files = _walk_files(APP)
    tmp = PAYLOAD + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for full, rel in files:
            z.write(full, rel)
        # 托盘按 foxmail.ico 找图标；安装器也会复制，但载荷里带一份更稳
        if os.path.isfile(ICO):
            z.write(ICO, 'app.ico')
            z.write(ICO, 'foxmail.ico')
    os.replace(tmp, PAYLOAD)
    raw = sum(os.path.getsize(f) for f, _ in files)
    print('payload.zip: %d files, raw %.1f MB -> %.1f MB'
          % (len(files), raw / 1048576, os.path.getsize(PAYLOAD) / 1048576))


def build_update():
    tmp = UPDATE + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for full, rel in _walk_files(APP):
            z.write(full, 'app/' + rel)
        if os.path.isfile(ICO):
            z.write(ICO, 'app/app.ico')
            z.write(ICO, 'app/foxmail.ico')
        z.writestr('更新到%(v)s.cmd' % {'v': VERSION},
                   UPDATE_CMD.replace('@VER@', VERSION).replace(CHR_NL, CHR_CRNL).encode('gbk'))
        note = ('MsgBridge %s 更新包\n\n'
                '用法：解压到任意位置，双击「更新到%s.cmd」。\n'
                '脚本会把旧的 app 目录改名成 app.bak-<时间> 保留，不删除任何数据；'
                '缓存、日志、注册表关联都不动。\n\n'
                '本次更新：\n'
                '1. 修复部分 .msg 报 “gbk codec can\'t decode byte 0xa1” 打不开的问题。\n'
                '2. 转换速度提升：RTF 正文改为自研快速解析，500KB 正文从约 3 秒降到 0.1 秒级。\n'
                '3. 安装体积从约 88MB 降到约 35MB。\n') % (VERSION, VERSION)
        z.writestr('更新说明.txt', note.encode('utf-8-sig'))
    os.replace(tmp, UPDATE)
    print('%s: %.1f MB' % (os.path.basename(UPDATE), os.path.getsize(UPDATE) / 1048576))


if __name__ == '__main__':
    if not os.path.isdir(APP):
        sys.exit('找不到 %s，先跑 PyInstaller' % APP)
    build_payload()
    build_update()