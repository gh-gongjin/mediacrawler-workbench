# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""QQ 音乐：搜索、链接解析与 yt-dlp 下载。

搜索走 ``client_search_cp``（匿名可用）；下载走 yt-dlp 的 qqmusic 提取器，
必须带上整理浏览器里的 ``uin / qqmusic_key / fqm_pvqid``。
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import httpx
import yt_dlp
from yt_dlp.utils import DownloadError

from tools import utils

from ..types import (
    QQ_FORMAT_CHAINS,
    MusicDownloadCancelled,
    MusicError,
    max_quality,
    quality_from_format_id,
)
from ..cookies import current_cookie_values
from ._stream import PREVIEW_BYTES_PER_SECOND, probe_stream_size

SEARCH_URL = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
MUSICU_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
DETAIL_URL = "https://y.qq.com/n/ryqq/songDetail/{mid}"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://y.qq.com/",
}

_URL_PATTERNS: list[tuple[str, str]] = [
    (r"y\.qq\.com/n/ryqq/songDetail/([0-9A-Za-z]+)", "song"),
    (r"y\.qq\.com/n/ryqq/playlist/(\d+)", "playlist"),
    (r"y\.qq\.com/n/ryqq/albumDetail/([0-9A-Za-z]+)", "album"),
    (r"y\.qq\.com/n/ryqq/toplist/(\d+)", "toplist"),
    (r"y\.qq\.com/n/ryqq/singer/([0-9A-Za-z]+)", "singer"),
]

# 微信扫码登录只有 wxuin，没有 QQ 号 uin；登录凭证是 qqmusic_key / qm_keyst
_LOGIN_COOKIES = ("uin", "wxuin", "qqmusic_key", "qm_keyst", "fqm_pvqid")

# 试听档位：一次请求把整曲各档位和平台的试听流一起问出来，按顺序取第一个有地址的。
# RS02 是 QQ 音乐自带的试听流（实测 60 秒、128K、不带 cookie 也能取），放在最后当兜底。
_PREVIEW_TIERS = (
    ("F000", ".flac", "flac"),
    ("M800", ".mp3", "mp3_320"),
    ("M500", ".mp3", "mp3_128"),
    ("C400", ".m4a", "aac"),
    ("RS02", ".mp3", "mp3_128"),
)
_PREVIEW_CLIP_PREFIX = "RS02"
# vkey 接口要求带 guid；固定值即可，平台只拿它做设备区分
_PREVIEW_GUID = "10000"
# songmid -> 音频文件名 mid 的进程内缓存：同一首会连点好几次播放
_MEDIA_MID_CACHE_LIMIT = 512

_STREAM_SUFFIXES = (".m4a", ".mp3", ".flac", ".ape", ".aac", ".ogg", ".wav")
# vkey 地址按文件名前缀标音质：F000=FLAC、A000=APE、M800=320K、M500=128K、C400=AAC
_STREAM_QUALITY_PREFIXES = (
    ("F000", "flac"),
    ("A000", "ape"),
    ("M800", "mp3_320"),
    ("M500", "mp3_128"),
    ("C400", "aac"),
)


def _stream_quality(url: str, ext: str = "") -> str:
    name = Path(urlsplit(url).path).name.upper()
    for prefix, quality in _STREAM_QUALITY_PREFIXES:
        if name.startswith(prefix):
            return quality
    return quality_from_format_id(None, ext)


def _guess_ext(content_type: str, url: str) -> str:
    lowered = (content_type or "").lower()
    if "flac" in lowered:
        return "flac"
    if "ape" in lowered:
        return "ape"
    if "mpeg" in lowered or "mp3" in lowered:
        return "mp3"
    if "mp4" in lowered or "m4a" in lowered or "aac" in lowered:
        return "m4a"
    suffix = Path(urlsplit(url).path).suffix.lower()
    if suffix in _STREAM_SUFFIXES:
        return suffix.lstrip(".")
    return "m4a"


def _cover_url(album_mid: str, size: int = 500) -> str:
    if not album_mid:
        return ""
    return f"https://y.gtimg.cn/music/photo_new/T002R{size}x{size}M000{album_mid}.jpg"


def _singer_names(song: dict[str, Any]) -> list[str]:
    names = []
    for singer in song.get("singer") or []:
        if isinstance(singer, dict) and singer.get("name"):
            names.append(str(singer["name"]))
    return names


def _song_qualities(song: dict[str, Any]) -> list[str]:
    qualities: list[str] = []
    if int(song.get("size128") or 0) > 0:
        qualities.append("mp3_128")
    if int(song.get("size320") or 0) > 0:
        qualities.append("mp3_320")
    if int(song.get("sizeape") or 0) > 0:
        qualities.append("ape")
    if int(song.get("sizeflac") or 0) > 0:
        qualities.append("flac")
    return qualities


def _song_from_search(song: dict[str, Any]) -> dict[str, Any]:
    song_mid = str(song.get("songmid") or "")
    album_mid = str(song.get("albummid") or "")
    pay = song.get("pay") or {}
    qualities = _song_qualities(song)
    return {
        "id": song_mid,
        "songmid": song_mid,
        "platform": "qq",
        "title": str(song.get("songname") or ""),
        "artist": " / ".join(_singer_names(song)),
        "album": str(song.get("albumname") or ""),
        "duration": int(song.get("interval") or 0),
        "vip": int(pay.get("payplay") or 0) == 1,
        "cover": _cover_url(album_mid),
        "qualities": qualities,
        "max_quality": max_quality(qualities),
        "url": DETAIL_URL.format(mid=song_mid) if song_mid else "",
    }


def _song_from_detail(info: dict[str, Any]) -> dict[str, Any]:
    song_mid = str(info.get("mid") or info.get("songmid") or "")
    album = info.get("album") or {}
    album_mid = str(album.get("mid") or "")
    singers = info.get("singer") or []
    if isinstance(singers, dict):
        singers = [singers]
    qualities: list[str] = []
    file_info = info.get("file") or {}
    for key, quality in (
        ("size_128mp3", "mp3_128"),
        ("size_320mp3", "mp3_320"),
        ("size_ape", "ape"),
        ("size_flac", "flac"),
    ):
        if int(file_info.get(key) or 0) > 0:
            qualities.append(quality)
    pay = info.get("pay") or {}
    return {
        "id": song_mid,
        "songmid": song_mid,
        "platform": "qq",
        "title": str(info.get("title") or info.get("name") or ""),
        "artist": " / ".join(
            str(item.get("name")) for item in singers if isinstance(item, dict) and item.get("name")
        ),
        "album": str(album.get("title") or album.get("name") or ""),
        "duration": int(info.get("interval") or 0),
        "vip": int(pay.get("pay_play") or pay.get("payplay") or 0) == 1,
        "cover": _cover_url(album_mid),
        "qualities": qualities,
        "max_quality": max_quality(qualities),
        "url": DETAIL_URL.format(mid=song_mid) if song_mid else "",
    }


def _song_from_playlist(song: dict[str, Any], album_name: str = "") -> dict[str, Any]:
    song_mid = str(song.get("songmid") or "")
    album_mid = str(song.get("albummid") or "")
    qualities: list[str] = []
    for key, quality in (
        ("size128", "mp3_128"),
        ("size320", "mp3_320"),
        ("sizeape", "ape"),
        ("sizeflac", "flac"),
    ):
        if int(song.get(key) or 0) > 0:
            qualities.append(quality)
    pay = song.get("pay") or {}
    return {
        "id": song_mid,
        "songmid": song_mid,
        "platform": "qq",
        "title": str(song.get("songname") or song.get("name") or ""),
        "artist": " / ".join(_singer_names(song)),
        "album": str(song.get("albumname") or album_name or ""),
        "duration": int(song.get("interval") or 0),
        "vip": int(pay.get("payplay") or 0) == 1,
        "cover": _cover_url(album_mid),
        "qualities": qualities,
        "max_quality": max_quality(qualities),
        "url": DETAIL_URL.format(mid=song_mid) if song_mid else "",
    }


def _strip_jsonp(text: str) -> Any:
    body = text.strip()
    match = re.match(r"^[\w$.]+\((.*)\)\s*;?\s*$", body, re.S)
    if match:
        body = match.group(1)
    return json.loads(body)


class QQMusicProvider:
    name = "qq"

    def __init__(self) -> None:
        self._login_cache: tuple[float, dict[str, Any]] | None = None
        self._media_mid_cache: dict[str, str] = {}

    @staticmethod
    def _client() -> httpx.AsyncClient:
        # trust_env=False：Windows 上 NO_PROXY 含 [::1] 时 httpx 解析代理表会抛
        # InvalidURL，音乐接口本身也不需要走代理。
        return httpx.AsyncClient(
            headers=BASE_HEADERS, timeout=20.0, follow_redirects=True, trust_env=False
        )

    async def search(self, keyword: str, page: int = 1, limit: int = 20) -> dict[str, Any]:
        keyword = keyword.strip()
        if not keyword:
            raise MusicError("请输入歌名、歌手或链接")
        params = {"p": max(1, page), "n": max(1, min(limit, 50)), "w": keyword, "format": "json"}
        try:
            async with self._client() as client:
                response = await client.get(
                    SEARCH_URL, params=params, headers={"Cookie": "uin=0"}
                )
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "QQ 音乐搜索失败", detail="请检查网络后重试。", status_code=502
            ) from exc
        song_data = (data.get("data") or {}).get("song") or {}
        tracks = [_song_from_search(item) for item in song_data.get("list") or []]
        tracks = [item for item in tracks if item["songmid"]]
        return {
            "platform": "qq",
            "keyword": keyword,
            "page": page,
            "total": int(song_data.get("totalnum") or len(tracks)),
            "tracks": tracks,
        }

    async def resolve(self, url: str) -> dict[str, Any]:
        target = (url or "").strip()
        for pattern, kind in _URL_PATTERNS:
            match = re.search(pattern, target)
            if not match:
                continue
            item_id = match.group(1)
            if kind == "song":
                return await self._resolve_song(item_id, target)
            if kind == "playlist":
                return await self._resolve_playlist(item_id, target)
            if kind == "album":
                return await self._resolve_album(item_id, target)
            if kind == "toplist":
                return await self._resolve_toplist(item_id, target)
            if kind == "singer":
                return await self._resolve_singer(item_id, target)
        raise MusicError(
            "无法识别的 QQ 音乐链接",
            detail="支持歌曲、歌单、专辑、排行榜与歌手页链接（y.qq.com）",
        )

    async def _resolve_song(self, song_mid: str, url: str) -> dict[str, Any]:
        payload = {
            "comm": {"cv": 0, "ct": 24, "format": "json", "uin": 0},
            "detail": {
                "module": "music.pf_song_detail_svr",
                "method": "get_song_detail_yqq",
                "param": {"song_mid": song_mid, "song_type": 0},
            },
        }
        try:
            async with self._client() as client:
                response = await client.post(MUSICU_URL, json=payload)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "QQ 音乐歌曲解析失败", detail="请稍后重试，或重新粘贴链接再解析。", status_code=502
            ) from exc
        info = ((data.get("detail") or {}).get("data") or {}).get("track_info") or {}
        if not info:
            raise MusicError("没有取到歌曲信息，链接可能已失效", status_code=404)
        track = _song_from_detail(info)
        return {
            "platform": "qq",
            "kind": "song",
            "title": track["title"],
            "artist": track["artist"],
            "cover": track["cover"],
            "url": url,
            "total": 1,
            "tracks": [track],
        }

    async def _resolve_playlist(self, playlist_id: str, url: str) -> dict[str, Any]:
        params = {
            "type": 1,
            "json": 1,
            "utf8": 1,
            "onlysong": 0,
            "disstid": playlist_id,
        }
        try:
            async with self._client() as client:
                response = await client.get(
                    "https://i.y.qq.com/qzone-music/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg",
                    params=params,
                    headers={"Referer": url},
                )
                response.raise_for_status()
                data = _strip_jsonp(response.text)
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "歌单解析失败", detail="请稍后重试，或重新粘贴链接再解析。", status_code=502
            ) from exc
        playlists = data.get("cdlist") or []
        if not playlists:
            raise MusicError("没有取到歌单信息，链接可能已失效", status_code=404)
        playlist = playlists[0]
        tracks = [
            _song_from_playlist(item)
            for item in playlist.get("songlist") or []
            if item.get("songmid")
        ]
        return {
            "platform": "qq",
            "kind": "playlist",
            "title": str(playlist.get("dissname") or "QQ音乐歌单"),
            "artist": "",
            "cover": str(playlist.get("logo") or (tracks[0]["cover"] if tracks else "")),
            "url": url,
            "total": len(tracks),
            "tracks": tracks,
        }

    async def _resolve_album(self, album_mid: str, url: str) -> dict[str, Any]:
        params = {"albummid": album_mid, "format": "json"}
        try:
            async with self._client() as client:
                response = await client.get(
                    "https://i.y.qq.com/v8/fcg-bin/fcg_v8_album_info_cp.fcg", params=params
                )
                response.raise_for_status()
                data = (response.json() or {}).get("data") or {}
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "专辑解析失败", detail="请稍后重试，或重新粘贴链接再解析。", status_code=502
            ) from exc
        if not data:
            raise MusicError("没有取到专辑信息，链接可能已失效", status_code=404)
        album_name = str(data.get("name") or "QQ音乐专辑")
        tracks = [
            _song_from_playlist(item, album_name)
            for item in data.get("list") or []
            if item.get("songmid")
        ]
        return {
            "platform": "qq",
            "kind": "album",
            "title": album_name,
            "artist": str(data.get("singername") or ""),
            "cover": _cover_url(album_mid),
            "url": url,
            "total": len(tracks),
            "tracks": tracks,
        }

    async def _resolve_toplist(self, top_id: str, url: str) -> dict[str, Any]:
        params = {"type": "toplist", "topid": top_id, "format": "json"}
        try:
            async with self._client() as client:
                response = await client.get(
                    "https://i.y.qq.com/v8/fcg-bin/fcg_v8_toplist_cp.fcg",
                    params=params,
                    headers={"Referer": url},
                )
                response.raise_for_status()
                data = response.json() or {}
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "排行榜解析失败", detail="请稍后重试，或重新粘贴链接再解析。", status_code=502
            ) from exc
        tracks = [
            _song_from_playlist(item.get("data") or {})
            for item in data.get("songlist") or []
            if (item.get("data") or {}).get("songmid")
        ]
        if not tracks:
            raise MusicError("没有取到排行榜内容，链接可能已失效", status_code=404)
        top_info = data.get("topinfo") or {}
        return {
            "platform": "qq",
            "kind": "toplist",
            "title": str(top_info.get("ListName") or "QQ音乐排行榜"),
            "artist": "",
            "cover": tracks[0]["cover"],
            "url": url,
            "total": len(tracks),
            "tracks": tracks,
        }

    async def _resolve_singer(self, singer_mid: str, url: str) -> dict[str, Any]:
        payload = {
            "comm": {"cv": 0, "ct": 24, "format": "json", "uin": 0},
            "singer": {
                "module": "music.web_singer_info_svr",
                "method": "get_singer_detail_info",
                "param": {"sort": 5, "singermid": singer_mid, "sin": 0, "num": 100},
            },
        }
        try:
            async with self._client() as client:
                response = await client.post(MUSICU_URL, json=payload)
                response.raise_for_status()
                data = response.json() or {}
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "歌手页解析失败", detail="请稍后重试，或重新粘贴链接再解析。", status_code=502
            ) from exc
        singer_data = ((data.get("singer") or {}).get("data") or {})
        tracks = [
            _song_from_playlist(item)
            for item in singer_data.get("songlist") or []
            if item.get("songmid")
        ]
        if not tracks:
            raise MusicError("没有取到歌手歌曲，链接可能已失效", status_code=404)
        return {
            "platform": "qq",
            "kind": "singer",
            "title": str(singer_data.get("singer_name") or tracks[0]["artist"] or "QQ音乐歌手"),
            "artist": str(singer_data.get("singer_name") or tracks[0]["artist"]),
            "cover": tracks[0]["cover"],
            "url": url,
            "total": len(tracks),
            "tracks": tracks,
        }

    async def login_state(self) -> dict[str, Any]:
        values = await current_cookie_values(_LOGIN_COOKIES, "qq.com")
        uin = (values.get("uin") or values.get("wxuin") or "").strip()
        key = (values.get("qqmusic_key") or values.get("qm_keyst") or "").strip()
        logged_in = bool(uin.strip("0") and key)
        account = ""
        if uin and len(uin) > 4:
            account = f"{uin[:2]}***{uin[-2:]}"
        return {"logged_in": logged_in, "account": account}

    def download_track(
        self,
        track: dict[str, Any],
        quality: str,
        target_dir,
        stem: str,
        cookie_path,
        on_progress: Callable[[dict[str, Any]], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        def hook(status: dict[str, Any]) -> None:
            if cancelled():
                raise MusicDownloadCancelled()
            on_progress(status)

        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "format": QQ_FORMAT_CHAINS.get(quality, QQ_FORMAT_CHAINS["auto"]),
            "outtmpl": {"default": str(target_dir / f"{stem}.%(ext)s")},
            "windowsfilenames": True,
            "noplaylist": True,
            "retries": 2,
            "fragment_retries": 2,
            "socket_timeout": 30,
            "progress_hooks": [hook],
        }
        if cookie_path is not None:
            options["cookiefile"] = str(cookie_path)
        proxy = _download_proxy()
        if proxy:
            options["proxy"] = proxy
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(track["url"], download=True)
                path = ydl.prepare_filename(info)
        except MusicDownloadCancelled:
            raise
        except DownloadError as exc:
            message = str(exc)
            if "registered users" in message or "log in" in message.lower():
                raise MusicError(
                    "会员曲目下载失败",
                    detail="当前登录方式只能下载普通曲目，会员曲目请改用 QQ 扫码登录后再试。",
                    status_code=401,
                    allow_official_player=True,
                ) from exc
            if "No video formats found" in message:
                # 平台对会员 / 数字专辑曲目不返回音频地址，底层只会报「没有可用格式」
                if track.get("vip"):
                    raise MusicError(
                        "会员曲目下载失败",
                        detail=(
                            "这首是会员或数字专辑曲目，QQ 音乐没有向当前账号返回下载地址。"
                            "请先在 QQ 音乐客户端确认该账号有没有这首曲目的播放与下载权限。"
                        ),
                        status_code=403,
                        allow_official_player=True,
                    ) from exc
                raise MusicError(
                    "歌曲下载失败",
                    detail="QQ 音乐没有返回可下载地址，可能受版权或会员限制。可以换一首或重新搜索后再试。",
                    status_code=502,
                    allow_official_player=True,
                ) from exc
            raise MusicError(
                "歌曲下载失败",
                detail="请稍后重试；如果一直失败，可以重新搜索后再下载。",
                status_code=502,
            ) from exc

        subtitles = info.get("subtitles") or {}
        origin = (subtitles.get("origin") or [{}])[0]
        return {
            "path": path,
            "ext": str(info.get("ext") or ""),
            "quality": quality_from_format_id(info.get("format_id"), info.get("ext") or ""),
            "bitrate": int(info.get("abr") or 0),
            "lyrics": str(origin.get("data") or ""),
            "cover": str(info.get("thumbnail") or ""),
            "title": str(info.get("title") or track.get("title") or ""),
            "artist": " / ".join(info.get("creators") or []) or str(track.get("artist") or ""),
            "album": str(info.get("album") or track.get("album") or ""),
            "duration": int(info.get("duration") or track.get("duration") or 0),
            "format_id": str(info.get("format_id") or ""),
        }

    async def download_track_async(
        self,
        track: dict[str, Any],
        quality: str,
        target_dir: Path,
        stem: str,
        cookie_path,
        on_progress: Callable[[dict[str, Any]], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        """先走常规下载；平台明确不给音频地址时，再用官方播放器取一次流。"""
        try:
            return await asyncio.to_thread(
                self.download_track,
                track,
                quality,
                target_dir,
                stem,
                cookie_path,
                on_progress,
                cancelled,
            )
        except MusicError as exc:
            if not exc.allow_official_player or cancelled():
                raise
            utils.logger.info(f"[Music] QQ 常规下载失败，改用官方播放器取流：{exc.message}")
            try:
                return await self._download_from_official_player(
                    track, target_dir, stem, on_progress, cancelled
                )
            except MusicDownloadCancelled:
                raise
            except MusicError as fallback_exc:
                utils.logger.info(
                    f"[Music] QQ 官方播放器取流失败：{fallback_exc.message} {fallback_exc.detail}"
                )
                raise exc from fallback_exc

    async def preview_url(self, track: dict[str, Any]) -> dict[str, Any]:
        """试听直链：问官方 vkey 接口一次拿齐各档位，不走 yt-dlp、不落盘。

        必须带账号区那份**真实登录态**：会员曲目在非会员账号上整曲档位一律回
        ``result=104003``（无权限），但平台仍会给一条 ``RS02`` 试听流（实测 60 秒），
        用它就能做到「先听，觉得可以再下载」，而不是把「已登录」的用户赶去登录。
        连试听流都没有时如实报错，并把「没登录」和「已登录但这首不可播」分开说。
        """
        mid = str(track.get("songmid") or track.get("id") or "").strip()
        if not mid:
            raise MusicError(
                "缺少 QQ 音乐曲目标识",
                detail="试听需要曲目 mid，请重新搜索后再点播放。",
            )
        values = await current_cookie_values(_LOGIN_COOKIES, "qq.com")
        uin = (values.get("uin") or values.get("wxuin") or "").strip("0")
        cookie_header = "; ".join(
            f"{name}={value}" for name, value in sorted(values.items()) if value
        )
        clips = await self._preview_urls(mid, uin, cookie_header)
        for prefix, _ext, quality in _PREVIEW_TIERS:
            media_url = clips.get(prefix) or ""
            if not media_url:
                continue
            clip = prefix == _PREVIEW_CLIP_PREFIX
            seconds = 0
            if clip:
                # 试听流长度不定（多数是 60 秒），按总字节数换算，别把「试听 60 秒」写死
                size = await probe_stream_size(media_url, {"User-Agent": USER_AGENT})
                seconds = int(round(size / PREVIEW_BYTES_PER_SECOND)) if size > 0 else 0
            return {
                "url": media_url,
                "headers": {
                    "User-Agent": USER_AGENT,
                    "Referer": "https://y.qq.com/",
                    "Accept": "*/*",
                },
                "clip": clip,
                "seconds": seconds,
                "quality": quality,
            }
        raise self._preview_error(uin)

    async def _preview_urls(self, mid: str, uin: str, cookie_header: str) -> dict[str, str]:
        """问 vkey 接口拿到「文件名前缀 -> 完整地址」，只保留有 purl 的档位。"""
        # filename 里的 mid 必须是音频文件名 mid：会员曲 / 重制版本的 songmid 与它不同，
        # 用 songmid 拼出来的地址 vkey 照给 purl，CDN 却回 404 file not exist
        file_mid = await self._media_mid(mid)
        names = [f"{prefix}{file_mid}{ext}" for prefix, ext, _quality in _PREVIEW_TIERS]
        payload = {
            "comm": {"uin": uin, "format": "json", "ct": 24, "cv": 0},
            "req_0": {
                "module": "vkey.GetVkeyServer",
                "method": "CgiGetVkey",
                "param": {
                    "guid": _PREVIEW_GUID,
                    "songmid": [mid] * len(names),
                    "songtype": [0] * len(names),
                    "filename": names,
                    "uin": uin,
                    "loginflag": 1 if uin else 0,
                    "platform": "20",
                },
            },
        }
        headers = {**BASE_HEADERS, "Content-Type": "application/json"}
        if cookie_header:
            headers["Cookie"] = cookie_header
        try:
            async with self._client() as client:
                response = await client.post(MUSICU_URL, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "QQ 音乐试听解析失败", detail="请检查网络后重试。", status_code=502
            ) from exc
        req = (data or {}).get("req_0") or {}
        body = req.get("data") or {}
        host = str((body.get("sip") or [""])[0] or "")
        found: dict[str, str] = {}
        for row in body.get("midurlinfo") or []:
            if not isinstance(row, dict):
                continue
            purl = str(row.get("purl") or "")
            name = str(row.get("filename") or "")
            if not purl or not name:
                continue
            for prefix, _ext, _quality in _PREVIEW_TIERS:
                if name.startswith(prefix):
                    found[prefix] = f"{host}{purl}"
                    break
        return found

    async def _media_mid(self, song_mid: str) -> str:
        """取曲目的音频文件名 mid（``track_info.file.media_mid``），查不到就用 songmid。

        vkey 的 ``songmid`` 参数仍要传真实 songmid，只有 ``filename`` 换这个 mid；
        否则会员曲 / 重制版本会拿到一条 CDN 上不存在的地址（404 file not exist）。
        """
        cached = self._media_mid_cache.get(song_mid)
        if cached:
            return cached
        payload = {
            "comm": {"cv": 0, "ct": 24, "format": "json", "uin": 0},
            "detail": {
                "module": "music.pf_song_detail_svr",
                "method": "get_song_detail_yqq",
                "param": {"song_mid": song_mid, "song_type": 0},
            },
        }
        file_mid = ""
        try:
            async with self._client() as client:
                response = await client.post(MUSICU_URL, json=payload)
                response.raise_for_status()
                data = response.json()
            detail = data.get("detail") if isinstance(data, dict) else None
            body = detail.get("data") if isinstance(detail, dict) else None
            info = body.get("track_info") if isinstance(body, dict) else None
            file_info = info.get("file") if isinstance(info, dict) else None
            if isinstance(file_info, dict):
                file_mid = str(file_info.get("media_mid") or "").strip()
        except (httpx.HTTPError, ValueError):
            file_mid = ""
        if not file_mid:
            # 查不到不吃缓存：下次还能再问一次，别把错误答案永久钉住
            return song_mid
        if len(self._media_mid_cache) >= _MEDIA_MID_CACHE_LIMIT:
            self._media_mid_cache.pop(next(iter(self._media_mid_cache)))
        self._media_mid_cache[song_mid] = file_mid
        return file_mid

    @staticmethod
    def _preview_error(uin: str) -> MusicError:
        """没有可用地址时把「没登录」和「登录了但没权限」分开，别让用户白找登录按钮。"""
        if not uin:
            return MusicError(
                "这首曲目需要登录 QQ 音乐才能试听",
                detail="会员曲目匿名拿不到音频地址，请先在账号区登录后再试。",
                status_code=403,
                allow_official_player=True,
            )
        return MusicError(
            "QQ 音乐没有给这首曲目提供试听",
            detail=(
                "当前账号已登录，但这首连试听流都没有（多为版权下架、"
                "数字专辑或需要单独付费的曲目）。可以换一首或换平台再试。"
            ),
            status_code=403,
            allow_official_player=True,
        )

    async def _download_from_official_player(
        self,
        track: dict[str, Any],
        target_dir: Path,
        stem: str,
        on_progress: Callable[[dict[str, Any]], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        """用已登录的浏览器打开官方播放页，抓播放器自己请求的音频流。

        只复用账号本来就能播放的音频，不伪造签名、不改写权限；账号没权限时
        播放器不会发音频请求，这里如实报错。
        """
        from api.services.link_download import link_download_manager

        song_url = str(track.get("url") or "").strip()
        if not song_url:
            song_mid = str(track.get("songmid") or track.get("id") or "")
            song_url = DETAIL_URL.format(mid=song_mid) if song_mid else ""
        if not song_url:
            raise MusicError("缺少歌曲链接，无法用播放器取流", status_code=400)
        if track.get("vip") and not await self._has_login():
            raise MusicError(
                "会员曲目需要先登录",
                detail="请先在「QQ 音乐」账号卡里用 QQ 扫码登录，再重新下载。",
                status_code=401,
            )
        try:
            items, cookies, user_agent, page_meta = await link_download_manager.capture_audio(
                song_url, cancelled
            )
        except MusicDownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - 浏览器异常统一转业务错误
            raise MusicError(
                "官方播放器取流失败",
                detail="浏览器没能打开播放页，请稍后重试。",
                status_code=502,
            ) from exc
        if cancelled():
            raise MusicDownloadCancelled()
        expected_duration = int(track.get("duration") or 0)
        played_duration = float(page_meta.get("duration") or 0)
        if expected_duration and played_duration and played_duration < expected_duration * 0.6:
            # 没有完整播放权限时播放器只给 30 秒试听，不能当整曲存下来
            raise MusicError(
                "会员曲目下载失败",
                detail="官方播放器只给出了试听片段，当前账号没有这首曲目的完整播放权限。",
                status_code=403,
            )
        if not items:
            raise MusicError(
                "官方播放器没有取到音频",
                detail="当前账号在这台浏览器里没能播放这首曲目。",
                status_code=404,
            )
        last_error: MusicError | None = None
        for item in items[:3]:
            if cancelled():
                raise MusicDownloadCancelled()
            try:
                return await self._stream_audio(
                    item,
                    track,
                    target_dir,
                    stem,
                    user_agent,
                    page_meta,
                    cookies,
                    song_url,
                    on_progress,
                    cancelled,
                )
            except MusicDownloadCancelled:
                raise
            except MusicError as exc:
                last_error = exc
        raise last_error or MusicError("官方播放器音频下载失败", status_code=502)

    async def _stream_audio(
        self,
        item: dict[str, Any],
        track: dict[str, Any],
        target_dir: Path,
        stem: str,
        user_agent: str,
        page_meta: dict[str, str],
        cookies: list[dict[str, Any]],
        page_url: str,
        on_progress: Callable[[dict[str, Any]], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        media_url = str(item.get("url") or "")
        if not media_url:
            raise MusicError("官方播放器没有返回音频地址", status_code=502)
        captured = item.get("headers") or {}
        headers = {
            "User-Agent": user_agent or str(captured.get("user-agent") or USER_AGENT),
            "Referer": str(captured.get("referer") or page_url or "https://y.qq.com/"),
            "Accept": "*/*",
        }
        cookie_header = self._cookie_header(media_url, cookies)
        if cookie_header:
            headers["Cookie"] = cookie_header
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
                    content_type = response.headers.get("content-type", "").lower()
                    if content_type.startswith(("text/", "application/json")):
                        # 地址过期时平台会返回一段错误页或 JSON，不能当音频存下来
                        raise MusicError(
                            "官方播放器音频下载失败",
                            detail="音频地址可能已过期，请重新下载。",
                            status_code=502,
                        )
                    ext = _guess_ext(content_type, media_url)
                    final_path = target_dir / f"{stem}.{ext}"
                    total = int(response.headers.get("content-length") or 0)
                    downloaded = 0
                    with open(temp_path, "wb") as handle:
                        async for chunk in response.aiter_bytes(64 * 1024):
                            if cancelled():
                                raise MusicDownloadCancelled()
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
        except MusicDownloadCancelled:
            temp_path.unlink(missing_ok=True)
            raise
        except httpx.HTTPError as exc:
            temp_path.unlink(missing_ok=True)
            raise MusicError(
                "官方播放器音频下载失败",
                detail="音频地址可能已过期，请重新下载。",
                status_code=502,
            ) from exc
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise
        ext = final_path.suffix.lstrip(".") if final_path else "m4a"
        return {
            "path": str(final_path or ""),
            "ext": ext,
            "quality": _stream_quality(media_url, ext),
            "bitrate": 0,
            "lyrics": "",
            "cover": str(page_meta.get("image") or track.get("cover") or ""),
            "title": str(track.get("title") or ""),
            "artist": str(track.get("artist") or ""),
            "album": str(track.get("album") or ""),
            "duration": int(track.get("duration") or 0),
            "format_id": "",
        }

    async def _has_login(self) -> bool:
        values = await current_cookie_values(_LOGIN_COOKIES, "qq.com")
        uin = (values.get("uin") or values.get("wxuin") or "").strip("0")
        key = (values.get("qqmusic_key") or values.get("qm_keyst") or "").strip()
        return bool(uin and key)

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


def _download_proxy() -> str:
    try:
        from api.services.download_settings import download_settings
        from media_platform.youtube.helpers import resolve_proxy

        return resolve_proxy(str(download_settings.get().get("proxy") or ""))
    except Exception:  # noqa: BLE001 - 代理配置读不到就直连
        return ""
