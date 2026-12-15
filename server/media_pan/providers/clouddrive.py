# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""云盘分享接口的公共实现（夸克 / UC 共用同一套接口形态）。

流程只有三步：

1. ``share/sharepage/token``：用分享 id + 提取码换一次性 ``stoken``；
2. ``share/sharepage/detail``：按目录逐层列出文件，每个条目的
   ``share_fid_token`` 下载时要用；
3. ``share/sharepage/download``：逐文件换短时直链 ``download_url``。

直链带时效，下载 403 时重新签发一次即可，不会让整单失败。
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..base import PanError, PanFile, PanShare

PAN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 一次分享最多收这么多文件，超大分享直接截断并提示，别把服务卡死在递归里
MAX_FILES = 5000
MAX_DEPTH = 8
PAGE_SIZE = 100
# 连续签发直链时平台会限流（429），两次签发之间留一点间隔
SIGN_INTERVAL_SEC = 0.8

_UA_HEADERS = {
    "User-Agent": PAN_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def _new_client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout, connect=10.0),
        follow_redirects=True,
    )


def _message(payload: Dict[str, Any]) -> str:
    for key in ("message", "msg", "error_msg"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("message", "msg"):
            value = str(data.get(key) or "").strip()
            if value:
                return value
    return ""


def _classify(message: str) -> str:
    text = message or ""
    if any(word in text for word in ("提取码", "密码", "passcode")):
        return "need_code"
    if any(word in text for word in ("登录", "login", "credential")):
        return "login_required"
    if any(word in text for word in ("失效", "不存在", "取消", "删除", "过期")):
        return "share_invalid"
    if any(word in text for word in ("频繁", "限流", "稍后", "too many", "429")):
        return "rate_limited"
    return "pan_error"


def _read_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _raise_api_error(payload: Dict[str, Any]) -> None:
    message = _message(payload)
    code = payload.get("code")
    prefix = f"（错误码 {code}）" if code not in (None, 0) else ""
    if not message:
        message = "网盘接口返回了错误" + prefix
    raise PanError(message + (prefix if prefix not in message else ""), _classify(message))


class CloudDriveProvider:
    """同一份接口形态下的网盘实现，子类只差主机名与查询参数。"""

    key = ""
    name = ""
    auth_platform = ""
    api_host = ""
    share_origin = ""
    share_url_re = re.compile(r"$^")
    pr = "ucpro"
    fr = "pc"

    # ------------------------------------------------------------------ 链接

    def match(self, text: str) -> Optional[str]:
        found = self.share_url_re.search(text or "")
        return found.group(1) if found else None

    def page_url(self, pwd_id: str) -> str:
        return f"{self.share_origin}/s/{pwd_id}"

    # ------------------------------------------------------------------ HTTP

    def _headers(self, cookies: str, pwd_id: str) -> Dict[str, str]:
        headers = dict(_UA_HEADERS)
        headers["Referer"] = self.page_url(pwd_id)
        headers["Origin"] = self.share_origin
        if cookies:
            headers["Cookie"] = cookies
        return headers

    async def _call(
        self,
        method: str,
        path: str,
        *,
        pwd_id: str,
        cookies: str,
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
        timeout: float = 20.0,
    ) -> Dict[str, Any]:
        url = f"https://{self.api_host}{path}"
        query = {"pr": self.pr, "fr": self.fr, **(params or {})}
        try:
            async with _new_client(timeout) as client:
                response = await client.request(
                    method,
                    url,
                    params=query,
                    json=payload,
                    headers=self._headers(cookies, pwd_id),
                )
        except httpx.HTTPError as exc:
            raise PanError(f"网盘接口请求失败：{exc}", "network", 502) from exc
        if response.status_code == 429:
            raise PanError("网盘接口请求过于频繁，请稍后再试", "rate_limited", 429)
        if response.status_code >= 400:
            # 平台把业务错误也塞进 4xx 的 JSON 里（实测夸克分享不存在＝404 + code 41006），
            # 先按响应体分类，认不出来才当网络错误，否则「分享已失效」会被说成「HTTP 404」
            body = _read_json(response)
            if isinstance(body, dict) and (
                body.get("code") not in (None, 0) or _message(body)
            ):
                _raise_api_error(body)
            raise PanError(
                f"网盘接口返回 HTTP {response.status_code}", "network", 502
            )
        body = _read_json(response)
        if body is None:
            raise PanError("网盘接口返回的不是 JSON", "network", 502)
        if not isinstance(body, dict):
            raise PanError("网盘接口返回格式异常", "network", 502)
        code = body.get("code")
        if (code not in (None, 0)) or (body.get("status") not in (None, 200, "200")):
            _raise_api_error(body)
        data = body.get("data")
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ 三步

    async def token(self, pwd_id: str, passcode: str, cookies: str) -> str:
        data = await self._call(
            "POST",
            "/1/clouddrive/share/sharepage/token",
            pwd_id=pwd_id,
            cookies=cookies,
            payload={"pwd_id": pwd_id, "passcode": passcode or ""},
        )
        stoken = str(data.get("stoken") or "")
        if not stoken:
            raise PanError("拿不到分享凭证，分享可能需要提取码或已失效", "share_invalid")
        return stoken

    async def list_dir(
        self, pwd_id: str, stoken: str, pdir_fid: str, cookies: str
    ) -> Tuple[List[Dict[str, Any]], str]:
        items: List[Dict[str, Any]] = []
        title = ""
        page = 1
        while True:
            data = await self._call(
                "GET",
                "/1/clouddrive/share/sharepage/detail",
                pwd_id=pwd_id,
                cookies=cookies,
                params={
                    "pwd_id": pwd_id,
                    "stoken": stoken,
                    "pdir_fid": pdir_fid,
                    "force": 0,
                    "page": page,
                    "_page": page,
                    "size": PAGE_SIZE,
                    "_size": PAGE_SIZE,
                    "_fetch_banner": 0,
                    "_fetch_share": 1,
                    "_fetch_total": 1,
                    "_sort": "file_type:asc,updated_at:desc",
                },
            )
            if not title:
                share = data.get("share")
                if isinstance(share, dict):
                    title = str(share.get("title") or share.get("share_name") or "")
                if not title:
                    title = str(data.get("title") or "")
            batch = data.get("list")
            if not isinstance(batch, list):
                batch = []
            items.extend(item for item in batch if isinstance(item, dict))
            if len(batch) < PAGE_SIZE:
                break
            page += 1
            if page > 200:
                break
        return items, title

    async def sign(
        self,
        pwd_id: str,
        stoken: str,
        fid: str,
        share_token: str,
        cookies: str,
    ) -> str:
        data = await self._call(
            "POST",
            "/1/clouddrive/share/sharepage/download",
            pwd_id=pwd_id,
            cookies=cookies,
            payload={
                "fids": [fid],
                "pwd_id": pwd_id,
                "stoken": stoken,
                "share_fid_tokens": [share_token] if share_token else [],
            },
        )
        return _download_url(data)

    # ------------------------------------------------------------------ 解析

    async def resolve_children(
        self,
        pwd_id: str,
        stoken: str,
        pdir_fid: str,
        cookies: str,
    ) -> List[PanFile]:
        """按需懒加载单个子目录的直接子项；遇到子目录标记 ``children_loaded=False``。"""
        items, _ = await self.list_dir(pwd_id, stoken, pdir_fid, cookies)
        out: List[PanFile] = []
        for item in items:
            node = _to_file(item)
            if node is None:
                continue
            if node.is_dir:
                node.children_loaded = False
            out.append(node)
        return out

    async def resolve(
        self,
        pwd_id: str,
        passcode: str,
        cookies: str,
        *,
        lazy: bool = False,
    ) -> PanShare:
        stoken = await self.token(pwd_id, passcode, cookies)
        title = ""
        truncated = False
        total = 0
        roots: List[PanFile] = []
        if lazy:
            items, page_title = await self.list_dir(pwd_id, stoken, "0", cookies)
            if page_title:
                title = page_title
            for item in items:
                node = _to_file(item)
                if node is None:
                    continue
                if node.is_dir:
                    node.children_loaded = False
                roots.append(node)
            if not roots:
                raise PanError("分享里没有可下载的文件（可能是空文件夹）", "share_empty")
            return PanShare(
                provider=self.key,
                provider_name=self.name,
                pwd_id=pwd_id,
                title=title or f"分享 {pwd_id}",
                stoken=stoken,
                files=roots,
                truncated=False,
                passcode=passcode or "",
            )
        # 广度优先逐层展开：目录的 children 挂到父节点上，根目录单独放在 files
        pending: List[Tuple[str, int, List[PanFile]]] = [("0", 0, roots)]
        while pending:
            pdir_fid, depth, sink = pending.pop(0)
            items, page_title = await self.list_dir(
                pwd_id, stoken, pdir_fid, cookies
            )
            if page_title and not title:
                title = page_title
            for item in items:
                if total >= MAX_FILES:
                    truncated = True
                    break
                node = _to_file(item)
                if node is None:
                    continue
                total += 1
                sink.append(node)
                if node.is_dir and depth < MAX_DEPTH:
                    pending.append((node.fid, depth + 1, node.children))
                elif node.is_dir:
                    truncated = True
            if truncated:
                break
        if not roots:
            raise PanError("分享里没有可下载的文件（可能是空文件夹）", "share_empty")
        share = PanShare(
            provider=self.key,
            provider_name=self.name,
            pwd_id=pwd_id,
            title=title or f"分享 {pwd_id}",
            stoken=stoken,
            files=roots,
            truncated=truncated,
            passcode=passcode or "",
        )
        return share

    async def list_my_dir(self, pdir_fid: str, cookies: str) -> List[PanFile]:
        """列出用户自己网盘账号下的目录（需要登录 Cookie）。"""
        if not cookies:
            raise PanError(f"浏览我的网盘需要先登录{self.name}", "login_required", status_code=401)
        data = await self._call(
            "GET",
            "/1/clouddrive/file/sort",
            pwd_id="",
            cookies=cookies,
            params={
                "pdir_fid": "0" if str(pdir_fid or "0") in ("", "0") else str(pdir_fid),
                "_page": 1,
                "_size": 100,
                "_fetch_total": 1,
                "_sort": "file_type:asc,updated_at:desc",
            },
        )
        out: List[PanFile] = []
        for item in data.get("list") or []:
            if not isinstance(item, dict):
                continue
            node = _to_file(item)
            if node is not None:
                if node.is_dir:
                    node.children_loaded = False
                out.append(node)
        return out

    async def save_files(
        self,
        *,
        pwd_id: str,
        stoken: str,
        fids: List[str],
        target_dir_fid: str,
        cookies: str,
    ) -> int:
        """把分享里的文件一键转存到我的网盘指定目录。"""
        if not cookies:
            raise PanError(f"转存到我的网盘需要先登录{self.name}", "login_required", status_code=401)
        await self._call(
            "POST",
            "/1/clouddrive/share/sharepage/save",
            pwd_id=pwd_id,
            cookies=cookies,
            payload={
                "fid_list": list(fids),
                "fid_token_list": [],
                "to_pdir_fid": "0" if str(target_dir_fid or "0") in ("", "0") else str(target_dir_fid),
                "pwd_id": pwd_id,
                "stoken": stoken,
                "pdir_fid": "0",
                "scene": "link",
            },
        )
        return len(fids)


def _to_file(item: Dict[str, Any]) -> Optional[PanFile]:
    fid = str(item.get("fid") or "")
    name = str(item.get("file_name") or item.get("name") or "").strip()
    if not fid or not name:
        return None
    is_dir = bool(item.get("dir"))
    size = 0
    try:
        size = int(item.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return PanFile(
        fid=fid,
        name=name,
        is_dir=is_dir,
        size=size,
        token=str(item.get("share_fid_token") or ""),
        updated_at=int(item.get("updated_at") or 0),
    )


def _download_url(data: Dict[str, Any]) -> str:
    """下载接口的返回里找出直链：有的版本给对象，有的给数组。"""
    url = str(data.get("download_url") or data.get("url") or "")
    if url:
        return url
    for key in ("list", "files", "urls"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                url = str(item.get("download_url") or item.get("url") or "")
                if url:
                    return url
            elif isinstance(item, str) and item.startswith("http"):
                return item
    raise PanError("网盘没有返回下载直链", "pan_error", 502)


_SIGN_LOCK = asyncio.Lock()
_LAST_SIGN_AT = 0.0


async def throttled_sign(provider: CloudDriveProvider, **kwargs: Any) -> str:
    global _LAST_SIGN_AT
    async with _SIGN_LOCK:
        wait = SIGN_INTERVAL_SEC - (time.monotonic() - _LAST_SIGN_AT)
        if wait > 0:
            await asyncio.sleep(wait)
        url = await provider.sign(**kwargs)
        _LAST_SIGN_AT = time.monotonic()
        return url
