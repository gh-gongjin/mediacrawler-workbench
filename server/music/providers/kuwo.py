# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""酷我音乐：搜索 / 取流 / 歌词都用 web 与 H5 的公开接口。

* 搜索 ``search.kuwo.cn/r.s``——返回体是**单引号风格的 JSON**，得先容错转引号
  再解析；歌名里带 ``&nbsp;``、歌手名里带转义 ``&``，都要洗。
* 取流 ``antiserver.kuwo.cn/anti.s?type=convert_url&format=mp3&response=url``，
  返回的是**纯文本直链**（不是 JSON）。
* 歌词与详情 ``m.kuwo.cn/newh5/singles/songinfoandlrc``——``data.lrclist[]`` 每行
  给 ``time``（秒，浮点）与 ``lineLyric``，需要自己拼 LRC 时间标签。

实测（2026-11）：匿名只有 128K MP3——``format=flac`` 与 ``br=320kmp3`` 直接返回
``refuse request!``，即便搜索结果的 ``FORMATS`` 里写了 ``MP3H`` / ``ALFLAC``。
所以 ``max_quality`` 一律如实标 ``mp3_128``，不按 FORMATS 冒充 320K / 无损。
"""

from __future__ import annotations

import asyncio
import json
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

SEARCH_URL = "http://search.kuwo.cn/r.s"
PLAY_URL = "http://antiserver.kuwo.cn/anti.s"
DETAIL_URL = "http://m.kuwo.cn/newh5/singles/songinfoandlrc"
COVER_BASE = "https://img1.kuwo.cn/star/albumcover/"
SONG_PAGE = "https://www.kuwo.cn/play_detail/{}"

# 只有显式写了 key/value 的单引号才换掉，`Don't` 这种词内撇号不动
_QUOTE_RE = re.compile(r"(?<=[\[\{,:\s])'|'(?=\s*[\]\},:])")
# 酷我的详情链接形如 /play_detail/55357153，也接受 rid=MUSIC_55357153
_RID_RE = re.compile(r"(?:play_detail|/song/|/play/)[/=]?(\d{4,})")
_RID_ANY_RE = re.compile(r"(?:rid|musicId|musicid|MUSIC_)[=:_]?(\d{4,})", re.IGNORECASE)


def _clean_text(raw: Any) -> str:
    text = str(raw or "")
    text = text.replace("&nbsp;", " ").replace("\u00a0", " ")
    text = text.replace("\\u0026", "&").replace("\\&", "&")
    return re.sub(r"\s+", " ", text).strip()


def _parse_json(text: str) -> dict[str, Any]:
    """酷我返回单引号 JSON：先按原样解析，不行再把定界引号换成双引号。"""
    for candidate in (text, _QUOTE_RE.sub('"', text)):
        try:
            payload = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    raise MusicError(
        "酷我音乐接口返回异常", detail="搜索结果解析失败，请稍后重试。", status_code=502
    )


def _duration_seconds(raw: Any) -> int:
    try:
        value = int(float(raw or 0))
    except (TypeError, ValueError):
        return 0
    return max(0, round(value / 1000)) if value > 10000 else max(0, value)


def _rid_of(raw: Any) -> str:
    text = str(raw or "").strip()
    match = re.search(r"(\d{4,})", text)
    return match.group(1) if match else ""


def _cover_of(raw: Any) -> str:
    """搜索只给相册图相对路径，前面还要接资源域名。"""
    value = str(raw or "").strip()
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        return value.replace("http://", "https://", 1)
    return COVER_BASE + value.lstrip("/")


def _is_vip(raw: dict[str, Any]) -> bool:
    pay = str(raw.get("PAY") or "").strip().lower()
    return bool(pay) and pay not in ("0", "false", "none")


def _track_from_search(raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    rid = _rid_of(raw.get("MUSICRID") or raw.get("DC_TARGETID"))
    title = _clean_text(raw.get("SONGNAME") or raw.get("NAME"))
    if not rid or not title:
        return None
    vip = _is_vip(raw)
    return {
        "id": rid,
        "songmid": rid,
        "platform": "kuwo",
        "title": title,
        "artist": _clean_text(raw.get("ARTIST")),
        "album": _clean_text(raw.get("ALBUM")),
        "duration": _duration_seconds(raw.get("DURATION")),
        "vip": vip,
        "cover": _cover_of(raw.get("web_albumpic_short") or raw.get("web_artistpic_short")),
        "qualities": [] if vip else ["mp3_128"],
        "max_quality": "" if vip else "mp3_128",
        "url": SONG_PAGE.format(rid),
        "media_url": "",
        "headers": {},
        "size": 0,
    }


def _lrc_from_rows(rows: Any) -> str:
    """把 [{"time": 12.34, "lineLyric": "..."}] 拼成标准 LRC。"""
    if not isinstance(rows, list):
        return ""
    lines: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = str(row.get("lineLyric") or "").strip()
        if not text:
            continue
        try:
            seconds = float(row.get("time") or 0)
        except (TypeError, ValueError):
            continue
        if seconds < 0:
            continue
        minutes = int(seconds // 60)
        lines.append(f"[{minutes:02d}:{seconds - minutes * 60:05.2f}]{text}")
    return "\n".join(lines)


def _rid_from_url(url: str) -> str:
    parts = urlsplit(url or "")
    for blob in (parts.path or "", parts.query or "", parts.fragment or ""):
        if not blob:
            continue
        match = _RID_RE.search(blob) or _RID_ANY_RE.search(blob)
        if match:
            return match.group(1)
        query = parse_qs(blob.lstrip("/"))
        for key in ("musicId", "musicid", "rid", "id"):
            value = _rid_of((query.get(key) or [""])[0])
            if value:
                return value
    match = _RID_ANY_RE.search(url or "")
    return match.group(1) if match else ""


class KuwoProvider:
    name = "kuwo"

    @staticmethod
    def _client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers=_HEADERS, timeout=15.0, follow_redirects=True, trust_env=False
        )

    async def search(self, keyword: str, page: int = 1, limit: int = 20) -> dict[str, Any]:
        keyword = (keyword or "").strip()
        if not keyword:
            raise MusicError("请输入歌名、歌手或链接")
        page = max(1, int(page or 1))
        limit = max(1, min(int(limit or 20), 50))
        params = {
            "all": keyword,
            "ft": "music",
            "itemset": "web_2013",
            "client": "kt",
            "pn": (page - 1) * limit,
            "rn": limit,
            "rformat": "json",
            "encoding": "utf8",
        }
        try:
            async with self._client() as client:
                response = await client.get(SEARCH_URL, params=params)
                response.raise_for_status()
                text = response.text
        except httpx.HTTPError as exc:
            raise MusicError(
                "酷我音乐搜索失败", detail="请检查网络后重试。", status_code=502
            ) from exc
        payload = _parse_json(text)
        raw_items = payload.get("abslist") or []
        tracks = [
            track
            for track in (_track_from_search(item) for item in raw_items)
            if track is not None
        ]
        try:
            total = int(payload.get("TOTAL") or payload.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        notice = "" if tracks else "酷我音乐没有返回匹配的歌曲，换个关键词试试。"
        return {
            "platform": "kuwo",
            "keyword": keyword,
            "page": page,
            "total": total or len(tracks),
            "tracks": tracks,
            "notice": notice,
        }

    async def _detail(self, rid: str) -> dict[str, Any]:
        """详情与歌词同一个接口；拿不到就返回空，不影响下载。

        这个接口只覆盖部分曲目：DJ 版、下架曲会稳定返回 ``status=301 音乐查询失败``
        （不是限流，重试也没用），所以只补一次重试兜住偶发抖动，其余按「没有详情」
        处理——歌词留空、封面继续用搜索结果里的专辑图。
        """
        rid = str(rid or "").strip()
        if not rid.isdigit():
            return {}
        for attempt in range(2):
            try:
                async with self._client() as client:
                    response = await client.get(
                        DETAIL_URL, params={"musicId": rid, "httpsStatus": "1"}
                    )
                    response.raise_for_status()
                    payload = response.json()
            except (httpx.HTTPError, ValueError):
                payload = {}
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, dict) and data:
                return data
            await asyncio.sleep(0.2 * (attempt + 1))
        return {}

    async def _play_url(self, rid: str) -> str:
        params = {
            "type": "convert_url",
            "format": "mp3",
            "response": "url",
            "rid": f"MUSIC_{rid}",
        }
        try:
            async with self._client() as client:
                response = await client.get(PLAY_URL, params=params)
                response.raise_for_status()
                text = response.text.strip()
        except httpx.HTTPError as exc:
            raise MusicError(
                "酷我音乐取流失败", detail="请检查网络后重试。", status_code=502
            ) from exc
        if not text.startswith(("http://", "https://")):
            raise MusicError(
                "酷我没有返回可下载地址",
                detail=(
                    "这首曲目可能需要会员，或平台暂时拒绝了匿名请求。"
                    f"接口返回：{text[:120] or '（空）'}"
                ),
                status_code=502,
            )
        return text

    async def preview_url(self, track: dict[str, Any]) -> dict[str, Any]:
        """试听直链：酷我 antiserver 直接回纯文本地址，不落盘。

        会员曲匿名也能拿到地址，但给的是十几秒的试听片段（实测 181 KB 左右），
        所以这里按 `track["vip"]` 如实标成片段，避免界面上看起来像整首。
        """
        rid = _rid_of(track.get("id") or track.get("songmid"))
        if not rid:
            raise MusicError(
                "缺少酷我曲目标识",
                detail="试听需要曲目 rid，请重新搜索后再点播放。",
            )
        media_url = await self._play_url(rid)
        return {
            "url": media_url,
            "headers": {"User-Agent": _UA, "Referer": "https://www.kuwo.cn/"},
            "clip": bool(track.get("vip")),
            "seconds": 0,
            "quality": "mp3_128",
        }

    async def login_state(self) -> dict[str, Any]:
        values = await current_cookie_values(
            ("kw_token", "csrf", "Hm_Iuvt_cdb524f42f0ce19b169b807213a4d3e2"),
            "kuwo.cn",
            active_browser_only=True,
        )
        return {"logged_in": bool(values.get("kw_token")), "account": ""}

    async def resolve(self, url: str) -> dict[str, Any]:
        target = (url or "").strip()
        rid = _rid_from_url(target)
        if not rid:
            raise MusicError(
                "无法识别的酷我链接",
                detail="请粘贴 kuwo.cn 的歌曲详情链接（/play_detail/数字），或直接用关键词搜索。",
            )
        data = await self._detail(rid)
        info = data.get("songinfo") if isinstance(data.get("songinfo"), dict) else {}
        title = _clean_text(info.get("songName") or info.get("name"))
        if not title:
            raise MusicError(
                "酷我链接解析失败",
                detail="酷我详情接口这次没返回内容（偶发），稍等几秒重新解析即可。",
                status_code=502 if data else 404,
            )
        artist = _clean_text(info.get("artist") or info.get("artistName"))
        album = info.get("album")
        album_name = _clean_text(album.get("albumName") if isinstance(album, dict) else album)
        vip = str(info.get("pay") or info.get("isVip") or "").strip() not in ("", "0", "False")
        track = {
            "id": rid,
            "songmid": rid,
            "platform": "kuwo",
            "title": title,
            "artist": artist,
            "album": album_name,
            "duration": _duration_seconds(info.get("duration") or info.get("songTime")),
            "vip": vip,
            "cover": _cover_of(info.get("pic") or info.get("albumPic")),
            "qualities": [] if vip else ["mp3_128"],
            "max_quality": "" if vip else "mp3_128",
            "url": SONG_PAGE.format(rid),
            "media_url": "",
            "headers": {},
            "size": 0,
        }
        return {
            "platform": "kuwo",
            "kind": "song",
            "title": title,
            "artist": artist,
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
        rid = _rid_of(track.get("songmid") or track.get("id"))
        if not rid:
            raise MusicError("这首曲目缺少酷我 rid，请重新搜索后再下载")

        media_url = await self._play_url(rid)
        saved = await download_stream(
            media_url,
            target_dir,
            stem,
            headers={"User-Agent": _UA, "Referer": "https://www.kuwo.cn/"},
            ext_hint="mp3",
            on_progress=on_progress,
            cancelled=cancelled,
            label="酷我音乐音频",
        )
        path: Path = saved["path"]

        probed = await asyncio.to_thread(probe_audio_meta, path)
        declared = int(track.get("duration") or 0)
        actual = int(probed.get("duration") or 0)
        if declared >= 60 and 0 < actual < declared * 0.8:
            path.unlink(missing_ok=True)
            raise MusicError(
                "酷我只返回了试听片段",
                detail="这首曲目需要会员才能下载完整音频，请换一首或登录后再试。",
                status_code=403,
            )

        data = await self._detail(rid)
        info = data.get("songinfo") if isinstance(data.get("songinfo"), dict) else {}
        lyrics = _lrc_from_rows(data.get("lrclist"))
        # 搜索结果里的 web_albumpic_short 才是专辑封面；详情里的 pic 有时是歌手头像
        cover = str(track.get("cover") or "") or _cover_of(info.get("pic"))
        album = info.get("album")
        album_name = _clean_text(album.get("albumName") if isinstance(album, dict) else album)
        bitrate = int(probed.get("bitrate") or 0)

        return {
            "path": str(path),
            "ext": saved["ext"],
            "quality": "mp3_128" if bitrate < 300 else "mp3_320",
            "bitrate": bitrate,
            "lyrics": lyrics,
            "cover": cover,
            # 用户选中的那条歌名优先，详情里的写法可能少了版本后缀
            "title": str(track.get("title") or "") or _clean_text(info.get("songName")),
            "artist": str(track.get("artist") or "") or _clean_text(info.get("artist")),
            "album": str(track.get("album") or "") or album_name,
            "duration": actual or declared,
            "format_id": "",
        }
