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

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths
from media_pan import registry
from media_pan.base import (
    PanError,
    PanFile,
    PanShare,
    file_dir_parts,
    find_file,
    find_node,
    flat_files,
)
from media_pan.subscriptions import PanSubscriptions

from . import platform_auth
from .link_download import LinkDownloadError, link_download_manager
from .pan_postprocess import extract_archive

PAN_PARSE_TTL = 2 * 60 * 60
PAN_PARSE_KEEP = 30
PAN_MAX_BATCH = 500
PAN_HISTORY_KEEP = 30
PAN_PREVIEW_TTL = 5 * 60

_parses: Dict[str, Dict[str, Any]] = {}
_preview_cache: Dict[Tuple[str, str], Tuple[float, str, Dict[str, str]]] = {}
_subscriptions = PanSubscriptions()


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
        "children_loaded": bool(getattr(item, "children_loaded", True)),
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


def _history_path() -> Path:
    return paths.RUNTIME_DIR / "pan_history.json"


def _read_history() -> List[Dict[str, Any]]:
    target = _history_path()
    if not target.is_file():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        items = raw.get("items") if isinstance(raw, dict) else None
        return [dict(x) for x in items if isinstance(x, dict)] if isinstance(items, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _write_history(items: List[Dict[str, Any]]) -> None:
    target = _history_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass


def _record_history(share: PanShare, url: str, code: str) -> None:
    items = [
        item
        for item in _read_history()
        if not (item.get("provider") == share.provider and item.get("url") == url)
    ]
    entry = {
        "id": f"ph_{share.provider}_{share.pwd_id}",
        "provider": share.provider,
        "provider_name": share.provider_name,
        "url": url,
        "code": code or share.passcode or "",
        "title": share.title,
        "file_count": share.file_count,
        "total_size": share.total_size,
        "parsed_at": round(time.time(), 3),
    }
    items.insert(0, entry)
    _write_history(items[:PAN_HISTORY_KEEP])


def list_history() -> List[Dict[str, Any]]:
    return _read_history()


def delete_history(entry_id: str = "") -> Dict[str, Any]:
    if not entry_id:
        _write_history([])
        return {"status": "ok", "removed": "all"}
    items = [item for item in _read_history() if item.get("id") != entry_id]
    _write_history(items)
    return {"status": "ok", "removed": entry_id}


async def parse_share(text: str, code: str = "", *, lazy: bool = False) -> dict:
    """解析分享链接。``code`` 为空时从整段文案里找提取码。"""
    link = registry.detect(text, code)
    provider = registry.get_provider(link.provider)
    cookies = platform_auth.get_cookies(provider.auth_platform)
    share = await registry.parse_share(text, code, cookies, lazy=lazy)
    _prune()
    parse_id = f"pan_{uuid.uuid4().hex[:12]}"
    _parses[parse_id] = {"share": share, "created_at": time.time()}
    _record_history(share, link.page_url or text.strip(), link.passcode)
    return public_share(parse_id, share)


async def _ensure_children_loaded(share: PanShare, node: PanFile) -> None:
    if not node.is_dir or node.children_loaded:
        return
    provider = registry.get_provider(share.provider)
    cookies = platform_auth.get_cookies(provider.auth_platform)
    try:
        children = await provider.resolve_children(share.pwd_id, share.stoken, node.fid, cookies)
    except PanError as exc:
        if exc.code not in ("pan_error", "share_invalid", "need_code"):
            raise
        share.stoken = await provider.token(share.pwd_id, share.passcode or "", cookies)
        children = await provider.resolve_children(share.pwd_id, share.stoken, node.fid, cookies)
    node.children = children
    node.children_loaded = True


async def list_children(parse_id: str, fid: str) -> dict:
    """按需展开懒加载目录，返回该目录的直接子节点。"""
    share = _get_parse(parse_id)
    node = find_node(share.files, str(fid or ""))
    if node is None or not node.is_dir:
        raise PanError("目录不存在或已过期", "not_found", status_code=404)
    await _ensure_children_loaded(share, node)
    return {
        "parse_id": parse_id,
        "fid": node.fid,
        "children": [_node(child) for child in node.children],
    }


async def _expand_selected_dirs(share: PanShare, nodes: List[PanFile], selected: set[str]) -> None:
    for node in nodes:
        if not node.is_dir:
            continue
        if node.fid in selected:
            await _ensure_children_loaded(share, node)
            # 选中目录时把子目录也加入展开集合
            for child in node.children:
                if child.is_dir:
                    selected.add(child.fid)
        if node.children:
            await _expand_selected_dirs(share, node.children, selected)


def _get_parse(parse_id: str) -> PanShare:
    entry = _parses.get(str(parse_id or ""))
    if entry is None:
        raise PanParseExpired()
    if time.time() - float(entry.get("created_at") or 0) > PAN_PARSE_TTL:
        _parses.pop(str(parse_id), None)
        raise PanParseExpired()
    return entry["share"]


async def start_download(parse_id: str, fids: List[str]) -> List[Any]:
    """按 fid 建下载任务；选中目录时自动展开成目录里的全部文件。"""
    share = _get_parse(parse_id)
    target_fids = [str(item) for item in fids]
    await _expand_selected_dirs(share, share.files, set(target_fids))
    files = flat_files(share.files, target_fids)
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


async def resolve_preview(parse_id: str, fid: str) -> Tuple[str, Dict[str, str], str]:
    """为网盘文件签发或复用预览直链，返回 ``(url, headers, filename)``。"""
    share = _get_parse(parse_id)
    node = find_file(share.files, str(fid or ""))
    if node is None or node.is_dir:
        raise PanError("预览文件不存在或已过期", "not_found", status_code=404)
    key = (parse_id, node.fid)
    now = time.monotonic()
    cached = _preview_cache.get(key)
    provider = registry.get_provider(share.provider)
    if cached is not None and now - cached[0] < PAN_PREVIEW_TTL and cached[1]:
        return cached[1], dict(cached[2]), node.name
    cookies = platform_auth.get_cookies(provider.auth_platform)
    url, new_stoken = await registry.sign_file(
        share.provider,
        pwd_id=share.pwd_id,
        stoken=share.stoken,
        fid=node.fid,
        share_token=node.token,
        passcode=share.passcode,
        cookies=cookies,
    )
    share.stoken = new_stoken
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Referer": provider.page_url(share.pwd_id),
    }
    if cookies:
        headers["Cookie"] = cookies
    _preview_cache[key] = (now, url, headers)
    return url, dict(headers), node.name


async def batch_jobs(action: str) -> Dict[str, Any]:
    """批量操作网盘下载队列：pause_all / resume_all / retry_failed / clear_finished。"""
    jobs = link_download_manager.list_jobs(entry="pan").jobs
    affected = 0
    for job in jobs:
        status = job.status
        try:
            if action == "pause_all" and status in ("queued", "downloading"):
                await link_download_manager.pause(job.id)
                affected += 1
            elif action == "resume_all" and status == "paused":
                await link_download_manager.resume(job.id)
                affected += 1
            elif action == "retry_failed" and status == "failed":
                await link_download_manager.retry(job.id)
                affected += 1
            elif action == "clear_finished" and status in ("completed", "failed", "canceled", "cancelled", "rejected"):
                link_download_manager.remove(job.id, delete_file=False)
                affected += 1
        except Exception:
            continue
    return {"action": action, "affected": affected}


def provider_list() -> List[dict]:
    return registry.provider_public_list()


async def list_drive_files(provider_key: str, pdir_fid: str = "0") -> Dict[str, Any]:
    """浏览用户自己网盘账号下的目录。"""
    provider = registry.get_provider(provider_key)
    fn = getattr(provider, "list_my_dir", None)
    if fn is None:
        raise PanError(f"{provider.name}暂不支持浏览我的网盘", "unsupported", status_code=400)
    cookies = platform_auth.get_cookies(provider.auth_platform)
    files = await fn(pdir_fid, cookies)
    return {
        "provider": provider.key,
        "pdir_fid": str(pdir_fid or "0"),
        "files": [_node(item) for item in files],
    }


async def save_to_drive(parse_id: str, fids: List[str], target_dir_fid: str = "0") -> Dict[str, Any]:
    """将已解析分享中的选中条目一键转存到我的网盘指定目录。"""
    share = _get_parse(parse_id)
    provider = registry.get_provider(share.provider)
    fn = getattr(provider, "save_files", None)
    if fn is None:
        raise PanError(f"{provider.name}暂不支持一键转存", "unsupported", status_code=400)
    cookies = platform_auth.get_cookies(provider.auth_platform)
    saved = await fn(
        pwd_id=share.pwd_id,
        stoken=share.stoken,
        fids=[str(x) for x in fids],
        target_dir_fid=target_dir_fid,
        cookies=cookies,
    )
    return {"saved": int(saved), "target_dir_fid": str(target_dir_fid or "0")}


def list_subscriptions() -> List[Dict[str, Any]]:
    return _subscriptions.all()


async def create_subscription(url: str, code: str = "", title: str = "") -> Dict[str, Any]:
    link = registry.detect(url, code)
    provider = registry.get_provider(link.provider)
    cookies = platform_auth.get_cookies(provider.auth_platform)
    share = await registry.parse_share(url, code, cookies, lazy=False)
    known = [item.fid for item in flat_files(share.files, [n.fid for n in share.files])]
    return _subscriptions.create(
        provider=share.provider,
        provider_name=share.provider_name,
        url=link.page_url or url.strip(),
        code=link.passcode,
        title=title or share.title,
        known_fids=known,
    )


def delete_subscription(sub_id: str) -> Dict[str, Any]:
    return _subscriptions.delete(sub_id)


async def sync_subscription(sub_id: str) -> Dict[str, Any]:
    sub = _subscriptions.get(sub_id)
    provider = registry.get_provider(sub["provider"])
    cookies = platform_auth.get_cookies(provider.auth_platform)
    share = await registry.parse_share(sub["url"], sub.get("code") or "", cookies, lazy=False)
    all_files = flat_files(share.files, [n.fid for n in share.files])
    known = set(str(x) for x in (sub.get("known_fids") or []))
    new_files = [item for item in all_files if item.fid not in known]
    jobs = []
    for item in new_files[:PAN_MAX_BATCH]:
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
    updated = _subscriptions.mark_synced(
        sub_id,
        known_fids=[item.fid for item in all_files],
        added=len(jobs),
        title=share.title,
    )
    return {"subscription": updated, "added": len(jobs), "jobs": jobs}


def extract_job_archive(job_id: str, *, clean_source: bool = False) -> Dict[str, Any]:
    job = link_download_manager._jobs.get(job_id)  # noqa: SLF001
    if not job or not job.get("path"):
        raise LinkDownloadError("下载任务不存在或尚未完成", status_code=404)
    src = paths.DATA_HOME / str(job["path"])
    try:
        return extract_archive(src, clean_source=clean_source)
    except (FileNotFoundError, ValueError) as exc:
        raise LinkDownloadError(str(exc), status_code=400) from exc


__all__ = [
    "PAN_PARSE_TTL",
    "PanError",
    "PanParseExpired",
    "parse_share",
    "provider_list",
    "start_download",
]
