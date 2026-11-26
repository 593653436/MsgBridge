# MsgBridge 构建脚本
# 用法：powershell -ExecutionPolicy Bypass -File build.ps1
#       powershell -ExecutionPolicy Bypass -File build.ps1 -FoxmailIcon
param([switch]$FoxmailIcon)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

# 默认用项目自绘图标 app.ico。
# 加 -FoxmailIcon 改用根目录的 foxmail.ico（属于腾讯，仅供自己/内部部署，
# 不要当成 MIT 授权的一部分对外分发）。
if ($FoxmailIcon) {
    $custom = Join-Path $here 'foxmail.ico'
    if (-not (Test-Path $custom)) { throw '缺少 foxmail.ico，无法启用 -FoxmailIcon' }
    $env:MSGBRIDGE_ICON = $custom
    Write-Host ('使用图标：' + $custom)
} else {
    Remove-Item Env:\MSGBRIDGE_ICON -ErrorAction SilentlyContinue
    Write-Host ('使用图标：' + (Join-Path $here 'app.ico'))
}

Write-Host '[1/3] 打包主程序（onedir，安装包内嵌它）…'
Remove-Item -Recurse -Force build, dist, payload.zip -ErrorAction SilentlyContinue
pyinstaller MsgBridge.spec --noconfirm --clean --distpath dist --workpath build

Write-Host '[2/3] 生成 payload.zip 与「更新包」…'
python package.py

Write-Host '[3/3] 打包安装程序（onefile）…'
Remove-Item -Recurse -Force build2, dist2 -ErrorAction SilentlyContinue
pyinstaller MsgBridgeSetup.spec --noconfirm --clean --distpath dist2 --workpath build2

Write-Host "完成：$here\dist2\MsgBridgeSetup.exe"
Write-Host "       $here\MsgBridge-<版本>-更新包.zip"

if ($FoxmailIcon) { Write-Host '（本次使用 Foxmail 图标，请勿公开分发该产物）' }
