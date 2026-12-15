# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""适配器的 HTTP 客户端（注入式，§14-19）。

适配器只依赖 ``AsyncTransport`` 协议，真实实现用 httpx.AsyncClient；
单测注入假 transport，**不联网**。所有请求都带超时，且不记录 URL
（签名参数只在内存，见 §14-12）。
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Protocol, runtime_checkable

DEFAULT_TIMEOUT = 10.0
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

_LIVE_TO_AUTH_PLATFORM: Dict[str, str] = {
    "bilibili": "bili",
    "douyin": "dy",
    "kuaishou": "ks",
    "xiaohongshu": "xhs",
    "weibo": "wb",
    "youtube": "yt",
    "tiktok": "tk",
}


def resolve_platform_cookie(platform_id: str) -> str:
    """从 platform_auth 读取已登录平台的默认账号 Cookie（未登录返回空串）。"""
    pid = (platform_id or "").strip().lower()
    if not pid:
        return ""
    try:
        from .. import platform_auth

        auth_key = _LIVE_TO_AUTH_PLATFORM.get(pid, pid)
        cookie = platform_auth.get_cookies(auth_key)
        if not cookie and auth_key != pid:
            cookie = platform_auth.get_cookies(pid)
        return (cookie or "").strip()
    except Exception:  # noqa: BLE001
        return ""


@runtime_checkable
class TransportResponse(Protocol):
    status_code: int
    content: bytes
    text: str
    headers: Any


@runtime_checkable
class AsyncTransport(Protocol):
    async def get(
        self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = DEFAULT_TIMEOUT
    ) -> TransportResponse: ...

    async def post(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Dict[str, str]] = None,
        timeout: float = DEFAULT_TIMEOUT,
        content: Optional[bytes] = None,
    ) -> TransportResponse: ...


class HttpxAsyncTransport:
    """默认实现：一个进程复用一个 AsyncClient，连接复用并按平台按需注入登录 Cookie。"""

    def __init__(self, timeout: float = DEFAULT_TIMEOUT, platform_id: str = "") -> None:
        self._timeout = timeout
        self._platform_id = (platform_id or "").strip().lower()
        self._client: Any = None

    def _merge_cookie(self, headers: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
        if not self._platform_id:
            return headers
        has_cookie = any(k.lower() == "cookie" for k in (headers or {}))
        if has_cookie:
            return headers
        cookie = resolve_platform_cookie(self._platform_id)
        if not cookie:
            return headers
        merged = dict(headers or {})
        merged["Cookie"] = cookie
        return merged

    async def _ensure(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                headers={"User-Agent": DEFAULT_UA},
            )
        return self._client

    async def get(
        self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = DEFAULT_TIMEOUT
    ) -> TransportResponse:
        client = await self._ensure()
        return await client.get(url, headers=self._merge_cookie(headers), timeout=timeout)

    async def post(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Dict[str, str]] = None,
        timeout: float = DEFAULT_TIMEOUT,
        content: Optional[bytes] = None,
    ) -> TransportResponse:
        """表单 POST（斗鱼 getH5PlayV1）与原始正文 POST（YY stream-manager）。

        YY 的 Web SDK 把 JSON 正文按 ``text/plain`` 发；表单编码会被服务端
        回 500，所以这里单独给 ``content`` 通道，两者互斥。
        """
        client = await self._ensure()
        return await client.post(
            url, headers=self._merge_cookie(headers), data=data, content=content, timeout=timeout
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


class StaticTransport:
    """把固定响应喂给解析函数的测试替身（生产不用）。"""

    def __init__(self, responses: Dict[str, Any]) -> None:
        self._responses = responses
        self.calls: list[str] = []

    async def get(
        self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = DEFAULT_TIMEOUT
    ) -> TransportResponse:
        self.calls.append(url)
        for prefix, response in self._responses.items():
            if url.startswith(prefix):
                return response
        raise AssertionError(f"未预置的请求: {url.split('?')[0]}")

    async def post(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Dict[str, str]] = None,
        timeout: float = DEFAULT_TIMEOUT,
        content: Optional[bytes] = None,
    ) -> TransportResponse:
        self.calls.append(url)
        for prefix, response in self._responses.items():
            if url.startswith(prefix):
                return response
        raise AssertionError(f"未预置的请求: {url.split('?')[0]}")
