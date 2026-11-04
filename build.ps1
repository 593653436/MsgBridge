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
$icon = Join-Path $here 'app.ico'
if ($FoxmailIcon) {
    $custom = Join-Path $here 'foxmail.ico'
    if (-not (Test-Path $custom)) { throw '缺少 foxmail.ico，无法启用 -FoxmailIcon' }
    $icon = $custom
}
Write-Host ('使用图标：' + $icon)

Write-Host '[1/3] 打包主程序…'
Remove-Item -Recurse -Force build, dist, payload.zip -ErrorAction SilentlyContinue
pyinstaller app_entry.py --name MsgBridge --windowed --onedir --icon "$icon" `
  --noconfirm --clean --distpath dist --workpath build `
  --collect-all extract_msg --collect-all RTFDE --collect-all compressed_rtf

Copy-Item $icon (Join-Path $here (Join-Path 'dist\MsgBridge' 'foxmail.ico')) -Force

Write-Host '[2/3] 压缩 payload…'
python -c "import zipfile,os;r=r'dist\MsgBridge';z=zipfile.ZipFile('payload.zip','w',zipfile.ZIP_DEFLATED,compresslevel=9);[z.write(os.path.join(d,f),os.path.relpath(os.path.join(d,f),r)) for d,_,fs in os.walk(r) for f in fs];z.close();print('payload.zip %.1f MB'%(os.path.getsize('payload.zip')/1048576))"

Write-Host '[3/3] 打包安装程序…'
Remove-Item -Recurse -Force build2, dist2 -ErrorAction SilentlyContinue
pyinstaller setup_ui.py --name MsgBridgeSetup --windowed --onefile --icon "$icon" `
  --add-data "payload.zip;." --add-data "app.ico;." `
  --noconfirm --clean --distpath dist2 --workpath build2

Write-Host "完成：$here\dist2\MsgBridgeSetup.exe"

if ($FoxmailIcon) { Write-Host '（本次使用 Foxmail 图标，请勿公开分发该产物）' }
