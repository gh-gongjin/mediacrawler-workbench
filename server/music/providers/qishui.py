# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""汽水音乐：关键词搜索走公开目录接口，下载用真实浏览器嗅探音频地址。

官方 PC 接口（api.qishui.com/luna/...）要求字节系签名头，不带签名只返回空
body，因此搜索改走车载内容接口（api-vehicle.volcengine.com）的公开音乐目录。
下载优先解析分享页 HTML 里的 `_ROUTER_DATA`（自带音频地址与试听区间），
解析不到或只有试听片段时，再回落到「链接下载」的浏览器嗅探，用整理浏览器
profile 里的登录态抓播放器实际请求的音频流。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import httpx

from media_downloader.ffmpeg import ffprobe_path

from ..cookies import current_cookie_values
from ..types import MusicError

_AUDIO_SUFFIXES = (".m4a", ".mp3", ".flac", ".aac", ".ogg", ".wav")
_AUDIO_HINTS = ("/audio/", "mime_type=audio", "/music/", "audio_")
_SODA_HOSTS = ("music.douyin.com", "douyin.com", "iesdouyin.com")
_TITLE_SUFFIXES = ("- 汽水音乐", "-汽水音乐", "汽水音乐", "- QQ音乐", "-QQ音乐")
_CACHE_TTL = 1800

_SEARCH_URL = "https://api-vehicle.volcengine.com/v2/search/type"
_CONTENTS_URL = "https://api-vehicle.volcengine.com/v2/custom/contents"
_SEARCH_HEADERS = {
    "Accept": "application/json,text/plain,*/*",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
    ),
}
_SHARE_TRACK_URL = "https://music.douyin.com/qishui/share/track?track_id={}"
# 汽水公开目录以翻唱 / 片段为主，标题里带这些词的条目排在后面
_DERIVATIVE_HINTS = (
    ("伴奏", 70),
    ("纯音乐", 70),
    ("纯享", 60),
    ("消音", 70),
    ("karaoke", 70),
    ("ktv", 60),
    ("片段", 70),
    ("试听", 70),
    ("铃声", 70),
    ("翻唱", 60),
    ("cover", 45),
    ("慢摇", 60),
    ("慢三", 60),
    ("快三", 60),
    ("八音盒", 60),
    ("musicbox", 60),
    ("remix", 45),
    ("钢琴", 55),
    ("吉他", 50),
    ("尤克里里", 50),
    ("口琴", 50),
    ("古筝", 50),
    ("二胡", 50),
    ("器乐", 50),
    ("演奏", 45),
    ("前奏", 50),
    ("间奏", 60),
    ("高潮", 45),
    ("女声版", 45),
    ("男声版", 45),
    ("女生版", 45),
    ("男生版", 45),
    ("童声", 45),
    ("鬼畜", 80),
    ("恶搞", 80),
    ("串烧", 60),
    ("mashup", 50),
    ("medley", 50),
    ("dj", 45),
    ("live", 20),
    ("现场", 20),
    ("演唱会", 20),
    ("加速", 55),
    ("降速", 55),
    ("0.8x", 50),
    ("1.2x", 50),
    ("1.5x", 50),
    ("2.0x", 50),
)


def _looks_audio(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return path.endswith(_AUDIO_SUFFIXES) or any(hint in url.lower() for hint in _AUDIO_HINTS)


def _clean_title(raw: str) -> tuple[str, str]:
    title = (raw or "").strip()
    for suffix in _TITLE_SUFFIXES:
        if title.endswith(suffix):
            title = title[: -len(suffix)].strip()
    parts = [part.strip() for part in title.split(" - ") if part.strip()]
    if len(parts) >= 2:
        return parts[0], " / ".join(parts[1:])
    return title or "汽水音乐曲目", ""


def _duration_seconds(raw: Any) -> int:
    try:
        value = int(float(raw or 0))
    except (TypeError, ValueError):
        return 0
    # 公开目录里 duration 是秒、duration_ms 是毫秒，统一折算成秒
    return max(0, round(value / 1000)) if value > 10000 else max(0, value)


def _comparable(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)


def _derivative_penalty(title: str) -> int:
    lowered = str(title or "").lower()
    compact = _comparable(title)
    penalty = 0
    for hint, weight in _DERIVATIVE_HINTS:
        if hint.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(hint)}(?![a-z0-9])", lowered):
                penalty += weight
        elif hint in compact:
            penalty += weight
    return min(130, penalty)


def _search_score(
    title: str,
    artist: str,
    album: str,
    keyword: str,
    duration: int = 0,
    original: bool = False,
) -> float:
    """按歌名 / 歌手 / 专辑匹配度与版本质量排序。"""
    query = _comparable(keyword)
    if not query:
        return 0
    name = _comparable(title)
    singer = _comparable(artist)
    record = _comparable(album)
    score = 0.0
    if name == query:
        score += 200
    elif name.startswith(query):
        score += 150
    elif query in name:
        score += 110
    elif name and name in query and len(name) >= 2:
        score += 70
    if singer == query:
        score += 160
    elif query in singer:
        score += 110
    if record == query:
        score += 80
    elif query in record:
        score += 45
    for token in str(keyword or "").split():
        piece = _comparable(token)
        if len(piece) < 2:
            continue
        if piece in name:
            score += 28
        if piece in singer:
            score += 22
        if piece in record:
            score += 10
    if original:
        score += 18
    score -= _derivative_penalty(title)
    if duration:
        if duration < 60:
            score -= 80
        elif duration < 90:
            score -= 40
        elif duration >= 120:
            score += 8
    return score


def _track_id_from_url(url: str) -> str:
    path = urlsplit(url).path
    match = re.search(r"/track/([0-9A-Za-z]+)", path)
    if match:
        return match.group(1)
    query = parse_qs(urlsplit(url).query)
    return str((query.get("track_id") or [""])[0])


def _quality_from_file(ext: str) -> str:
    """汽水不给档位：无损按扩展名认，其余如实标成未知，不按扩展名猜 320K。"""
    suffix = (ext or "").lower().lstrip(".")
    return suffix if suffix in ("flac", "ape") else "unknown"


def probe_audio_meta(path: Path) -> dict[str, int]:
    """用 ffprobe 读真实时长与音频码率；工具缺失或读不出来就返回 0。"""
    probe = ffprobe_path()
    if not probe:
        return {}
    try:
        result = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=bit_rate:format=duration,bit_rate",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    try:
        payload = json.loads(result.stdout.decode("utf-8", "ignore") or "{}")
    except ValueError:
        return {}
    streams = payload.get("streams") or []
    stream = streams[0] if streams and isinstance(streams[0], dict) else {}
    fmt = payload.get("format") or {}
    try:
        duration = int(round(float(fmt.get("duration") or 0)))
    except (TypeError, ValueError):
        duration = 0
    bitrate = 0
    for raw in (stream.get("bit_rate"), fmt.get("bit_rate")):
        try:
            bitrate = int(int(raw) / 1000)
        except (TypeError, ValueError):
            continue
        if bitrate > 0:
            break
    return {"duration": max(0, duration), "bitrate": max(0, bitrate)}


def _guess_ext(content_type: str, url: str) -> str:
    lowered = (content_type or "").lower()
    if "flac" in lowered:
        return "flac"
    if "mpeg" in lowered:
        return "mp3"
    if "mp4" in lowered or "m4a" in lowered or "aac" in lowered:
        return "m4a"
    path = urlsplit(url).path.lower()
    for suffix in _AUDIO_SUFFIXES:
        if path.endswith(suffix):
            return suffix.lstrip(".")
    return "m4a"


class QishuiProvider:
    name = "soda"

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    async def search(self, keyword: str, page: int = 1, limit: int = 20) -> dict[str, Any]:
        keyword = (keyword or "").strip()
        if not keyword:
            raise MusicError("请输入歌名、歌手或链接")
        page = max(1, int(page or 1))
        limit = max(1, min(int(limit or 20), 50))
        # 公开目录单次可返回全部候选（实测一首歌 140~180 条），一次取全再本地排序分页
        params = {
            "keyword": keyword,
            "search_type": "music",
            "limit": 200,
            "real_offset": 0,
            "search_source": "qishui",
        }
        try:
            async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
                response = await client.get(_SEARCH_URL, params=params, headers=_SEARCH_HEADERS)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "汽水音乐搜索失败",
                detail="请检查网络后重试，也可以继续粘贴汽水音乐分享链接。",
                status_code=502,
            ) from exc

        raw_items = ((payload or {}).get("data") or {}).get("list") or []
        candidates: list[tuple[float, int, dict[str, Any]]] = []
        for index, raw in enumerate(raw_items):
            track = self._track_from_search(raw)
            if track is None:
                continue
            label = raw.get("qishui_label_info") or {}
            score = _search_score(
                track["title"],
                track["artist"],
                track["album"],
                keyword,
                duration=track["duration"],
                original=bool(label.get("is_original")),
            )
            candidates.append((score, index, track))
        matched = [item for item in candidates if item[0] > 0] or candidates
        matched.sort(key=lambda item: (-item[0], item[1]))

        start = (page - 1) * limit
        tracks = [self._remember(track) for _, _, track in matched[start : start + limit]]
        notice = "" if tracks else "汽水音乐没有返回匹配的歌曲，换个关键词或粘贴分享链接试试。"
        return {
            "platform": "soda",
            "keyword": keyword,
            "page": page,
            "total": len(matched),
            "tracks": tracks,
            "notice": notice,
        }

    @staticmethod
    def _track_from_search(raw: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        item_id = str(raw.get("item_id") or raw.get("id") or "").strip()
        title = str(raw.get("title") or raw.get("name") or "").strip()
        if not item_id or not title:
            return None
        author = raw.get("author_info") or raw.get("author") or {}
        album = raw.get("album_info") or raw.get("album") or {}
        label = raw.get("qishui_label_info") or {}
        return {
            "id": "",
            "platform": "soda",
            "songmid": item_id,
            "title": title,
            "artist": str(author.get("name") or raw.get("author_name") or ""),
            "album": str(album.get("name") or raw.get("album_name") or ""),
            "duration": _duration_seconds(raw.get("duration") or raw.get("duration_ms")),
            "vip": bool(label.get("only_vip_playable")),
            "cover": str(raw.get("cover_url") or raw.get("cover") or ""),
            "qualities": [],
            "max_quality": "",
            "url": _SHARE_TRACK_URL.format(item_id),
            "media_url": "",
            "headers": {},
            "size": 0,
        }

    async def fetch_share_track(self, url: str) -> dict[str, Any] | None:
        """解析分享页 HTML 里的 _ROUTER_DATA，拿到音频地址与试听区间。"""
        headers = {
            "User-Agent": _SEARCH_HEADERS["User-Agent"],
            "Accept": "text/html,application/xhtml+xml,*/*",
            "Referer": "https://music.douyin.com/",
        }
        try:
            async with httpx.AsyncClient(
                timeout=15.0, follow_redirects=True, trust_env=False
            ) as client:
                response = await client.get(url, headers=headers)
                response.raise_for_status()
                html = response.text
        except httpx.HTTPError:
            return None
        marker = re.search(r"_ROUTER_DATA\s*=\s*", html)
        if marker is None:
            return None
        try:
            payload, _ = json.JSONDecoder().raw_decode(html[marker.end() :])
        except ValueError:
            return None
        page = ((payload.get("loaderData") or {}).get("track_page") or {})
        audio = page.get("audioWithLyricsOption") or {}
        media_url = str(audio.get("url") or "")
        if not media_url:
            return None
        info = audio.get("trackInfo") or {}
        album = info.get("album") or {}
        artists = [
            str(item.get("name") or "")
            for item in (info.get("artists") or [])
            if isinstance(item, dict)
        ]
        try:
            duration = float(audio.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        if duration <= 0:
            duration = _duration_seconds(info.get("duration"))
        try:
            preview_start = float(audio.get("previewStart") or 0)
            preview_end = float(audio.get("previewEnd") or 0) or duration
        except (TypeError, ValueError):
            preview_start, preview_end = 0.0, duration
        full = duration <= 0 or preview_end - preview_start >= duration - 1
        return {
            "songmid": str(audio.get("track_id") or page.get("track_id") or ""),
            "title": str(audio.get("trackName") or info.get("name") or "").strip(),
            "artist": str(audio.get("artistName") or "")
            or " / ".join(name for name in artists if name),
            "album": str(album.get("name") or ""),
            "duration": int(round(duration)),
            "cover": str(audio.get("coverURL") or ""),
            "media_url": media_url,
            "full": full,
            # 只给片段时把区间长度记下来，试听界面要如实标「试听 N 秒」
            "preview_seconds": 0 if full else int(round(max(0.0, preview_end - preview_start))),
            "headers": {
                "User-Agent": _SEARCH_HEADERS["User-Agent"],
                "Referer": "https://music.douyin.com/",
                "Accept": "*/*",
            },
        }

    async def _fetch_lyric(self, item_id: str) -> str:
        """公开目录详情里带 LRC 原文；拿不到歌词不影响下载。"""
        item_id = str(item_id or "").strip()
        if not item_id:
            return ""
        params = {
            "sources": "qishui",
            "need_author": "true",
            "need_album": "true",
            "need_ugc": "true",
            "need_stat": "true",
            "item_ids": item_id,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
                response = await client.get(
                    _CONTENTS_URL, params=params, headers=_SEARCH_HEADERS
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return ""
        items = ((payload or {}).get("data") or {}).get("list") or []
        if not items or not isinstance(items[0], dict):
            return ""
        info = items[0].get("lyric_info") or items[0].get("lyric") or {}
        lyric = str(info.get("lyric_text") or info.get("content") or info.get("lyric") or "")
        return lyric if lyric.strip() else ""

    async def login_state(self) -> dict[str, Any]:
        values = await current_cookie_values(
            ("sessionid", "sessionid_ss", "passport_csrf_token"),
            "douyin.com",
            active_browser_only=True,
        )
        logged_in = bool(values.get("sessionid") or values.get("sessionid_ss"))
        return {"logged_in": logged_in, "account": ""}

    def _remember(self, track: dict[str, Any]) -> dict[str, Any]:
        track_id = hashlib.sha1(
            f"{track.get('url')}|{track.get('media_url')}".encode()
        ).hexdigest()[:16]
        track["id"] = track_id
        self._cache[track_id] = (time.time(), track)
        return track

    def hydrate(self, track: dict[str, Any]) -> dict[str, Any]:
        cached = self._cache.get(str(track.get("id") or ""))
        if cached and time.time() - cached[0] <= _CACHE_TTL:
            return cached[1]
        raise MusicError("解析结果已过期，请重新粘贴链接解析", status_code=410)

    async def resolve(self, url: str) -> dict[str, Any]:
        target = (url or "").strip()
        host = (urlsplit(target).hostname or "").lower()
        if not any(host == item or host.endswith(f".{item}") for item in _SODA_HOSTS):
            raise MusicError("无法识别的汽水音乐链接", detail="请粘贴 music.douyin.com 的歌曲或分享链接")

        share = await self.fetch_share_track(target)
        if share is not None:
            track = self._remember(self._track_from_share(target, share))
        else:
            sniffed = await self._sniff_audio(target)
            page_meta = sniffed["page_meta"]
            title, artist = _clean_title(str(page_meta.get("title") or ""))
            try:
                duration = int(float(page_meta.get("duration") or 0))
            except (TypeError, ValueError):
                duration = 0
            track = self._remember(
                {
                    "platform": "soda",
                    "songmid": _track_id_from_url(target),
                    "title": title,
                    "artist": artist,
                    "album": "",
                    "duration": max(0, duration),
                    "vip": False,
                    "cover": str(page_meta.get("image") or ""),
                    "qualities": [],
                    "max_quality": "",
                    "url": target,
                    "media_url": sniffed["media_url"],
                    "headers": sniffed["headers"],
                    "size": sniffed["size"],
                }
            )
        return {
            "platform": "soda",
            "kind": "song",
            "title": track["title"],
            "artist": track["artist"],
            "cover": track["cover"],
            "url": target,
            "total": 1,
            "tracks": [track],
        }

    @staticmethod
    def _track_from_share(target: str, share: dict[str, Any]) -> dict[str, Any]:
        """分享页只有试听片段时先不落音频地址，下载时再用登录态嗅探整首。"""
        playable = bool(share.get("full"))
        return {
            "platform": "soda",
            "songmid": str(share.get("songmid") or _track_id_from_url(target)),
            "title": str(share.get("title") or "汽水音乐曲目"),
            "artist": str(share.get("artist") or ""),
            "album": str(share.get("album") or ""),
            "duration": int(share.get("duration") or 0),
            "vip": False,
            "cover": str(share.get("cover") or ""),
            "qualities": [],
            "max_quality": "",
            "url": target,
            "media_url": str(share.get("media_url") or "") if playable else "",
            "headers": dict(share.get("headers") or {}) if playable else {},
            "size": 0,
        }

    async def _sniff_audio(self, target: str) -> dict[str, Any]:
        """打开分享页，抓播放器实际请求的音频地址与请求头。"""
        from api.services.link_download import link_download_manager

        try:
            media_items, cookies, user_agent, page_meta = await link_download_manager.sniff_media(
                target
            )
        except Exception as exc:  # noqa: BLE001 - 嗅探异常统一转成业务错误
            raise MusicError(
                "汽水音乐页面解析失败",
                detail="请稍后重试，或重新粘贴链接再解析。",
                status_code=502,
            ) from exc

        candidates = [item for item in media_items if item.kind == "direct"]
        audio_candidates = [item for item in candidates if _looks_audio(item.url)]
        if not audio_candidates:
            audio_candidates = await self._probe_audio(candidates)
        if not audio_candidates:
            raise MusicError(
                "没有在该页面找到音频",
                detail="汽水音乐页面可能需要登录，或链接不是歌曲详情页。",
                status_code=404,
            )

        audio_candidates.sort(key=lambda item: item.size or 0, reverse=True)
        best = audio_candidates[0]
        headers = {
            "User-Agent": user_agent or "Mozilla/5.0",
            "Referer": target,
            "Accept": "*/*",
        }
        cookie_header = self._cookie_header(best.url, cookies)
        if cookie_header:
            headers["Cookie"] = cookie_header
        return {
            "media_url": best.url,
            "headers": headers,
            "size": best.size or 0,
            "page_meta": page_meta or {},
        }

    @staticmethod
    def _cookie_header(url: str, cookies: list[dict[str, Any]]) -> str:
        host = (urlsplit(url).hostname or "").lower()
        picked: list[str] = []
        for cookie in cookies or []:
            name = str(cookie.get("name") or "")
            domain = str(cookie.get("domain") or "").lstrip(".").lower()
            if not name or not domain:
                continue
            if host == domain or host.endswith("." + domain):
                picked.append(f"{name}={cookie.get('value') or ''}")
        return "; ".join(picked)

    @staticmethod
    async def _probe_audio(candidates: list[Any]) -> list[Any]:
        keep: list[Any] = []
        async with httpx.AsyncClient(
            timeout=10.0, follow_redirects=True, trust_env=False
        ) as client:
            for item in candidates[:6]:
                try:
                    response = await client.head(item.url)
                    content_type = str(response.headers.get("content-type") or "")
                    if content_type.lower().startswith("audio/"):
                        keep.append(item)
                except httpx.HTTPError:
                    continue
        return keep

    async def _ensure_media(self, track: dict[str, Any]) -> None:
        """补齐音频地址：分享页 SSR 优先，拿不到完整音轨再回落浏览器嗅探。"""
        if str(track.get("media_url") or ""):
            return
        target = str(track.get("url") or "")
        share = await self.fetch_share_track(target) if target else None
        if share is not None:
            self._merge_share(track, share)
            if share.get("full"):
                return
        try:
            sniffed = await self._sniff_audio(target)
        except MusicError:
            if share is not None:
                # 分享页明确给了试听区间，嗅探也拿不到整首时，问题就是权限而不是网络
                raise MusicError(
                    "当前账号没有完整播放权限",
                    detail="汽水音乐只返回了试听片段，请确认登录账号是否可以完整播放这首歌。",
                    status_code=403,
                ) from None
            raise
        track["media_url"] = sniffed["media_url"]
        track["headers"] = sniffed["headers"]
        if not track.get("size"):
            track["size"] = sniffed["size"]
        if not track.get("duration"):
            try:
                track["duration"] = int(float(sniffed["page_meta"].get("duration") or 0))
            except (TypeError, ValueError):
                track["duration"] = 0

    @staticmethod
    def _merge_share(track: dict[str, Any], share: dict[str, Any]) -> None:
        for key in ("songmid", "title", "artist", "album", "cover"):
            if not str(track.get(key) or ""):
                track[key] = str(share.get(key) or "")
        if not track.get("duration"):
            track["duration"] = int(share.get("duration") or 0)
        if share.get("full"):
            track["media_url"] = str(share.get("media_url") or "")
            track["headers"] = dict(share.get("headers") or {})

    async def preview_url(self, track: dict[str, Any]) -> dict[str, Any]:
        """试听直链：只读分享页 SSR 里的音频地址，不启动浏览器嗅探。

        嗅探要拉起一个真实浏览器，点一下播放等三秒不可接受；分享页拿不到整首时
        直接把片段地址给出去并标成 ``clip``，让用户先听上，要整首再走下载。
        """
        item_id = str(track.get("songmid") or track.get("id") or "").strip()
        target = str(track.get("url") or "") or _SHARE_TRACK_URL.format(item_id)
        if not item_id and not target:
            raise MusicError(
                "缺少汽水曲目标识",
                detail="试听需要曲目 id，请重新搜索后再点播放。",
            )
        share = await self.fetch_share_track(target)
        if not share or not share.get("media_url"):
            raise MusicError(
                "汽水没有返回试听地址",
                detail="分享页没带音频地址，试听暂时不可用；可以先直接下载这首。",
                status_code=502,
            )
        return {
            "url": str(share.get("media_url") or ""),
            "headers": dict(share.get("headers") or {}),
            "clip": not bool(share.get("full")),
            "seconds": int(share.get("preview_seconds") or 0),
            "quality": "",
        }

    async def download_track(
        self,
        track: dict[str, Any],
        target_dir: Path,
        stem: str,
        on_progress: Callable[[dict[str, Any]], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        # 搜索结果只有曲目元数据，真正下载时再解析分享页 / 嗅探音频地址
        await self._ensure_media(track)
        media_url = str(track.get("media_url") or "")
        headers = dict(track.get("headers") or {})
        temp_path = target_dir / f"{stem}.part"
        final_path: Path | None = None
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(60.0, connect=20.0),
                follow_redirects=True,
                trust_env=False,
            ) as client:
                async with client.stream("GET", media_url, headers=headers) as response:
                    response.raise_for_status()
                    ext = _guess_ext(response.headers.get("content-type", ""), media_url)
                    final_path = target_dir / f"{stem}.{ext}"
                    total = int(response.headers.get("content-length") or 0)
                    downloaded = 0
                    with open(temp_path, "wb") as handle:
                        async for chunk in response.aiter_bytes(64 * 1024):
                            if cancelled():
                                raise MusicError("已取消下载")
                            handle.write(chunk)
                            downloaded += len(chunk)
                            on_progress(
                                {
                                    "status": "downloading",
                                    "downloaded_bytes": downloaded,
                                    "total_bytes": total or None,
                                }
                            )
            temp_path.replace(final_path)
        except MusicError:
            temp_path.unlink(missing_ok=True)
            raise
        except httpx.HTTPError as exc:
            temp_path.unlink(missing_ok=True)
            raise MusicError(
                "汽水音乐音频下载失败",
                detail="请检查网络后重试；如果一直失败，可以重新解析该曲目后再下载。",
                status_code=502,
            ) from exc

        ext = final_path.suffix.lstrip(".") if final_path else "m4a"
        probed = (
            await asyncio.to_thread(probe_audio_meta, final_path)
            if final_path is not None
            else {}
        )
        expected = int(track.get("duration") or 0)
        actual = int(probed.get("duration") or 0)
        if expected >= 60 and 0 < actual < expected * 0.8:
            # 没有完整播放权限时页面只发试听片段，不能当整首存下来
            if final_path is not None:
                final_path.unlink(missing_ok=True)
            raise MusicError(
                "当前账号没有完整播放权限",
                detail="汽水音乐只返回了试听片段，请确认登录账号是否可以完整播放这首歌。",
                status_code=403,
            )
        lyrics = await self._fetch_lyric(str(track.get("songmid") or ""))
        return {
            "path": str(final_path or ""),
            "ext": ext,
            "quality": _quality_from_file(ext),
            "bitrate": int(probed.get("bitrate") or 0),
            "lyrics": lyrics,
            "cover": str(track.get("cover") or ""),
            "title": str(track.get("title") or ""),
            "artist": str(track.get("artist") or ""),
            "album": str(track.get("album") or ""),
            "duration": actual or expected,
            "format_id": "",
        }
