# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""123 云盘：分享链接形如 ``https://www.123pan.com/s/<id>`` 或 ``123684.com/s/<id>``。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..base import PanError, PanFile, PanShare
from .clouddrive import MAX_DEPTH, MAX_FILES, PAGE_SIZE, PAN_UA

_SHARE_URL_RE = re.compile(
    r"(?:123pan\.com|123pan\.cn|123684\.com|123865\.com|123912\.com)/s/([0-9A-Za-z-]+)"
)
_API_BASE = "https://www.123pan.com"


def _pack_token(s3_key_flag: str, etag: str, size: int) -> str:
    return f"{s3_key_flag}|{etag}|{int(size or 0)}"


def _unpack_token(token: str) -> Tuple[str, str, int]:
    parts = str(token or "").split("|", 2)
    if len(parts) == 3:
        try:
            return parts[0], parts[1], int(parts[2] or 0)
        except ValueError:
            return parts[0], parts[1], 0
    return str(token or ""), "", 0


class Pan123Provider:
    key = "pan123"
    name = "123 云盘"
    auth_platform = "pan_123"
    share_origin = _API_BASE
    share_url_re = _SHARE_URL_RE

    def match(self, text: str) -> str:
        found = self.share_url_re.search(str(text or ""))
        return found.group(1) if found else ""

    def page_url(self, pwd_id: str) -> str:
        return f"{self.share_origin}/s/{pwd_id}"

    def _headers(self, pwd_id: str, cookies: str) -> Dict[str, str]:
        headers = {
            "User-Agent": PAN_UA,
            "Accept": "application/json, text/plain, */*",
            "Referer": self.page_url(pwd_id),
            "Origin": self.share_origin,
            "platform": "web",
            "App-Version": "3",
        }
        if cookies:
            headers["Cookie"] = cookies
        return headers

    async def token(self, pwd_id: str, passcode: str, cookies: str) -> str:
        # 123 云盘通过 SharePwd 直接查询接口校验，无需单独换 stoken
        return str(passcode or "")

    async def list_dir(
        self,
        pwd_id: str,
        stoken: str,
        pdir_fid: str,
        cookies: str,
    ) -> Tuple[List[Dict[str, Any]], str]:
        items: List[Dict[str, Any]] = []
        title = ""
        page = 1
        parent_id = "0" if str(pdir_fid or "0") in ("", "0") else str(pdir_fid)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            while True:
                resp = await client.get(
                    f"{_API_BASE}/b/api/share/get",
                    params={
                        "limit": PAGE_SIZE,
                        "next": 1,
                        "orderBy": "file_name",
                        "orderDirection": "asc",
                        "shareKey": pwd_id,
                        "SharePwd": stoken or "",
                        "ParentFileId": parent_id,
                        "Page": page,
                    },
                    headers=self._headers(pwd_id, cookies),
                )
                if resp.status_code == 429:
                    raise PanError("123 云盘请求过于频繁，请稍后重试", "rate_limited", status_code=429)
                if resp.status_code >= 400:
                    raise PanError(f"123 云盘接口异常（HTTP {resp.status_code}）", "pan_error", status_code=502)
                payload = resp.json()
                code = payload.get("code", 0)
                if code != 0:
                    msg = str(payload.get("message") or "123 云盘分享解析失败")
                    if "提取码" in msg or "密码" in msg:
                        raise PanError(msg, "need_code", status_code=400)
                    if "登录" in msg:
                        raise PanError(msg, "login_required", status_code=401)
                    raise PanError(msg, "share_invalid", status_code=400)
                data = payload.get("data") or {}
                if not title:
                    title = str(data.get("ShareName") or data.get("shareName") or "")
                batch = data.get("InfoList") or []
                if not isinstance(batch, list):
                    batch = []
                items.extend(x for x in batch if isinstance(x, dict))
                if len(batch) < PAGE_SIZE or page >= 200:
                    break
                page += 1
        return items, title

    @staticmethod
    def _to_file(item: Dict[str, Any]) -> Optional[PanFile]:
        fid = str(item.get("FileId") or item.get("fileId") or "").strip()
        name = str(item.get("FileName") or item.get("fileName") or "").strip()
        if not fid or not name:
            return None
        is_dir = int(item.get("Type") or 0) == 1
        size = 0 if is_dir else max(0, int(item.get("Size") or 0))
        token = _pack_token(
            str(item.get("S3KeyFlag") or ""),
            str(item.get("Etag") or ""),
            size,
        )
        return PanFile(
            fid=fid,
            name=name,
            is_dir=is_dir,
            size=size,
            token=token,
            updated_at=0,
        )

    async def resolve_children(
        self,
        pwd_id: str,
        stoken: str,
        pdir_fid: str,
        cookies: str,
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

        pending: List[Tuple[str, int, List[PanFile]]] = [("0", 0, roots)]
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
        self,
        pwd_id: str,
        stoken: str,
        fid: str,
        share_token: str,
        cookies: str,
    ) -> str:
        s3_flag, etag, size = _unpack_token(share_token)
        payload: Dict[str, Any] = {
            "ShareKey": pwd_id,
            "FileID": int(fid) if str(fid).isdigit() else fid,
            "S3keyFlag": s3_flag,
            "Size": size,
            "Etag": etag,
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            resp = await client.post(
                f"{_API_BASE}/b/api/share/download/info",
                json=payload,
                headers=self._headers(pwd_id, cookies),
            )
            if resp.status_code >= 400:
                raise PanError(f"123 云盘直链签发失败（HTTP {resp.status_code}）", "pan_error", status_code=502)
            body = resp.json()
            if body.get("code", 0) != 0:
                raise PanError(str(body.get("message") or "123 云盘直链签发失败"), "pan_error")
            url = str((body.get("data") or {}).get("DownloadURL") or "").strip()
            if not url:
                raise PanError("123 云盘未返回有效下载地址", "pan_error")
            return url
