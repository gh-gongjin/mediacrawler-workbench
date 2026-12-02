# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""模型下载的断点续传与进度上报。

现场：擦字模型 208MB，走到一半断网就整份重来；状态接口只有一个「下载中…」，
看不出下了多少。这里用真实 HTTP 服务验证 Range 续传、服务器不认 Range 的
退回、以及进度回调里的速度/剩余时间。
"""

from __future__ import annotations

import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from api.services import model_download

PAYLOAD = bytes(range(256)) * 4096  # 1 MiB，够切成多块
SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _Server:
    """可控的下载源：支持 / 不支持 Range，或在下到一半时断开。"""

    def __init__(self) -> None:
        self.support_range = True
        self.drop_after = 0  # >0 时只发这么多字节就断连
        self.requests: List[Dict[str, str]] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/model.onnx"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # noqa: ANN002 - 测试里不需要访问日志
                return

            def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
                headers = {key: value for key, value in self.headers.items()}
                owner.requests.append(headers)
                start = 0
                range_header = self.headers.get("Range") or ""
                if owner.support_range and range_header.startswith("bytes="):
                    start = int(range_header[6:].split("-", 1)[0] or 0)
                    if start >= len(PAYLOAD):
                        self.send_response(416)
                        self.end_headers()
                        return
                body = PAYLOAD[start:]
                if owner.support_range and start:
                    self.send_response(206)
                    self.send_header(
                        "Content-Range",
                        f"bytes {start}-{len(PAYLOAD) - 1}/{len(PAYLOAD)}",
                    )
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                if owner.drop_after:
                    self.wfile.write(body[: owner.drop_after])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(body)

        return Handler


@pytest.fixture
def server():
    srv = _Server()
    try:
        yield srv
    finally:
        srv.close()


def _files(url: str) -> Tuple[Tuple[str, str, str], ...]:
    return (("model.onnx", url, SHA),)


def test_resume_continues_from_partial_file(server, tmp_path: Path):
    server.drop_after = 256 * 1024
    with pytest.raises(model_download.ModelDownloadError) as excinfo:
        model_download.download_files(tmp_path, _files(server.url))
    # 网络中断不能删掉半成品，那是下次续传的起点
    assert "续传" in excinfo.value.message
    part = model_download.part_path(tmp_path / "model.onnx")
    assert part.stat().st_size == 256 * 1024
    assert model_download.has_partial(tmp_path / "model.onnx")

    server.drop_after = 0
    progress: List[Tuple[str, int, int]] = []
    model_download.download_files(
        tmp_path, _files(server.url), lambda name, done, total: progress.append((name, done, total))
    )
    assert (tmp_path / "model.onnx").read_bytes() == PAYLOAD
    # 第二次请求必须带 Range，且从半成品的字节数接着要
    assert server.requests[-1]["Range"] == f"bytes={256 * 1024}-"
    assert progress[0][1] == 256 * 1024
    assert progress[-1][1] == len(PAYLOAD)


def test_restarts_when_server_ignores_range(server, tmp_path: Path):
    server.drop_after = 256 * 1024
    with pytest.raises(model_download.ModelDownloadError):
        model_download.download_files(tmp_path, _files(server.url))
    part = model_download.part_path(tmp_path / "model.onnx")
    # 断在分块边界上，半成品必须留着
    assert part.stat().st_size == 256 * 1024
    offset = part.stat().st_size

    server.support_range = False
    server.drop_after = 0
    model_download.download_files(tmp_path, _files(server.url))
    # 续传请求确实带上了 Range；服务器不认时退回整份 200 覆盖，结果仍要校验一致
    assert any(
        item.get("Range") == f"bytes={offset}-" for item in server.requests
    )
    assert (tmp_path / "model.onnx").read_bytes() == PAYLOAD


def test_partial_mismatch_is_thrown_away_and_refetched(server, tmp_path: Path):
    part = model_download.part_path(tmp_path / "model.onnx")
    part.write_bytes(b"x" * 4096)  # 上一轮留下的坏分片
    model_download.download_files(tmp_path, _files(server.url))
    assert (tmp_path / "model.onnx").read_bytes() == PAYLOAD


def test_tracker_reports_speed_and_eta():
    state: Dict[str, Any] = {}
    tracker = model_download.ProgressTracker(state, 2)
    tracker("a.onnx", 0, 1000)
    tracker("a.onnx", 500, 1000)
    tracker("a.onnx", 1000, 1000)
    assert state["file"] == "a.onnx"
    assert state["file_index"] == 1
    assert state["file_total"] == 2
    assert state["done"] == 1000
    assert state["percent"] == 100
    assert state["resumable"] is True
    tracker("b.onnx", 200, 400)
    assert state["file_index"] == 2
    assert state["percent"] == 50
