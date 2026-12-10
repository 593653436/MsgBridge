# MsgBridge v1.2.0 构建脚本
# 用法：powershell -ExecutionPolicy Bypass -File build.ps1
#       powershell -ExecutionPolicy Bypass -File build.ps1 -FoxmailIcon
param([switch]$FoxmailIcon)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

if ($FoxmailIcon) {
    $custom = Join-Path $here 'foxmail.ico'
    if (-not (Test-Path $custom)) { throw '缺少 foxmail.ico，无法启用 -FoxmailIcon' }
    $env:MSGBRIDGE_ICON = $custom
    $icoPath = $custom
    Write-Host ('使用图标：' + $custom)
} else {
    Remove-Item Env:\MSGBRIDGE_ICON -ErrorAction SilentlyContinue
    $icoPath = Join-Path $here 'app.ico'
    Write-Host ('使用图标：' + $icoPath)
}

Write-Host '[1/4] 编译 31KB 纯 Win32 原生转发器 (MsgBridgeOpen.exe)…'
& (Join-Path $here 'native\build_open.bat') (Join-Path $here 'native\MsgBridgeOpen.exe') $icoPath
if ($LASTEXITCODE -ne 0) { throw 'MsgBridgeOpen.exe 编译失败' }

Write-Host '[2/4] 打包主程序（onedir，剔除 extract_msg / lxml / tzdata）…'
pyinstaller MsgBridge.spec --noconfirm --clean --distpath dist --workpath build
Copy-Item (Join-Path $here 'native\MsgBridgeOpen.exe') (Join-Path $here 'dist\MsgBridge\MsgBridgeOpen.exe') -Force

Write-Host '[3/4] 生成 payload.zip 与更新包…'
python package.py

Write-Host '[4/4] 打包安装程序（onefile）…'
pyinstaller MsgBridgeSetup.spec --noconfirm --clean --distpath dist2 --workpath build2
Copy-Item (Join-Path $here 'dist2\MsgBridgeSetup.exe') (Join-Path $here 'MsgBridgeSetup-1.2.0.exe') -Force

Write-Host "完成：$here\MsgBridgeSetup-1.2.0.exe"
Write-Host "       $here\MsgBridge-1.2.0-update.zip"

if ($FoxmailIcon) { Write-Host '（本次使用 Foxmail 图标，请勿公开分发该产物）' }
