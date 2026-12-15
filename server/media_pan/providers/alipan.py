# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""阿里云盘：分享链接形如 ``https://www.alipan.com/s/<id>`` 或 ``https://www.aliyundrive.com/s/<id>``。"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..base import PanError, PanFile, PanShare
from .clouddrive import MAX_DEPTH, MAX_FILES, PAGE_SIZE, PAN_UA

_SHARE_URL_RE = re.compile(r"(?:alipan\.com|aliyundrive\.com)/s/([0-9A-Za-z]+)")
_API_BASE = "https://api.aliyundrive.com"


def _extract_bearer(cookies: str) -> str:
    """从 Cookie / token 串中提取阿里云盘 access_token（若有）。"""
    raw = str(cookies or "")
    for pat in (
        re.compile(r"(?:^|;\s*)(?:access_token|token)=([^;]+)"),
        re.compile(r'"access_token"\s*:\s*"([^"]+)"'),
    ):
        m = pat.search(raw)
        if m:
            return m.group(1).strip()
    return ""


class AlipanProvider:
    key = "alipan"
    name = "阿里云盘"
    auth_platform = "pan_alipan"
    share_origin = "https://www.alipan.com"
    share_url_re = _SHARE_URL_RE

    def match(self, text: str) -> str:
        found = self.share_url_re.search(str(text or ""))
        return found.group(1) if found else ""

    def page_url(self, pwd_id: str) -> str:
        return f"{self.share_origin}/s/{pwd_id}"

    def _headers(self, pwd_id: str, cookies: str, share_token: str = "") -> Dict[str, str]:
        headers = {
            "User-Agent": PAN_UA,
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Referer": self.page_url(pwd_id),
            "Origin": self.share_origin,
        }
        if share_token:
            headers["x-share-token"] = share_token
        bearer = _extract_bearer(cookies)
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if cookies:
            headers["Cookie"] = cookies
        return headers

    async def token(self, pwd_id: str, passcode: str, cookies: str) -> str:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            resp = await client.post(
                f"{_API_BASE}/v2/share_link/get_share_token",
                json={"share_id": pwd_id, "share_pwd": passcode or ""},
                headers=self._headers(pwd_id, cookies),
            )
            if resp.status_code == 400 or resp.status_code == 403:
                try:
                    body = resp.json()
                except Exception:
                    body = {}
                msg = str(body.get("message") or "阿里云盘提取码错误或分享已失效")
                code = "need_code" if "pwd" in str(body.get("code") or "").lower() or "密码" in msg else "share_invalid"
                raise PanError(msg, code, status_code=400)
            if resp.status_code >= 400:
                raise PanError(f"阿里云盘接口异常（HTTP {resp.status_code}）", "pan_error", status_code=502)
            data = resp.json()
            stoken = str(data.get("share_token") or "").strip()
            if not stoken:
                raise PanError("阿里云盘未返回 share_token", "share_invalid", status_code=400)
            return stoken

    async def list_dir(
        self,
        pwd_id: str,
        stoken: str,
        pdir_fid: str,
        cookies: str,
    ) -> Tuple[List[Dict[str, Any]], str]:
        items: List[Dict[str, Any]] = []
        title = ""
        marker = ""
        parent = "root" if str(pdir_fid or "0") in ("", "0", "root") else str(pdir_fid)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            # 顺带取一次分享标题
            try:
                info_resp = await client.post(
                    f"{_API_BASE}/adrive/v3/share_link/get_share_by_anonymous",
                    json={"share_id": pwd_id},
                    headers=self._headers(pwd_id, cookies),
                )
                if info_resp.status_code == 200:
                    title = str((info_resp.json() or {}).get("share_name") or "")
            except Exception:
                pass
            for _ in range(200):
                resp = await client.post(
                    f"{_API_BASE}/adrive/v2/file/list_by_share",
                    json={
                        "share_id": pwd_id,
                        "parent_file_id": parent,
                        "limit": PAGE_SIZE,
                        "order_by": "name",
                        "order_direction": "ASC",
                        "marker": marker,
                    },
                    headers=self._headers(pwd_id, cookies, stoken),
                )
                if resp.status_code == 429:
                    raise PanError("阿里云盘请求过于频繁，请稍后重试", "rate_limited", status_code=429)
                if resp.status_code >= 400:
                    raise PanError(f"阿里云盘目录读取失败（HTTP {resp.status_code}）", "pan_error", status_code=502)
                data = resp.json() or {}
                batch = data.get("items") or []
                if isinstance(batch, list):
                    items.extend(x for x in batch if isinstance(x, dict))
                marker = str(data.get("next_marker") or "")
                if not marker:
                    break
        return items, title

    @staticmethod
    def _to_file(item: Dict[str, Any]) -> Optional[PanFile]:
        fid = str(item.get("file_id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not fid or not name:
            return None
        is_dir = str(item.get("type") or "") == "folder"
        size = 0 if is_dir else max(0, int(item.get("size") or 0))
        return PanFile(fid=fid, name=name, is_dir=is_dir, size=size, token=fid, updated_at=0)

    async def resolve_children(
        self, pwd_id: str, stoken: str, pdir_fid: str, cookies: str
    ) -> List[PanFile]:
        items, _ = await self.list_dir(pwd_id, stoken, pdir_fid, cookies)
        out: List[PanFile] = []
        for item in items:
            node = self._to_file(item)
            if node is None:
                continue
            if node.is_dir:
                node.children_loaded = False
            out.append(node)
        return out

    async def resolve(
        self, pwd_id: str, passcode: str, cookies: str, *, lazy: bool = False
    ) -> PanShare:
        stoken = await self.token(pwd_id, passcode, cookies)
        title = ""
        truncated = False
        total = 0
        roots: List[PanFile] = []
        if lazy:
            items, page_title = await self.list_dir(pwd_id, stoken, "root", cookies)
            title = page_title
            for item in items:
                node = self._to_file(item)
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

        pending: List[Tuple[str, int, List[PanFile]]] = [("root", 0, roots)]
        while pending:
            pdir_fid, depth, sink = pending.pop(0)
            items, page_title = await self.list_dir(pwd_id, stoken, pdir_fid, cookies)
            if page_title and not title:
                title = page_title
            for item in items:
                if total >= MAX_FILES:
                    truncated = True
                    break
                node = self._to_file(item)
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
        return PanShare(
            provider=self.key,
            provider_name=self.name,
            pwd_id=pwd_id,
            title=title or f"分享 {pwd_id}",
            stoken=stoken,
            files=roots,
            truncated=truncated,
            passcode=passcode or "",
        )

    async def sign(
        self, pwd_id: str, stoken: str, fid: str, share_token: str, cookies: str
    ) -> str:
        if not _extract_bearer(cookies):
            raise PanError("阿里云盘获取直链需要先登录账号", "login_required", status_code=401)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            resp = await client.post(
                f"{_API_BASE}/v2/file/get_share_link_download_url",
                json={"share_id": pwd_id, "file_id": fid, "expire_sec": 600},
                headers=self._headers(pwd_id, cookies, stoken),
            )
            if resp.status_code == 401:
                raise PanError("阿里云盘登录态已过期，请重新登录", "login_required", status_code=401)
            if resp.status_code >= 400:
                raise PanError(f"阿里云盘直链签发失败（HTTP {resp.status_code}）", "pan_error", status_code=502)
            url = str((resp.json() or {}).get("download_url") or "").strip()
            if not url:
                raise PanError("阿里云盘未返回有效下载地址", "pan_error")
            return url

    async def list_my_dir(self, pdir_fid: str, cookies: str) -> List[PanFile]:
        bearer = _extract_bearer(cookies)
        if not bearer:
            raise PanError("浏览我的网盘需要先登录阿里云盘", "login_required", status_code=401)
        parent = "root" if str(pdir_fid or "0") in ("", "0", "root") else str(pdir_fid)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            user_resp = await client.post(
                f"{_API_BASE}/adrive/v2/user/get",
                json={},
                headers=self._headers("", cookies),
            )
            if user_resp.status_code == 401:
                raise PanError("阿里云盘登录态已过期，请重新登录", "login_required", status_code=401)
            drive_id = str((user_resp.json() or {}).get("default_drive_id") or "")
            if not drive_id:
                raise PanError("无法获取阿里云盘 default_drive_id", "pan_error")
            resp = await client.post(
                f"{_API_BASE}/adrive/v3/file/list",
                json={"drive_id": drive_id, "parent_file_id": parent, "limit": 100},
                headers=self._headers("", cookies),
            )
            if resp.status_code >= 400:
                raise PanError(f"阿里云盘目录读取失败（HTTP {resp.status_code}）", "pan_error")
            out: List[PanFile] = []
            for item in (resp.json() or {}).get("items") or []:
                node = self._to_file(item)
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
        bearer = _extract_bearer(cookies)
        if not bearer:
            raise PanError("转存到我的网盘需要先登录阿里云盘", "login_required", status_code=401)
        to_parent = "root" if str(target_dir_fid or "0") in ("", "0", "root") else str(target_dir_fid)
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), follow_redirects=True) as client:
            user_resp = await client.post(
                f"{_API_BASE}/adrive/v2/user/get",
                json={},
                headers=self._headers(pwd_id, cookies),
            )
            drive_id = str((user_resp.json() or {}).get("default_drive_id") or "")
            if not drive_id:
                raise PanError("无法获取阿里云盘 drive_id", "pan_error")
            requests_batch = [
                {
                    "body": {
                        "file_id": fid,
                        "share_id": pwd_id,
                        "auto_rename": True,
                        "to_parent_file_id": to_parent,
                        "to_drive_id": drive_id,
                    },
                    "headers": {"Content-Type": "application/json"},
                    "id": str(idx),
                    "method": "POST",
                    "url": "/file/copy",
                }
                for idx, fid in enumerate(fids)
            ]
            resp = await client.post(
                f"{_API_BASE}/adrive/v3/batch",
                json={"requests": requests_batch, "resource": "file"},
                headers=self._headers(pwd_id, cookies, stoken),
            )
            if resp.status_code >= 400:
                raise PanError(f"阿里云盘转存失败（HTTP {resp.status_code}）", "pan_error")
            responses = (resp.json() or {}).get("responses") or []
            return sum(1 for r in responses if 200 <= int(r.get("status") or 0) < 300)
