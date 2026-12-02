# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""两阶段启动门：先把端口与静态页面挂起来，再在后台导入业务依赖。

``api.main`` 的导入要 4~5 秒（jieba / yt-dlp / pandas / 各平台客户端），
改造前这段时间端口还没监听：桌面壳和浏览器只能干等，用户看到的是白屏。
现在 uvicorn 先跑这个 ASGI 门，页面与 ``/api/boot-status`` 立刻可用，业务
接口在依赖就绪前统一回 503 ``ENGINE_LOADING``，前端据此显示「依赖载入中」。
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import threading
import traceback
from pathlib import Path
from typing import Optional

from paths import REPO_ROOT, WEBUI_DIR
from runtime import detect_runtime_mode

HOST = os.environ.get("MW_HOST", "0.0.0.0")
PORT = int(os.environ.get("MW_PORT", "8080"))
DESKTOP_DIST_DIR = Path(
    os.environ.get(
        "MWB_WEBUI_DIST_DIR",
        str(REPO_ROOT / "windows_desktop" / "dist"),
    )
)

GATE_VERSION = "4.0.0"
_CAPABILITY_HEADERS = {
    "X-MWB-Local-Capability": "sidecar-127.0.0.1:8080",
    "X-MWB-Engine-Version": "v4.0",
}


def _scope_header(scope: dict, name: bytes) -> str:
    for key, value in scope.get("headers") or []:
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


async def _noop_receive() -> dict:
    return {"type": "http.disconnect"}


async def _send_json(send, status: int, payload: dict, headers: Optional[dict] = None) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    raw_headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"),
    ]
    for key, value in {**_CAPABILITY_HEADERS, **(headers or {})}.items():
        raw_headers.append((key.encode("latin-1"), value.encode("latin-1")))
    await send({"type": "http.response.start", "status": status, "headers": raw_headers})
    await send({"type": "http.response.body", "body": body})


class BootGate:
    """uvicorn 直接托管的 ASGI 应用；依赖导入完成后把请求转给真正的 app。"""

    def __init__(
        self,
        webui_dir: Path = WEBUI_DIR,
        dist_dir: Path = DESKTOP_DIST_DIR,
    ) -> None:
        self.webui_dir = Path(webui_dir)
        self.dist_dir = Path(dist_dir)
        self.ready = False
        self.stage = "starting"
        self.error = ""
        self.app = None
        self._loader: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ ASGI

    async def __call__(self, scope, receive, send) -> None:
        scope_type = scope.get("type")
        if scope_type == "lifespan":
            await self._lifespan(receive, send)
            return
        if self.ready and self.app is not None:
            await self.app(scope, receive, send)
            return
        if scope_type == "http":
            await self._serve_loading(scope, receive, send)
            return
        if scope_type == "websocket":
            # 依赖没就绪时前端还没开始连 WS；直接拒掉，免得客户端以为掉线
            await send({"type": "websocket.close", "code": 1013})
            return

    async def _serve_loading(self, scope, receive, send) -> None:
        path = scope.get("path") or "/"
        if path == "/api/boot-status":
            await _send_json(
                send,
                200,
                {
                    "ready": False,
                    "stage": self.stage,
                    "error": self.error,
                    "version": GATE_VERSION,
                },
            )
            return
        if path == "/api/health":
            await _send_json(
                send,
                200,
                {
                    "status": "loading",
                    "ready": False,
                    "stage": self.stage,
                    "version": GATE_VERSION,
                    "runtime_mode": detect_runtime_mode(
                        _scope_header(scope, b"x-mwb-client-mode") or None
                    ),
                },
            )
            return
        if path.startswith("/api/"):
            await _send_json(
                send,
                503,
                {
                    "code": "ENGINE_LOADING",
                    "message": "依赖载入中，请稍候",
                    "stage": self.stage,
                },
                headers={"Retry-After": "1"},
            )
            return
        await self._serve_static(scope, send, path)

    async def _serve_static(self, scope, send, path: str) -> None:
        from starlette.responses import FileResponse

        index_names = ("/", "/index.html", "/studio")
        for root in self._static_roots():
            if path in index_names:
                index = root / "index.html"
                if index.is_file():
                    response = FileResponse(
                        str(index),
                        media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
                    )
                    await response(scope, _noop_receive, send)
                    return
                continue
            try:
                candidate = (root / path.lstrip("/")).resolve()
                candidate.relative_to(root.resolve())
            except (OSError, ValueError):
                continue
            if candidate.is_file():
                media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
                await FileResponse(
                    str(candidate), media_type=media_type
                )(scope, _noop_receive, send)
                return
        await _send_json(send, 404, {"code": "NOT_FOUND", "message": path})

    def _static_roots(self) -> list[Path]:
        roots: list[Path] = []
        if self.dist_dir.is_dir():
            roots.append(self.dist_dir)
        if self.webui_dir.is_dir() and self.webui_dir.resolve() not in {
            root.resolve() for root in roots
        }:
            roots.append(self.webui_dir)
        return roots

    # --------------------------------------------------------------- 生命周期

    async def _lifespan(self, receive, send) -> None:
        message = await receive()
        if message.get("type") != "lifespan.startup":
            return
        loop = asyncio.get_running_loop()
        self._loader = threading.Thread(
            target=self._load_app,
            args=(loop,),
            name="engine-boot",
            daemon=True,
        )
        self._loader.start()
        await send({"type": "lifespan.startup.complete"})
        while True:
            message = await receive()
            if message.get("type") == "lifespan.shutdown":
                await self._shutdown()
                await send({"type": "lifespan.shutdown.complete"})
                return

    def _load_app(self, loop: asyncio.AbstractEventLoop) -> None:
        try:
            self.stage = "importing"
            from api.main import app

            self.app = app
            self.stage = "starting"
            asyncio.run_coroutine_threadsafe(app.router.startup(), loop).result()
            self.stage = "ready"
            self.ready = True
        except BaseException as exc:  # noqa: BLE001 - 导入失败要暴露给前端，不能静默
            self.stage = "failed"
            self.error = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()

    async def _shutdown(self) -> None:
        if self.app is None:
            return
        try:
            await self.app.router.shutdown()
        except Exception:  # noqa: BLE001 - 收尾失败不该阻塞进程退出
            traceback.print_exc()
        self.ready = False

    # ------------------------------------------------------------------ 探测

    def boot_status(self) -> dict:
        return {
            "ready": self.ready,
            "stage": self.stage,
            "error": self.error,
            "version": GATE_VERSION,
        }
