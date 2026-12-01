# -*- coding: utf-8 -*-
"""采集/收藏记录的封面本地缓存：远端图床签名过期后浏览器不再直连。

下载成品链路有自己的 ``.cover.jpg`` 兜底；这里把同一套思路泛化到只存了元信息、
本地没下载媒体的采集记录。封面按 ``data/covers/<platform>/<id>.<ext>`` 持久化：

- 端点先命中已落盘的缓存文件；
- 未命中时用请求 query 里带来的远端地址，由**服务端**抓一次落盘，再返回本地文件；
- 抓不到 / 不是图片 / 超限一律返回 None，前端回退占位图标，不把裸图床地址抛给浏览器。
"""

import contextlib
import os
import re
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlsplit

import httpx

import paths
from media_platform.youtube.helpers import resolve_proxy

from .download_settings import download_settings

COVER_MAX_BYTES = 20 * 1024 * 1024
FETCH_TIMEOUT = 8.0
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_IMAGE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "image/bmp": ".bmp",
}
_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]")


def _safe(part: str) -> str:
    return _SAFE_RE.sub("_", str(part or "").strip())[:120]


def _proxy() -> str:
    return resolve_proxy(str(download_settings.get().get("proxy") or ""))


def _covers_dir() -> Path:
    return paths.DATA_DIR / "covers"


def _stem(platform: str, note_id: str) -> Path:
    return _covers_dir() / _safe(platform) / _safe(note_id)


def existing(platform: str, note_id: str) -> Optional[Path]:
    """已落盘的缓存封面；没有则返回 None。"""
    stem = _stem(platform, note_id)
    if not stem.parent.is_dir():
        return None
    for candidate in stem.parent.glob(f"{stem.name}.cover.*"):
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def cache_url(platform: str, note_id: str, remote_url: str = "") -> str:
    """给前端的本地端点。

    未命中缓存时把远端地址带在 query 里，供端点按需抓取落盘；浏览器请求目标始终是
    本机 ``/api/data/...``，不直连图床。抓过一次后缓存命中，后续可不带 ``u``。
    """
    base = (
        f"/api/data/cover-cache/{quote(_safe(platform), safe='')}"
        f"/{quote(_safe(note_id), safe='')}"
    )
    if remote_url.startswith(("http://", "https://")):
        return base + "?u=" + quote(remote_url, safe="")
    return base


async def fetch(platform: str, note_id: str, remote_url: str) -> Optional[Path]:
    """服务端抓远端封面并落盘；失败返回 None，不当作错误抛出。"""
    if not remote_url.startswith(("http://", "https://")):
        return None
    hit = existing(platform, note_id)
    if hit is not None:
        return hit

    stem = _stem(platform, note_id)
    headers = {"User-Agent": _UA}
    host = urlsplit(remote_url).hostname or ""
    if host:
        headers["Referer"] = f"https://{host}/"

    try:
        async with httpx.AsyncClient(
            proxy=_proxy(),
            timeout=FETCH_TIMEOUT,
            follow_redirects=True,
            headers=headers,
        ) as client:
            response = await client.get(remote_url)
            response.raise_for_status()
            content = response.content
            ctype = response.headers.get("content-type", "").split(";")[0].strip().lower()
    except Exception:  # noqa: BLE001 - 抓不到就交占位，不阻断列表
        return None

    if not ctype.startswith("image/") or not content:
        return None
    if len(content) > COVER_MAX_BYTES:
        return None

    ext = _IMAGE_EXT.get(ctype, ".jpg")
    target = stem.parent / f"{stem.name}.cover{ext}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(content)
        os.replace(tmp, target)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
        return None
    return target
