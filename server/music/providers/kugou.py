# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""酷狗音乐：搜索、取流、歌词全走移动端公开接口，不需要签名头。

* 搜索 ``mobilecdn.kugou.com/api/v3/search/song``——只有 http 那台通，https 域名
  证书主机名不匹配。
* 取流 ``trackercdn.kugou.com/i/``，``key = md5(hash + "kgcloud")``；返回的 url
  可能是字符串也可能是数组，两种都要接。
* 歌词 ``krcs.kugou.com/search`` 找 id/accesskey，再 ``lyrics.kugou.com/download``
  取回——**content 是 base64**，解出来才是有 BOM 的 LRC。
* 详情与封面 ``m.kugou.com/app/i/getSongInfo.php``（``album_img`` 带 ``{size}``
  占位符）、``mobilecdn.kugou.com/api/v3/album/info``。

实测（2026-11）：匿名请求只拿得到 128K MP3；``/i/v2/?br=hq|flac`` 对免费曲也
回落 128K。付费曲（``pay_type``/``privilege`` 非 0）取流直接返回
``The Resource Needs to be Paid``，v2 返回 ``status=2``。所以：
``max_quality`` 对免费曲如实标 ``mp3_128``、对付费曲留空，绝不按搜索里的
``320filesize`` / ``sqfilesize`` 冒充；付费曲在下载时抛明确错误而不是假装失败。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import httpx

from ..cookies import current_cookie_values
from ..types import MusicError
from ._stream import download_stream, probe_audio_meta

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)
_HEADERS = {"User-Agent": _UA, "Accept": "application/json,text/plain,*/*"}

SEARCH_URL = "http://mobilecdn.kugou.com/api/v3/search/song"
STREAM_URL = "http://trackercdn.kugou.com/i/"
SONG_INFO_URL = "http://m.kugou.com/app/i/getSongInfo.php"
ALBUM_URL = "http://mobilecdn.kugou.com/api/v3/album/info"
LYRIC_SEARCH_URL = "http://krcs.kugou.com/search"
LYRIC_DOWNLOAD_URL = "http://lyrics.kugou.com/download"
SONG_PAGE = "https://www.kugou.com/song/#hash={}&album_id={}"
COVER_SIZE = "480"

# 取流签名盐，两版盐对应两个接口
_SALT_V1 = "kgcloud"
_HASH_RE = re.compile(r"[0-9A-Fa-f]{32}")
_PAID_MARKERS = ("paid", "付费", "购买", "vip")


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _duration_seconds(raw: Any) -> int:
    try:
        value = int(float(raw or 0))
    except (TypeError, ValueError):
        return 0
    # duration 是秒、timeLength 也是秒，但偶尔给毫秒，超长值一律折算
    return max(0, round(value / 1000)) if value > 10000 else max(0, value)


def _quality_from_bitrate(bitrate: int, ext: str) -> str:
    """按真实码率标档位：拿不到就标未知，不往上猜。"""
    suffix = (ext or "").lower().lstrip(".")
    if suffix in ("flac", "ape"):
        return suffix
    if bitrate >= 300:
        return "mp3_320"
    if bitrate >= 176:
        return "mp3_192"
    if bitrate >= 96:
        return "mp3_128"
    return "unknown"


def _cover_url(raw: str) -> str:
    url = str(raw or "").strip()
    if not url:
        return ""
    return url.replace("{size}", COVER_SIZE)


def _is_vip(raw: dict[str, Any]) -> bool:
    for key in ("pay_type", "privilege"):
        try:
            if int(raw.get(key) or 0) > 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _track_from_search(raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    hash_ = str(raw.get("hash") or "").strip()
    title = str(raw.get("songname") or "").strip()
    if not _HASH_RE.fullmatch(hash_) or not title:
        return None
    vip = _is_vip(raw)
    album_id = str(raw.get("album_id") or "")
    return {
        "id": hash_,
        "songmid": hash_,
        "platform": "kugou",
        "title": title,
        "artist": str(raw.get("singername") or "").strip(),
        "album": str(raw.get("album_name") or "").strip(),
        "duration": _duration_seconds(raw.get("duration")),
        "vip": vip,
        # 搜索接口不带封面图，硬拼地址只会拿到 404 图，留空让前端走占位
        "cover": "",
        "qualities": [] if vip else ["mp3_128"],
        "max_quality": "" if vip else "mp3_128",
        "url": SONG_PAGE.format(hash_, album_id),
        "album_id": album_id,
        "media_url": "",
        "headers": {},
        "size": 0,
    }


def _hash_from_url(url: str) -> str:
    parts = urlsplit(url or "")
    for blob in (parts.fragment or "", parts.query or ""):
        if not blob:
            continue
        for key in ("hash", "HASH"):
            value = str((parse_qs(blob).get(key) or [""])[0]).strip()
            if _HASH_RE.fullmatch(value):
                return value.lower()
    match = _HASH_RE.search(url or "")
    return match.group(0).lower() if match else ""


def _stream_error(payload: dict[str, Any], track: dict[str, Any]) -> MusicError:
    error = str(payload.get("error") or "")
    try:
        status = int(payload.get("status") or 0)
    except (TypeError, ValueError):
        status = 0
    lowered = error.lower()
    if track.get("vip") or any(marker in lowered for marker in _PAID_MARKERS) or status == 2:
        return MusicError(
            "这首曲目需要酷狗会员",
            detail=(
                "酷狗没有向未登录请求返回音频地址。可以换一首免费曲目，"
                "或在「平台账号」里登录酷狗后再试。"
            ),
            status_code=403,
        )
    return MusicError(
        "酷狗音乐取流失败",
        detail=f"接口返回 status={status}" + (f"（{error}）" if error else ""),
        status_code=502,
    )


class KugouProvider:
    name = "kugou"

    @staticmethod
    def _client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers=_HEADERS, timeout=15.0, follow_redirects=True, trust_env=False
        )

    async def _get_json(
        self, url: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            async with self._client() as client:
                response = await client.get(url, params=params)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "酷狗音乐接口请求失败", detail="请检查网络后重试。", status_code=502
            ) from exc
        if not isinstance(payload, dict):
            raise MusicError("酷狗音乐接口返回异常", detail="请稍后重试。", status_code=502)
        return payload

    async def search(self, keyword: str, page: int = 1, limit: int = 20) -> dict[str, Any]:
        keyword = (keyword or "").strip()
        if not keyword:
            raise MusicError("请输入歌名、歌手或链接")
        page = max(1, int(page or 1))
        limit = max(1, min(int(limit or 20), 50))
        payload = await self._get_json(
            SEARCH_URL,
            {
                "format": "json",
                "keyword": keyword,
                "page": page,
                "pagesize": limit,
                "showtype": 1,
            },
        )
        data = payload.get("data") or {}
        raw_items = data.get("info") or []
        tracks = [
            track
            for track in (_track_from_search(item) for item in raw_items)
            if track is not None
        ]
        try:
            total = int(data.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        notice = "" if tracks else "酷狗音乐没有返回匹配的歌曲，换个关键词试试。"
        return {
            "platform": "kugou",
            "keyword": keyword,
            "page": page,
            "total": total or len(tracks),
            "tracks": tracks,
            "notice": notice,
        }

    async def _song_info(self, hash_: str) -> dict[str, Any]:
        payload = await self._get_json(
            SONG_INFO_URL, {"cmd": "playInfo", "hash": hash_}
        )
        # 接口出错时也返回 200，只带 error/errcode
        if str(payload.get("error") or "").strip() and not payload.get("songName"):
            raise MusicError(
                "酷狗音乐曲目详情读取失败",
                detail=str(payload.get("error") or ""),
                status_code=502,
            )
        return payload

    async def _album_meta(self, album_id: str) -> dict[str, str]:
        """专辑接口同时给封面模板与专辑名；匿名曲目常常两条都空，按空处理。"""
        album_id = str(album_id or "").strip()
        if not album_id.isdigit() or album_id == "0":
            return {}
        try:
            payload = await self._get_json(
                ALBUM_URL, {"format": "json", "albumid": album_id}
            )
        except MusicError:
            return {}
        data = payload.get("data") or {}
        return {
            "cover": _cover_url(str(data.get("imgurl") or "")),
            "name": str(data.get("albumname") or "").strip(),
        }

    async def _lyric(self, hash_: str) -> str:
        """先按 hash 找歌词 id，再下载——content 是 base64 编码的 LRC。"""
        if not _HASH_RE.fullmatch(hash_ or ""):
            return ""
        try:
            found = await self._get_json(
                LYRIC_SEARCH_URL,
                {"ver": 1, "man": "yes", "client": "mobi", "hash": hash_},
            )
        except MusicError:
            return ""
        candidates = found.get("candidates") or []
        first = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
        lyric_id = str(first.get("id") or "").strip()
        accesskey = str(first.get("accesskey") or "").strip()
        if not lyric_id or not accesskey:
            return ""
        try:
            payload = await self._get_json(
                LYRIC_DOWNLOAD_URL,
                {
                    "ver": 1,
                    "client": "pc",
                    "id": lyric_id,
                    "accesskey": accesskey,
                    "fmt": "lrc",
                    "charset": "utf8",
                },
            )
        except MusicError:
            return ""
        content = str(payload.get("content") or "")
        if not content:
            return ""
        text = _decode_lyric(content)
        return text if "[" in text else ""

    def _stream_params(self, hash_: str) -> dict[str, Any]:
        return {
            "cmd": 4,
            "pid": 1,
            "behavior": "play",
            "hash": hash_,
            "key": _md5(hash_ + _SALT_V1),
        }

    async def _stream_info(self, hash_: str) -> dict[str, Any]:
        payload = await self._get_json(STREAM_URL, self._stream_params(hash_))
        return payload

    async def preview_url(self, track: dict[str, Any]) -> dict[str, Any]:
        """试听直链：与下载共用同一套取流接口，只解析地址、不落盘。

        酷狗没有「试听片段」接口，免费曲给的就是整曲；付费曲连地址都不给，
        这里原样把 403 抛出去，让界面显示「需要酷狗会员」而不是假装能播。
        """
        hash_ = str(track.get("id") or track.get("songmid") or "").strip().lower()
        if not _HASH_RE.fullmatch(hash_):
            raise MusicError(
                "缺少酷狗曲目标识",
                detail="试听需要曲目 hash，请重新搜索后再点播放。",
            )
        info = await self._stream_info(hash_)
        urls = info.get("url")
        media_url = str(urls[0]) if isinstance(urls, list) and urls else str(urls or "")
        if int(info.get("status") or 0) != 1 or not media_url:
            raise _stream_error(info, track)
        return {
            "url": media_url,
            "headers": {"User-Agent": _UA, "Referer": "https://www.kugou.com/"},
            "clip": False,
            "seconds": 0,
            # 接口里的 bitRate 报的是「申请档位」不是实际码率（实测申报 320000、
            # 实际只有 128K），所以照匿名能拿到的档位如实写，别按它虚标
            "quality": "mp3_128",
        }

    async def login_state(self) -> dict[str, Any]:
        values = await current_cookie_values(
            ("userid", "token", "UserID"), "kugou.com", active_browser_only=True
        )
        return {"logged_in": bool(values.get("userid") or values.get("token")), "account": ""}

    async def resolve(self, url: str) -> dict[str, Any]:
        target = (url or "").strip()
        hash_ = _hash_from_url(target)
        if not hash_:
            raise MusicError(
                "无法识别的酷狗链接",
                detail=(
                    "酷狗歌曲页是脚本渲染的，只有带 #hash= 的歌曲链接能直接解析。"
                    "请在酷狗里复制歌曲链接，或直接用关键词搜索后勾选下载。"
                ),
            )
        info = await self._song_info(hash_)
        title = str(info.get("songName") or "").strip()
        if not title:
            raise MusicError(
                "酷狗链接解析失败", detail="没有读到这首曲目的信息。", status_code=404
            )
        album_id = str(info.get("albumid") or "")
        vip = _is_vip(info)
        track = {
            "id": hash_,
            "songmid": hash_,
            "platform": "kugou",
            "title": title,
            "artist": str(info.get("singerName") or "").strip(),
            "album": "",
            "duration": _duration_seconds(info.get("timeLength")),
            "vip": vip,
            "cover": _cover_url(str(info.get("album_img") or "")),
            "qualities": [] if vip else ["mp3_128"],
            "max_quality": "" if vip else "mp3_128",
            "url": SONG_PAGE.format(hash_, album_id),
            "album_id": album_id,
            "media_url": "",
            "headers": {},
            "size": 0,
        }
        return {
            "platform": "kugou",
            "kind": "song",
            "title": title,
            "artist": track["artist"],
            "cover": track["cover"],
            "url": target,
            "total": 1,
            "tracks": [track],
        }

    async def download_track(
        self,
        track: dict[str, Any],
        target_dir: Path,
        stem: str,
        on_progress: Callable[[dict[str, Any]], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        hash_ = str(track.get("songmid") or track.get("id") or "").strip()
        if not _HASH_RE.fullmatch(hash_):
            raise MusicError("这首曲目缺少酷狗 hash，请重新搜索后再下载")

        info = await self._stream_info(hash_)
        try:
            status = int(info.get("status") or 0)
        except (TypeError, ValueError):
            status = 0
        urls = info.get("url")
        media_url = ""
        if isinstance(urls, list) and urls:
            media_url = str(urls[0] or "")
        elif isinstance(urls, str):
            media_url = urls
        if status != 1 or not media_url:
            raise _stream_error(info, track)

        saved = await download_stream(
            media_url,
            target_dir,
            stem,
            headers={"User-Agent": _UA, "Referer": "https://www.kugou.com/"},
            ext_hint=str(info.get("extName") or "mp3"),
            on_progress=on_progress,
            cancelled=cancelled,
            label="酷狗音乐音频",
        )
        path: Path = saved["path"]

        probed = await asyncio.to_thread(probe_audio_meta, path)
        declared = _duration_seconds(info.get("timeLength")) or int(
            track.get("duration") or 0
        )
        actual = int(probed.get("duration") or 0)
        if declared >= 60 and 0 < actual < declared * 0.8:
            # 只拿到试听片段：不能当整首存下来
            path.unlink(missing_ok=True)
            raise MusicError(
                "酷狗只返回了试听片段",
                detail="这首曲目需要会员才能下载完整音频，请换一首或登录后再试。",
                status_code=403,
            )

        bitrate = int(probed.get("bitrate") or 0)
        if not bitrate:
            try:
                bitrate = int(int(info.get("bitRate") or 0) / 1000)
            except (TypeError, ValueError):
                bitrate = 0

        detail: dict[str, Any] = {}
        try:
            detail = await self._song_info(hash_)
        except MusicError:
            detail = {}
        cover = _cover_url(str(detail.get("album_img") or ""))
        album = str(track.get("album") or "").strip()
        if not cover or not album:
            meta = await self._album_meta(
                str(track.get("album_id") or detail.get("albumid") or "")
            )
            cover = cover or str(meta.get("cover") or "")
            album = album or str(meta.get("name") or "")
        lyrics = await self._lyric(hash_)

        return {
            "path": str(path),
            "ext": saved["ext"],
            "quality": _quality_from_bitrate(bitrate, saved["ext"]),
            "bitrate": bitrate,
            "lyrics": lyrics,
            "cover": cover,
            # 搜索里的歌名带着「(网友改编)」这类后缀，详情里的 songName 反而被截短，
            # 所以以用户选中的那条为准，只有它为空时才用详情兜底
            "title": str(track.get("title") or "") or str(detail.get("songName") or ""),
            "artist": str(track.get("artist") or "") or str(detail.get("singerName") or ""),
            "album": album,
            "duration": actual or declared,
            "format_id": "",
        }


def _decode_lyric(content: str) -> str:
    """酷狗歌词接口给的是 base64；解不出就按原文用，别把歌词整段丢掉。"""
    raw = content.strip()
    text = ""
    try:
        text = base64.b64decode(raw, validate=False).decode("utf-8", "ignore")
    except (binascii.Error, ValueError):
        text = ""
    if "[id:" not in text and "[" not in text:
        text = raw
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
