# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘分享：解析成文件树，再把选中的文件丢进下载引擎。

解析结果只缓存在服务端（与链接解析同一套语义），前端拿着 ``parse_id``
勾选文件；下载开始时由下载引擎现签直链，不需要客户端拼 URL。
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List

from media_pan import registry
from media_pan.base import (
    PanError,
    PanFile,
    PanShare,
    file_dir_parts,
    flat_files,
)

from . import platform_auth
from .link_download import LinkDownloadError, link_download_manager

PAN_PARSE_TTL = 2 * 60 * 60
PAN_PARSE_KEEP = 30
PAN_MAX_BATCH = 500

_parses: Dict[str, Dict[str, Any]] = {}


class PanParseExpired(LinkDownloadError):
    def __init__(self) -> None:
        super().__init__("网盘解析结果已过期，请重新解析分享", status_code=410)


def _prune() -> None:
    now = time.time()
    for parse_id, entry in list(_parses.items()):
        if now - float(entry.get("created_at") or 0) > PAN_PARSE_TTL:
            _parses.pop(parse_id, None)
    while len(_parses) > PAN_PARSE_KEEP:
        oldest = min(_parses, key=lambda key: float(_parses[key].get("created_at") or 0))
        _parses.pop(oldest, None)


def _node(item: PanFile) -> dict:
    return {
        "fid": item.fid,
        "name": item.name,
        "is_dir": item.is_dir,
        "size": item.size,
        "token": item.token,
        "updated_at": item.updated_at,
        "children": [_node(child) for child in item.children],
    }


def public_share(parse_id: str, share: PanShare) -> dict:
    notice = ""
    if share.truncated:
        notice = "分享内容过多，只列出了前面一部分文件"
    return {
        "parse_id": parse_id,
        "provider": share.provider,
        "provider_name": share.provider_name,
        "platform": registry.get_provider(share.provider).auth_platform,
        "title": share.title,
        "file_count": share.file_count,
        "total_size": share.total_size,
        "truncated": share.truncated,
        "files": [_node(item) for item in share.files],
        "notice": notice,
    }


async def parse_share(text: str, code: str = "") -> dict:
    """解析分享链接。``code`` 为空时从整段文案里找提取码。"""
    link = registry.detect(text, code)
    provider = registry.get_provider(link.provider)
    cookies = platform_auth.get_cookies(provider.auth_platform)
    share = await registry.parse_share(text, code, cookies)
    _prune()
    parse_id = f"pan_{uuid.uuid4().hex[:12]}"
    _parses[parse_id] = {"share": share, "created_at": time.time()}
    return public_share(parse_id, share)


def _get_parse(parse_id: str) -> PanShare:
    entry = _parses.get(str(parse_id or ""))
    if entry is None:
        raise PanParseExpired()
    if time.time() - float(entry.get("created_at") or 0) > PAN_PARSE_TTL:
        _parses.pop(str(parse_id), None)
        raise PanParseExpired()
    return entry["share"]


def start_download(parse_id: str, fids: List[str]) -> List[Any]:
    """按 fid 建下载任务；选中目录时自动展开成目录里的全部文件。"""
    share = _get_parse(parse_id)
    files = flat_files(share.files, [str(item) for item in fids])
    if not files:
        raise LinkDownloadError("选中的条目里没有可下载的文件", status_code=400)
    if len(files) > PAN_MAX_BATCH:
        raise LinkDownloadError(
            f"一次最多下载 {PAN_MAX_BATCH} 个文件，请分批勾选", status_code=400
        )
    provider = registry.get_provider(share.provider)
    jobs = []
    for item in files:
        jobs.append(
            link_download_manager.start_pan_file(
                page_url=provider.page_url(share.pwd_id),
                provider=share.provider,
                provider_name=share.provider_name,
                pwd_id=share.pwd_id,
                stoken=share.stoken,
                passcode=share.passcode,
                share_token=item.token,
                fid=item.fid,
                filename=item.name,
                size=item.size,
                share_title=share.title,
                rel_parts=file_dir_parts(share.files, item.fid),
            )
        )
    return jobs


def provider_list() -> List[dict]:
    return registry.provider_public_list()


__all__ = [
    "PAN_PARSE_TTL",
    "PanError",
    "PanParseExpired",
    "parse_share",
    "provider_list",
    "start_download",
]
