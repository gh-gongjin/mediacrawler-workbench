# 安装 Electron 宿主依赖（国内镜像加速）
$ErrorActionPreference = "Stop"
$DesktopDir = Split-Path -Parent $PSScriptRoot
Set-Location $DesktopDir

$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
$env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"

npm install --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw "npm install 失败" }

# npm 11 不再支持 .npmrc 自定义键，Electron 二进制可能没下载，这里补一次
if (-not (Test-Path "node_modules\electron\dist\electron.exe")) {
    Write-Host "Electron 二进制缺失，手动下载…" -ForegroundColor Yellow
    node node_modules/electron/install.js
    if ($LASTEXITCODE -ne 0) { throw "Electron 二进制下载失败" }
}
Write-Host "Electron 依赖就绪" -ForegroundColor Green
