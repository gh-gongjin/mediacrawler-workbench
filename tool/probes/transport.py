# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""探针的 httpx 传输实现；离线断言可换成 fake transport。"""

from __future__ import annotations

import os
from typing import Dict, Optional

import httpx

from .adapters.base import FIRST_BYTE_LIMIT, Response, StreamResult


def _sanitize_no_proxy_env() -> None:
    """与 ``server/tools/httpx_util.py`` 同口径，但探针不依赖运行时包。

    httpx 0.28 会把 NO_PROXY 里的 ``[::1]`` 展开成非法挂载规则，
    建客户端阶段就抛 ``InvalidURL: Invalid port: ':1]'``。
    """
    for name in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(name)
        if not raw or ("[" not in raw and "]" not in raw):
            continue
        kept = [item.strip() for item in raw.split(",") if item.strip() and "[" not in item and "]" not in item]
        os.environ[name] = ",".join(kept)


class HttpxTransport:
    def __init__(self, timeout: float = 10.0) -> None:
        _sanitize_no_proxy_env()
        self.timeout = timeout
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"Accept-Language": "zh-CN,zh;q=0.9"},
        )

    def close(self) -> None:
        self._client.close()

    @staticmethod
    def _headers(response: "httpx.Response") -> Dict[str, str]:
        headers = dict(response.headers)
        # httpx 把重复响应头合并成逗号串；set-cookie 单独按行保留，
        # 否则抖音的 ttwid 会和其它 Cookie 属性粘在一起没法解析。
        cookies = response.headers.get_list("set-cookie")
        if cookies:
            headers["set-cookie"] = "\n".join(cookies)
        return headers

    def get(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 10.0) -> Response:
        response = self._client.get(url, headers=headers, timeout=timeout)
        return Response(
            status_code=response.status_code,
            text=response.text,
            headers=self._headers(response),
        )

    def post(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Dict[str, str]] = None,
        timeout: float = 10.0,
        content: Optional[bytes] = None,
    ) -> Response:
        # YY 的 stream-manager 要 JSON 原文（表单编码会被回 500），其余平台仍是表单
        response = self._client.post(url, headers=headers, data=data, content=content, timeout=timeout)
        return Response(
            status_code=response.status_code,
            text=response.text,
            headers=self._headers(response),
        )

    def stream(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        limit: int = FIRST_BYTE_LIMIT,
        timeout: float = 8.0,
    ) -> StreamResult:
        """只读取前 ``limit`` 字节就断开，不下载完整直播流。"""
        chunks: list[bytes] = []
        total = 0
        with self._client.stream("GET", url, headers=headers, timeout=timeout) as response:
            content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
            for piece in response.iter_bytes(chunk_size=2048):
                chunks.append(piece)
                total += len(piece)
                if total >= limit:
                    break
            return StreamResult(
                status_code=response.status_code,
                data=b"".join(chunks)[:limit],
                content_type=content_type,
            )
