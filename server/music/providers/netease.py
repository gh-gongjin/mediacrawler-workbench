# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网易云音乐：搜索、链接解析与 yt-dlp 下载。

搜索 / 详情 / 歌词 / 歌单 / 专辑 / 歌手都走 music.163.com 的公开 Web 接口，
匿名即可访问；下载走 yt-dlp 的 netease 提取器，会员曲目必须带上整理浏览器
里的 ``MUSIC_U``。匿名下载会员曲目只会得到 30 秒试听片段，所以下载后要用
ffprobe 读真实时长做一次校验，避免把试听当整首存下来。
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import httpx
import yt_dlp
from yt_dlp.utils import DownloadError

from ..cookies import current_cookie_values
from ..types import MusicDownloadCancelled, MusicError, max_quality
from .qishui import probe_audio_meta

SEARCH_URL = "https://music.163.com/api/cloudsearch/pc"
DETAIL_URL = "https://music.163.com/api/song/detail"
PLAYLIST_URL = "https://music.163.com/api/v6/playlist/detail"
LYRIC_URL = "https://music.163.com/api/song/lyric"
PLAYER_URL = "https://music.163.com/api/song/enhance/player/url"
ALBUM_URL = "https://music.163.com/api/album/{}"
ALBUM_FALLBACK_URL = "https://music.163.com/api/v1/album/{}"
ARTIST_URL = "https://music.163.com/api/artist/{}"
ACCOUNT_URL = "https://music.163.com/api/nuser/account/get"
SONG_PAGE = "https://music.163.com/song?id={}"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://music.163.com/",
}
# 不带这两个 cookie 时 cloudsearch 会拒绝匿名请求
_COOKIE_HEADER = "os=pc; appver=2.10.6"

_LOGIN_COOKIES = ("MUSIC_U", "__csrf")

# yt-dlp 的 format_id 就是接口里的档位名，从低到高
_LEVEL_QUALITY = {
    "standard": "mp3_128",
    "higher": "mp3_192",
    "exhigh": "mp3_320",
    "lossless": "flac",
    "hires": "flac",
    "jyeffect": "flac",
    "jymaster": "flac",
    "sky": "flac",
}
_FREE_LEVELS = ("standard", "higher", "exhigh")
_VIP_FEES = (1, 4)
_MAX_RESOLVE_TRACKS = 500
_DETAIL_BATCH = 200

# 搜索用 l/m/h/sq/hr，详情用 bMusic/mMusic/hMusic/sqMusic/hrMusic
_QUALITY_OBJECTS = (
    (("l", "bMusic"), "mp3_128"),
    (("m", "mMusic"), "mp3_192"),
    (("h", "hMusic"), "mp3_320"),
    (("sq", "sqMusic"), "flac"),
    (("hr", "hrMusic"), "flac"),
)

_FORMAT_CHAINS = {
    "auto": "bestaudio/best",
    "flac": "bestaudio/best",
    "mp3_320": "exhigh/higher/standard/bestaudio",
    "mp3_128": "standard/higher/bestaudio",
}

_PATH_KINDS = (
    ("song", re.compile(r"/(?:#/)?song(?:/(\d+))?(?=/|$)")),
    ("playlist", re.compile(r"/(?:#/)?(?:playlist|toplist)(?:/(\d+))?(?=/|$)")),
    ("album", re.compile(r"/(?:#/)?album(?:/(\d+))?(?=/|$)")),
    ("artist", re.compile(r"/(?:#/)?artist(?:/(\d+))?(?=/|$)")),
)


def _qualities_from_level(level: str) -> list[str]:
    value = (level or "").strip().lower()
    if value in ("", "none", "unknown"):
        return []
    if value in _LEVEL_QUALITY and value not in _FREE_LEVELS:
        return ["mp3_128", "mp3_192", "mp3_320", "flac"]
    try:
        index = _FREE_LEVELS.index(value)
    except ValueError:
        return []
    return [_LEVEL_QUALITY[name] for name in _FREE_LEVELS[: index + 1]]


def _qualities_from_br(bitrate: int) -> list[str]:
    if bitrate >= 900000:
        return ["mp3_128", "mp3_192", "mp3_320", "flac"]
    if bitrate >= 320000:
        return ["mp3_128", "mp3_192", "mp3_320"]
    if bitrate >= 192000:
        return ["mp3_128", "mp3_192"]
    if bitrate > 0:
        return ["mp3_128"]
    return []


def _qualities_from_song(song: dict[str, Any]) -> list[str]:
    present = False
    qualities: list[str] = []
    for keys, quality in _QUALITY_OBJECTS:
        info = next(
            (song.get(key) for key in keys if isinstance(song.get(key), dict)), None
        )
        if info is None:
            continue
        present = True
        try:
            size = int(info.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if size > 0 and quality not in qualities:
            qualities.append(quality)
    if present:
        # 有文件信息就以它为准；全部为 0 说明平台没给可用音频（无版权 / 下架）
        return qualities

    privilege = song.get("privilege") or {}
    level = str(privilege.get("maxBrLevel") or privilege.get("plLevel") or "")
    if level:
        return _qualities_from_level(level)
    try:
        bitrate = int(
            privilege.get("maxbr") or privilege.get("playMaxbr") or privilege.get("maxBr") or 0
        )
    except (TypeError, ValueError):
        bitrate = 0
    return _qualities_from_br(bitrate)


def _is_vip(song: dict[str, Any]) -> bool:
    fee = song.get("fee")
    if fee is None:
        fee = (song.get("privilege") or {}).get("fee")
    try:
        return int(fee) in _VIP_FEES
    except (TypeError, ValueError):
        return False


def _name_of(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "")
    return str(value or "")


def _artist_names(song: dict[str, Any]) -> str:
    items = song.get("ar") or song.get("artists") or []
    if isinstance(items, dict):
        items = [items]
    names = [
        str(item.get("name"))
        for item in items
        if isinstance(item, dict) and item.get("name")
    ]
    return " / ".join(names)


def _album_info(song: dict[str, Any]) -> dict[str, Any]:
    album = song.get("al") or song.get("album") or {}
    return album if isinstance(album, dict) else {}


def _cover_url(song: dict[str, Any]) -> str:
    album = _album_info(song)
    url = str(album.get("picUrl") or album.get("blurPicUrl") or "")
    if url.startswith("http://"):
        # 网易云封面同时支持 https，避免前端拿到明文地址
        url = "https://" + url[len("http://"):]
    return url


def _duration_seconds(song: dict[str, Any]) -> int:
    raw = song.get("dt") or song.get("duration") or 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    if value > 10000:
        value = int(round(value / 1000))
    return max(0, value)


def _track_from_song(song: dict[str, Any]) -> dict[str, Any]:
    song_id = str(song.get("id") or "")
    qualities = _qualities_from_song(song)
    return {
        "id": song_id,
        "songmid": song_id,
        "platform": "netease",
        "title": str(song.get("name") or ""),
        "artist": _artist_names(song),
        "album": str(_album_info(song).get("name") or ""),
        "duration": _duration_seconds(song),
        "vip": _is_vip(song),
        "cover": _cover_url(song),
        "qualities": qualities,
        "max_quality": max_quality(qualities),
        "url": SONG_PAGE.format(song_id) if song_id else "",
    }


def _target_path_and_query(url: str) -> tuple[str, dict[str, list[str]]]:
    parts = urlsplit(url)
    path = parts.path or ""
    query = parse_qs(parts.query)
    fragment = parts.fragment or ""
    if fragment:
        frag_path, _, frag_query = fragment.partition("?")
        path = f"{path}/{frag_path}"
        if frag_query:
            query = parse_qs(frag_query) or query
    return path, query


def _match_target(url: str) -> tuple[str, str]:
    path, query = _target_path_and_query(url)
    for kind, pattern in _PATH_KINDS:
        match = pattern.search(path)
        if not match:
            continue
        ident = match.group(1) or str((query.get("id") or [""])[0])
        ident = re.sub(r"\D", "", ident)
        if ident:
            return kind, ident
    return "", ""


def _quality_from_result(format_id: str, ext: str, abr: int) -> str:
    level = (format_id or "").lower()
    if level in _LEVEL_QUALITY:
        return _LEVEL_QUALITY[level]
    suffix = (ext or "").lower().lstrip(".")
    if suffix == "flac":
        return "flac"
    if abr >= 300:
        return "mp3_320"
    if abr >= 176:
        return "mp3_192"
    return "mp3_128"


class NeteaseProvider:
    name = "netease"

    @staticmethod
    def _client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers=BASE_HEADERS, timeout=20.0, follow_redirects=True, trust_env=False
        )

    async def _get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        with_cookie: bool = True,
        extra_cookie: str = "",
    ) -> dict[str, Any]:
        cookie = _COOKIE_HEADER if with_cookie else ""
        if extra_cookie:
            cookie = f"{cookie}; {extra_cookie}" if cookie else extra_cookie
        headers = {"Cookie": cookie} if cookie else {}
        try:
            async with self._client() as client:
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "网易云音乐接口请求失败", detail="请检查网络后重试。", status_code=502
            ) from exc
        if not isinstance(payload, dict):
            raise MusicError("网易云音乐接口返回异常", detail="请稍后重试。", status_code=502)
        return payload

    async def search(self, keyword: str, page: int = 1, limit: int = 20) -> dict[str, Any]:
        keyword = (keyword or "").strip()
        if not keyword:
            raise MusicError("请输入歌名、歌手或链接")
        page = max(1, int(page or 1))
        limit = max(1, min(int(limit or 20), 50))
        payload = {
            "s": keyword,
            "type": "1",
            "limit": str(limit),
            "offset": str((page - 1) * limit),
            "total": "true",
            "csrf_token": "",
        }
        try:
            async with self._client() as client:
                response = await client.post(
                    SEARCH_URL, data=payload, headers={"Cookie": _COOKIE_HEADER}
                )
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError(
                "网易云音乐搜索失败", detail="请检查网络后重试。", status_code=502
            ) from exc
        result = (data or {}).get("result") or {}
        tracks = [
            _track_from_song(item)
            for item in result.get("songs") or []
            if isinstance(item, dict)
        ]
        tracks = [track for track in tracks if track["songmid"]]
        return {
            "platform": "netease",
            "keyword": keyword,
            "page": page,
            "total": int(result.get("songCount") or len(tracks)),
            "tracks": tracks,
        }

    async def _expand_short(self, url: str) -> str:
        try:
            async with self._client() as client:
                response = await client.get(url)
                return str(response.url)
        except httpx.HTTPError as exc:
            raise MusicError(
                "网易云短链接解析失败", detail="请重新复制歌曲或歌单链接再试。", status_code=502
            ) from exc

    async def resolve(self, url: str) -> dict[str, Any]:
        target = (url or "").strip()
        if not target:
            raise MusicError("请粘贴网易云音乐链接")
        host = (urlsplit(target).hostname or "").lower()
        if host == "163cn.tv" or host.endswith(".163cn.tv"):
            target = await self._expand_short(target)
        kind, ident = _match_target(target)
        if not ident:
            raise MusicError(
                "无法识别的网易云音乐链接",
                detail="支持歌曲、歌单、专辑与歌手页链接（music.163.com）",
            )
        if kind == "song":
            return await self._resolve_song(ident, target)
        if kind == "playlist":
            return await self._resolve_playlist(ident, target)
        if kind == "album":
            return await self._resolve_album(ident, target)
        return await self._resolve_artist(ident, target)

    async def _fetch_details(self, ids: list[str]) -> list[dict[str, Any]]:
        ordered: list[str] = []
        seen: set[str] = set()
        for raw in ids:
            ident = re.sub(r"\D", "", str(raw or ""))
            if ident and ident not in seen:
                seen.add(ident)
                ordered.append(ident)
        songs: list[dict[str, Any]] = []
        for start in range(0, len(ordered), _DETAIL_BATCH):
            chunk = ordered[start:start + _DETAIL_BATCH]
            payload = await self._get_json(
                DETAIL_URL, params={"ids": json.dumps([int(item) for item in chunk])}
            )
            privileges = {
                str(item.get("id") or ""): item
                for item in payload.get("privileges") or []
                if isinstance(item, dict)
            }
            for song in payload.get("songs") or []:
                if not isinstance(song, dict) or not song.get("id"):
                    continue
                if not song.get("privilege"):
                    song = dict(song)
                    song["privilege"] = privileges.get(str(song.get("id")), {})
                songs.append(song)
        return songs

    async def preview_url(self, track: dict[str, Any]) -> dict[str, Any]:
        """试听直链：走公开的 player/url 接口，不启动 yt-dlp、不落盘。

        请求要带上账号区那份 ``MUSIC_U``：同一首会员曲，匿名连地址都不给，
        登录后至少能给一段带 ``freeTrialInfo`` 的试听流（实测 39 秒）。
        只给片段时按 ``freeTrialInfo`` 的区间标成试听片段。
        """
        song_id = re.sub(r"\D", "", str(track.get("id") or track.get("songmid") or ""))
        if not song_id:
            raise MusicError(
                "缺少网易云曲目标识",
                detail="试听需要曲目 id，请重新搜索后再点播放。",
            )
        values = await current_cookie_values(_LOGIN_COOKIES, "163.com")
        login_cookie = "; ".join(
            f"{name}={value}" for name, value in sorted(values.items()) if value
        )
        payload = await self._get_json(
            PLAYER_URL,
            params={"id": song_id, "ids": json.dumps([int(song_id)]), "br": 320000},
            extra_cookie=login_cookie,
        )
        rows = payload.get("data") or []
        row = rows[0] if isinstance(rows, list) and rows else {}
        if not isinstance(row, dict):
            row = {}
        media_url = str(row.get("url") or "")
        if not media_url:
            fee = int(row.get("fee") or 0)
            denied = bool(fee or track.get("vip"))
            raise MusicError(
                "网易云没有返回试听地址",
                detail=(
                    (
                        "当前账号已登录，但这首没有可播放的试听片段（多为会员专属或已下架），"
                        "可以换一首或换平台再试。"
                        if login_cookie
                        else "这首曲目需要登录或会员才能播放，请先在账号区登录网易云后再试。"
                    )
                    if denied
                    else f"接口返回 code={row.get('code')}，可能已下架或区域受限。"
                ),
                status_code=403 if denied else 502,
            )
        trial = row.get("freeTrialInfo")
        clip = isinstance(trial, dict) and bool(trial)
        seconds = 0
        if clip:
            try:
                seconds = int(float(trial.get("end") or 0) - float(trial.get("start") or 0))
            except (TypeError, ValueError):
                seconds = 0
        br = int(row.get("br") or 0)
        qualities = _qualities_from_br(br)
        return {
            "url": media_url,
            "headers": {**BASE_HEADERS, "Referer": "https://music.163.com/"},
            "clip": clip,
            "seconds": max(0, seconds),
            "quality": qualities[-1] if qualities else "",
        }

    async def _resolve_song(self, song_id: str, url: str) -> dict[str, Any]:
        songs = await self._fetch_details([song_id])
        if not songs:
            raise MusicError("没有取到歌曲信息，链接可能已失效", status_code=404)
        track = _track_from_song(songs[0])
        return {
            "platform": "netease",
            "kind": "song",
            "title": track["title"],
            "artist": track["artist"],
            "cover": track["cover"],
            "url": url,
            "total": 1,
            "tracks": [track],
        }

    async def _resolve_playlist(self, playlist_id: str, url: str) -> dict[str, Any]:
        payload = await self._get_json(
            PLAYLIST_URL, params={"id": playlist_id, "n": "1000", "s": "0"}
        )
        playlist = payload.get("playlist") or {}
        if not isinstance(playlist, dict) or not playlist:
            raise MusicError("没有取到歌单信息，链接可能已失效", status_code=404)
        ids = [
            str(item.get("id") or "")
            for item in playlist.get("trackIds") or []
            if isinstance(item, dict)
        ]
        songs = await self._fetch_details(ids[:_MAX_RESOLVE_TRACKS]) if ids else []
        if not songs:
            songs = [item for item in playlist.get("tracks") or [] if isinstance(item, dict)]
        tracks = [track for track in map(_track_from_song, songs) if track["songmid"]]
        if not tracks:
            raise MusicError("歌单里没有可下载的曲目", status_code=404)
        return {
            "platform": "netease",
            "kind": "playlist",
            "title": str(playlist.get("name") or "网易云音乐歌单"),
            "artist": "",
            "cover": str(playlist.get("coverImgUrl") or tracks[0]["cover"]),
            "url": url,
            "total": len(tracks),
            "tracks": tracks,
        }

    async def _resolve_album(self, album_id: str, url: str) -> dict[str, Any]:
        payload = await self._get_json(ALBUM_URL.format(album_id))
        album = payload.get("album") or {}
        songs = payload.get("songs") or []
        if not album or not songs:
            fallback = await self._get_json(ALBUM_FALLBACK_URL.format(album_id))
            album = fallback.get("album") or album
            songs = fallback.get("songs") or songs
        if not isinstance(album, dict) or not album:
            raise MusicError("没有取到专辑信息，链接可能已失效", status_code=404)
        album_name = str(album.get("name") or "网易云音乐专辑")
        album_artist = _name_of(album.get("artist")) or _artist_names(album)
        album_cover = str(album.get("picUrl") or "")
        if album_cover.startswith("http://"):
            album_cover = "https://" + album_cover[len("http://"):]
        tracks: list[dict[str, Any]] = []
        for song in songs:
            if not isinstance(song, dict):
                continue
            track = _track_from_song(song)
            if not track["songmid"]:
                continue
            track["album"] = track["album"] or album_name
            track["artist"] = track["artist"] or album_artist
            track["cover"] = track["cover"] or album_cover
            tracks.append(track)
        if not tracks:
            raise MusicError("专辑里没有可下载的曲目", status_code=404)
        return {
            "platform": "netease",
            "kind": "album",
            "title": album_name,
            "artist": album_artist,
            "cover": album_cover or tracks[0]["cover"],
            "url": url,
            "total": len(tracks),
            "tracks": tracks,
        }

    async def _resolve_artist(self, artist_id: str, url: str) -> dict[str, Any]:
        payload = await self._get_json(ARTIST_URL.format(artist_id))
        artist = payload.get("artist") or {}
        hot_songs = [item for item in payload.get("hotSongs") or [] if isinstance(item, dict)]
        ids = [str(item.get("id") or "") for item in hot_songs]
        songs = await self._fetch_details(ids) if ids else []
        if not songs:
            songs = hot_songs
        tracks = [track for track in map(_track_from_song, songs) if track["songmid"]]
        if not tracks:
            raise MusicError("没有取到歌手歌曲，链接可能已失效", status_code=404)
        name = str(artist.get("name") or tracks[0]["artist"] or "网易云音乐歌手")
        cover = str(artist.get("picUrl") or tracks[0]["cover"])
        if cover.startswith("http://"):
            cover = "https://" + cover[len("http://"):]
        return {
            "platform": "netease",
            "kind": "artist",
            "title": name,
            "artist": name,
            "cover": cover,
            "url": url,
            "total": len(tracks),
            "tracks": tracks,
        }

    async def login_state(self) -> dict[str, Any]:
        values = await current_cookie_values(
            _LOGIN_COOKIES, "163.com", active_browser_only=True
        )
        music_u = (values.get("MUSIC_U") or "").strip()
        if not music_u:
            return {"logged_in": False, "account": ""}
        return {"logged_in": True, "account": await self._account_name(music_u)}

    async def _account_name(self, music_u: str) -> str:
        try:
            async with self._client() as client:
                response = await client.get(
                    ACCOUNT_URL, headers={"Cookie": f"MUSIC_U={music_u}; os=pc"}
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return ""
        profile = payload.get("profile") if isinstance(payload, dict) else None
        return str((profile or {}).get("nickname") or "")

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
        song_id = str(track.get("songmid") or track.get("id") or "")
        song_url = str(track.get("url") or "") or (
            SONG_PAGE.format(song_id) if song_id else ""
        )
        if not song_url:
            raise MusicError("缺少歌曲链接，无法下载", status_code=400)

        def hook(status: dict[str, Any]) -> None:
            if cancelled():
                raise MusicDownloadCancelled()
            on_progress(status)

        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "format": _FORMAT_CHAINS.get(quality, _FORMAT_CHAINS["auto"]),
            "outtmpl": {"default": str(Path(target_dir) / f"{stem}.%(ext)s")},
            "windowsfilenames": True,
            "noplaylist": True,
            "retries": 2,
            "fragment_retries": 2,
            "socket_timeout": 30,
            "progress_hooks": [hook],
        }
        if cookie_path is not None:
            options["cookiefile"] = str(cookie_path)
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(song_url, download=True)
                path = ydl.prepare_filename(info)
        except MusicDownloadCancelled:
            raise
        except DownloadError as exc:
            raise self._download_error(exc, track) from exc

        audio_path = Path(path)
        probed = probe_audio_meta(audio_path) if audio_path.is_file() else {}
        expected = int(track.get("duration") or 0)
        actual = int(probed.get("duration") or 0)
        if expected >= 60 and 0 < actual < expected * 0.8:
            # 没有完整播放权限时平台只发试听片段，不能当整首存下来
            audio_path.unlink(missing_ok=True)
            raise MusicError(
                "当前账号没有完整播放权限",
                detail="网易云只返回了试听片段，请确认登录账号是否可以完整播放这首歌。",
                status_code=403,
            )

        subtitles = info.get("subtitles") or {}
        lyric_entry = (subtitles.get("lyrics") or [{}])[0]
        lyrics = str(lyric_entry.get("data") or "")
        if not lyrics:
            description = str(info.get("description") or "")
            if "[00:" in description:
                lyrics = description
        ext = str(info.get("ext") or "")
        abr = int(info.get("abr") or 0)
        return {
            "path": path,
            "ext": ext,
            "quality": _quality_from_result(str(info.get("format_id") or ""), ext, abr),
            "bitrate": abr,
            "lyrics": lyrics,
            "cover": str(info.get("thumbnail") or track.get("cover") or ""),
            "title": str(info.get("title") or track.get("title") or ""),
            "artist": " / ".join(info.get("creators") or [])
            or str(track.get("artist") or ""),
            "album": str(info.get("album") or track.get("album") or ""),
            "duration": actual or int(info.get("duration") or track.get("duration") or 0),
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
        result = await asyncio.to_thread(
            self.download_track,
            track,
            quality,
            target_dir,
            stem,
            cookie_path,
            on_progress,
            cancelled,
        )
        # M2-c1：公开歌词接口能匿名拿到译文与罗马音（逐字 yrc 匿名返回空，
        # 不强求）。补取失败只影响副行显示，绝不让下载任务失败。
        await self._attach_lyric_extras(result, track)
        return result

    async def _attach_lyric_extras(
        self, result: dict[str, Any], track: dict[str, Any]
    ) -> None:
        song_id = str(track.get("songmid") or track.get("id") or "")
        if not song_id.isdigit():
            return
        try:
            payload = await self._get_json(
                LYRIC_URL, params={"id": song_id, "lv": 1, "kv": 1, "tv": 1, "rv": 1}
            )
        except MusicError:
            return
        for source_key, field in (
            ("tlyric", "lyrics_trans"),
            ("romalrc", "lyrics_roma"),
        ):
            node = payload.get(source_key)
            value = str(node.get("lyric") or "") if isinstance(node, dict) else ""
            if value.strip():
                result[field] = value

    @staticmethod
    def _download_error(exc: DownloadError, track: dict[str, Any]) -> MusicError:
        message = str(exc)
        lowered = message.lower()
        if "login" in lowered or "registered users" in lowered:
            return MusicError(
                "会员曲目需要先登录",
                detail="请先在「网易云音乐」账号卡里登录，再重新下载。",
                status_code=401,
            )
        if track.get("vip"):
            return MusicError(
                "会员曲目下载失败",
                detail=(
                    "网易云没有向当前账号返回可播放地址，请确认账号是否有这首曲目的"
                    "完整播放权限；未登录的话请先登录后再试。"
                ),
                status_code=403,
            )
        return MusicError(
            "歌曲下载失败",
            detail="网易云没有返回可播放地址，可能没有版权或已下架。可以换一首或重新搜索后再试。",
            status_code=403,
        )
