# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""端口占用的探测必须真的发现占用。

Windows 上 ``SO_REUSEADDR`` 允许把一个新套接字绑到已监听端口上，用它探测会让
``_resolve_available_port`` 永远返回首选端口，8080 被占用时启动直接失败。
"""

import socket

import run


def _listen(host: str) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((host, 0))
    listener.listen(1)
    return listener


def test_busy_preferred_port_is_skipped(monkeypatch):
    monkeypatch.setenv("MW_PORT", "original")
    listener = _listen("127.0.0.1")
    port = listener.getsockname()[1]
    try:
        chosen = run._resolve_available_port("0.0.0.0", port)
        assert chosen != port
        assert run._port_taken("0.0.0.0", chosen) is False
    finally:
        listener.close()


def test_free_preferred_port_is_kept(monkeypatch):
    monkeypatch.setenv("MW_PORT", "original")
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("0.0.0.0", 0))
    port = probe.getsockname()[1]
    probe.close()
    assert run._resolve_available_port("0.0.0.0", port) == port
