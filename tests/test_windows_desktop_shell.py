# -*- coding: utf-8 -*-
"""
MediaCrawler Workbench — Windows 桌面端 Electron 壳契约测试

不做 UI 驱动，只校验「壳 ↔ 引擎 ↔ 打包」这条链上不能被静默改坏的约定：
1. 主进程传参：MW_HOST / MW_PORT / MW_DESKTOP_SIDECAR / MWB_WEBUI_DIST_DIR / MW_DATA_HOME
2. 端口策略：17800-17899 探测池 + 候选端口重试，不能再退回 8080-8099
3. 打包配置：NSIS/zip 双产物、sidecar 随包、图标存在且尺寸合规
4. sidecar 组装：ffmpeg 固定 9.0.2，且缓存会校验实际版本
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DESKTOP_DIR = PROJECT_ROOT / "windows_desktop"
MAIN_JS = DESKTOP_DIR / "electron" / "main.js"
PORTS_JS = DESKTOP_DIR / "electron" / "ports.js"
SPLASH_HTML = DESKTOP_DIR / "electron" / "splash.html"
BUILD_SIDECAR = DESKTOP_DIR / "scripts" / "build_sidecar.ps1"
DEV_JS = DESKTOP_DIR / "scripts" / "dev.js"
PACKAGE_JSON = DESKTOP_DIR / "package.json"
ICON_PNG = DESKTOP_DIR / "build" / "icon.png"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def test_01_package_targets_and_sidecar_resources():
    """打包产物为 NSIS 安装包 + zip，且 sidecar 作为 extraResources 随包。"""
    pkg = json.loads(_read(PACKAGE_JSON))
    assert pkg["main"] == "electron/main.js"

    build = pkg["build"]
    assert build["appId"] == "com.mediacrawler.workbench.desktop"
    assert build["win"]["icon"] == "build/icon.png"

    targets = {item["target"] for item in build["win"]["target"]}
    assert {"nsis", "zip"} <= targets

    resources = {(item["from"], item["to"]) for item in build["extraResources"]}
    assert ("sidecar", "sidecar") in resources

    assert "electron" in pkg["devDependencies"]
    assert "electron-builder" in pkg["devDependencies"]


def test_02_main_js_engine_env_contract():
    """主进程必须把桌面模式与数据目录通过环境变量传给服务端。"""
    src = _read(MAIN_JS)
    for key in (
        "MW_HOST",
        "MW_PORT",
        "MW_DESKTOP_SIDECAR",
        "MW_RUNTIME_MODE",
        "MWB_WEBUI_DIST_DIR",
        "MW_DATA_HOME",
    ):
        assert key in src, f"main.js 缺少 {key} 注入"

    assert "'windows_sidecar'" in src, "Windows 壳必须声明 windows_sidecar，不能落成 macos/web"

    assert "/api/health" in src, "主进程缺少引擎健康检查"
    assert "requestSingleInstanceLock" in src, "缺少单实例锁"
    assert "taskkill" in src and "'/T'" in src and "'/F'" in src, "退出时未清理引擎进程树"
    assert "loadFile" in src and "splash.html" in src


def test_03_port_strategy_uses_dedicated_range():
    """端口策略必须走独立端口池，并支持候选端口重试。"""
    ports_src = _read(PORTS_JS)
    assert "const PORT_MIN = 17800" in ports_src
    assert "const PORT_MAX = 17899" in ports_src
    assert "findFreePorts" in ports_src
    assert "server.listen(port, '0.0.0.0')" in ports_src, "探测必须绑通配地址，否则检测不到 0.0.0.0 占用"

    main_src = _read(MAIN_JS)
    assert "require('./ports')" in main_src
    assert "findFreePorts" in main_src
    assert "PORT_ATTEMPTS" in main_src, "缺少候选端口重试次数"
    assert "ENGINE_EXIT" in main_src, "缺少引擎退出时的换端口判据"
    assert "8080" not in main_src, "主进程不应再硬编码 8080 段"


def test_04_splash_page_contract():
    """启动页需要提供状态更新与错误展示两个桥接函数，并保持 CSP 收紧。"""
    src = _read(SPLASH_HTML)
    assert "window.setSplashStatus" in src
    assert "window.showEngineError" in src
    assert "Content-Security-Policy" in src


def test_04b_first_run_hint_only_on_first_launch():
    """“首次启动”提示不能是每次启动都显示的静态文案。"""
    splash = _read(SPLASH_HTML)
    assert 'id="hint" hidden' in splash, "提示默认应隐藏"
    assert "window.showSplashHint" in splash

    main_src = _read(MAIN_JS)
    assert "isFirstRun" in main_src, "缺少首次启动判定"
    assert "showSplashHint" in main_src, "首次启动时未显示提示"


def test_05_icon_exists_and_is_512_png():
    """electron-builder 需要 ≥256×256 的 PNG 图标，这里固定 512×512。"""
    assert ICON_PNG.exists(), "缺少 build/icon.png，打包会退回默认 Electron 图标"
    data = ICON_PNG.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "build/icon.png 不是 PNG"
    width, height = struct.unpack(">II", data[16:24])
    assert (width, height) == (512, 512)
    assert len(data) > 1024, "图标文件过小，可能是空白图"


def test_06_sidecar_pins_ffmpeg_9_0_2():
    """sidecar 必须固定 ffmpeg 9.0.2，且对缓存的二进制核对实际版本。"""
    src = _read(BUILD_SIDECAR)
    assert '[string]$FfmpegVersion = "9.0.2"' in src
    assert "packages/ffmpeg-$FfmpegVersion-essentials_build.zip" in src
    assert "ffmpeg-release-essentials.zip" not in src, "不能继续使用跟随最新版的下载地址"
    assert "ffmpeg version $FfmpegVersion" in src, "缺少解压后的版本校验"
    assert "ffmpeg-$FfmpegVersion" in src, "缓存目录未按版本隔离"


def test_07_webui_entry_present_for_shell():
    """壳加载的是同源页面，前端构建产物必须存在（或给出可执行的构建命令）。"""
    assert (PROJECT_ROOT / "server" / "run.py").exists()
    assert (DESKTOP_DIR / "scripts" / "build_icon.py").exists()
    assert (DESKTOP_DIR / "build" / "icon.svg").exists()


def test_08_skipdeps_reuses_python_and_sidecar_is_trimmed():
    """-SkipDeps 必须真正复用 python\\，且 sidecar 会剔除测试/缓存/重复 driver。"""
    src = _read(BUILD_SIDECAR)
    assert "$ReusePython = $SkipDeps" in src, "-SkipDeps 未识别可复用的 python\\"
    assert "无可复用的 Python 依赖" in src, "缺少 python\\ 时 -SkipDeps 应明确报错"
    assert 'Where-Object { $_.Name -ne "python" }' in src, "重建时必须保留 python\\"

    assert "--no-dev" in src, "uv export 未排除开发依赖组"
    assert "--no-compile" in src, "pip 安装仍会生成 __pycache__"
    assert '"patchright\\driver"' in src, "未裁剪 patchright 重复 driver"
    assert '-Filter "__pycache__"' in src
    assert '$_.Name -in @("tests", "test")' in src


def test_09_ffmpeg_zip_is_reused_from_cache():
    """手动放进缓存的 essentials 压缩包应被直接使用，不再重复下载/删除。"""
    src = _read(BUILD_SIDECAR)
    assert '$FfmpegCache = Join-Path $Cache "ffmpeg-$FfmpegVersion-essentials"' in src
    assert '$Zip = Join-Path $Cache "ffmpeg-$FfmpegVersion-essentials_build.zip"' in src
    assert "使用已下载的压缩包" in src
    assert "Remove-Item $Zip -Force" not in src, "不能解压后删掉压缩包，否则每次都要重下"


def test_10_branding_matches_webui_and_migrates_legacy_data():
    """壳层品牌必须与网页端一致，且改名后能接管旧 userData 目录。"""
    pkg = json.loads(_read(PACKAGE_JSON))
    assert pkg["build"]["productName"] == "MediaCrawler Workbench"
    assert pkg["build"]["nsis"]["shortcutName"] == "MediaCrawler Workbench"

    main_src = _read(MAIN_JS)
    assert "const PRODUCT_NAME = 'MediaCrawler Workbench'" in main_src
    assert "LEGACY_PRODUCT_NAME" in main_src, "改名后缺少旧数据目录迁移"
    assert "migrateLegacyUserData" in main_src

    splash = _read(SPLASH_HTML)
    assert "<h1>MediaCrawler Workbench</h1>" in splash
    assert "全网内容采集与本地素材库" in splash
    assert "Media Workbench Pro" not in splash
    assert "创作者跨端算力工作站" not in splash


def test_11_dev_mode_loads_vite_server_with_fixed_engine_port():
    """开发模式必须直连 vite（改前端即时生效），引擎端口固定供代理使用。"""
    pkg = json.loads(_read(PACKAGE_JSON))
    assert pkg["scripts"]["dev"] == "node scripts/dev.js"

    src = _read(DEV_JS)
    assert "MW_WEBUI_DEV_URL" in src, "未把 vite 地址传给壳"
    assert "MW_PORT" in src, "未固定引擎端口"
    assert "API_PROXY_TARGET" in src, "vite 代理未指向本地引擎"
    assert "ELECTRON_RUN_AS_NODE" in src, "未处理 ELECTRON_RUN_AS_NODE，Electron 会退化成 Node"
    assert "taskkill" in src, "退出时未清理子进程树"

    main_src = _read(MAIN_JS)
    assert "MW_WEBUI_DEV_URL" in main_src
    assert "waitForDevServer" in main_src, "未等待 vite 就绪"
    # 变量名从 windowUrl 改成了 webuiUrl（引擎地址与 vite 地址共用一个变量再 loadURL）
    assert "webuiUrl = devWebuiUrl" in main_src, "开发模式没把 vite 地址接上"
    assert "loadURL(webuiUrl)" in main_src, "开发模式未加载 vite 页面"
    # 直连 vite 时不应再要求前端构建产物
    assert "!devWebuiUrl && !fs.existsSync" in main_src
