# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""两阶段启动门：依赖就绪前页面立刻可用，业务接口明确回 503。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import engine_boot
from engine_boot import BootGate

SERVER_DIR = Path(__file__).resolve().parent.parent / "server"


class _StubApp:
    """就绪后顶替真实 app：只回显路径，证明请求确实转发出去了。"""

    def __init__(self) -> None:
        self.paths: list[str] = []

    async def __call__(self, scope, receive, send) -> None:
        self.paths.append(scope["path"])
        body = json.dumps({"ok": True, "path": scope["path"]}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def _gate(tmp_path) -> BootGate:
    webui = tmp_path / "webui"
    webui.mkdir(exist_ok=True)
    return BootGate(webui_dir=webui, dist_dir=tmp_path / "absent")


def test_loading_gate_serves_page_and_blocks_api(tmp_path):
    gate = _gate(tmp_path)
    gate.stage = "importing"
    (gate.webui_dir / "index.html").write_text("<!doctype html>MediaCrawler Workbench", encoding="utf-8")
    (gate.webui_dir / "assets").mkdir()
    (gate.webui_dir / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    client = TestClient(gate)

    status = client.get("/api/boot-status")
    assert status.status_code == 200
    assert status.json() == {
        "ready": False,
        "stage": "importing",
        "error": "",
        "version": engine_boot.GATE_VERSION,
    }

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "loading"
    assert health.json()["ready"] is False
    # 桌面壳靠这个头区分「自家引擎」与别的进程占着端口
    assert health.headers["x-mwb-local-capability"] == "sidecar-127.0.0.1:8080"

    blocked = client.get("/api/library/items")
    assert blocked.status_code == 503
    assert blocked.json() == {
        "code": "ENGINE_LOADING",
        "message": "依赖载入中，请稍候",
        "stage": "importing",
    }
    assert blocked.headers["retry-after"] == "1"

    for path in ("/", "/index.html", "/studio"):
        page = client.get(path)
        assert page.status_code == 200
        assert "MediaCrawler Workbench" in page.text
        assert "no-store" in page.headers["cache-control"]

    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert "javascript" in asset.headers["content-type"]

    missing = client.get("/missing.js")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"


def test_failed_stage_exposes_error(tmp_path):
    gate = _gate(tmp_path)
    gate.stage = "failed"
    gate.error = "ImportError: libmissing"

    payload = TestClient(gate).get("/api/boot-status").json()

    assert payload["ready"] is False
    assert payload["stage"] == "failed"
    assert payload["error"] == "ImportError: libmissing"


def test_ready_gate_delegates_every_request(tmp_path):
    gate = _gate(tmp_path)
    stub = _StubApp()
    gate.app = stub
    gate.stage = "ready"
    gate.ready = True
    client = TestClient(gate)

    assert client.get("/api/library/items").json() == {
        "ok": True,
        "path": "/api/library/items",
    }
    # 就绪后静态页也交给真 app，启动门不再插手
    assert client.get("/").json() == {"ok": True, "path": "/"}
    assert stub.paths == ["/api/library/items", "/"]


@pytest.mark.asyncio
async def test_websocket_is_closed_while_loading(tmp_path):
    gate = _gate(tmp_path)
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "websocket.connect"}

    async def send(message: dict) -> None:
        sent.append(message)

    await gate({"type": "websocket", "path": "/ws"}, receive, send)

    assert sent == [{"type": "websocket.close", "code": 1013}]


class _StubGate(BootGate):
    """lifespan 只起线程；导入被放行后才切成就绪。"""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.release = threading.Event()

    def _load_app(self, loop) -> None:
        self.stage = "importing"
        self.release.wait(5)
        self.app = _StubApp()
        self.stage = "ready"
        self.ready = True


def test_lifespan_boots_loader_and_switches_to_ready(tmp_path):
    gate = _StubGate(webui_dir=tmp_path, dist_dir=tmp_path / "absent")

    with TestClient(gate) as client:
        assert client.get("/api/boot-status").json()["ready"] is False
        gate.release.set()
        deadline = time.monotonic() + 5
        while not gate.ready and time.monotonic() < deadline:
            time.sleep(0.01)
        assert gate.ready and gate.stage == "ready"
        assert client.get("/api/anything").json() == {"ok": True, "path": "/api/anything"}

    # 关停后不再转发，避免 uvicorn 退出阶段把请求丢给已经收尾的 app
    assert gate.ready is False


def test_uvicorn_accepts_gate_instance(tmp_path):
    """uvicorn 的 factory 探测会拿零参调用实例；必须仍是 asgi3、仍是同一个对象。"""
    import uvicorn

    gate = _gate(tmp_path)
    config = uvicorn.Config(gate, host="127.0.0.1", port=0)

    config.load()

    # 默认 proxy_headers 会在外面再套一层中间件，剥掉后必须还是启动门本身
    assert getattr(config.loaded_app, "app", None) is gate
    assert config.interface == "asgi3"


def test_importing_run_module_does_not_import_api_main():
    """run.py 的模块级导入必须保持轻量，否则端口又要等 4~5 秒才监听。"""
    code = "import sys; import run; print('api.main' in sys.modules)"

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SERVER_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"


def _gate_probe(publish: bool, no_publish: bool = False, env_value: str = "") -> str:
    """在干净子进程里问一次：启动参数/环境变量到底把总闸定成了什么。"""
    code = (
        "import argparse, os, run\n"
        "args = argparse.Namespace(publish=%s, no_publish=%s)\n"
        "ok = run._apply_publish_gate(args)\n"
        "print(ok, os.environ.get('MW_PUBLISH_ENABLED'))\n" % (publish, no_publish)
    )
    env = dict(os.environ)
    env.pop("MW_PUBLISH_ENABLED", None)
    # 启动日志带中文；不指定就按系统 GBK 输出，父进程按 utf-8 解码会炸
    env["PYTHONIOENCODING"] = "utf-8"
    if env_value:
        env["MW_PUBLISH_ENABLED"] = env_value
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SERVER_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


def test_publish_gate_is_open_without_any_flag():
    # 用户装好、配好授权、按平时的方式启动，发布就该可用
    assert _gate_probe(publish=False) == "True None"


def test_no_publish_flag_closes_the_gate():
    assert _gate_probe(publish=False, no_publish=True) == "False 0"


def test_env_zero_closes_the_gate():
    assert _gate_probe(publish=False, env_value="0") == "False 0"


def test_publish_flag_still_accepted_for_old_commands():
    # 旧文档/旧习惯里的 --publish 继续可用，不再必需
    assert _gate_probe(publish=True) == "True 1"


# --------------------------------------------------------------- 控制台冻结守卫


def test_quick_edit_is_disabled_before_serving():
    """机械守卫：关「快速编辑」必须在起 uvicorn 之前执行。

    控制台进入选择态时任何输出写入都会阻塞，uvicorn 的日志是同步写 stderr，
    于是事件循环卡在 ``logging.StreamHandler.emit``：端口 LISTEN、TCP 能连上、
    但所有请求都没响应。这条守卫只认调用点在服务启动之前。
    """
    source = (SERVER_DIR / "run.py").read_text(encoding="utf-8")
    call_at = source.index("_disable_console_quick_edit()")
    serve_at = source.index("uvicorn.Server(cfg).run(sockets=sockets)")
    assert call_at < serve_at
    # 定义处 + 调用处，至少两处，防止有人把函数删了只留注释
    assert source.count("_disable_console_quick_edit") >= 2


def test_quick_edit_helper_is_safe_without_console():
    """无控制台（sidecar / 重定向到管道）时必须返回 False，而不是抛异常。"""
    code = (
        "import run\n"
        "print('result', run._disable_console_quick_edit())\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SERVER_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "result False" in result.stdout
