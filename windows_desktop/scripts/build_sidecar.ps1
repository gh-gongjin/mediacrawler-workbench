# ==============================================================================
# MediaCrawler Workbench - Windows sidecar 组装脚本
#
# 产物目录：windows_desktop/sidecar/
#   python/        便携 CPython（含全部依赖，随目录移动可用）
#   server/        服务端代码 + bin/ffmpeg.exe + bin/ffprobe.exe
#   webui_dist/    前端生产构建
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build_sidecar.ps1
#   ... -SkipWebui       复用已有 webui/dist
#   ... -SkipDeps        复用已有 sidecar/python，只重建 server/webui
#   ... -PythonSource D:\python311   指定基础 Python 目录
#   ... -PipIndexUrl https://pypi.org/simple
# ==============================================================================
param(
    [string]$PythonSource = "",
    [string]$PipIndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple",
    [string]$FfmpegVersion = "9.0.2",
    [switch]$SkipWebui,
    [switch]$SkipDeps,
    [switch]$SkipFfmpeg
)

$ErrorActionPreference = "Stop"
$DesktopDir = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $DesktopDir
$Out = Join-Path $DesktopDir "sidecar"
$Cache = Join-Path $DesktopDir ".cache"

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Invoke-Robocopy([string]$Source, [string]$Target, [string[]]$ExtraArgs) {
    $args = @($Source, $Target) + $ExtraArgs + @("/NFL", "/NDL", "/NJH", "/NJS", "/NP")
    robocopy @args | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy 失败：$Source -> $Target (code $LASTEXITCODE)" }
}

New-Item -ItemType Directory -Force -Path $Cache | Out-Null

# ------------------------------------------------------------------ 1. 前端
# webui/vite.config.ts 的 outDir 是 server/api/webui
if (-not $SkipWebui) {
    Write-Step "构建前端（server/api/webui）"
    Push-Location $RepoRoot
    try {
        npm --prefix webui run build
        if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
    }
    finally {
        Pop-Location
    }
}
$WebuiDist = Join-Path $RepoRoot "server\api\webui"
if (-not (Test-Path (Join-Path $WebuiDist "index.html"))) {
    throw "缺少前端产物：$WebuiDist\index.html，请先构建 webui"
}

# ------------------------------------------------------------------ 2. 服务端
# -SkipDeps 复用上次装好的 python\；其余目录照常重建
$ReusePython = $SkipDeps -and (Test-Path (Join-Path $Out "python\python.exe"))
if ($SkipDeps -and -not $ReusePython) {
    throw "指定了 -SkipDeps，但 $(Join-Path $Out 'python\python.exe') 不存在，无可复用的 Python 依赖"
}

Write-Step "准备 sidecar 目录并复制服务端代码"
if ($ReusePython) {
    Get-ChildItem $Out -Force | Where-Object { $_.Name -ne "python" } | Remove-Item -Recurse -Force
}
elseif (Test-Path $Out) {
    Remove-Item $Out -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $Out | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Out "server\bin") | Out-Null

Invoke-Robocopy (Join-Path $RepoRoot "server") (Join-Path $Out "server") @("/E", "/XD", "__pycache__", "models", "cosyvoice3-0.5b", "/XF", "*.pyc", "model.bin", "pytorch_model.bin", "*.safetensors", "ggml-*.bin", "*.onnx", "*.pt")
# 仓库内置的 ffmpeg/ffprobe 是 macOS 版（dylib），Windows 版下面单独放
Get-ChildItem (Join-Path $Out "server\bin") -File | Where-Object { $_.Extension -ne ".exe" } | Remove-Item -Force
Invoke-Robocopy $WebuiDist (Join-Path $Out "webui_dist") @("/E")

# 模型权重一律不进安装包：由用户首次在字幕窗口按需下载到数据目录。
# [MODEL_WEIGHT_GUARD_BEGIN]
Write-Step "剔除模型权重（安装包不带权重，由用户首次使用时下载）"
foreach ($modelDir in @((Join-Path $Out "server\models"), (Join-Path $Out "models"), (Join-Path $Out "server\cosyvoice3-0.5b"), (Join-Path $Out "cosyvoice3-0.5b"))) {
    if (Test-Path $modelDir) {
        Write-Host "    剔除目录：$modelDir" -ForegroundColor Yellow
        Remove-Item $modelDir -Recurse -Force
    }
}
$WeightRoots = @((Join-Path $Out "server"), (Join-Path $Out "webui_dist"))
$WeightFiles = @()
foreach ($weightRoot in $WeightRoots) {
    if (-not (Test-Path $weightRoot)) { continue }
    $WeightFiles += Get-ChildItem $weightRoot -Recurse -File -ErrorAction SilentlyContinue | Where-Object {
        $_.Length -gt 20MB -and (
            $_.Name -in @("model.bin", "pytorch_model.bin", "model.safetensors", "model.pt") -or
            $_.Name -like "*.safetensors" -or
            $_.Name -like "ggml-*.bin" -or
            $_.Name -like "*.onnx" -or
            $_.Name -like "*.pt"
        )
    }
}
foreach ($weightFile in $WeightFiles) {
    Write-Host "    剔除文件：$($weightFile.FullName)" -ForegroundColor Yellow
    Remove-Item $weightFile.FullName -Force
}
$RemainingWeights = @()
foreach ($weightRoot in $WeightRoots) {
    if (-not (Test-Path $weightRoot)) { continue }
    $RemainingWeights += Get-ChildItem $weightRoot -Recurse -File -ErrorAction SilentlyContinue | Where-Object {
        $_.Length -gt 20MB -and (
            $_.Name -in @("model.bin", "pytorch_model.bin", "model.safetensors", "model.pt") -or
            $_.Name -like "*.safetensors" -or
            $_.Name -like "ggml-*.bin" -or
            $_.Name -like "*.onnx" -or
            $_.Name -like "*.pt"
        )
    }
}
if ($RemainingWeights.Count -gt 0) {
    throw "安装包内仍残留模型权重：$($RemainingWeights[0].FullName)"
}
# [MODEL_WEIGHT_GUARD_END]

# ------------------------------------------------------------------ 3. Python
if ($ReusePython) {
    Write-Step "复用已有便携 Python（-SkipDeps）"
}
else {
    Write-Step "复制便携 Python"
    if (-not $PythonSource) {
        $PyvenvCfg = Join-Path $RepoRoot ".venv\pyvenv.cfg"
        if (-not (Test-Path $PyvenvCfg)) { throw "找不到 .venv\pyvenv.cfg，请用 -PythonSource 指定 Python 目录" }
        $homeLine = Select-String -Path $PyvenvCfg -Pattern '^home\s*=\s*(.+)$' | Select-Object -First 1
        if (-not $homeLine) { throw "pyvenv.cfg 缺少 home 配置" }
        $PythonSource = $homeLine.Matches[0].Groups[1].Value.Trim()
    }
    if (-not (Test-Path (Join-Path $PythonSource "python.exe"))) {
        throw "基础 Python 目录无效：$PythonSource"
    }
    Write-Host "    来源：$PythonSource"
    Invoke-Robocopy $PythonSource (Join-Path $Out "python") @("/E", "/XD", "__pycache__", "/XF", "*.pyc")
}

$PythonExe = Join-Path $Out "python\python.exe"

# uv 托管的解释器带 PEP 668 标记；这里是私有副本，去掉后才能 pip 安装
foreach ($marker in @("python\Lib\EXTERNALLY-MANAGED", "python\Lib\site-packages\EXTERNALLY-MANAGED")) {
    $path = Join-Path $Out $marker
    if (Test-Path $path) { Remove-Item $path -Force }
}

# ------------------------------------------------------------------ 4. 依赖
if (-not $SkipDeps) {
    Write-Step "导出并安装 Python 依赖"
    $ReqFile = Join-Path $Cache "requirements-sidecar.txt"
    Push-Location $RepoRoot
    try {
        # --no-dev：pytest / pytest-asyncio / pre-commit 只在开发机上用，不进安装包
        uv export --frozen --no-hashes --no-dev --format requirements-txt --output-file $ReqFile
        if ($LASTEXITCODE -ne 0) { throw "uv export 失败" }
    }
    finally {
        Pop-Location
    }
    # --no-compile：不生成 __pycache__，首轮就省约 140MB，运行时按需编译
    $pipArgs = @("-m", "pip", "install", "--no-warn-script-location", "--disable-pip-version-check", "--no-compile", "-r", $ReqFile)
    if ($PipIndexUrl) { $pipArgs += @("-i", $PipIndexUrl) }
    & $PythonExe @pipArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host "    镜像安装失败，改用默认 PyPI 重试…" -ForegroundColor Yellow
        $fallback = @("-m", "pip", "install", "--no-warn-script-location", "--disable-pip-version-check", "--no-compile", "-r", $ReqFile)
        & $PythonExe @fallback
        if ($LASTEXITCODE -ne 0) { throw "Python 依赖安装失败" }
    }
}

Write-Step "校验关键依赖"
& $PythonExe -c "import fastapi, uvicorn, trafilatura, scrapling.fetchers, yt_dlp, gallery_dl, playwright, lxml; print('    deps ok')"
if ($LASTEXITCODE -ne 0) { throw "关键依赖导入失败" }

# ------------------------------------------------------------------ 5. 精简
Write-Step "精简 site-packages（测试用例 / 字节码缓存 / 重复 driver）"
$SitePackages = Join-Path $Out "python\Lib\site-packages"
if (Test-Path $SitePackages) {
    Get-ChildItem $SitePackages -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    # 第三方包自带的单测对运行无意义，先删深层再删浅层
    Get-ChildItem $SitePackages -Recurse -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -in @("tests", "test") } |
        Sort-Object { $_.FullName.Length } -Descending |
        ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
    # patchright 自带的 driver 与 playwright 的重复（约 100MB）；本项目只用 scrapling 的 curl_cffi Fetcher，
    # 不启动 patchright 浏览器，删掉 driver 后 `from patchright.sync_api import Error` 仍可导入
    $PatchrightDriver = Join-Path $SitePackages "patchright\driver"
    if (Test-Path $PatchrightDriver) { Remove-Item $PatchrightDriver -Recurse -Force }
}
foreach ($unused in @("Lib\test", "Lib\idlelib", "Lib\ensurepip")) {
    $unusedPath = Join-Path $Out "python\$unused"
    if (Test-Path $unusedPath) { Remove-Item $unusedPath -Recurse -Force }
}

# ------------------------------------------------------------------ 6. ffmpeg
if (-not $SkipFfmpeg) {
    Write-Step "准备 ffmpeg.exe / ffprobe.exe（$FfmpegVersion essentials）"
    $FfmpegCache = Join-Path $Cache "ffmpeg-$FfmpegVersion-essentials"
    $FfmpegExe = Join-Path $FfmpegCache "ffmpeg.exe"
    $FfprobeExe = Join-Path $FfmpegCache "ffprobe.exe"
    $Zip = Join-Path $Cache "ffmpeg-$FfmpegVersion-essentials_build.zip"
    if (-not (Test-Path $FfmpegExe) -or -not (Test-Path $FfprobeExe)) {
        New-Item -ItemType Directory -Force -Path $FfmpegCache | Out-Null
        if (Test-Path $Zip) {
            Write-Host "    使用已下载的压缩包：$Zip"
        }
        else {
            Write-Host "    下载 ffmpeg $FfmpegVersion essentials（约 80MB，失败可重试）"
            Write-Host "    也可手动下载后放到：$Zip"
            Invoke-WebRequest -Uri "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-$FfmpegVersion-essentials_build.zip" -OutFile $Zip -UseBasicParsing
        }
        $ExtractDir = Join-Path $Cache "ffmpeg-extract"
        if (Test-Path $ExtractDir) { Remove-Item $ExtractDir -Recurse -Force }
        # Windows PowerShell 5.1 的 Expand-Archive 在部分环境下找不到 3 参数重载，直接用 .NET 解压
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($Zip, $ExtractDir)
        Get-ChildItem $ExtractDir -Recurse -Filter "ffmpeg.exe" | Select-Object -First 1 | Copy-Item -Destination $FfmpegExe -Force
        Get-ChildItem $ExtractDir -Recurse -Filter "ffprobe.exe" | Select-Object -First 1 | Copy-Item -Destination $FfprobeExe -Force
        # 压缩包保留在缓存里，重复构建不再下载；解压临时目录清掉
        Remove-Item $ExtractDir -Recurse -Force
    }
    if (-not (Test-Path $FfmpegExe)) { throw "ffmpeg.exe 准备失败" }
    # 缓存可能来自旧版本，必须核对实际版本号
    $VersionLine = (& $FfmpegExe -version 2>&1 | Select-Object -First 1)
    if ($VersionLine -notmatch ([regex]::Escape("ffmpeg version $FfmpegVersion"))) {
        throw "ffmpeg 版本不符：$VersionLine（期望 $FfmpegVersion）"
    }
    Copy-Item $FfmpegExe (Join-Path $Out "server\bin\ffmpeg.exe") -Force
    if (Test-Path $FfprobeExe) {
        Copy-Item $FfprobeExe (Join-Path $Out "server\bin\ffprobe.exe") -Force
    }
}

# ------------------------------------------------------------------ 6. 汇总
$sizeMb = [math]::Round(((Get-ChildItem $Out -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "sidecar 组装完成：$Out（$sizeMb MB）" -ForegroundColor Green
