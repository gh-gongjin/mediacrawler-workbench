# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""服务监听地址：通配绑定必须同时接受 IPv4 与 IPv6 环回。

Windows 把 ``localhost`` 解析成 ``::1`` 优先，只绑 ``0.0.0.0`` 时浏览器每条新连接
都要先等约 2 秒的 IPv6 拒绝再回落 IPv4，素材库首屏因此白等。这里真起服务真连接，
不 mock 套接字——uvicorn 标准启动路径根本不调用 ``Config.bind_socket()``，只测那个
方法会漏掉真正的绑定行为。
"""

from __future__ import annotations

import asyncio
import http.client
import socket
import threading
import time
from types import SimpleNamespace

import pytest
import uvicorn

import run as server_run


@pytest.mark.parametrize("host", ["0.0.0.0", ""])
def test_wildcard_host_defers_to_asyncio_dual_stack(host):
    assert server_run._listen_host(host) is None


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "192.168.1.5", "localhost"])
def test_explicit_host_is_preserved(host):
    assert server_run._listen_host(host) == host


async def _ok_app(scope, receive, send):
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-length", b"2")],
        }
    )
    await send({"type": "http.response.body", "body": b"ok"})


def _ipv6_loopback_available() -> bool:
    if not socket.has_ipv6:
        return False
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
            sock.bind(("::1", 0))
    except OSError:
        return False
    return True


def _free_port() -> int:
    # 不能传 port=0：asyncio 会给 IPv4/IPv6 两个套接字各自分配不同的临时端口。
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _RunningServer:
    """在后台线程真起一个 uvicorn，退出时只关自己起的这个。"""

    def __init__(self, host: str | None):
        self.port = _free_port()
        self.config = uvicorn.Config(
            _ok_app, host=host, port=self.port, log_level="critical", lifespan="off"
        )
        self.server = uvicorn.Server(self.config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise RuntimeError("测试服务未能启动")
            time.sleep(0.02)
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)

    def get(self, host: str) -> tuple[int, float]:
        started = time.monotonic()
        conn = http.client.HTTPConnection(host, self.port, timeout=10)
        try:
            conn.request("GET", "/")
            status = conn.getresponse().status
        finally:
            conn.close()
        return status, time.monotonic() - started


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_wildcard_listen_answers_both_loopbacks_quickly(host):
    if host == "::1" and not _ipv6_loopback_available():
        pytest.skip("本机没有 IPv6 环回")

    with _RunningServer(server_run._listen_host("0.0.0.0")) as srv:
        status, elapsed = srv.get(host)

    assert status == 200
    assert elapsed < 1.0, f"{host} 连接耗时 {elapsed:.3f}s，环回不该等"


def test_ipv4_only_listen_refuses_ipv6_loopback():
    """变异对照：退回只绑 0.0.0.0 时，::1 必须连不上（Windows 上还要白等约 2 秒）。"""
    if not _ipv6_loopback_available():
        pytest.skip("本机没有 IPv6 环回")

    with _RunningServer("0.0.0.0") as srv:
        assert srv.get("127.0.0.1")[0] == 200
        with pytest.raises(OSError):
            srv.get("::1")


@pytest.mark.parametrize(
    "host,loopback",
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("testclient", True),
        ("192.168.1.5", False),
    ],
)
def test_lan_token_only_exempt_loopback(monkeypatch, host, loopback):
    from api.main import lan_local_token_middleware

    monkeypatch.setenv("MWB_ENFORCE_LAN_TOKEN", "1")
    request = SimpleNamespace(
        client=SimpleNamespace(host=host),
        url=SimpleNamespace(path="/api/library/items"),
        headers={},
        query_params={},
    )
    downstream = SimpleNamespace(headers={})

    async def call_next(_request):
        return downstream

    result = asyncio.run(lan_local_token_middleware(request, call_next))

    if loopback:
        assert result is downstream
    else:
        assert result.status_code == 401