# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import os

import httpx
import config


def sanitize_no_proxy_env() -> None:
    """摘掉 NO_PROXY 里 httpx 解析不了的 IPv6 方括号条目。

    httpx 0.28 建客户端时会把 NO_PROXY 每一项展开成 ``all://`` 挂载规则，
    ``[::1]`` 会生成 ``all://*[::1]``，urlparse 直接抛
    ``InvalidURL: Invalid port: ':1]'``——所有 httpx 请求在发出去之前就失败。
    这类条目通常与不带括号的 ``::1`` 重复，摘掉不影响其余 no_proxy 规则。
    """
    for name in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(name)
        if not raw or ("[" not in raw and "]" not in raw):
            continue
        kept = [
            item.strip()
            for item in raw.split(",")
            if item.strip() and "[" not in item and "]" not in item
        ]
        os.environ[name] = ",".join(kept)


def make_async_client(**kwargs) -> httpx.AsyncClient:
    """创建统一配置的 httpx.AsyncClient。

    从配置文件读取 DISABLE_SSL_VERIFY（默认 False，即开启 SSL 验证）。
    仅在使用企业代理、Burp、mitmproxy 等中间人代理时才需将其设为 True。
    """
    sanitize_no_proxy_env()
    kwargs.setdefault("verify", not getattr(config, "DISABLE_SSL_VERIFY", False))
    return httpx.AsyncClient(**kwargs)