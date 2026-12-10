# -*- coding: utf-8 -*-
"""
package.py — 生成两个交付物：

1. payload.zip                 安装器内置的载荷（dist/MsgBridge + 原生转发器 + 图标）
2. MsgBridge-<版本>-update.zip 给已经装过老版本的机器做原地升级
                               （旧 app/ 目录改名保留，不删任何数据，并切换关联到极速原生转发器）

用法：python package.py
"""
import os
import sys
import zipfile

CHR_NL = chr(10)
CHR_CRNL = chr(13) + chr(10)

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, 'dist', 'MsgBridge')
VERSION = '1.2.0'
ICO = os.environ.get('MSGBRIDGE_ICON') or os.path.join(HERE, 'app.ico')
PAYLOAD = os.path.join(HERE, 'payload.zip')
UPDATE = os.path.join(HERE, 'MsgBridge-%s-update.zip' % VERSION)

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

echo [1/5] 停止正在运行的 MsgBridge...
taskkill /F /IM MsgBridge.exe >nul 2>&1
taskkill /F /IM MsgBridgeOpen.exe >nul 2>&1
ping -n 2 127.0.0.1 >nul

echo [2/5] 备份旧版本...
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

echo [3/5] 释放新版本文件...
xcopy "%NEWAPP%" "%BASE%\app\" /E /I /H /Y >nul
if errorlevel 1 (
  echo.
  echo 复制失败。请检查磁盘空间或杀毒软件是否拦截。
  pause
  exit /b 1
)

echo [4/5] 切换 .msg 关联到极速原生转发器...
if exist "%BASE%\app\MsgBridgeOpen.exe" (
  reg add "HKCU\Software\Classes\MsgBridge.msg\shell\open\command" /ve /d "\"%BASE%\app\MsgBridgeOpen.exe\" \"%%1\"" /f >nul
  reg add "HKCU\Software\Classes\MsgBridge.msg\DefaultIcon" /ve /d "%BASE%\app\MsgBridgeOpen.exe" /f >nul
)

echo [5/5] 启动托盘与热常驻守护...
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
        if os.path.isfile(ICO):
            z.write(ICO, 'app.ico')
            z.write(ICO, 'foxmail.ico')
    os.replace(tmp, PAYLOAD)
    raw = sum(os.path.getsize(f) for f, _ in files)
    print('payload.zip: %d files, raw %.2f MB -> %.2f MB'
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
                '脚本会把旧的 app 目录改名成 app.bak-<时间> 保留，不删除任何数据；\n'
                '并自动把 .msg 文件关联切到 31KB 原生转发器 MsgBridgeOpen.exe。\n\n'
                '本次更新：\n'
                '1. 桌面双击改为 31KB 原生 Win32 转发器 + 常驻进程 WM_COPYDATA 热转发与模块预热，\n'
                '   消除每次双击冷启 Python 与导入解析库的延迟。\n'
                '2. Foxmail 附件监听改用 ReadDirectoryChangesW 事件驱动 + 句柄保活 + 异步非阻塞，\n'
                '   响应延迟大幅下降且连点不卡顿。\n'
                '3. 主解析路径改用纯 olefile + 直出 MIME 拼接，跳过冗余 RTF 解压与整封 EML 重解析，\n'
                '   转换提速约 2 倍，打包文件数与安装体积大幅缩减。\n'
                '4. 修复 Foxmail 占用旧缓存 .eml 时重转触发 WinError 5 的问题。\n') % (VERSION, VERSION)
        z.writestr('更新说明.txt', note.encode('utf-8-sig'))
    os.replace(tmp, UPDATE)
    print('%s: %.2f MB' % (os.path.basename(UPDATE), os.path.getsize(UPDATE) / 1048576))


if __name__ == '__main__':
    if not os.path.isdir(APP):
        sys.exit('找不到 %s，先跑 PyInstaller' % APP)
    build_payload()
    build_update()
