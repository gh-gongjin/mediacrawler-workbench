# -*- coding: utf-8 -*-
"""
四端运行模式兼容与自包含环境验证测试:
1. Mode A (`web_standalone`): Web 独立服务模式，requires_manual_env_setup=True, out_of_the_box=False
2. Mode B (`macos_sidecar`): macOS 桌面端内嵌开箱即用模式，requires_manual_env_setup=False, out_of_the_box=True，
   自动注入内置 Node (playwright/driver/node)、FFmpeg、yt-dlp 及浏览器回退。
3. Mode B2 (`windows_sidecar`): Windows 桌面端（Electron）内嵌开箱即用模式，能力与 macOS 对齐，
   但由 Windows 客户端声明，不能再被误报成 macos_sidecar。
4. Mode C (`ios_companion`): iOS 移动端协同模式，requires_manual_env_setup=False, out_of_the_box=True，
   远端投递算力免本地爬虫环境检查。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

# 仓库不附带 server/bin 下的 ffmpeg / node 二进制，这两个用例只在装了二进制的机器上有意义
pytestmark = pytest.mark.skipif(
    not (SERVER_DIR / "bin").is_dir(),
    reason="仓库不附带内置 ffmpeg/node 二进制，跳过自包含环境断言",
)

from api.main import app
import runtime


def test_bootstrap_runtime_env_injects_embedded_node_and_ffmpeg():
    info = runtime.bootstrap_runtime_env()
    assert info["python"] == sys.executable
    assert info["node"] is not None, "Playwright 内置 Node 或系统 Node 应自动注入 PATH"
    assert info["ffmpeg"] is not None, "内置 server/bin/ffmpeg 应自动注入 PATH"
    assert os.environ.get("EXECJS_RUNTIME") == "Node"


def test_runtime_modes_detection(monkeypatch):
    monkeypatch.delenv("MW_DESKTOP_SIDECAR", raising=False)
    monkeypatch.delenv("MW_RUNTIME_MODE", raising=False)
    assert runtime.detect_runtime_mode(None) == "web_standalone"
    assert runtime.detect_runtime_mode("macos_sidecar") == "macos_sidecar"
    assert runtime.detect_runtime_mode("windows_sidecar") == "windows_sidecar"
    assert runtime.detect_runtime_mode("ios_companion") == "ios_companion"
    assert runtime.detect_runtime_mode("desktop") == (
        "windows_sidecar" if sys.platform == "win32" else "macos_sidecar"
    )
    assert runtime.is_macos_sidecar_mode("macos_sidecar") is True
    assert runtime.is_desktop_sidecar_mode("windows_sidecar") is True
    assert runtime.is_desktop_sidecar_mode("web_standalone") is False

    # 桌面壳的环境标记按宿主平台落位，Windows 上不能再返回 macos_sidecar
    monkeypatch.setenv("MW_DESKTOP_SIDECAR", "1")
    expected_sidecar = "windows_sidecar" if sys.platform == "win32" else "macos_sidecar"
    assert runtime.detect_runtime_mode(None) == expected_sidecar
    # 桌面壳内浏览器页面会声明 web_standalone，不能盖掉宿主的桌面端身份
    assert runtime.detect_runtime_mode("web_standalone") == expected_sidecar

    monkeypatch.delenv("MW_DESKTOP_SIDECAR")
    monkeypatch.setenv("MW_RUNTIME_MODE", "windows_sidecar")
    assert runtime.detect_runtime_mode("web_standalone") == "windows_sidecar"


def test_env_check_across_web_desktop_and_ios_modes(monkeypatch):
    client = TestClient(app)

    # 1. Web 独立服务模式
    monkeypatch.delenv("MW_DESKTOP_SIDECAR", raising=False)
    monkeypatch.delenv("MW_RUNTIME_MODE", raising=False)
    res_web = client.get("/api/env/check", params={"client_mode": "web_standalone"})
    assert res_web.status_code == 200
    body_web = res_web.json()
    assert body_web["runtime_mode"] == "web_standalone"
    assert body_web["out_of_the_box"] is False
    assert body_web["requires_manual_env_setup"] is True
    assert "mode_matrix" in body_web["sidecar_and_cdp"]

    # 2. macOS 桌面端内嵌开箱即用模式
    res_mac = client.get(
        "/api/env/check",
        headers={"X-MWB-Client-Mode": "macos_sidecar"},
    )
    assert res_mac.status_code == 200
    body_mac = res_mac.json()
    assert body_mac["success"] is True
    assert body_mac["runtime_mode"] == "macos_sidecar"
    assert body_mac["out_of_the_box"] is True
    assert body_mac["requires_manual_env_setup"] is False
    assert body_mac["sidecar_and_cdp"]["node_js"]["available"] is True
    assert body_mac["sidecar_and_cdp"]["ffmpeg"]["available"] is True

    # 3. Windows 桌面端内嵌开箱即用模式
    res_win = client.get(
        "/api/env/check",
        headers={"X-MWB-Client-Mode": "windows_sidecar"},
    )
    assert res_win.status_code == 200
    body_win = res_win.json()
    assert body_win["success"] is True
    assert body_win["runtime_mode"] == "windows_sidecar"
    assert body_win["out_of_the_box"] is True
    assert body_win["requires_manual_env_setup"] is False
    assert "Windows" in body_win["message"]
    assert "windows_sidecar" in body_win["sidecar_and_cdp"]["mode_matrix"]

    # 4. iOS 移动协同端模式
    res_ios = client.get(
        "/api/env/check",
        headers={"X-MWB-Client-Mode": "ios_companion"},
    )
    assert res_ios.status_code == 200
    body_ios = res_ios.json()
    assert body_ios["success"] is True
    assert body_ios["runtime_mode"] == "ios_companion"
    assert body_ios["out_of_the_box"] is True
    assert body_ios["requires_manual_env_setup"] is False


def test_missing_chrome_prompts_user_download(monkeypatch):
    from api.services import cdp_browser_detector

    monkeypatch.setattr(cdp_browser_detector, "detect_local_cdp_browsers", lambda: [])

    # 1. 需要 Chrome 浏览器的平台 (如 dy/xhs/bili) 返回 CHROME_BROWSER_REQUIRED 与下载链接
    check_dy = cdp_browser_detector.check_chrome_available_for_platform("dy")
    assert check_dy["ok"] is False
    assert check_dy["code"] == "CHROME_BROWSER_REQUIRED"
    assert check_dy["download_url"] == "https://www.google.cn/chrome/"
    assert check_dy["global_download_url"] == "https://www.google.com/chrome/"

    # 2. 免浏览器平台 (如 yt/rdt/bsy/feed) 即使未装 Chrome 也照常放行
    check_yt = cdp_browser_detector.check_chrome_available_for_platform("yt")
    assert check_yt["ok"] is True
    assert check_yt["requires_browser"] is False

    # 3. 调用 /api/crawler/start 采集 dy 时返回 HTTP 428 引导前端弹出 Chrome 下载弹窗
    client = TestClient(app)
    res = client.post(
        "/api/crawler/start",
        json={
            "platform": "dy",
            "login_type": "qrcode",
            "crawler_type": "detail",
            "specified_ids": "https://www.douyin.com/jingxuan?modal_id=7697513956739030490",
        },
    )
    assert res.status_code == 428
    detail = res.json()["detail"]
    assert detail["code"] == "CHROME_BROWSER_REQUIRED"
    assert "Google Chrome" in detail["message"]
    assert detail["download_url"] == "https://www.google.cn/chrome/"
