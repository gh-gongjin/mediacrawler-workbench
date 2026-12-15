# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""百度网盘：分享链接形如 ``https://pan.baidu.com/s/<id>``。"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ..base import PanError, PanFile, PanShare
from .clouddrive import MAX_DEPTH, MAX_FILES, PAGE_SIZE, PAN_UA

_SHARE_URL_RE = re.compile(r"pan\.baidu\.com/s/([0-9A-Za-z_-]+)")
_ORIGIN = "https://pan.baidu.com"


class BaiduPanProvider:
    key = "baidu"
    name = "百度网盘"
    auth_platform = "pan_baidu"
    share_origin = _ORIGIN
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
            "Referer": self.page_url(pwd_id) if pwd_id else f"{_ORIGIN}/disk/main",
            "Origin": _ORIGIN,
        }
        if cookies:
            headers["Cookie"] = cookies
        return headers

    @staticmethod
    def _shorturl(pwd_id: str) -> str:
        raw = str(pwd_id or "")
        return raw[1:] if raw.startswith("1") and len(raw) > 1 else raw

    async def token(self, pwd_id: str, passcode: str, cookies: str) -> str:
        if not passcode:
            return ""
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            resp = await client.post(
                f"{_ORIGIN}/share/verify",
                params={"surl": self._shorturl(pwd_id), "t": "0"},
                data={"pwd": passcode, "vcode": "", "vcode_str": ""},
                headers=self._headers(pwd_id, cookies),
            )
            if resp.status_code >= 400:
                raise PanError(f"百度网盘校验提取码失败（HTTP {resp.status_code}）", "pan_error", status_code=502)
            body = resp.json() or {}
            errno = int(body.get("errno") or 0)
            if errno != 0:
                raise PanError("百度网盘提取码错误或分享已失效", "need_code" if errno in (-9, -12) else "share_invalid", status_code=400)
            return str(body.get("randsk") or "")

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
        dir_path = "" if str(pdir_fid or "0") in ("", "0") else str(pdir_fid)
        cookie_hdr = cookies
        if stoken and "BDCLND=" not in cookie_hdr:
            cookie_hdr = f"{cookie_hdr}; BDCLND={stoken}".strip("; ")
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            for _ in range(200):
                params: Dict[str, Any] = {
                    "shorturl": self._shorturl(pwd_id),
                    "root": 1 if not dir_path else 0,
                    "page": page,
                    "num": PAGE_SIZE,
                    "order": "name",
                    "desc": 0,
                    "web": 1,
                }
                if dir_path:
                    params["dir"] = dir_path
                resp = await client.get(
                    f"{_ORIGIN}/share/list",
                    params=params,
                    headers=self._headers(pwd_id, cookie_hdr),
                )
                if resp.status_code >= 400:
                    raise PanError(f"百度网盘目录读取失败（HTTP {resp.status_code}）", "pan_error", status_code=502)
                body = resp.json() or {}
                errno = int(body.get("errno") or 0)
                if errno != 0:
                    if errno in (-9, -62):
                        raise PanError("百度网盘分享需要提取码或提取码错误", "need_code", status_code=400)
                    raise PanError(f"百度网盘解析失败（errno={errno}）", "share_invalid", status_code=400)
                if not title:
                    title = str(body.get("title") or "")
                batch = body.get("list") or []
                if isinstance(batch, list):
                    items.extend(x for x in batch if isinstance(x, dict))
                if len(batch) < PAGE_SIZE:
                    break
                page += 1
        return items, title

    @staticmethod
    def _to_file(item: Dict[str, Any]) -> Optional[PanFile]:
        fs_id = str(item.get("fs_id") or "").strip()
        path = str(item.get("path") or "").strip()
        name = str(item.get("server_filename") or (path.rsplit("/", 1)[-1] if path else "")).strip()
        is_dir = int(item.get("isdir") or 0) == 1
        fid = path if is_dir and path else fs_id
        if not fid or not name:
            return None
        size = 0 if is_dir else max(0, int(item.get("size") or 0))
        return PanFile(fid=fid, name=name, is_dir=is_dir, size=size, token=fs_id, updated_at=0)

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
            items, page_title = await self.list_dir(pwd_id, stoken, "0", cookies)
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
        self, pwd_id: str, stoken: str, fid: str, share_token: str, cookies: str
    ) -> str:
        if not cookies:
            raise PanError("百度网盘获取直链需要先登录账号", "login_required", status_code=401)
        fs_id = share_token or fid
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            resp = await client.get(
                f"{_ORIGIN}/api/filemetas",
                params={"fsids": json.dumps([int(fs_id) if str(fs_id).isdigit() else fs_id]), "dlink": 1},
                headers=self._headers(pwd_id, cookies),
            )
            if resp.status_code >= 400:
                raise PanError(f"百度网盘直链签发失败（HTTP {resp.status_code}）", "pan_error", status_code=502)
            body = resp.json() or {}
            if int(body.get("errno") or 0) in (-6, 111):
                raise PanError("百度网盘登录态已过期，请重新登录", "login_required", status_code=401)
            info_list = body.get("info") or []
            dlink = str((info_list[0] or {}).get("dlink") or "").strip() if info_list else ""
            if not dlink:
                raise PanError("百度网盘未返回有效下载地址（建议先转存到我的网盘再下载）", "pan_error")
            return dlink

    async def list_my_dir(self, pdir_fid: str, cookies: str) -> List[PanFile]:
        if not cookies:
            raise PanError("浏览我的网盘需要先登录百度网盘", "login_required", status_code=401)
        dir_path = "/" if str(pdir_fid or "0") in ("", "0", "/") else str(pdir_fid)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=True) as client:
            resp = await client.get(
                f"{_ORIGIN}/api/list",
                params={"dir": dir_path, "order": "name", "num": 100, "page": 1, "web": 1},
                headers=self._headers("", cookies),
            )
            if resp.status_code >= 400:
                raise PanError(f"百度网盘目录读取失败（HTTP {resp.status_code}）", "pan_error")
            body = resp.json() or {}
            if int(body.get("errno") or 0) in (-6, 111):
                raise PanError("百度网盘登录态已过期，请重新登录", "login_required", status_code=401)
            out: List[PanFile] = []
            for item in body.get("list") or []:
                node = self._to_file(item)
                if node is not None:
                    if node.is_dir:
                        node.children_loaded = False
                    out.append(node)
            return out
