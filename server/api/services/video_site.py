# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频站整理：按平台搜索作品、列出选集，把选中的集交给下载引擎。

平台与数据来源：
- 腾讯视频：``MbSearch`` 搜索，``PageService/getPage`` 取选集（分页参数在 tabs 里）。
- 优酷：``search.youku.com`` 搜索，选集走 ``openapi.youku.com/v2`` 的
  ``shows/videos.json``（列表页已改成重定向到播放页，浏览器读不到全集），
  作品名与已更新集数取 ``shows/show.json``，接口拿不到时再退回搜索结果里的选集组件。
- 爱奇艺：``homePageV3`` 搜索，选集用搜索结果里剧集的 ``videos`` 列表；每集的
  ``playUrl`` 带 tvid 与 vid，播放页是纯 JS 渲染的，分片靠遗留的 tmts 接口换清单。
- 芒果TV：搜索接口带签名，必须由浏览器发起；选集走 ``pc/videos/v1`` 明文接口。
- B站：只做番剧与影视（PGC），播放页是 ``/bangumi/play/ep``、``/bangumi/play/ss``
  或 ``/bangumi/media/md``，三者都落到 ``pgc/view/web/season``；搜索走 wbi 签名的
  PGC 检索，不涉及普通 UGC 稿件。

下载统一交给链接下载引擎（yt-dlp / 浏览器嗅探），本模块不直接写文件，
也不启用 gallery-dl——图片下载仍只属于链接下载页签。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import html
import json
import os
import re
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import requests

import config
from media_platform.bilibili.help import BilibiliSign
from tools import utils

from ..schemas.video_site import (
    VideoSiteDownloadItem,
    VideoSiteDownloadTask,
    VideoSiteDownloadTasksResponse,
    VideoSiteEpisode,
    VideoSiteEpisodesResponse,
    VideoSiteItem,
    VideoSitePlatformSearchResult,
    VideoSiteSearchAllResponse,
    VideoSiteSearchResponse,
    VideoSiteWatchlistCheckResponse,
    VideoSiteWatchlistItem,
    VideoSiteWatchlistResponse,
)
from . import iqiyi_stream, notifications
from .hongguo_client import HongguoError, _normalize_title, hongguo_client
from .link_download import RESTART_INTERRUPTED, link_download_manager
from paths import RUNTIME_DIR

# 下载任务记录落盘：链接下载页的记录重启后还在，视频站的任务面板也得一样
VIDEO_TASKS_PATH = RUNTIME_DIR / "video_site_tasks.json"
VIDEO_WATCHLIST_PATH = RUNTIME_DIR / "video_site_watchlist.json"
MAX_TASKS = 50

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 爱奇艺 m 站只对手机 UA 返回带 tvid 的 SSR 播放页，桌面 UA 会被 302 回 www 通用壳
_IQIYI_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

PLATFORM_NAMES: Dict[str, str] = {
    "qq": "腾讯视频",
    "youku": "优酷",
    "iqiyi": "爱奇艺",
    "mgtv": "芒果TV",
    "migu": "咪咕视频",
    "sohu": "搜狐视频",
    "bili": "B站",
    "hongguo": "红果短剧",
}

MAX_EPISODE_PAGES = 20
YOUKU_OPEN_API = "https://openapi.youku.com/v2"
# 优酷开放接口的公开 client_id（PC web 与 yt-dlp 等都在用），不涉及账号
YOUKU_CLIENT_ID = "53e6cc67237fc59a"
YOUKU_PAGE_SIZE = 50


class VideoSiteError(Exception):
    """接口层可展示的错误。"""

    def __init__(self, message: str, detail: str = "", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class _DownloadCanceled(Exception):
    """用户取消了排队中的下载。"""


# --------------------------------------------------------------------- 基础工具


def _clean_title(value: Any) -> str:
    """去掉搜索结果里的高亮标签，保留纯文本。"""
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def _decode_page(content: bytes) -> str:
    """搜狐播放页的编码不统一：同一站里既有 GBK 也有 UTF-8，meta 还常写错。"""
    for encoding in ("utf-8", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("gb18030", errors="replace")


def _encode_title(title: str) -> str:
    return base64.urlsafe_b64encode((title or "").encode("utf-8")).decode("ascii")


def _decode_title(blob: str) -> str:
    try:
        return base64.urlsafe_b64decode((blob or "").encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001 - 解不出来就当没有标题
        return ""


def _as_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _abs_url(url: str) -> str:
    """把协议相对地址补成 https。"""
    text = str(url or "").strip()
    if not text:
        return ""
    if text.startswith("//"):
        return "https:" + text
    if text.startswith("http://") or text.startswith("https://"):
        return text
    return urljoin("https://www.mgtv.com/", text)


def _now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _elapsed_seconds(started_at: str, finished_at: str, live: bool) -> int:
    """开始到结束的秒数；任务还在跑（``live``）就按当前时间算，旧记录返回 0"""
    if not started_at or (not finished_at and not live):
        return 0
    try:
        start = time.mktime(time.strptime(started_at, "%Y-%m-%d %H:%M:%S"))
        end = (
            time.mktime(time.strptime(finished_at, "%Y-%m-%d %H:%M:%S"))
            if finished_at
            else time.time()
        )
    except (TypeError, ValueError):
        return 0
    return max(0, int(end - start))


def _duration_seconds(value: Any) -> int:
    """``78:50`` 或 ``4607`` 都转成秒。"""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return 0
    if ":" in text:
        total = 0
        for part in text.split(":"):
            total = total * 60 + _as_int(part)
        return total
    return _as_int(text)


def _episode_order(episode: VideoSiteEpisode) -> Tuple[int, int]:
    """按集号排序：先认「第 N 集/话」，再认纯数字的集号名。"""
    for source in (episode.title or "", episode.label or ""):
        match = re.search(r"第\s*(\d+)\s*[话集]", source)
        if match:
            return 0, int(match.group(1))
    number = _as_int(episode.name)
    if number:
        return 0, number
    return 1, episode.index


def _youku_episode_unit(category: Any) -> str:
    """优酷的动画片按「话」计，其余按「集」计，跟平台自己的说法一致。"""
    text = str(category or "")
    for keyword in ("动漫", "动画", "少儿", "漫画", "卡通"):
        if keyword in text:
            return "话"
    return "集"


def _youku_episode_label(stage: str, unit: str) -> str:
    """集号标签，作品标题里没带集数时用它拼出成品文件名。"""
    if not stage.isdigit():
        return ""
    return f"第{int(stage)}{unit}"


def _split_episode_title(title: str) -> Tuple[str, str]:
    """把平台给的集标题拆成集号标签和纯标题。

    腾讯「仙逆 第01话」、爱奇艺「琅琊榜第1集」这类标题把作品名和集号混在
    一起，拆开后集号单独一列、标题列不再重复；优酷那种只有剧情名的标题
    （「挡我者死」）拆不出集号，原样保留。
    """
    text = (title or "").strip()
    match = re.search(r"第\s*0*(\d+)\s*([话集])?", text)
    if not match:
        return "", text
    unit = match.group(2) or "集"
    rest = f"{text[: match.start()]} {text[match.end():]}"
    rest = re.sub(r"^[\s\-·、:：]+|[\s\-·、:：]+$", "", rest).strip()
    return f"第{int(match.group(1))}{unit}", rest


def _episode_display(episode: VideoSiteEpisode) -> str:
    """选集标题带上集号，成品文件名和任务列表才认得出是哪一集。"""
    title = (episode.title or "").strip()
    label = (episode.label or "").strip()
    if not label:
        return title
    if not title or label in title:
        return title or label
    return f"{label} {title}".strip()


def _episode_file_stem(work: str, episode: VideoSiteEpisode) -> str:
    """成品文件名的主干：作品名 + 集号 + 集标题。

    同一块信息只出现一次：作品名已经写在集标题里（优酷搜索结果那种
    「光阴之外 第1话」）就不再单独拼，平台给的集标题与作品名重复时也只留一个。
    """
    pieces = [
        (work or "").strip(),
        (episode.label or "").strip(),
        (episode.title or "").strip(),
    ]
    unique: List[str] = []
    for piece in pieces:
        if piece and piece not in unique:
            unique.append(piece)
    kept = [
        piece
        for piece in unique
        if not any(piece != other and piece in other for other in unique)
    ]
    return " ".join(kept).strip()


def _album_has_episodes(album: Dict[str, Any]) -> bool:
    """爱奇艺的专辑里既有真正的剧集，也有「XX剧场系列」这种合集卡片。

    合集卡片没有逐集编号，列不出选集，直接从搜索结果里剔掉。
    """
    for video in album.get("videos") or []:
        if not isinstance(video, dict):
            continue
        number = str(video.get("number") or "")
        name = _clean_title(video.get("title"))
        if number.isdigit() or re.search(r"第\s*\d+\s*集", name):
            return True
    return False


def _pick_option(parsed: Any, preferred_quality: str = "720p") -> Tuple[str, str]:
    """按用户清晰度偏好挑下载画质，返回 (选项 id, 画质文案)。"""
    videos = [opt for opt in (parsed.options or []) if getattr(opt, "height", None)]
    if not videos:
        if parsed.options:
            opt = parsed.options[0]
            return opt.id, str(opt.label or "")
        if parsed.sniffed:
            item = parsed.sniffed[0]
            return item.id, str(item.label or "")
        return "", ""
    if preferred_quality == "best":
        chosen = max(videos, key=lambda opt: opt.height)
    elif preferred_quality == "480p":
        pool = [opt for opt in videos if opt.height <= 480]
        if not pool:
            chosen = min(videos, key=lambda opt: opt.height)
        else:
            exact = [opt for opt in pool if opt.height == 480]
            chosen = exact[0] if exact else max(pool, key=lambda opt: opt.height)
    elif preferred_quality == "1080p":
        pool = [opt for opt in videos if opt.height <= 1080]
        if not pool:
            chosen = min(videos, key=lambda opt: opt.height)
        else:
            exact = [opt for opt in pool if opt.height == 1080]
            chosen = exact[0] if exact else max(pool, key=lambda opt: opt.height)
    else:
        pool = [opt for opt in videos if opt.height <= 1080]
        if not pool:
            chosen = min(videos, key=lambda opt: opt.height)
        else:
            exact = [opt for opt in pool if opt.height == 720]
            chosen = exact[0] if exact else max(pool, key=lambda opt: opt.height)
    return chosen.id, str(chosen.label or "")


async def _http_json(
    url: str,
    *,
    method: str = "GET",
    params: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 25,
) -> Any:
    def _run() -> Any:
        session = requests.Session()
        session.headers.update({"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"})
        if headers:
            session.headers.update(headers)
        resp = session.request(method, url, params=params, json=body, timeout=timeout)
        resp.raise_for_status()
        return resp.json()

    try:
        return await asyncio.to_thread(_run)
    except requests.RequestException as exc:
        raise VideoSiteError(
            "请求视频站接口失败", detail=f"{type(exc).__name__}: {exc}", status_code=502
        ) from exc
    except ValueError as exc:
        raise VideoSiteError(
            "视频站接口返回的不是 JSON", detail=str(exc), status_code=502
        ) from exc


async def _http_text(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 25,
) -> str:
    """拉播放页 HTML；优酷/爱奇艺/芒果的编码不统一，按字节再解码。"""

    def _run() -> str:
        session = requests.Session()
        session.headers.update({"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9"})
        if headers:
            session.headers.update(headers)
        resp = session.get(url, timeout=timeout)
        resp.raise_for_status()
        return _decode_page(resp.content)

    try:
        return await asyncio.to_thread(_run)
    except requests.RequestException as exc:
        raise VideoSiteError(
            "请求视频站页面失败", detail=f"{type(exc).__name__}: {exc}", status_code=502
        ) from exc


# --------------------------------------------------------------------- 浏览器


class VideoSiteBrowser:
    """视频站整理用的浏览器上下文。

    复用链接下载的嗅探浏览器：整理浏览器在跑时附着它（带登录态），
    否则用它的持久化 profile。芒果搜索接口必须由真实浏览器发起签名请求。
    """

    def __init__(self) -> None:
        self._context = None

    async def context(self):
        if self._context is not None:
            try:
                await asyncio.wait_for(self._context.cookies(), timeout=3)
                return self._context
            except Exception:  # noqa: BLE001 - 上下文失效就重新拿
                self._context = None
        self._context = await link_download_manager.sniffer_context()
        return self._context

    async def close(self) -> None:
        self._context = None


_browser = VideoSiteBrowser()


# --------------------------------------------------------------------- 腾讯视频


class TencentAdapter:
    platform = "qq"

    _SEARCH_URL = (
        "https://pbaccess.video.qq.com/trpc.videosearch.mobile_search."
        "MultiTerminalSearch/MbSearch?vversion_platform=2"
    )
    _PAGE_URL = (
        "https://pbaccess.video.qq.com/trpc.vector_layout.page_view."
        "PageService/getPage?vdevice_guid={guid}&video_appid=3000010"
        "&vversion_name=8.5.96&vversion_platform=2"
    )
    _HEADERS = {
        "Content-Type": "application/json",
        "Referer": "https://v.qq.com/",
        "Origin": "https://v.qq.com",
    }

    @staticmethod
    def _cid_from_url(url: str) -> str:
        match = re.search(r"/x/cover/([a-z0-9]+)", url or "")
        return match.group(1) if match else ""

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        body = {
            "version": "26022601",
            "clientType": 1,
            "filterValue": "",
            "uuid": "F3B0C8B1-1A2B-4C3D-9E4F-5A6B7C8D9E0F",
            "retry": 0,
            "query": keyword,
            "pagenum": max(0, page - 1),
            "isPrefetch": True,
            "pagesize": 30,
            "queryFrom": 0,
            "searchDatakey": "",
            "transInfo": "",
            "isneedQc": True,
            "preQid": "",
            "adClientInfo": "",
            "extraInfo": {
                "isNewMarkLabel": "1",
                "multi_terminal_pc": "1",
                "themeType": "1",
                "sugRelatedIds": "{}",
                "appVersion": "",
                "frontVersion": "26102607",
            },
            "featureList": [
                "DEFAULT_FEFEATURE",
                "PC_SHORT_VIDEOS_WATERFALL",
                "PC_WANT_EPISODE_V2",
                "PC_WANT_EPISODE",
                "RECOMMEND_AI_QUERY",
            ],
        }
        data = await _http_json(
            self._SEARCH_URL, method="POST", body=body, headers=self._HEADERS
        )
        root = (data or {}).get("data") or {}
        # 剧集主结果在 areaBoxList（boxId=MainNeed），normalList 只是短视频瀑布流，
        # 那些条目没有 episodeSites，解析不出播放地址。
        entries: List[Dict[str, Any]] = []
        for box in root.get("areaBoxList") or []:
            entries.extend(box.get("itemList") or [])
        entries.extend((root.get("normalList") or {}).get("itemList") or [])
        items: List[VideoSiteItem] = []
        seen: set = set()
        for entry in entries:
            info = entry.get("videoInfo") or {}
            title = _clean_title(info.get("title"))
            if not title:
                continue
            total = 0
            url = ""
            cid = ""
            vid = ""
            source = "腾讯视频"
            for site in info.get("episodeSites") or []:
                if str(site.get("enName") or "") != "qq":
                    continue
                total = _as_int(site.get("totalEpisode"))
                source = str(site.get("showName") or source)
                episodes = site.get("episodeInfoList") or []
                if episodes:
                    url = str(episodes[0].get("url") or "")
                    vid = str(episodes[0].get("id") or "")
                    cid = self._cid_from_url(url)
                break
            if not cid or not url:
                continue
            item_id = f"qq:{cid}:{vid}"
            if item_id in seen:
                continue
            seen.add(item_id)
            parts = [
                str(info.get("year") or ""),
                str(info.get("typeName") or ""),
                str(info.get("area") or ""),
            ]
            items.append(
                VideoSiteItem(
                    id=item_id,
                    platform=self.platform,
                    title=title,
                    subtitle=" · ".join([part for part in parts if part and part != "0"]),
                    cover=str(info.get("imgUrl") or ""),
                    description=_clean_title(info.get("descrip")),
                    episode_total=total,
                    source=source,
                    url=url,
                )
            )
        return items, len(items), ""

    _COVER_URL_RE = re.compile(r"/x/cover/([A-Za-z0-9]+)(?:/([A-Za-z0-9]+))?\.html")

    async def resolve(self, url: str) -> VideoSiteItem:
        """播放页链接 → 作品卡片。cid/vid 直接取自链接，选集页认作品名。

        PageService 不传 vid 也能返回全集（实测），所以纯作品页链接同样支持。
        """
        match = self._COVER_URL_RE.search(url or "")
        if not match:
            raise VideoSiteError("这不是腾讯视频的播放页链接", status_code=400)
        cid, vid = match.group(1), match.group(2) or ""
        doc = await self._page(cid, vid, "")
        collected = self._collect(doc)
        if not collected:
            raise VideoSiteError("没能从链接里认出这部作品", status_code=404)
        _, title = _split_episode_title(collected[0]["title"] or "")
        total = 0
        for tab in self._tabs(doc):
            total = max(total, self._tab_range(tab)[1])
        return VideoSiteItem(
            id=f"qq:{cid}:{vid}",
            platform=self.platform,
            title=title,
            # 页面数据里没有专辑封面卡，用第一集的封面顶上
            cover=str(collected[0]["cover"] or ""),
            episode_total=total or len(collected),
            source="腾讯视频",
            url=(
                f"https://v.qq.com/x/cover/{cid}/{vid}.html"
                if vid
                else f"https://v.qq.com/x/cover/{cid}.html"
            ),
        )

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 2)
        if len(parts) < 3:
            raise VideoSiteError("作品标识无效", status_code=400)
        cid = parts[1]
        vid = parts[2]
        doc = await self._page(cid, vid, "")
        collected = self._collect(doc)
        notice = ""
        for tab in self._tabs(doc):
            context = str(tab.get("page_context") or "")
            if not context:
                continue
            begin, end = self._tab_range(tab)
            if begin and self._covered(collected, begin, end):
                continue
            # 翻页要把它包一层，否则服务端会当成第一页
            extra = await self._page(cid, vid, {"page_context": context})
            collected.extend(self._collect(extra))
        episodes: List[VideoSiteEpisode] = []
        seen = set()
        for entry in collected:
            episode_vid = entry["vid"]
            if episode_vid in seen:
                continue
            seen.add(episode_vid)
            # 腾讯的集标题是「作品名 第01话」，集号拆出来单独一列
            raw_title = entry["title"] or entry["number"] or f"第{len(episodes) + 1}集"
            label, pure = _split_episode_title(raw_title)
            if not label and str(entry["number"]).isdigit():
                label = f"第{int(entry['number'])}集"
            episodes.append(
                VideoSiteEpisode(
                    index=len(episodes) + 1,
                    title=pure,
                    name=entry["number"],
                    label=label,
                    url=f"https://v.qq.com/x/cover/{cid}/{episode_vid}.html",
                    duration=entry["duration"],
                    cover=entry["cover"],
                )
            )
        episodes.sort(key=_episode_order)
        for position, episode in enumerate(episodes, start=1):
            episode.index = position
        # 作品名：去掉集号剩下的就是作品名，取不到时由上层退回搜索卡片名
        title = ""
        if episodes:
            title = (episodes[0].title or "").strip()
        return episodes, title, notice

    async def _page(self, cid: str, vid: str, page_context: Any) -> Dict[str, Any]:
        import uuid

        guid = uuid.uuid4().hex
        body = {
            "page_params": {
                "ad_wechat_authorization_status": "0",
                "req_from": "web_vsite",
                "ad_exp_ids": "",
                "pc_sdk_version": "",
                "pc_oaid": "",
                "new_mark_label_enabled": "1",
                "pc_device_info": "",
                "support_pc_yyb_mobile_app_engine": "0",
                "pc_wegame_version": "",
                "cid": cid,
                "history_vid": "",
                "vid": vid,
                "is_pc_new_detail_page": "0",
                "is_from_web_flyflow": "1",
                "lid": "",
            },
            "page_bypass_params": {
                "params": {"caller_id": "3000010", "platform_id": "2"},
                "scene": "desk_detail",
                "app_version": "",
                "abtest_bypass_id": guid,
            },
            "page_context": page_context,
        }
        url = self._PAGE_URL.format(guid=guid)
        headers = dict(self._HEADERS)
        headers["Referer"] = f"https://v.qq.com/x/cover/{cid}.html"
        data = await _http_json(url, method="POST", body=body, headers=headers)
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _episode_cards(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
        cards = (doc.get("data") or {}).get("CardList") or []
        return [
            card
            for card in cards
            if str(card.get("type") or "") == "pc_web_episode_list"
        ]

    @classmethod
    def _collect(cls, doc: Dict[str, Any]) -> List[Dict[str, Any]]:
        collected: List[Dict[str, Any]] = []
        for card in cls._episode_cards(doc):
            children = card.get("children_list") or {}
            for key in sorted(children.keys(), key=lambda item: _as_int(item)):
                group = children.get(key) or {}
                for item in group.get("cards") or []:
                    params = item.get("params") or {}
                    episode_vid = str(params.get("vid") or "")
                    if not episode_vid:
                        continue
                    if str(params.get("is_trailer") or "") == "1":
                        continue
                    collected.append(
                        {
                            "vid": episode_vid,
                            "number": str(params.get("c_title_output") or "").strip(),
                            "title": _clean_title(params.get("play_title")),
                            "duration": _duration_seconds(params.get("duration")),
                            "cover": str(params.get("image_url") or ""),
                        }
                    )
        return collected

    @classmethod
    def _tabs(cls, doc: Dict[str, Any]) -> List[Dict[str, Any]]:
        for card in cls._episode_cards(doc):
            raw = (card.get("params") or {}).get("tabs")
            if not raw:
                continue
            try:
                tabs = json.loads(raw) if isinstance(raw, str) else raw
            except (TypeError, ValueError):
                continue
            if isinstance(tabs, list):
                usable = [tab for tab in tabs if isinstance(tab, dict)]
                return sorted(usable, key=lambda tab: cls._tab_range(tab)[0])
        return []

    @staticmethod
    def _tab_range(tab: Dict[str, Any]) -> Tuple[int, int]:
        """选集分页的上下文里带着这一段的集数区间。"""
        context = str(tab.get("page_context") or "")
        if not context:
            return 0, 0
        params = parse_qs(context)
        return _as_int((params.get("episode_begin") or [""])[0]), _as_int(
            (params.get("episode_end") or [""])[0]
        )

    @staticmethod
    def _covered(collected: List[Dict[str, Any]], begin: int, end: int) -> bool:
        if not begin or not end or end <= begin:
            return False
        numbers = set()
        for entry in collected:
            value = _as_int(entry.get("number"))
            if value:
                numbers.add(value)
        return all(number in numbers for number in range(begin, end + 1))


# --------------------------------------------------------------------- 优酷


class YoukuAdapter:
    platform = "youku"

    _SEARCH_URL = "https://search.youku.com/api/search"
    _HEADERS = {"Referer": "https://search.youku.com/"}

    def __init__(self) -> None:
        # 作品 id → 已更新集数；搜索结果角标与选集面板都按这个口径
        self._show_totals: Dict[str, int] = {}
        # 作品 id → 开放接口的作品信息（名称、集数），一次请求两边用
        self._show_meta: Dict[str, Dict[str, Any]] = {}

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        data = await _http_json(
            self._SEARCH_URL, params={"keyword": keyword, "pg": page}, headers=self._HEADERS
        )
        items: List[VideoSiteItem] = []
        seen = set()
        for component in (data or {}).get("pageComponentList") or []:
            component_map = component.get("componentMap") or {}
            common = component.get("commonData") or {}
            # 1052 只是搜索结果里顺带的一小段选集，不能代表全剧；真正能列多少
            # 以开放接口的已更新集数为准，拿不到时再退回这段的长度。
            listed = component_map.get("1052") or {}
            listed_count = len(listed.get("data") or [])
            listed_show_id = str(common.get("showId") or "")
            cards = (component_map.get("1027") or {}).get("data") or []
            for card in cards:
                if not isinstance(card, dict):
                    continue
                # 只留优酷自有剧：外站（腾讯等）的内容放在对应平台搜更合适
                if _as_int(card.get("isYouku")) != 1:
                    continue
                show_id = str(card.get("showId") or "")
                if not show_id or show_id in seen:
                    continue
                title = _clean_title(
                    (card.get("titleDTO") or {}).get("displayName")
                    or (card.get("leftButtonDTO") or {}).get("displayName")
                )
                if not title:
                    continue
                action = (card.get("leftButtonDTO") or {}).get("action") or {}
                url = str(action.get("value") or (card.get("action") or {}).get("value") or "")
                seen.add(show_id)
                items.append(
                    VideoSiteItem(
                        id=f"youku:{show_id}:{_encode_title(title)}",
                        platform=self.platform,
                        title=title,
                        subtitle=_clean_title(card.get("feature")),
                        cover=str((card.get("posterDTO") or {}).get("vThumbUrl") or ""),
                        description="",
                        episode_total=(
                            listed_count
                            if listed_count and show_id == listed_show_id
                            else 0
                        ),
                        source=str(card.get("sourceName") or "优酷"),
                        url=url,
                    )
                )
        await self._fill_episode_totals(items)
        return items, len(items), ""

    async def _fill_episode_totals(self, items: List[VideoSiteItem]) -> None:
        """搜索卡片的集数角标要和选集面板对得上，否则默认展开的可能是预告片。"""
        show_ids = []
        for item in items:
            parts = item.id.split(":", 2)
            if len(parts) >= 2 and parts[1] not in show_ids:
                show_ids.append(parts[1])
        missing = [show_id for show_id in show_ids if show_id not in self._show_totals]
        if missing:
            await asyncio.gather(*(self._show_total(show_id) for show_id in missing))
        for item in items:
            parts = item.id.split(":", 2)
            total = self._show_totals.get(parts[1], 0) if len(parts) >= 2 else 0
            if total:
                item.episode_total = total

    async def _show_total(self, show_id: str) -> int:
        meta = await self._show_info(show_id)
        total = _as_int(meta.get("episode_collected")) or _as_int(meta.get("episode_count"))
        if total:
            self._show_totals[show_id] = total
        return total

    async def _show_info(self, show_id: str) -> Dict[str, Any]:
        """作品信息（名称、集数）走开放接口，同一个作品只请求一次。"""
        cached = self._show_meta.get(show_id)
        if cached is not None:
            return cached
        try:
            data = await _http_json(
                f"{YOUKU_OPEN_API}/shows/show.json",
                params={"client_id": YOUKU_CLIENT_ID, "show_id": show_id},
                headers={"Referer": "https://www.youku.com/"},
            )
        except Exception:  # noqa: BLE001 - 作品信息拿不到不影响选集
            return {}
        meta = data if isinstance(data, dict) else {}
        self._show_meta[show_id] = meta
        return meta

    _VIDEO_URL_RE = re.compile(r"id_([A-Za-z0-9%=]+)\.html")

    async def resolve(self, url: str) -> VideoSiteItem:
        """优酷播放页链接 → 作品：页面里的 showLongId 换开放接口的作品信息。"""
        match = self._VIDEO_URL_RE.search(url or "")
        if not match:
            raise VideoSiteError("这不是优酷的播放页链接", status_code=400)
        encode_vid = match.group(1)
        page_url = f"https://v.youku.com/v_show/id_{encode_vid}.html"
        page = await _http_text(page_url)
        show_id = ""
        id_match = re.search(r'"showLongId":(\d+)', page) or re.search(
            r'"showId":"([0-9a-fA-F]+)"', page
        )
        if id_match:
            show_id = id_match.group(1)
        if not show_id:
            raise VideoSiteError("没能从链接里认出优酷作品", status_code=404)
        meta = await self._show_info(show_id)
        title = _clean_title(meta.get("name")) or self._title_from_page(page)
        total = _as_int(meta.get("episode_collected")) or _as_int(
            meta.get("episode_count")
        )
        return VideoSiteItem(
            id=f"youku:{show_id}:{_encode_title(title or encode_vid)}",
            platform=self.platform,
            title=title or encode_vid,
            cover=str(meta.get("thumbnail_large") or meta.get("thumbnail") or ""),
            episode_total=total,
            source="优酷",
            url=page_url,
        )

    @staticmethod
    def _title_from_page(page: str) -> str:
        """开放接口拿不到作品名时退回页面标题（「作品名 - … - 优酷视频」）。"""
        match = re.search(r"<title>([^<]+)</title>", page)
        if not match:
            return ""
        text = html.unescape(match.group(1)).split("-")[0]
        return text.split("：")[0].strip()

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 2)
        if len(parts) < 3:
            raise VideoSiteError("作品标识无效", status_code=400)
        show_id = parts[1]
        # 作品名以开放接口的为准，搜索卡片的标题只是兜底
        title = _clean_title((await self._show_info(show_id)).get("name")) or _decode_title(
            parts[2]
        )
        notice = ""
        episodes: List[VideoSiteEpisode] = []
        try:
            episodes = await self._episodes_from_open_api(show_id)
        except Exception as exc:  # noqa: BLE001 - 开放接口挂了就退回搜索结果
            utils.logger.info(f"[VideoSite] 优酷开放接口读取选集失败: {exc}")
        if not episodes:
            fallback = await self._episodes_from_search(show_id, title)
            if fallback:
                episodes = fallback
            else:
                notice = "暂时拿不到优酷选集，请稍后再试"
        self._sort_and_index(episodes)
        return episodes, title, notice

    @staticmethod
    def _sort_and_index(episodes: List[VideoSiteEpisode]) -> None:
        episodes.sort(key=_episode_order)
        for position, episode in enumerate(episodes, start=1):
            episode.index = position

    async def _episodes_from_open_api(self, show_id: str) -> List[VideoSiteEpisode]:
        """``shows/videos.json`` 一次最多 50 条，按 total 翻页拿全。"""
        episodes: List[VideoSiteEpisode] = []
        seen = set()
        total = 0
        # 单集的 category 偶尔缺，整部作品的类别兜底，「话/集」才不会时对时错
        show_category = str((await self._show_info(show_id)).get("category") or "")
        for page in range(1, MAX_EPISODE_PAGES + 1):
            data = await _http_json(
                f"{YOUKU_OPEN_API}/shows/videos.json",
                params={
                    "client_id": YOUKU_CLIENT_ID,
                    "show_id": show_id,
                    "page": page,
                    "count": YOUKU_PAGE_SIZE,
                },
                headers={"Referer": "https://www.youku.com/"},
            )
            videos = (data or {}).get("videos") if isinstance(data, dict) else None
            if not isinstance(videos, list) or not videos:
                break
            total = _as_int(data.get("total")) or total
            for entry in videos:
                if not isinstance(entry, dict):
                    continue
                vid = str(entry.get("id") or "").strip()
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                stage = str(entry.get("seq") or entry.get("stage") or "").strip()
                unit = _youku_episode_unit(entry.get("category") or show_category)
                label = _youku_episode_label(stage, unit)
                episodes.append(
                    VideoSiteEpisode(
                        index=len(episodes) + 1,
                        title=_clean_title(entry.get("title")),
                        name=stage,
                        label=label,
                        url=f"https://v.youku.com/v_show/id_{vid}.html",
                        duration=_duration_seconds(entry.get("duration")),
                        cover=str(
                            entry.get("thumbnail_v2")
                            or entry.get("thumbnail")
                            or entry.get("bigthumbnail")
                            or ""
                        ),
                    )
                )
            if total and len(seen) >= total:
                break
            if len(videos) < YOUKU_PAGE_SIZE:
                break
        return episodes

    async def _episodes_from_search(
        self, show_id: str, title: str
    ) -> List[VideoSiteEpisode]:
        keyword = title or show_id
        data = await _http_json(
            self._SEARCH_URL, params={"keyword": keyword, "pg": 1}, headers=self._HEADERS
        )
        entries: List[Dict[str, Any]] = []
        for component in (data or {}).get("pageComponentList") or []:
            common = component.get("commonData") or {}
            block = (component.get("componentMap") or {}).get("1052")
            if not block:
                continue
            if str(common.get("showId") or "") not in ("", show_id):
                continue
            for entry in block.get("data") or []:
                if not isinstance(entry, dict):
                    continue
                entries.append(entry)
            if entries:
                break
        episodes: List[VideoSiteEpisode] = []
        for entry in entries:
            vid = str(entry.get("videoId") or "")
            if not vid:
                continue
            stage = str(entry.get("showVideoStage") or "")
            label, pure = _split_episode_title(
                _clean_title(entry.get("displayName") or entry.get("title"))
            )
            episodes.append(
                VideoSiteEpisode(
                    index=len(episodes) + 1,
                    title=pure,
                    name=stage,
                    label=label,
                    url=f"https://v.youku.com/v_show/id_{vid}.html",
                )
            )
        return episodes


# --------------------------------------------------------------------- 爱奇艺


class IqiyiAdapter:
    platform = "iqiyi"

    _SEARCH_URL = "https://mesh.if.iqiyi.com/portal/lw/search/homePageV3"
    _HEADERS = {"Referer": "https://www.iqiyi.com/"}

    def __init__(self) -> None:
        self._albums: Dict[str, Dict[str, Any]] = {}

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        data = await _http_json(
            self._SEARCH_URL,
            params={
                "key": keyword,
                "current_page": page,
                "mode": 1,
                "source": "location",
                "dataType": "",
                "labelType": "",
                "suggest": "",
                "pcv": "17.104.26750",
                "version": "17.104.26750",
                "pageNum": page - 1,
            },
            headers=self._HEADERS,
        )
        items: List[VideoSiteItem] = []
        seen = set()
        for template in (data or {}).get("data", {}).get("templates") or []:
            album = template.get("albumInfo") or {}
            if str(album.get("siteId") or "") != "iqiyi":
                continue
            title = _clean_title(album.get("title"))
            if not title:
                continue
            videos = album.get("videos") or []
            total = _as_int(album.get("totalNumber")) or len(videos)
            if not total:
                continue
            if not _album_has_episodes(album):
                continue
            album_id = str(album.get("qipuId") or "")
            tvid = str(album.get("playQipuId") or "")
            if not tvid and videos:
                tvid = str(videos[0].get("qipuId") or "")
            key = album_id or title
            if key in seen:
                continue
            seen.add(key)
            if album_id:
                self._albums[album_id] = album
            self._albums[f"t:{title}"] = album
            year = album.get("year") or {}
            items.append(
                VideoSiteItem(
                    id=f"iqiyi:{album_id}:{tvid}:{_encode_title(title)}",
                    platform=self.platform,
                    title=title,
                    subtitle=" · ".join(
                        [
                            str(year.get("value") or ""),
                            str(album.get("channel") or "").split(",")[0],
                            str(album.get("subscriptContent") or ""),
                        ]
                    ).strip(" ·"),
                    cover=str(album.get("img") or ""),
                    description=str(album.get("introduction") or ""),
                    episode_total=total,
                    source="爱奇艺",
                    url=str(album.get("pageUrl") or ""),
                )
            )
        return items, len(items), ""

    _VIDEO_URL_RE = re.compile(r"/v_([A-Za-z0-9]+)\.html")

    async def resolve(self, url: str) -> VideoSiteItem:
        """爱奇艺 PC 播放页是 JS 壳，认集走手机站（SSR 里带 tvid 与专辑 id）。"""
        match = self._VIDEO_URL_RE.search(url or "")
        if not match:
            raise VideoSiteError("这不是爱奇艺的播放页链接", status_code=400)
        code = match.group(1)
        page = await _http_text(
            f"https://m.iqiyi.com/v_{code}.html",
            headers={"User-Agent": _IQIYI_MOBILE_UA},
        )
        tvid_match = re.search(r'"tvid"\s*:\s*(\d+)', page)
        aid_match = re.search(r'"aid"\s*:\s*(\d+)', page)
        if not tvid_match:
            raise VideoSiteError("没能从链接里认出爱奇艺作品", status_code=404)
        title = ""
        title_match = re.search(r"<title>([^<]+)</title>", page)
        if title_match:
            # 手机站标题形如「琅琊榜第1集-电视剧全集-…」，拆掉集号就是作品名
            _, title = _split_episode_title(
                html.unescape(title_match.group(1)).split("-")[0].strip()
            )
        album_id = aid_match.group(1) if aid_match else ""
        # 手机站 SSR 没有 og:image，专辑图以 a_ 开头嵌在页面数据里（a_{albumId}_m_…）
        cover_match = re.search(
            r"https?://[a-z0-9.]*iqiyipic\.com/image/[^\"'\s\\]+a_\d+[^\"'\s\\]*",
            page,
        )
        if not cover_match:
            cover_match = re.search(
                r"https?://[a-z0-9.]*iqiyipic\.com/image/[^\"'\s\\]+v_\d+[^\"'\s\\]*",
                page,
            )
        return VideoSiteItem(
            id=f"iqiyi:{album_id}:{tvid_match.group(1)}:{_encode_title(title)}",
            platform=self.platform,
            title=title,
            cover=cover_match.group(0) if cover_match else "",
            source="爱奇艺",
            url=f"https://www.iqiyi.com/v_{code}.html",
        )

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 3)
        if len(parts) < 4:
            raise VideoSiteError("作品标识无效", status_code=400)
        album_id = parts[1]
        title = _decode_title(parts[3])
        album = await self._album(album_id, title)
        videos = album.get("videos") or []
        episodes: List[VideoSiteEpisode] = []
        for video in videos:
            if not isinstance(video, dict):
                continue
            number = str(video.get("number") or "")
            raw_title = _clean_title(video.get("title"))
            if not number.isdigit() and not re.search(r"第\s*\d+\s*集", raw_title):
                continue
            url = str(video.get("pageUrl") or "")
            if not url:
                continue
            # 爱奇艺的集标题是「琅琊榜第1集」，集号拆出来单独一列
            label, pure = _split_episode_title(raw_title)
            if not label and number.isdigit():
                label = f"第{int(number)}集"
            # 播放页是纯 JS 渲染的，下不了分片，tvid 与 vid 留着换播放清单
            tvid, vid = iqiyi_stream.parse_play_url(str(video.get("playUrl") or ""))
            if not tvid:
                tvid = str(video.get("qipuId") or "")
            episodes.append(
                VideoSiteEpisode(
                    index=len(episodes) + 1,
                    title=pure,
                    name=number,
                    label=label,
                    url=url,
                    duration=_duration_seconds(video.get("duration")) // 1000,
                    cover=str(video.get("img") or ""),
                    tvid=tvid,
                    vid=vid,
                )
            )
        total = _as_int(album.get("totalNumber"))
        notice = ""
        if total and len(episodes) < total:
            notice = f"接口只返回前 {len(episodes)} 集，全剧共 {total} 集"
        return episodes, title or _clean_title(album.get("title")), notice

    async def _album(self, album_id: str, title: str) -> Dict[str, Any]:
        """按剧集 ID 找剧集信息；拿不到就按标题再搜一次。"""
        cached = self._albums.get(album_id) or self._albums.get(f"t:{title}")
        if cached and cached.get("videos"):
            return cached
        keyword = title or album_id
        data = await _http_json(
            self._SEARCH_URL,
            params={
                "key": keyword,
                "current_page": 1,
                "mode": 1,
                "source": "location",
                "dataType": "",
                "labelType": "",
                "suggest": "",
                "pcv": "17.104.26750",
                "version": "17.104.26750",
                "pageNum": 0,
            },
            headers=self._HEADERS,
        )
        fallback: Dict[str, Any] = {}
        for template in (data or {}).get("data", {}).get("templates") or []:
            album = template.get("albumInfo") or {}
            if str(album.get("siteId") or "") != "iqiyi":
                continue
            if not album.get("videos"):
                continue
            if album_id and str(album.get("qipuId") or "") == album_id:
                return album
            if not fallback:
                fallback = album
            elif title and _clean_title(album.get("title")) == title:
                fallback = album
        if fallback:
            return fallback
        raise VideoSiteError("没有找到这个剧集的选集", status_code=404)


# --------------------------------------------------------------------- 芒果TV


class MgtvAdapter:
    platform = "mgtv"

    _SEARCH_HOST = "https://mobileso.bz.mgtv.com/pc/search/v2"
    _EPISODE_URL = "https://mobileso.bz.mgtv.com/pc/videos/v1"
    _EPISODE_HOST = "https://www.mgtv.com"

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        payload = await self._browser_search(keyword, page)
        contents = (payload.get("data") or {}).get("contents") or []
        items: List[VideoSiteItem] = []
        elsewhere: Dict[str, str] = {}
        for content in contents:
            data = content.get("data")
            if not isinstance(data, dict):
                continue
            year_list = data.get("yearList") or []
            if year_list:
                for year_entry in year_list:
                    item = self._program_item(year_entry)
                    if item is not None:
                        items.append(item)
                    else:
                        self._collect_elsewhere(year_entry, elsewhere)
                continue
            item = self._single_video_item(data)
            if item is not None:
                items.append(item)
            else:
                self._collect_elsewhere(data, elsewhere)
        return items, len(items), self._elsewhere_notice(items, elsewhere)

    def _collect_elsewhere(self, data: Dict[str, Any], elsewhere: Dict[str, str]) -> None:
        """记下芒果没有版权、只在别的平台有这部戏的条目。

        芒果的搜索会把别家的剧也聚合进来，sourceList 里 source 是 imgo 才是芒果自有，
        其它 source 都带着平台名（name）与跳转地址。
        """
        for source in data.get("sourceList") or []:
            if str(source.get("source") or "") == "imgo":
                continue
            name = _clean_title(source.get("name"))
            if not name:
                continue
            title = _clean_title(data.get("title") or data.get("hitTitle"))
            if title:
                elsewhere.setdefault(name, title)

    def _elsewhere_notice(
        self, items: List[VideoSiteItem], elsewhere: Dict[str, str]
    ) -> str:
        """搜不到时告诉用户这部戏在哪个平台有，别让人以为芒果搜坏了。"""
        if items or not elsewhere:
            return ""
        parts = "、".join(
            f"《{title}》在{name}" for name, title in elsewhere.items()
        )
        return f"芒果TV 没有这几部的版权：{parts}，切换上方页签再搜"

    def _program_item(self, year_entry: Dict[str, Any]) -> Optional[VideoSiteItem]:
        title = _clean_title(year_entry.get("hitTitle"))
        if not title:
            return None
        for source in year_entry.get("sourceList") or []:
            if str(source.get("source") or "") != "imgo":
                continue
            more = str(source.get("moreUrl") or "")
            query = urlsplit(more).query
            params = {
                key: value[0]
                for key, value in parse_qs(query).items()
                if value
            }
            uuid = params.get("id") or ""
            cid = params.get("cid") or ""
            year = params.get("year") or str(year_entry.get("year") or "")
            if not uuid or not cid:
                continue
            return VideoSiteItem(
                id=f"mgtv:{uuid}:{cid}:{year}:{_encode_title(title)}",
                platform=self.platform,
                title=title,
                subtitle=_clean_title(year_entry.get("playTime")),
                cover=str(year_entry.get("pic") or ""),
                description=_clean_title(year_entry.get("story")),
                # 卡片里的 videoList 只是搜索结果展示的那几条，
                # 真正的选集要翻分页接口才知道，这里先不报数。
                episode_total=0,
                source="芒果TV",
                url=f"{self._EPISODE_HOST}/h/{cid}.html",
            )
        return None

    def _single_video_item(self, data: Dict[str, Any]) -> Optional[VideoSiteItem]:
        title = _clean_title(data.get("title"))
        vid = str(data.get("vid") or "")
        url = str(data.get("url") or "")
        if not title or not vid or not url:
            return None
        return VideoSiteItem(
            id=f"mgtv:{vid}:{_encode_title(title)}",
            platform=self.platform,
            title=title,
            subtitle=_clean_title(data.get("subTitle")),
            cover=str(data.get("pic") or ""),
            description="",
            episode_total=1,
            source="芒果TV",
            url=_abs_url(url),
        )

    _B_URL_RE = re.compile(r"/b/([A-Za-z0-9]+)/([A-Za-z0-9]+)\.html")
    _H_URL_RE = re.compile(r"/h/([A-Za-z0-9]+)\.html")
    _VIDEO_INFO_URL = "https://pcweb.api.mgtv.com/video/info"
    _EPISODE_LIST_URL = "https://pcweb.api.mgtv.com/episode/list"

    async def resolve(self, url: str) -> VideoSiteItem:
        """芒果链接分两种：/b/{cid}/{vid} 单集播放页与 /h/{cid} 节目页。"""
        path = urlsplit(url or "").path
        match = self._B_URL_RE.search(path)
        if match:
            return await self._resolve_video(match.group(1), match.group(2))
        match = self._H_URL_RE.search(path)
        if match:
            return await self._resolve_program(match.group(1))
        raise VideoSiteError("这不是芒果TV的播放页链接", status_code=400)

    async def _resolve_video(self, cid: str, vid: str) -> VideoSiteItem:
        data: Dict[str, Any] = {}
        try:
            payload = await _http_json(
                self._VIDEO_INFO_URL,
                params={"vid": vid, "_support": "10000000"},
                headers={"Referer": f"{self._EPISODE_HOST}/b/{cid}/{vid}.html"},
            )
            # 节目名与视频名都在 data.info 里（clipName=节目名，videoName=集标题）
            data = (payload.get("data") or {}).get("info") or {}
        except VideoSiteError:
            pass  # 视频信息拿不到就当单条视频处理
        # 按单集 vid 反查整部剧：一次请求定位节目与集数，不必再开浏览器搜索
        show_title, show_total = "", 0
        try:
            show_title, show_total, _ = await self._episode_list(vid)
        except Exception:  # noqa: BLE001 - 反查失败退回搜索匹配
            utils.logger.info("[VideoSite] 芒果按集反查节目失败，退回搜索匹配")
        title = show_title or _clean_title(data.get("clipName"))
        if title and show_total > 1:
            return VideoSiteItem(
                id=f"mgtv:{vid}:{cid}:{_encode_title(title)}",
                platform=self.platform,
                title=title,
                cover=str(data.get("clipImage") or data.get("clipImage2") or ""),
                episode_total=show_total,
                source="芒果TV",
                url=f"{self._EPISODE_HOST}/b/{cid}/{vid}.html",
            )
        # 反查不到整部剧时退回搜索匹配，再不行按单条视频展示
        matched = await self._match_program(_clean_title(data.get("clipName")), cid)
        if matched is not None:
            return matched
        title = _clean_title(data.get("videoName")) or _clean_title(data.get("clipName"))
        if not title:
            raise VideoSiteError("没能从链接里认出这部视频", status_code=404)
        return VideoSiteItem(
            id=f"mgtv:{cid}/{vid}:{_encode_title(title)}",
            platform=self.platform,
            title=title,
            cover=str(
                data.get("clipImage")
                or data.get("clipImage2")
                or data.get("videoImage")
                or ""
            ),
            episode_total=1,
            source="芒果TV",
            url=f"{self._EPISODE_HOST}/b/{cid}/{vid}.html",
        )

    async def _episode_list(
        self, video_id: str
    ) -> Tuple[str, int, List[VideoSiteEpisode]]:
        """按任意一集 vid 反查整部剧：节目名、总集数、正片选集。

        episode/list 把正片和「第x集看点」片段混在一起、集号还会重排，
        52 条里正片只有 36 集，所以按集号去重，同集号保留时长最长的那条。
        """
        title = ""
        total = 0
        best: Dict[int, VideoSiteEpisode] = {}
        page = 1
        while page <= MAX_EPISODE_PAGES:
            data = await _http_json(
                self._EPISODE_LIST_URL,
                params={
                    "video_id": video_id,
                    "page": page,
                    "size": 50,
                    "_support": "10000000",
                },
                headers={"Referer": "https://www.mgtv.com/"},
            )
            payload = data.get("data") or {}
            title = _clean_title((payload.get("info") or {}).get("title")) or title
            total = _as_int(payload.get("total")) or total
            for entry in payload.get("list") or []:
                if not isinstance(entry, dict):
                    continue
                url = str(entry.get("url") or "")
                number = _as_int(entry.get("t1"))
                if not number:
                    label_match = re.search(r"\d+", str(entry.get("t4") or ""))
                    number = int(label_match.group(0)) if label_match else 0
                if not url or not number:
                    continue
                duration = _duration_seconds(entry.get("time"))
                previous = best.get(number)
                if previous is not None and (previous.duration or 0) >= (duration or 0):
                    continue
                best[number] = VideoSiteEpisode(
                    index=0,
                    title=_clean_title(entry.get("t2")),
                    name=str(number),
                    label=f"第{number}集",
                    url=_abs_url(url),
                    duration=duration,
                    cover=str(entry.get("img") or ""),
                    member=str(entry.get("isvip") or "0") == "1",
                )
            if page >= (_as_int(payload.get("total_page")) or 1):
                break
            page += 1
        episodes = [best[number] for number in sorted(best)]
        for position, episode in enumerate(episodes, start=1):
            episode.index = position
        return title, total, episodes

    async def _resolve_program(self, cid: str) -> VideoSiteItem:
        page = await _http_text(f"{self._EPISODE_HOST}/h/{cid}.html")
        title = ""
        title_match = re.search(r"<title>([^<]+)</title>", page)
        if title_match:
            title = html.unescape(title_match.group(1)).split("-")[0].strip()
        matched = await self._match_program(title, cid)
        if matched is None:
            raise VideoSiteError("没能从链接里认出这个节目", status_code=404)
        return matched

    async def _match_program(
        self, keyword: str, target_cid: str
    ) -> Optional[VideoSiteItem]:
        """按节目名搜一次，yearList 卡片 moreUrl 里的 cid 对上就是它。"""
        if not keyword:
            return None
        try:
            items, _, _ = await self.search(keyword, 1)
        except VideoSiteError:
            return None
        for item in items:
            parts = item.id.split(":", 4)
            if len(parts) == 5 and parts[2] == target_cid:
                return item
        return None

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 4)
        if len(parts) < 3:
            raise VideoSiteError("作品标识无效", status_code=400)
        title = _decode_title(parts[-1])
        if len(parts) == 3:
            # 单条视频：mgtv:<vid>:<标题>，vid 可能带合集段（cid/vid）
            vid = parts[1]
            url = f"{self._EPISODE_HOST}/b/{vid}"
            label, pure = _split_episode_title(title or vid)
            return (
                [
                    VideoSiteEpisode(
                        index=1,
                        title=pure,
                        name="",
                        label=label,
                        url=url,
                    )
                ],
                title,
                "",
            )
        if len(parts) == 4:
            # 链接解析构造的 id：mgtv:<单集vid>:<cid>:<标题>，按这集反查整部剧
            video_id, cid = parts[1], parts[2]
            show_title, show_total, show_episodes = await self._episode_list(video_id)
            if show_episodes:
                notice = ""
                if show_total and len(show_episodes) < show_total:
                    notice = f"只读取了前 {len(show_episodes)} 集"
                return show_episodes, show_title or title, notice
            label, pure = _split_episode_title(title or video_id)
            return (
                [
                    VideoSiteEpisode(
                        index=1,
                        title=pure,
                        name="",
                        label=label,
                        url=f"{self._EPISODE_HOST}/b/{cid}/{video_id}",
                    )
                ],
                title,
                "",
            )
        uuid, cid, year = parts[1], parts[2], parts[3]
        episodes: List[VideoSiteEpisode] = []
        page = 1
        while page <= MAX_EPISODE_PAGES:
            data = await _http_json(
                self._EPISODE_URL,
                params={
                    "id": uuid,
                    "source": "imgo",
                    "year": year,
                    "pn": page,
                    "cid": cid,
                    "plType": 0,
                },
                headers={"Referer": "https://so.mgtv.com/"},
            )
            payload = data.get("data") or {}
            for entry in payload.get("videoList") or []:
                if not isinstance(entry, dict):
                    continue
                url = str(entry.get("url") or "")
                if not url:
                    continue
                # 芒果的集标题多数是「第01集」，剧情名在副标题里
                raw_title = _clean_title(entry.get("title"))
                subtitle = _clean_title(entry.get("subtitle"))
                label, pure = _split_episode_title(raw_title)
                episode_title = pure or (subtitle if subtitle != raw_title else "")
                episodes.append(
                    VideoSiteEpisode(
                        index=len(episodes) + 1,
                        title=episode_title,
                        name=subtitle,
                        label=label,
                        url=_abs_url(url),
                        duration=_duration_seconds(entry.get("updateInfo")),
                        cover=str(entry.get("pic") or ""),
                    )
                )
            if not payload.get("hasMore"):
                break
            page += 1
        if not episodes:
            # 老的节目 id 在分页接口上拿不到时，按同一段当单集 vid 再反查一次
            show_title, _, show_episodes = await self._episode_list(uuid)
            episodes = show_episodes
            title = show_title or title
        notice = ""
        if page > MAX_EPISODE_PAGES:
            notice = f"只读取了前 {len(episodes)} 集"
        return episodes, title, notice

    async def _browser_search(self, keyword: str, page: int) -> Dict[str, Any]:
        """芒果搜索接口带签名，只能让浏览器自己发起。"""
        context = await _browser.context()
        hits: List[str] = []
        browser_page = await context.new_page()

        async def on_response(response) -> None:
            if self._SEARCH_HOST in response.url:
                with contextlib.suppress(Exception):
                    hits.append(await response.text())

        browser_page.on("response", on_response)
        try:
            url = f"https://so.mgtv.com/so?k={requests.utils.quote(keyword)}"
            await browser_page.goto(url, wait_until="domcontentloaded", timeout=60000)
            best: Dict[str, Any] = {}
            for _ in range(40):
                await browser_page.wait_for_timeout(500)
                for body in hits:
                    try:
                        payload = json.loads(body)
                    except ValueError:
                        continue
                    if (payload.get("data") or {}).get("contents"):
                        best = payload
                        break
                if best:
                    break
            if not best:
                utils.logger.info(f"[VideoSite] 芒果搜索没有可用响应，捕获 {len(hits)} 条")
                raise VideoSiteError(
                    "芒果搜索没有返回数据，可能触发了站点校验",
                    detail="",
                    status_code=502,
                )
            return best
        finally:
            with contextlib.suppress(Exception):
                await browser_page.close()


# --------------------------------------------------------------------- 咪咕视频


# 搜索接口要求带一份栏目白名单（网页端原样抄的），少了结果会变少
_MIGU_PACK_ID = (
    "1002581,1002601,1003861,1003862,1003863,1003864,1003865,1003866,1004041,1004121,"
    "1004261,1004262,1004281,1004321,1004262,1004281,1004322,1004261,1004421,1004422,"
    "1002781,1004301,1004641,1004761,1005061,1005261,1005301,1005321,1005361,1005362,"
    "1005341,1005342,1005521,1005722,1005721,1015749,1015761,1015760,1015762,1015763,"
    "1015768,1015786,1015790,1015812,1015813,1015814,1015815,1015816,1015817,1015820,"
    "1015819,1015821,1015837,1015836"
)


def _migu_sid() -> str:
    """搜索接口要一个 56 位会话号，随机给一个就认。"""
    return secrets.token_hex(28).upper()


def _migu_cover(source: Dict[str, Any]) -> str:
    pics = source.get("pics") or {}
    return str(pics.get("highResolutionH") or pics.get("lowResolutionH") or "")


class MiguAdapter:
    platform = "migu"

    _SEARCH_URL = "https://jadeite.migu.cn/search/v3/open-search"
    _DETAIL_URL = "https://www.miguvideo.com/p/detail/{pid}"
    _HEADERS = {"Referer": "https://www.miguvideo.com/"}
    # GKE 是资讯短视频、OTHER 是用户剪的片段，两者都列不出选集
    _SKIP_TYPES = {"", "GKE", "OTHER"}
    _TYPE_NAMES = {
        "TV_PLAY": "电视剧",
        "MOVIE": "电影",
        "VARIETY_SHOW": "综艺",
        "DOCUMENTARY": "纪录片",
        "ANIME": "动漫",
        "MUSIC": "音乐",
        "SPORT": "体育",
    }

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        """搜索接口是明文的 POST JSON，不需要签名，也不走浏览器。"""
        payload = await _http_json(
            self._SEARCH_URL,
            method="POST",
            body={
                "appVersion": "6.1.1.00",
                "ct": 101,
                "isCorrectWord": 1,
                "k": keyword,
                "mediaSource": 9000000,
                "packId": _MIGU_PACK_ID,
                "pageIdx": page,
                "pageSize": 30,
                "sid": _migu_sid(),
                "copyrightTerminal": 3,
                "searchScene": 2,
                "uiVersion": "A3.26.0",
            },
            headers={**self._HEADERS, "Content-Type": "application/json"},
        )
        body = (payload or {}).get("body") or {}
        entries = body.get("contentInfoList") or []
        items: List[VideoSiteItem] = []
        for entry in entries:
            item = self._item((entry or {}).get("shortMediaAsset") or {})
            if item is not None:
                items.append(item)
        notice = ""
        if entries and not items:
            notice = "咪咕这次只搜到短视频和片段，换个关键词试试"
        return items, len(items), notice

    _LINK_RE = re.compile(r"/p/detail/(\d+)")

    @classmethod
    def _link_pid(cls, url: str) -> str:
        match = cls._LINK_RE.search(url or "")
        if match:
            return match.group(1)
        # 老版详情页把作品标识放在 cid 里
        query = parse_qs(urlsplit(url or "").query)
        for key in ("cid", "pid", "contId"):
            value = (query.get(key) or [""])[0]
            if value.isdigit():
                return value
        return ""

    async def resolve(self, url: str) -> VideoSiteItem:
        """详情页是服务端渲染的，``/p/detail/{pid}`` 里就有整部剧。"""
        pid = self._link_pid(url)
        if not pid:
            raise VideoSiteError("这不是咪咕视频的播放页链接", status_code=400)
        data = await self._content_info(pid)
        title = _clean_title(data.get("name"))
        if not title:
            raise VideoSiteError("没能从链接里认出这部作品", status_code=404)
        program_type = str(data.get("programType") or data.get("programTypeV2") or "")
        subtitle = " · ".join(
            part
            for part in (
                self._TYPE_NAMES.get(program_type, ""),
                str(data.get("year") or "")[:4],
            )
            if part
        )
        return VideoSiteItem(
            id=f"migu:{pid}:{_encode_title(title)}",
            platform=self.platform,
            title=title,
            subtitle=subtitle,
            cover=_migu_cover(data),
            description=_clean_title(data.get("detail")),
            episode_total=_as_int(data.get("epsCount")) or 1,
            source="咪咕视频",
            url=self._DETAIL_URL.format(pid=pid),
        )

    def _item(self, asset: Dict[str, Any]) -> Optional[VideoSiteItem]:
        program_type = str(asset.get("programType") or "")
        if program_type in self._SKIP_TYPES:
            return None
        title = _clean_title(asset.get("name"))
        pid = str(asset.get("pID") or "")
        if not title or not pid:
            return None
        extra = asset.get("extraData") or {}
        total = (
            _as_int(extra.get("episodeSize"))
            or len(extra.get("episodes") or [])
            or _as_int(asset.get("updateV"))
        )
        kind = self._TYPE_NAMES.get(
            str(asset.get("programTypeV2") or program_type), ""
        )
        subtitle = " · ".join(
            part
            for part in (
                _clean_title(asset.get("updateEP")),
                kind,
                str(asset.get("publishTime") or "")[:4],
            )
            if part
        )
        return VideoSiteItem(
            id=f"migu:{pid}:{_encode_title(title)}",
            platform=self.platform,
            title=title,
            subtitle=subtitle,
            cover=_migu_cover(asset),
            description=_clean_title(asset.get("subTitle") or asset.get("wcKeyword")),
            episode_total=total or 1,
            source="咪咕视频",
            url=self._DETAIL_URL.format(pid=pid),
        )

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 2)
        if len(parts) < 2 or not parts[1]:
            raise VideoSiteError("作品标识无效", status_code=400)
        pid = parts[1]
        data = await self._content_info(pid)
        title = _clean_title(data.get("name")) or (
            _decode_title(parts[2]) if len(parts) > 2 else ""
        )
        album_cover = _migu_cover(data)
        episodes: List[VideoSiteEpisode] = []
        for entry in data.get("datas") or []:
            if not isinstance(entry, dict):
                continue
            epid = str(entry.get("pID") or "")
            if not epid:
                continue
            raw = _clean_title(entry.get("name"))
            label, pure = _split_episode_title(raw)
            # 咪咕的集名常带着剧名前缀（《长剑相思》 ：……），列表里已有剧名就省略
            for prefix in (f"《{title}》", title):
                if title and pure.startswith(prefix) and pure != prefix:
                    pure = pure[len(prefix):].strip(" ：:-·、")
                    break
            number = str(entry.get("index") or "").strip()
            if not label and number.isdigit():
                label = f"第{int(number)}集"
            episodes.append(
                VideoSiteEpisode(
                    index=len(episodes) + 1,
                    title=pure,
                    name=number,
                    label=label,
                    # 播放页带上 eps 就直接播这一集，省一次选集操作
                    url=f"{self._DETAIL_URL.format(pid=pid)}?eps={epid}",
                    duration=_duration_seconds(entry.get("duration")),
                    cover=_migu_cover(entry) or album_cover,
                )
            )
        if not episodes:
            # 电影这类只有一条正片，详情页把当前这条放在 playing 里
            playing = data.get("playing") or {}
            epid = str(playing.get("pID") or "")
            if epid:
                label, pure = _split_episode_title(
                    _clean_title(playing.get("name")) or title
                )
                suffix = f"?eps={epid}" if epid != pid else ""
                episodes.append(
                    VideoSiteEpisode(
                        index=1,
                        title=pure or title,
                        label=label,
                        url=f"{self._DETAIL_URL.format(pid=pid)}{suffix}",
                        duration=_duration_seconds(playing.get("duration")),
                        cover=album_cover,
                    )
                )
        if not episodes:
            raise VideoSiteError(
                "这一部没有可下载的选集", detail="可能是预告片或需要会员的内容", status_code=404
            )
        total = _as_int(data.get("epsCount")) or len(episodes)
        notice = ""
        if total and len(episodes) < total:
            notice = f"详情页只给出前 {len(episodes)} 集，全剧共 {total} 集"
        return episodes, title, notice

    async def _content_info(self, pid: str) -> Dict[str, Any]:
        """详情页是服务端渲染的，``__CONTENT_INFO__`` 里就带着整部剧的选集，
        不用开浏览器。"""

        def _run() -> Dict[str, Any]:
            resp = requests.get(
                self._DETAIL_URL.format(pid=pid),
                headers={"User-Agent": _UA, **self._HEADERS},
                timeout=25,
            )
            resp.raise_for_status()
            text = resp.text
            start = text.find("window.__CONTENT_INFO__")
            if start < 0:
                return {}
            brace = text.find("{", start)
            if brace < 0:
                return {}
            try:
                info, _ = json.JSONDecoder().raw_decode(text[brace:])
            except ValueError:
                return {}
            node: Any = next(iter(info.values()), {}) if isinstance(info, dict) else {}
            while isinstance(node, dict) and "body" not in node:
                node = next(iter(node.values()), {})
            data = (node or {}).get("body", {}).get("data") or {}
            return data if isinstance(data, dict) else {}

        try:
            data = await asyncio.to_thread(_run)
        except requests.RequestException as exc:
            raise VideoSiteError(
                "咪咕详情页打不开", detail=f"{type(exc).__name__}: {exc}", status_code=502
            ) from exc
        if not data:
            raise VideoSiteError(
                "咪咕详情页没有选集信息",
                detail="这一部可能已下架，或需要登录后才能观看",
                status_code=404,
            )
        return data


# --------------------------------------------------------------------- 搜狐视频

# 搜索结果是服务端渲染的列表，直接按卡片抽字段，比正则抠 HTML 稳
_SOHU_SEARCH_SCRIPT = """
() => Array.from(document.querySelectorAll('div.ssItem')).map((el) => {
  const link = el.querySelector('h2 a') || el.querySelector('a[title]');
  const img = el.querySelector('img');
  const badge = el.querySelector('.maskTx');
  const kind = el.querySelector('.label-red');
  return {
    title: link ? (link.getAttribute('title') || link.textContent || '') : '',
    href: link ? link.href : '',
    cover: img ? (img.getAttribute('lazysrc') || img.getAttribute('src') || '') : '',
    badge: badge ? badge.textContent : '',
    kind: kind ? kind.textContent : '',
  };
})
"""


class SohuAdapter:
    platform = "sohu"

    _SEARCH_URL = "https://so.tv.sohu.com/mts?wd={keyword}"
    _PLAY_INFO_URL = "https://hot.vrs.sohu.com/vrs_pc_play.action"
    _PLAYLIST_URL = "https://pl.hd.sohu.com/videolist"
    _HEADERS = {"Referer": "https://tv.sohu.com/"}

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        rows = await self._browser_search(keyword)
        items: List[VideoSiteItem] = []
        albums = 0
        for row in rows:
            href = str(row.get("href") or "")
            page_id = self._page_id(href)
            title = _clean_title(row.get("title"))
            if not page_id:
                # /item/ 是剧集介绍页，真正的播放已经交给别家平台
                albums += 1
                continue
            if not title:
                continue
            subtitle = " · ".join(
                part
                for part in (_clean_title(row.get("badge")), _clean_title(row.get("kind")))
                if part
            )
            items.append(
                VideoSiteItem(
                    id=f"sohu:{page_id}:{_encode_title(title)}",
                    platform=self.platform,
                    title=title,
                    subtitle=subtitle,
                    cover=_abs_url(row.get("cover")),
                    description="",
                    # 集数要打开播放页才知道，选集时再回填
                    episode_total=0,
                    source="搜狐视频",
                    url=f"https://tv.sohu.com/v/{page_id}.html",
                )
            )
        notice = ""
        if albums:
            notice = (
                f"另有 {albums} 部在搜狐只剩剧集介绍页，实际播放已经转到其他平台"
            )
        return items, len(items), notice

    @staticmethod
    def _page_id(href: str) -> str:
        """``tv.sohu.com/v/<base64>.html`` 里的那段就是这部作品的标识。"""
        path = urlsplit(str(href or "")).path
        match = re.match(r"^/v/([^/]+)\.s?html$", path)
        return match.group(1) if match else ""

    async def resolve(self, url: str) -> VideoSiteItem:
        """播放页 → vid → pid → 选集接口，整条链路都是明文 HTTP。"""
        page_id = self._page_id(url)
        if not page_id:
            raise VideoSiteError("这不是搜狐视频的播放页链接", status_code=400)
        try:
            return await asyncio.to_thread(self._resolve_sync, page_id)
        except requests.RequestException as exc:
            raise VideoSiteError(
                "搜狐播放页请求失败", detail=f"{type(exc).__name__}: {exc}", status_code=502
            ) from exc

    def _resolve_sync(self, page_id: str) -> VideoSiteItem:
        page_url = f"https://tv.sohu.com/v/{page_id}.html"
        vid, page_title = self._page_info(page_url)
        if not vid:
            raise VideoSiteError(
                "搜狐播放页里没有解析到视频标识",
                detail="页面结构可能改了，先刷新重试",
                status_code=502,
            )
        info = self._play_info(vid)
        pid = str(info.get("pid") or "")
        data = self._video_list(pid, vid) if pid else {}
        title = _clean_title(data.get("albumName")) or page_title
        if not title:
            raise VideoSiteError("没能从链接里认出这部作品", status_code=404)
        videos = [entry for entry in data.get("videos") or [] if isinstance(entry, dict)]
        cover = _abs_url(data.get("largeHorPicUrl"))
        if not cover:
            pics = info.get("pvpic") or {}
            cover = str(pics.get("big") or "") if isinstance(pics, dict) else ""
        if not cover and videos:
            cover = _abs_url(videos[0].get("largePicUrl"))
        return VideoSiteItem(
            id=f"sohu:{page_id}:{_encode_title(title)}",
            platform=self.platform,
            title=title,
            subtitle=_clean_title(info.get("caname")),
            cover=cover,
            description="",
            episode_total=_as_int(data.get("totalSet")) or len(videos) or 1,
            source="搜狐视频",
            url=page_url,
        )

    async def _browser_search(self, keyword: str) -> List[Dict[str, Any]]:
        """搜索页只给浏览器看：直连会先跳到反爬中介页，点一下「点击观看」才放行。"""
        context = await _browser.context()
        browser_page = await context.new_page()
        url = self._SEARCH_URL.format(keyword=requests.utils.quote(keyword))
        try:
            await browser_page.goto(url, wait_until="domcontentloaded", timeout=60000)
            await browser_page.wait_for_timeout(2000)
            if "anti-reptile" in browser_page.url:
                with contextlib.suppress(Exception):
                    await browser_page.locator("text=点击观看").first.click(timeout=4000)
                await browser_page.wait_for_timeout(3500)
                await browser_page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await browser_page.wait_for_timeout(2500)
            rows = await browser_page.evaluate(_SOHU_SEARCH_SCRIPT)
        finally:
            with contextlib.suppress(Exception):
                await browser_page.close()
        if not rows:
            utils.logger.info("[VideoSite] 搜狐搜索页没有列出作品，可能被反爬拦住")
            raise VideoSiteError(
                "搜狐搜索没有返回结果，可能触发了站点校验",
                detail="在链接下载页先打开一次搜狐视频，确认页面正常后重试",
                status_code=502,
            )
        return [row for row in rows if isinstance(row, dict)]

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 2)
        if len(parts) < 2 or not parts[1]:
            raise VideoSiteError("作品标识无效", status_code=400)
        page_id = parts[1]
        page_url = f"https://tv.sohu.com/v/{page_id}.html"
        try:
            vid, page_title = await asyncio.to_thread(self._page_info, page_url)
            if not vid:
                raise VideoSiteError(
                    "搜狐播放页里没有解析到视频标识",
                    detail="页面结构可能改了，先刷新重试",
                    status_code=502,
                )
            info = await asyncio.to_thread(self._play_info, vid)
            pid = str(info.get("pid") or "")
            # 没有 pid 的是用户上传的单条视频，自己就是一集
            data = await asyncio.to_thread(self._video_list, pid, vid) if pid else {}
        except requests.RequestException as exc:
            raise VideoSiteError(
                "搜狐接口请求失败", detail=f"{type(exc).__name__}: {exc}", status_code=502
            ) from exc
        title = _clean_title(data.get("albumName")) or page_title or (
            _decode_title(parts[2]) if len(parts) > 2 else ""
        )
        episodes: List[VideoSiteEpisode] = []
        for entry in data.get("videos") or []:
            if not isinstance(entry, dict):
                continue
            url = _abs_url(entry.get("pageUrl"))
            if not url:
                continue
            raw = _clean_title(entry.get("name"))
            show = _clean_title(entry.get("showName"))
            label, rest = _split_episode_title(raw)
            if not label and show and re.match(r"^第\s*\d+\s*[集期话案]", show):
                label = show
                rest = raw
            if not label:
                order = str(entry.get("order") or "").strip()
                if order.isdigit():
                    label = f"第{int(order)}集"
            episode_title = rest
            if title and episode_title.startswith(title):
                episode_title = episode_title[len(title):].strip(" -·、:：")
            episodes.append(
                VideoSiteEpisode(
                    index=len(episodes) + 1,
                    title=episode_title if episode_title != raw else "",
                    name=str(entry.get("order") or ""),
                    label=label,
                    url=url,
                    duration=int(float(entry.get("playLength") or 0)),
                    cover=_abs_url(entry.get("largePicUrl")),
                    # 搜狐逐集标了会员（tvIsFee），免费的集别也标成会员
                    member=_as_int(entry.get("tvIsFee")) > 0,
                )
            )
        if not episodes:
            # 单条视频（用户上传、没有所属剧集）就下载它自己
            episodes.append(
                VideoSiteEpisode(
                    index=1,
                    title="",
                    label="",
                    url=page_url,
                    duration=0,
                    cover=_abs_url((info.get("pvpic") or {}).get("big")),
                    member=_as_int(info.get("is_member_play")) > 0,
                )
            )
            return episodes, title, "这一条是单集视频，没有所属剧集"
        notice = ""
        total = _as_int(data.get("totalSet"))
        if total and len(episodes) < total:
            notice = f"播放页只列出前 {len(episodes)} 集，全剧共 {total} 集"
        members = sum(1 for episode in episodes if episode.member)
        if members:
            notice = (
                (notice + "；" if notice else "")
                + f"其中 {members} 集是会员内容，未登录搜狐会员账号只能拿到试看片段"
            )
        return episodes, title, notice

    @staticmethod
    def _page_info(page_url: str) -> Tuple[str, str]:
        """播放页里 ``var vid`` 是视频标识，``og:title`` 是标题。"""
        resp = requests.get(
            page_url, headers={"User-Agent": _UA, "Referer": "https://tv.sohu.com/"}, timeout=25
        )
        resp.raise_for_status()
        text = _decode_page(resp.content)
        match = re.search(r"var\s+vid\s*=\s*['\"]?(\d+)", text)
        vid = match.group(1) if match else ""
        title = ""
        for pattern in (
            r'property="og:title"\s+content="([^"]*)"',
            r"<title>([^<]*)</title>",
        ):
            found = re.search(pattern, text)
            if found:
                title = _clean_title(found.group(1))
                break
        title = re.sub(r"\s*-\s*(?:高清正版在线观看|搜狐视频).*$", "", title).strip()
        return vid, title

    @staticmethod
    def _play_info(vid: str) -> Dict[str, Any]:
        resp = requests.get(
            "https://hot.vrs.sohu.com/vrs_pc_play.action",
            params={"vid": vid, "ver": 1, "pflag": "pch5", "prod": "h5n", "ssl": 1},
            headers={"User-Agent": _UA, "Referer": "https://tv.sohu.com/"},
            timeout=25,
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _video_list(pid: str, vid: str) -> Dict[str, Any]:
        resp = requests.get(
            "https://pl.hd.sohu.com/videolist",
            params={
                "platform_source": "pc",
                "playlistid": pid,
                "vid": vid,
                "pagenum": 1,
                "pagesize": 500,
                "pageRule": 2,
                "order": 0,
                "withPgcVideo": 1,
                "withLookPoint": 1,
                "cnt": 1,
                "ssl": 0,
                "isShowCD": 1,
            },
            headers={"User-Agent": _UA, "Referer": "https://tv.sohu.com/"},
            timeout=25,
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}


class BilibiliAdapter:
    """B站番剧与影视（PGC）：ep / ss / md 三种链接都先换成 season 再取选集。

    普通 UGC 稿件（``/video/BV…``）不在这里处理：它没有季集概念，
    链接下载页按单条视频下，和视频站整理不是一套东西。
    """

    platform = "bili"

    _SEASON_URL = "https://api.bilibili.com/pgc/view/web/season"
    _MEDIA_URL = "https://api.bilibili.com/pgc/review/user"
    _SEARCH_URL = "https://api.bilibili.com/x/web-interface/wbi/search/type"
    _NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
    _PLAY_URL = "https://www.bilibili.com/bangumi/play/ss{season_id}"
    _HEADERS = {"Referer": "https://www.bilibili.com/"}
    _SHORT_HOSTS = ("b23.tv", "bili2233.cn")
    _TYPE_NAMES = {1: "番剧", 2: "电影", 3: "纪录片", 4: "国创", 5: "电视剧", 7: "综艺"}
    _ANIME_TYPES = (1, 4)
    _WBI_TTL = 6 * 3600
    _LINK_RE = re.compile(r"^/bangumi/(?:play/(ep|ss)|media/md)(\d+)", re.IGNORECASE)

    _wbi_keys: Optional[Tuple[str, str]] = None
    _wbi_at = 0.0

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        items: List[VideoSiteItem] = []
        seen = set()
        for search_type in ("media_bangumi", "media_ft"):
            payload = await self._search_page(search_type, keyword, page)
            for entry in ((payload.get("data") or {}).get("result")) or []:
                if not isinstance(entry, dict):
                    continue
                season_id = str(entry.get("season_id") or "").strip()
                title = _clean_title(entry.get("title"))
                if not season_id or not title or season_id in seen:
                    continue
                seen.add(season_id)
                subtitle = " · ".join(
                    part
                    for part in (
                        _clean_title(entry.get("index_show")),
                        _clean_title(entry.get("areas")),
                    )
                    if part
                )
                items.append(
                    VideoSiteItem(
                        id=self._item_id(season_id, title),
                        platform=self.platform,
                        title=title,
                        subtitle=subtitle,
                        cover=self._image(entry.get("cover")),
                        description="",
                        # 集数只在 season 接口里，展开选集时再回填
                        episode_total=0,
                        source="B站",
                        url=self._PLAY_URL.format(season_id=season_id),
                    )
                )
        return items, len(items), ""

    async def resolve(self, url: str) -> VideoSiteItem:
        target = (url or "").strip()
        if self._is_short(target):
            try:
                target = await asyncio.to_thread(self._follow_short, target)
            except requests.RequestException as exc:
                raise VideoSiteError(
                    "B站短链打不开", detail=f"{type(exc).__name__}: {exc}", status_code=502
                ) from exc
        kind, ident = self._link_ids(target)
        if not ident:
            raise VideoSiteError(
                "这不是B站番剧或影视的播放页链接",
                detail="支持 /bangumi/play/ep…、/bangumi/play/ss…、/bangumi/media/md… 和 b23.tv 短链",
                status_code=400,
            )
        result = await self._season(kind, ident)
        title = _clean_title(result.get("title") or result.get("season_title"))
        if not title:
            raise VideoSiteError("没能从链接里认出这部作品", status_code=404)
        season_id = str(result.get("season_id") or "")
        return VideoSiteItem(
            id=self._item_id(season_id, title),
            platform=self.platform,
            title=title,
            subtitle=self._subtitle(result),
            cover=self._image(result.get("cover")),
            description=_clean_title(result.get("evaluate")),
            episode_total=_as_int(result.get("total")) or 1,
            source="B站",
            url=self._PLAY_URL.format(season_id=season_id),
        )

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 2)
        season_id = parts[1] if len(parts) > 1 else ""
        if not season_id.isdigit():
            raise VideoSiteError("作品标识无效", status_code=400)
        result = await self._season("ss", season_id)
        fallback = _decode_title(parts[2]) if len(parts) > 2 else ""
        title = _clean_title(result.get("title") or result.get("season_title")) or fallback
        type_no = _as_int(result.get("type"))
        unit = "话" if type_no in self._ANIME_TYPES else "集"
        episodes: List[VideoSiteEpisode] = []
        for entry in result.get("episodes") or []:
            if not isinstance(entry, dict):
                continue
            ep_id = str(entry.get("id") or "")
            url = _abs_url(entry.get("link")) or (
                f"https://www.bilibili.com/bangumi/play/ep{ep_id}" if ep_id else ""
            )
            if not url:
                continue
            raw = _clean_title(entry.get("title"))
            duration_ms = _as_int(entry.get("duration"))
            episodes.append(
                VideoSiteEpisode(
                    index=len(episodes) + 1,
                    title=_clean_title(entry.get("long_title")),
                    name=ep_id,
                    label=self._episode_label(raw, len(episodes) + 1, unit),
                    url=url,
                    duration=duration_ms // 1000 if duration_ms else 0,
                    cover=self._image(entry.get("cover")),
                    member="会员" in _clean_title(entry.get("badge")),
                )
            )
        notice = ""
        total = _as_int(result.get("total"))
        if total and len(episodes) < total:
            notice = f"共 {total} {unit}，目前放出 {len(episodes)} {unit}"
        members = sum(1 for episode in episodes if episode.member)
        if members:
            notice = (
                (notice + "；" if notice else "")
                + f"其中 {members} {unit}是大会员内容，未登录 B站账号只能拿到试看片段"
            )
        return episodes, title, notice

    # ------------------------------------------------------------------ 内部

    @classmethod
    def _is_short(cls, url: str) -> bool:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            return False
        return host in cls._SHORT_HOSTS

    @staticmethod
    def _follow_short(url: str) -> str:
        """b23.tv 短链只做 302，跟着跳到真正的播放页再解析。"""
        resp = requests.get(
            url, headers={"User-Agent": _UA}, timeout=20, allow_redirects=True
        )
        resp.raise_for_status()
        return resp.url

    @classmethod
    def _link_ids(cls, url: str) -> Tuple[str, str]:
        try:
            path = urlsplit(url).path
        except ValueError:
            return "", ""
        match = cls._LINK_RE.match(path)
        if not match:
            return "", ""
        return (match.group(1) or "md").lower(), match.group(2)

    async def _season(self, kind: str, ident: str) -> Dict[str, Any]:
        """ep / ss / md 都收敛成一次 season 请求。"""
        season_id = ident
        if kind == "md":
            media = await _http_json(
                self._MEDIA_URL, params={"media_id": ident}, headers=self._HEADERS
            )
            season_id = str(
                (((media.get("result") or {}).get("media")) or {}).get("season_id") or ""
            )
            if not season_id:
                raise VideoSiteError("这个媒体页还没有关联番剧或影视", status_code=404)
        params = {"ep_id": ident} if kind == "ep" else {"season_id": season_id}
        payload = await _http_json(self._SEASON_URL, params=params, headers=self._HEADERS)
        result = payload.get("result") or {}
        if payload.get("code") != 0 or not result.get("season_id"):
            raise VideoSiteError(
                self._season_error(payload),
                detail=f"code={payload.get('code')}",
                status_code=404,
            )
        return result

    @staticmethod
    def _season_error(payload: Dict[str, Any]) -> str:
        code = payload.get("code")
        message = str(payload.get("message") or "")
        if code == -404:
            return "B站没有这个番剧或影视"
        if code in (-403, -10403):
            return "B站限制了这部作品的访问（地区或会员限制）"
        return f"B站接口返回错误：{message or code}"

    async def _search_page(
        self, search_type: str, keyword: str, page: int
    ) -> Dict[str, Any]:
        keys = await self._wbi_sign_keys()
        params = BilibiliSign(keys[0], keys[1]).sign(
            {"search_type": search_type, "keyword": keyword, "page": page}
        )
        payload = await _http_json(
            self._SEARCH_URL,
            params=params,
            headers={"Referer": "https://search.bilibili.com/"},
        )
        if payload.get("code") != 0:
            raise VideoSiteError(
                "B站搜索被拒绝，可能触发了风控",
                detail=str(payload.get("message") or payload.get("code") or ""),
                status_code=502,
            )
        return payload

    async def _wbi_sign_keys(self) -> Tuple[str, str]:
        """wbi 签名密钥六小时有效，过期再取一次；导航接口不登录也能拿。"""
        now = time.time()
        cached = type(self)._wbi_keys
        if cached and now - type(self)._wbi_at < self._WBI_TTL:
            return cached
        payload = await _http_json(self._NAV_URL, headers=self._HEADERS)
        wbi = (payload.get("data") or {}).get("wbi_img") or {}
        img_key = str(wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
        sub_key = str(wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
        if not img_key or not sub_key:
            raise VideoSiteError(
                "B站没有返回搜索签名密钥",
                detail="可能被风控拦截，稍后再试或直接粘贴播放页链接",
                status_code=502,
            )
        type(self)._wbi_keys = (img_key, sub_key)
        type(self)._wbi_at = now
        return img_key, sub_key

    @staticmethod
    def _item_id(season_id: str, title: str) -> str:
        return f"bili:{season_id}:{_encode_title(title)}"

    @staticmethod
    def _image(value: Any) -> str:
        """B站图床两个协议都在用，页面是 https，统一补成 https。"""
        text = _abs_url(value)
        return "https://" + text[len("http://") :] if text.startswith("http://") else text

    @classmethod
    def _subtitle(cls, result: Dict[str, Any]) -> str:
        type_name = cls._TYPE_NAMES.get(_as_int(result.get("type")), "")
        publish = result.get("publish") or {}
        year = str(publish.get("pub_time") or "")[:4]
        return " · ".join(part for part in (type_name, year) if part)

    @staticmethod
    def _episode_label(raw: str, index: int, unit: str) -> str:
        text = (raw or "").strip()
        if text.isdigit():
            return f"第{int(text)}{unit}"
        match = re.search(r"第\s*(\d+)\s*([话集期])", text)
        if match:
            return f"第{int(match.group(1))}{match.group(2)}"
        # 「正片」这类没有集号的条目原样当标签
        return text or f"第{index}{unit}"


class HongguoAdapter:
    """红果短剧：匿名协议客户端直连 App 接口（hongguo_client），不走浏览器。

    搜索与剧集列表在这里；分集视频下载见 _download_one 的 hongguo 分支
    （playback 模型 + ffmpeg 解密，落在 link_download 的 hongguo 模式）。
    """

    platform = "hongguo"
    # 种子召回条数：多一页原始结果便于看到长版/副标题条目
    _PAGE_SIZE = 20
    # 返回给前端的每页条数：首屏只探够这一页就返回，点「加载更多」再续探
    _PAGE_ITEMS = 10
    # 红果搜索对裸词常只召回一季（如「万妖图录传」只回第一季），其余季要用
    # 「base+第N季」变体词才召回得到，这里做同系列补召回
    _SEASON_TAIL = re.compile(r"第([0-9０-９一二两三四五六七八九十]+)(季|部)")
    # 正版季用「剧名：第N季」命名；同一部剧还有一路无冒号长版
    # （实测「持械入宋第二季」143 集 / 「第三季」341 集），靠分隔符分开两套
    _SEASON_STYLE = re.compile(r"[：:·•—\-]\s*第")
    # 季数必须探到收敛：写死上限会漏季（「持械入宋」实测 10 季、「烬九州」30+ 季）
    _SEASON_PROBE_MAX = 40
    # 每批并发几个变体词；一批就是首屏的量，批内连续 _SEASON_PROBE_MISS 个
    # 季号都不存在就认为探完
    _SEASON_PROBE_BATCH = 10
    _SEASON_PROBE_MISS = 2
    # 同一关键词短时间内翻页不必重新探季；现场也记着已探到哪个季号
    _SERIES_CACHE_TTL = 300
    _SERIES_CACHE_MAX = 64
    _series_cache: Dict[str, Dict[str, Any]] = {}
    _SEASON_UNITS = {
        "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
        "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
    }
    # 封面是 App 图床的 HEIC（浏览器不渲染），经本地代理转成 JPEG
    _COVER_HOST_SUFFIX = ".fqnovelpic.com"
    _COVER_CACHE = RUNTIME_DIR / "hongguo_covers"

    @classmethod
    def cover_proxy_url(cls, url: str) -> str:
        if not url:
            return ""
        return f"/api/video-site/hongguo/cover?u={quote(url, safe='')}"

    @classmethod
    async def load_cover(cls, url: str) -> bytes:
        host = urlsplit(url).hostname or ""
        if not host.endswith(cls._COVER_HOST_SUFFIX):
            raise VideoSiteError("只代理红果图床的封面地址", status_code=400)
        cache = cls._COVER_CACHE / f"{hashlib.sha1(urlsplit(url).path.encode()).hexdigest()}.jpg"
        if cache.exists():
            return cache.read_bytes()
        data, mime = await asyncio.to_thread(cls._fetch_cover, url)
        if mime.startswith("image/heic"):
            data = await asyncio.to_thread(cls._heic_to_jpeg, data)
        cls._COVER_CACHE.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(data)
        return data

    @staticmethod
    def _fetch_cover(url: str) -> Tuple[bytes, str]:
        resp = requests.get(url, headers={"User-Agent": _UA}, timeout=20)
        resp.raise_for_status()
        return resp.content, (resp.headers.get("Content-Type") or "").lower()

    @staticmethod
    def _heic_to_jpeg(data: bytes) -> bytes:
        import io

        from PIL import Image
        import pillow_heif

        pillow_heif.register_heif_opener()
        with Image.open(io.BytesIO(data)) as image:
            image.convert("RGB").save(buffer := io.BytesIO(), format="JPEG", quality=88)
        return buffer.getvalue()

    async def search(self, keyword: str, page: int) -> Tuple[List[VideoSiteItem], int, str]:
        query = keyword.strip()
        if page == 1 and re.search(r"https?://", query, re.I):
            item = await self.resolve(query)
            return [item], 1, ""
        if page <= 1:
            rows, has_more = await self._call(
                hongguo_client.search(query, count=self._PAGE_SIZE, offset=0)
            )
            state = await self._start_series(query, rows)
            if state is None:
                items = self._rows_to_items(rows[: self._PAGE_ITEMS])
                notice = "" if has_more or len(rows) > self._PAGE_ITEMS else "没有更多结果了"
                return items, len(items), notice
            page_rows, notice = await self._next_page(state)
            return self._rows_to_items(page_rows), len(page_rows), notice
        state = self._load_state(query)
        if state is None:
            # 进程内现场已过期或服务重启：退回原始分页，不重新探季
            rows, has_more = await self._call(
                hongguo_client.search(
                    query, count=self._PAGE_ITEMS, offset=(page - 1) * self._PAGE_ITEMS
                )
            )
            items = self._rows_to_items(rows)
            return items, len(items), "" if has_more else "没有更多结果了"
        page_rows, notice = await self._next_page(state)
        return self._rows_to_items(page_rows), len(page_rows), notice

    @classmethod
    def _season_number(cls, text: str) -> int:
        t = (text or "").strip().translate(str.maketrans("０１２３４５６７８９", "0123456789"))
        if t.isdigit():
            return int(t)
        units = cls._SEASON_UNITS
        if t == "十":
            return 10
        if t.startswith("十") and t[1:] in units:
            return 10 + units[t[1:]]
        if t.endswith("十") and t[:-1] in units:
            return units[t[:-1]] * 10
        head, sep, tail = t.partition("十")
        if sep and head in units and tail in units:
            return units[head] * 10 + units[tail]
        return units.get(t, 0)

    @classmethod
    def _season_label(cls, num: int, arabic: bool) -> str:
        if arabic:
            return str(num)
        units = "零一二三四五六七八九"
        if num < 10:
            return units[num]
        if num == 10:
            return "十"
        tens, rest = divmod(num, 10)
        head = (units[tens] + "十") if tens else "十"
        return head + (units[rest] if rest else "")

    async def _start_series(
        self, query: str, rows: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """第一页确认是多季剧时建展开现场，后续页从这里接着探。"""
        if self._SEASON_TAIL.search(query):
            return None
        base = _normalize_title(query)
        if len(base) < 2:
            return None
        members = [row for row in rows if self._is_series_row(row, base)]
        cached = self._load_state(query)
        if cached is not None:
            # 刷新/重搜同一关键词：沿用已探到的现场，只把首页重新发一遍
            for row in members:
                self._take_series_row(row, base, cached["rows"])
            known = {str(row.get("id") or "") for row in self._ordered_rows(cached)}
            cached["rest"].extend(
                row
                for row in rows
                if str(row.get("id") or "") not in known
                and base in _normalize_title(_clean_title(row.get("title")))
            )
            cached["served"] = set()
            cached["at"] = time.monotonic()
            self._drop_parallel(base, cached["rows"])
            return cached
        # 只有第一页出现「去掉季尾缀正好等于查询词」的条目才算搜到了具体剧集，
        # 否则泛词（如「大明」）会把一堆同前缀的剧都拉进来
        if not any(self._season_series_of(row, base) for row in members):
            # 只回了无季后缀的主条目时，先问服务端它是不是多季剧再决定要不要探季
            if not await self._seed_is_multi_season(base, members):
                return None
        found: Dict[str, Dict[str, Any]] = {}
        for row in members:
            self._take_series_row(row, base, found)
        # 补召回生效说明用户搜的是具体剧名，搜索页夹带的推荐流只留标题沾边的
        rest = [
            row
            for row in rows
            if str(row.get("id") or "") not in found
            and base in _normalize_title(_clean_title(row.get("title")))
        ]
        self._drop_parallel(base, found)
        state = {
            "base": base,
            "at": time.monotonic(),
            "rows": found,
            "rest": rest,
            "served": set(),
            "cursor": 1,
            "misses": 0,
            "done": False,
            # 阿拉伯写法召回更宽（实测「第3季」能带出无冒号长版，「第三季」只回 1 条）
            "arabic": True,
            "suffix": self._season_suffix(members),
        }
        self._store_state(state)
        return state

    async def _next_page(
        self, state: Dict[str, Any]
    ) -> Tuple[List[Dict[str, Any]], str]:
        fresh = self._fresh_rows(state)
        # 先攒够一页再发：边探边发会让排在后面的无季条目插到季号行前面
        while len(fresh) < self._PAGE_ITEMS and not state["done"]:
            await self._advance(state)
            fresh = self._fresh_rows(state)
        rows = fresh[: self._PAGE_ITEMS]
        state["served"].update(str(row.get("id") or "") for row in rows)
        notice = "没有更多结果了" if state["done"] and not self._has_fresh(state) else ""
        return rows, notice

    @classmethod
    def _fresh_rows(cls, state: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [
            row
            for row in cls._ordered_rows(state)
            if str(row.get("id") or "") not in state["served"]
        ]

    @classmethod
    def _ordered_rows(cls, state: Dict[str, Any]) -> List[Dict[str, Any]]:
        series = sorted(state["rows"].values(), key=lambda row: cls._series_sort_key(row))
        return series + list(state["rest"])

    @classmethod
    def _has_fresh(cls, state: Dict[str, Any]) -> bool:
        return bool(cls._fresh_rows(state))

    async def _advance(self, state: Dict[str, Any]) -> None:
        """再探一批季号；连续两个季号不存在就收尾。"""
        if state["done"]:
            return
        batch = list(
            range(
                state["cursor"],
                min(state["cursor"] + self._SEASON_PROBE_BATCH, self._SEASON_PROBE_MAX + 1),
            )
        )
        if not batch:
            state["done"] = True
            return
        state["cursor"] = batch[-1] + 1
        have = {self._season_of(row) for row in state["rows"].values()}
        todo = [num for num in batch if num not in have]
        if todo:
            added = await self._probe_batch(
                state["base"], todo, state["suffix"], state["arabic"], state["rows"]
            )
            if not added and state["arabic"]:
                # 有些剧只认中文数字写法，换一种写法把这批再探一次
                await self._probe_batch(
                    state["base"], todo, state["suffix"], False, state["rows"]
                )
                state["arabic"] = False
            self._drop_parallel(state["base"], state["rows"])
            have = {self._season_of(row) for row in state["rows"].values()}
        # 批内按季号顺序看，连续两个季号都不存在就认为已经探完
        for num in batch:
            if num in have:
                state["misses"] = 0
            else:
                state["misses"] += 1
                if state["misses"] >= self._SEASON_PROBE_MISS:
                    break
        if state["misses"] >= self._SEASON_PROBE_MISS or state["cursor"] > self._SEASON_PROBE_MAX:
            state["done"] = True

    def _store_state(self, state: Dict[str, Any]) -> None:
        base = state["base"]
        if len(self._series_cache) >= self._SERIES_CACHE_MAX and base not in self._series_cache:
            self._series_cache.pop(next(iter(self._series_cache)))
        self._series_cache[base] = state

    def _load_state(self, query: str) -> Optional[Dict[str, Any]]:
        state = self._series_cache.get(_normalize_title(query))
        if state is None:
            return None
        if time.monotonic() - state["at"] > self._SERIES_CACHE_TTL:
            self._series_cache.pop(state["base"], None)
            return None
        return state

    def _rows_to_items(self, rows: List[Dict[str, Any]]) -> List[VideoSiteItem]:
        items: List[VideoSiteItem] = []
        for row in rows:
            title = _clean_title(row.get("title"))
            series_id = str(row.get("id") or "")
            if not title or not series_id:
                continue
            count = _as_int(row.get("episode_count"))
            items.append(
                VideoSiteItem(
                    id=f"hongguo:{series_id}:{_encode_title(title)}",
                    platform=self.platform,
                    title=title,
                    subtitle=f"短剧 · 共{count}集" if count else "短剧",
                    cover=self.cover_proxy_url(str(row.get("cover") or "")),
                    description=_clean_title(row.get("description")),
                    episode_total=count or 0,
                    source="红果短剧",
                    # 红果只有 App 播放页，没有可供下载引擎解析的 web 播放页
                    url="",
                )
            )
        return items

    async def _seed_is_multi_season(
        self, base: str, members: List[Dict[str, Any]]
    ) -> bool:
        # 「烬九州」这类剧的裸词搜索有时只回无后缀主条目，靠详情里的
        # is_multi_season 判断它还有没有后续季
        for row in members:
            if _normalize_title(_clean_title(row.get("title"))) != base:
                continue
            sid = str(row.get("id") or "")
            if not sid.isdigit():
                continue
            try:
                series, _ = await self._call(hongguo_client.series(sid))
            except VideoSiteError:
                return False
            return bool(series.get("is_multi_season"))
        return False

    async def _probe_batch(
        self,
        base: str,
        nums: List[int],
        suffix: str,
        arabic: bool,
        found: Dict[str, Dict[str, Any]],
    ) -> int:
        responses = await asyncio.gather(
            *(self._probe_season(base, num, suffix, arabic) for num in nums),
            return_exceptions=True,
        )
        added = 0
        for result in responses:
            if isinstance(result, BaseException):
                continue
            for row in result:
                if self._take_series_row(row, base, found) and self._season_of(row):
                    added += 1
        return added

    @classmethod
    def _take_series_row(
        cls, row: Dict[str, Any], base: str, bucket: Dict[str, Dict[str, Any]]
    ) -> int:
        sid = str(row.get("id") or "")
        if not sid or sid in bucket or not cls._is_series_row(row, base):
            return 0
        bucket[sid] = row
        return 1

    @staticmethod
    def _is_series_row(row: Dict[str, Any], base: str) -> bool:
        title = _normalize_title(_clean_title(row.get("title")))
        return title.startswith(base)

    @classmethod
    def _season_series_of(cls, row: Dict[str, Any], base: str) -> bool:
        """条目是不是「查询词 + 第N季」，用来确认搜到的是具体剧集而不是泛词。"""
        title = _normalize_title(_clean_title(row.get("title")))
        if not cls._SEASON_TAIL.search(title):
            return False
        return cls._SEASON_TAIL.sub("", title) == base

    @classmethod
    def _season_of(cls, row: Dict[str, Any]) -> int:
        tail = cls._SEASON_TAIL.search(_normalize_title(_clean_title(row.get("title"))))
        return cls._season_number(tail.group(1)) if tail else 0

    @classmethod
    def _season_suffix(cls, rows: List[Dict[str, Any]]) -> str:
        for row in rows:
            tail = cls._SEASON_TAIL.search(_normalize_title(_clean_title(row.get("title"))))
            if tail:
                return tail.group(2)
        return "季"

    @classmethod
    def _drop_parallel(cls, base: str, rows: Dict[str, Dict[str, Any]]) -> None:
        """同一部剧常有两套上传：正版「剧名：第N季」与无冒号长版。

        以第一季的命名风格为准，同一季的两套只留风格一致的那套；正版带分隔符时，
        同名裸条目也是另一套上传，一并去掉。
        """
        style: Optional[bool] = None
        for row in rows.values():
            if cls._season_of(row) == 1:
                style = bool(cls._SEASON_STYLE.search(_clean_title(row.get("title"))))
                break
        if style is None:
            return
        by_season: Dict[int, List[str]] = {}
        for sid, row in rows.items():
            num = cls._season_of(row)
            if num:
                by_season.setdefault(num, []).append(sid)
        for sids in by_season.values():
            if len(sids) < 2:
                continue
            keep = [
                sid for sid in sids
                if bool(cls._SEASON_STYLE.search(_clean_title(rows[sid].get("title")))) == style
            ]
            if not keep:
                continue
            for sid in sids:
                if sid not in keep:
                    rows.pop(sid, None)
        if not style:
            return
        for sid, row in list(rows.items()):
            if not cls._season_of(row) and _normalize_title(_clean_title(row.get("title"))) == base:
                rows.pop(sid, None)

    @classmethod
    def _series_sort_key(cls, row: Dict[str, Any]) -> Tuple[int, int, int, str]:
        # 有季号的按季升序；同一季号长版（集数多）在前；番外/新编等无季号的排最后
        num = cls._season_of(row)
        count = _as_int(row.get("episode_count"))
        return (0 if num else 1, num, -count, _clean_title(row.get("title")))

    @staticmethod
    async def _probe_season(base: str, num: int, suffix: str, arabic: bool) -> List[Dict[str, Any]]:
        # 一次多要一些：实测探测词会顺带召回同系列的番外/合集条目
        rows, _ = await hongguo_client.search(
            f"{base}第{HongguoAdapter._season_label(num, arabic)}{suffix}", count=20
        )
        return rows

    async def episodes(self, item_id: str) -> Tuple[List[VideoSiteEpisode], str, str]:
        parts = item_id.split(":", 2)
        if len(parts) < 2 or not parts[1].isdigit():
            raise VideoSiteError("作品标识无效", status_code=400)
        series, rows = await self._call(hongguo_client.series(parts[1]))
        title = _clean_title(series.get("title")) or (
            _decode_title(parts[2]) if len(parts) > 2 else ""
        )
        episodes: List[VideoSiteEpisode] = []
        blocked = 0
        for row in rows:
            number = _as_int(row.get("number")) or (len(episodes) + 1)
            label, pure = _split_episode_title(_clean_title(row.get("title")))
            if not label:
                label = f"第{number}集"
            playable = bool(row.get("playable"))
            if not playable:
                blocked += 1
            episodes.append(
                VideoSiteEpisode(
                    index=len(episodes) + 1,
                    title="" if pure == label else pure,
                    label=label,
                    # 下载走专用管线，靠 vid 找回这一集的播放模型
                    url="",
                    duration=_as_int(row.get("duration")),
                    cover=self.cover_proxy_url(str(row.get("cover") or "")),
                    vid=str(row.get("id") or ""),
                    member=not playable,
                )
            )
        notice = ""
        if blocked:
            notice = f"有 {blocked} 集暂不可播，无法下载"
        return episodes, title, notice

    def _series_to_item(self, series: Dict[str, Any], fallback_count: int = 0) -> VideoSiteItem:
        title = _clean_title(series.get("title")) or "红果短剧"
        series_id = str(series.get("id") or "").strip()
        count = _as_int(series.get("episode_count")) or fallback_count
        return VideoSiteItem(
            id=f"hongguo:{series_id}:{_encode_title(title)}",
            platform=self.platform,
            title=title,
            subtitle=f"短剧 · 共{count}集" if count else "短剧",
            cover=self.cover_proxy_url(str(series.get("cover") or "")),
            description=_clean_title(series.get("description")),
            episode_total=count or 0,
            source="红果短剧",
            url="",
        )

    @staticmethod
    def _extract_hongguo_candidates(text: str) -> Tuple[List[str], List[str], List[str]]:
        """从红果分享链接、重定向地址或 HTML 文本中提取 (series_ids, video_ids, titles)。"""
        from urllib.parse import parse_qs, unquote

        series_ids: List[str] = []
        video_ids: List[str] = []
        titles: List[str] = []

        def _add(bucket: List[str], val: str) -> None:
            v = (val or "").strip()
            if v and v not in bucket:
                bucket.append(v)

        # 1. 提取书名号《...》或【...】中的剧名
        for m in re.finditer(r"《([^《》\r\n]{1,60})》", text):
            cand = m.group(1).strip()
            if cand and cand not in ("红果免费短剧", "红果短剧", "番茄小说", "番茄短剧"):
                _add(titles, cand)

        # 2. 解析 URL 查询参数与路径
        url_match = re.search(r"https?://[^\s\"'<>]+", text)
        target_url = url_match.group(0) if url_match else text
        try:
            parsed = urlsplit(target_url)
            qs = parse_qs(parsed.query)
            for key in (
                "series_id",
                "seriesId",
                "series_id_str",
                "book_id",
                "bookId",
                "short_play_id",
                "shortPlayId",
                "album_id",
                "albumId",
                "sp_id",
                "drama_id",
            ):
                for val in qs.get(key, []):
                    if val.strip().isdigit():
                        _add(series_ids, val.strip())
            for key in (
                "video_id",
                "videoId",
                "from_video_id",
                "group_id",
                "groupId",
                "item_id",
                "itemId",
                "vid",
                "episode_id",
            ):
                for val in qs.get(key, []):
                    if val.strip().isdigit():
                        _add(video_ids, val.strip())
            for key in ("title", "series_title", "book_name", "name", "keyword", "query", "q"):
                for val in qs.get(key, []):
                    decoded = _clean_title(unquote(val))
                    if decoded:
                        _add(titles, decoded)

            path = parsed.path or ""
            for m in re.finditer(
                r"/(?:series|short_play|book|page|drama|album|detail)/(\d{10,24})",
                path,
                re.I,
            ):
                _add(series_ids, m.group(1))
            for m in re.finditer(
                r"/(?:hongguo|video|episode|play|item)/(\d{10,24})",
                path,
                re.I,
            ):
                _add(video_ids, m.group(1))
            for m in re.finditer(r"/(\d{15,22})(?:\.html|/|$)", path):
                _add(series_ids, m.group(1))
                _add(video_ids, m.group(1))
        except Exception:
            pass

        # 3. 从 JSON / HTML 文本中提取字段
        for m in re.finditer(
            r'"(?:series_id|series_id_str|book_id|short_play_id|album_id)"\s*:\s*"?(\d{10,24})"?',
            text,
        ):
            _add(series_ids, m.group(1))
        for m in re.finditer(
            r'"(?:video_id|from_video_id|group_id|item_id|vid)"\s*:\s*"?(\d{10,24})"?',
            text,
        ):
            _add(video_ids, m.group(1))
        for m in re.finditer(
            r'"(?:series_title|book_name|drama_title|album_name)"\s*:\s*"([^"\\]{1,80})"',
            text,
        ):
            cleaned = _clean_title(m.group(1))
            if cleaned and cleaned not in ("红果免费短剧", "红果短剧"):
                _add(titles, cleaned)
        for m in re.finditer(
            r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
            text,
            re.I,
        ):
            cleaned = _clean_title(re.sub(r"[-_｜|—].*?(?:红果|番茄).*$", "", m.group(1)))
            if cleaned and cleaned not in ("红果免费短剧", "红果短剧"):
                _add(titles, cleaned)
        title_tag = re.search(r"<title[^>]*>([^<]+)</title>", text, re.I)
        if title_tag:
            raw_t = _clean_title(title_tag.group(1))
            raw_t = re.sub(r"[-_｜|—].*?(?:红果|番茄|免费短剧).*$", "", raw_t).strip()
            if raw_t and raw_t not in ("红果免费短剧", "红果短剧", "番茄小说"):
                _add(titles, raw_t)

        return series_ids, video_ids, titles

    @staticmethod
    def _fetch_share_page(url: str) -> Tuple[str, str]:
        mobile_ua = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
        )
        resp = requests.get(
            url,
            headers={"User-Agent": mobile_ua, "Accept-Language": "zh-CN,zh;q=0.9"},
            timeout=12,
            allow_redirects=True,
        )
        return str(resp.url or url), (resp.text or "")[:200000]

    async def resolve(self, url: str) -> VideoSiteItem:
        raw = (url or "").strip()
        if not raw:
            raise VideoSiteError("请先粘贴红果短剧分享链接或输入剧名", status_code=400)

        # 支持直接传 hongguo:<series_id> 或纯数字 series_id
        if raw.startswith("hongguo:"):
            parts = raw.split(":", 2)
            if len(parts) >= 2 and parts[1].isdigit():
                series, rows = await self._call(hongguo_client.series(parts[1]))
                return self._series_to_item(series, len(rows))
        if raw.isdigit() and len(raw) >= 10:
            try:
                series, rows = await self._call(hongguo_client.series(raw))
                return self._series_to_item(series, len(rows))
            except Exception:
                series, rows = await self._call(hongguo_client.series_by_video_id(raw))
                return self._series_to_item(series, len(rows))

        series_ids, video_ids, titles = self._extract_hongguo_candidates(raw)

        for sid in series_ids:
            try:
                series, rows = await self._call(hongguo_client.series(sid))
                return self._series_to_item(series, len(rows))
            except Exception:
                continue

        for vid in video_ids:
            try:
                series, rows = await self._call(hongguo_client.series_by_video_id(vid))
                return self._series_to_item(series, len(rows))
            except Exception:
                try:
                    series, rows = await self._call(hongguo_client.series(vid))
                    return self._series_to_item(series, len(rows))
                except Exception:
                    continue

        # 若初始 URL 未直接命中，跟随重定向并抓取分享页 HTML
        url_match = re.search(r"https?://[^\s\"'<>，,。！!？?）)】》]+", raw)
        target_url = url_match.group(0) if url_match else (
            raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        )
        try:
            final_url, html_text = await asyncio.to_thread(self._fetch_share_page, target_url)
            s2, v2, t2 = self._extract_hongguo_candidates(final_url + "\n" + html_text)
            for sid in s2:
                if sid not in series_ids:
                    try:
                        series, rows = await self._call(hongguo_client.series(sid))
                        return self._series_to_item(series, len(rows))
                    except Exception:
                        continue
            for vid in v2:
                if vid not in video_ids:
                    try:
                        series, rows = await self._call(hongguo_client.series_by_video_id(vid))
                        return self._series_to_item(series, len(rows))
                    except Exception:
                        try:
                            series, rows = await self._call(hongguo_client.series(vid))
                            return self._series_to_item(series, len(rows))
                        except Exception:
                            continue
            for t in t2:
                if t not in titles:
                    titles.append(t)
        except Exception:
            pass

        # 使用提取到的剧名回退搜索
        for title_q in titles:
            items, _, _ = await self.search(title_q, 1)
            if items:
                return items[0]

        raise VideoSiteError(
            "未能从该链接识别出红果短剧作品 ID，请直接粘贴含《剧名》的分享口令或输入短剧名称搜索",
            status_code=400,
        )

    @staticmethod
    async def _call(awaitable) -> Any:
        try:
            return await awaitable
        except HongguoError as exc:
            raise VideoSiteError(str(exc), status_code=502) from exc


ADAPTERS = {
    "qq": TencentAdapter(),
    "youku": YoukuAdapter(),
    "iqiyi": IqiyiAdapter(),
    "mgtv": MgtvAdapter(),
    "migu": MiguAdapter(),
    "sohu": SohuAdapter(),
    "bili": BilibiliAdapter(),
    "hongguo": HongguoAdapter(),
}


# --------------------------------------------------------------------- 链接解析


# 播放页链接按域名认平台，主域及其子域都算（m.iqiyi.com、m.v.qq.com 之类）
_LINK_PLATFORM_HOSTS: Tuple[Tuple[str, str], ...] = (
    ("v.qq.com", "qq"),
    ("youku.com", "youku"),
    ("iqiyi.com", "iqiyi"),
    ("mgtv.com", "mgtv"),
    ("miguvideo.com", "migu"),
    ("sohu.com", "sohu"),
    ("bilibili.com", "bili"),
    ("b23.tv", "bili"),
    ("bili2233.cn", "bili"),
    ("hongguoduanju.com", "hongguo"),
    ("fqnovel.com", "hongguo"),
    ("fanqienovel.com", "hongguo"),
    ("fqnovelpic.com", "hongguo"),
    ("novelquickapp.com", "hongguo"),
    ("changdunovel.com", "hongguo"),
    ("novelfm.com", "hongguo"),
    ("snssdk.com", "hongguo"),
)


def _link_platform(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    for suffix, platform in _LINK_PLATFORM_HOSTS:
        if host == suffix or host.endswith("." + suffix):
            return platform
    return ""


async def resolve_video_site_link(
    url: str, hint_platform: Optional[str] = None
) -> VideoSiteItem:
    """播放页链接 → 作品卡片。

    支持腾讯视频、优酷、爱奇艺、芒果TV、咪咕视频、搜狐视频、
    B站番剧/影视播放页（``/bangumi/…``，含 b23.tv 短链）以及红果短剧分享链接。
    """
    raw_text = (url or "").strip()
    if not raw_text:
        raise VideoSiteError("请先粘贴播放页链接", status_code=400)
    url_match = re.search(r"https?://[^\s\"'<>，,。！!？?）)】》]+", raw_text)
    text = url_match.group(0) if url_match else raw_text
    if not text.startswith(("http://", "https://")):
        text = f"https://{text}"
    platform = _link_platform(text)
    if not platform and (
        "红果" in raw_text
        or "series_id=" in text
        or "short_play_id=" in text
        or hint_platform == "hongguo"
    ):
        platform = "hongguo"
    if not platform:
        raise VideoSiteError(
            "只支持腾讯视频、优酷、爱奇艺、芒果TV、咪咕视频、搜狐视频、"
            "B站番剧/影视及红果短剧的播放页/分享链接",
            status_code=400,
        )
    if platform == "hongguo":
        return await ADAPTERS["hongguo"].resolve(raw_text)
    return await ADAPTERS[platform].resolve(text)


# --------------------------------------------------------------------- 下载调度


class VideoSiteManager:
    """搜索与选集结果留在内存，选集下载排队执行，进度实时可查。

    下载任务记录会落盘到 ``.runtime/video_site_tasks.json``，重启后任务面板
    与选集角的「已完成」还在。已在跑的任务重启不了，恢复时按底层下载记录
    对账：底下的成品已收编就算完成，否则标成中断。
    """

    def __init__(
        self,
        storage: Optional[Path] = VIDEO_TASKS_PATH,
        watchlist_storage: Optional[Path] = None,
    ) -> None:
        self._items: Dict[str, VideoSiteItem] = {}
        self._episodes: Dict[str, List[VideoSiteEpisode]] = {}
        # 作品 id → 作品名：任务标题与成品文件名都要用它
        self._work_titles: Dict[str, str] = {}
        self._tasks: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._workers: Dict[str, asyncio.Task] = {}
        self._storage = storage
        if watchlist_storage is not None:
            self._watchlist_storage: Optional[Path] = watchlist_storage
        elif storage is None:
            self._watchlist_storage = None
        elif storage == VIDEO_TASKS_PATH:
            self._watchlist_storage = VIDEO_WATCHLIST_PATH
        else:
            self._watchlist_storage = storage.with_name("video_site_watchlist.json")
        self._watchlist: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._last_persist = 0.0
        self._restore_tasks()
        self._restore_watchlist()

    # ------------------------------------------------------------------ 记录落盘

    def _persist(self) -> None:
        if self._storage is None:
            return
        payload = [
            {
                "id": record["id"],
                "platform": record.get("platform", ""),
                "item_id": record.get("item_id", ""),
                "title": record.get("title", ""),
                "status": record["status"],
                "total": record["total"],
                "finished": record["finished"],
                "failed": record["failed"],
                "items": [entry.model_dump() for entry in record["items"]],
                "created_at": record.get("created_at", ""),
                "started_at": record.get("started_at", ""),
                "finished_at": record.get("finished_at", ""),
                "notice": record.get("notice", ""),
                "quality": record.get("quality", "720p"),
                "concurrency": int(record.get("concurrency") or 1),
                "episodes_snapshot": [
                    ep.model_dump()
                    for ep in (record.get("episodes_snapshot") or {}).values()
                ],
            }
            for record in self._tasks.values()
        ]
        self._storage.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._storage.with_name(self._storage.name + ".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(temp_path, self._storage)
        except OSError as exc:
            utils.logger.warning(f"[VideoSite] 写入下载任务记录失败: {exc}")

    def _persist_throttled(self) -> None:
        now = time.monotonic()
        if now - self._last_persist < 2.0:
            return
        self._last_persist = now
        self._persist()

    def _restore_tasks(self) -> None:
        if self._storage is None:
            return
        try:
            with open(self._storage, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return
        jobs = {job.id: job for job in link_download_manager.list_jobs().jobs}
        for data in raw:
            if not isinstance(data, dict):
                continue
            task_id = str(data.get("id") or "")
            if not task_id or task_id in self._tasks:
                continue
            try:
                record: Dict[str, Any] = {
                    "id": task_id,
                    "platform": str(data.get("platform") or ""),
                    "item_id": str(data.get("item_id") or ""),
                    "title": str(data.get("title") or ""),
                    "status": str(data.get("status") or "completed"),
                    "total": int(data.get("total") or 0),
                    "finished": int(data.get("finished") or 0),
                    "failed": int(data.get("failed") or 0),
                    "items": [
                        VideoSiteDownloadItem(**entry)
                        for entry in data.get("items") or []
                        if isinstance(entry, dict)
                    ],
                    "created_at": str(data.get("created_at") or ""),
                    "started_at": str(data.get("started_at") or ""),
                    "finished_at": str(data.get("finished_at") or ""),
                    "notice": str(data.get("notice") or ""),
                    "quality": str(data.get("quality") or "720p"),
                    "concurrency": max(1, min(3, int(data.get("concurrency") or 1))),
                    "episodes_snapshot": {
                        int(ep_data["index"]): VideoSiteEpisode(**ep_data)
                        for ep_data in (data.get("episodes_snapshot") or [])
                        if isinstance(ep_data, dict) and "index" in ep_data
                    },
                    "cancel_requested": False,
                    "pause_requested": False,
                }
            except (TypeError, ValueError):
                continue
            if record["status"] not in (
                "running",
                "paused",
                "completed",
                "failed",
                "canceled",
            ):
                record["status"] = "failed"
            self._tasks[task_id] = record
            # 对账结果不回写：每次启动都按底层记录重算一遍，避免测试/只读进程改盘
            self._settle_interrupted(record, jobs)

    @staticmethod
    def _settle_interrupted(record: Dict[str, Any], jobs: Dict[str, Any]) -> None:
        """上次没跑完的任务按底层下载记录对账。"""
        unfinished = [
            entry
            for entry in record["items"]
            if entry.status in ("pending", "running", "merging", "paused")
        ]
        if not unfinished:
            return
        for entry in unfinished:
            job = jobs.get(entry.job_id) if entry.job_id else None
            if job is not None and job.status == "completed" and job.path:
                entry.status = "completed"
                entry.path = job.path
                entry.quality = job.quality or entry.quality
                entry.size = int(job.size or 0)
                entry.downloaded = entry.size
                entry.progress = 100
            elif job is not None and job.status == "failed":
                entry.status = "failed"
                entry.error = job.error or "下载失败"
            elif job is not None and job.status == "canceled":
                entry.status = "canceled"
            elif job is not None and job.status == "paused":
                # 暂停中的下载：留着半成品，等用户点继续
                entry.status = "paused"
            elif entry.status == "pending":
                # 还没开始的那几集本来就没事，标已取消比标失败准确
                entry.status = "canceled"
            else:
                entry.status = "failed"
                entry.error = RESTART_INTERRUPTED
            entry.speed = 0
        record["finished"] = sum(
            1 for entry in record["items"] if entry.status == "completed"
        )
        record["failed"] = sum(
            1 for entry in record["items"] if entry.status == "failed"
        )
        if all(entry.status == "canceled" for entry in record["items"]):
            record["status"] = "canceled"
        elif record["failed"] and not record["finished"]:
            record["status"] = "failed"
        elif any(entry.status == "paused" for entry in record["items"]):
            record["status"] = "paused"
        else:
            record["status"] = "completed"

    # ------------------------------------------------------------------ 查询

    def platforms(self) -> List[Dict[str, str]]:
        return [{"id": key, "name": name} for key, name in PLATFORM_NAMES.items()]

    async def search(
        self, platform: str, keyword: str, page: int
    ) -> VideoSiteSearchResponse:
        adapter = self._adapter(platform)
        items, total, notice = await adapter.search(keyword, page)
        for item in items:
            self._items[item.id] = item
            self._episodes.pop(item.id, None)
        return VideoSiteSearchResponse(
            platform=platform,
            keyword=keyword,
            page=page,
            items=items,
            total=total,
            notice=notice,
        )

    def downloaded_indexes_for(self, platform: str, item_id: str) -> List[int]:
        """返回该作品已成功落盘的集号列表，供前端「跳过已下」使用。"""
        done: set[int] = set()
        for record in self._tasks.values():
            if record.get("platform") != platform or record.get("item_id") != item_id:
                continue
            for entry in record.get("items") or []:
                if entry.status != "completed":
                    continue
                if entry.path and not Path(entry.path).exists():
                    continue
                done.add(int(entry.index))
        return sorted(done)

    async def search_all(
        self,
        keyword: str,
        page: int = 1,
        platforms: Optional[List[str]] = None,
    ) -> VideoSiteSearchAllResponse:
        targets = [p for p in (platforms or list(PLATFORM_NAMES.keys())) if p in ADAPTERS]

        async def _search_one(plat: str) -> VideoSitePlatformSearchResult:
            name = PLATFORM_NAMES.get(plat, plat)
            try:
                res = await self.search(plat, keyword, page)
                return VideoSitePlatformSearchResult(
                    platform=plat,
                    platform_name=name,
                    items=res.items,
                    total=res.total,
                    notice=res.notice,
                )
            except VideoSiteError as exc:
                return VideoSitePlatformSearchResult(
                    platform=plat,
                    platform_name=name,
                    error=exc.message,
                )
            except Exception as exc:  # noqa: BLE001
                return VideoSitePlatformSearchResult(
                    platform=plat,
                    platform_name=name,
                    error=str(exc)[:120],
                )

        results = await asyncio.gather(*(_search_one(p) for p in targets))
        return VideoSiteSearchAllResponse(
            keyword=keyword,
            page=page,
            results=list(results),
        )

    async def episodes(self, platform: str, item_id: str) -> VideoSiteEpisodesResponse:
        adapter = self._adapter(platform)
        episodes, title, notice = await adapter.episodes(item_id)
        self._episodes[item_id] = episodes
        if title:
            self._work_titles[item_id] = title
        item = self._items.get(item_id)
        if item is not None and title:
            item.title = title
        return VideoSiteEpisodesResponse(
            platform=platform,
            item_id=item_id,
            title=title or (item.title if item else ""),
            episodes=episodes,
            total=len(episodes),
            notice=notice,
            downloaded_indexes=self.downloaded_indexes_for(platform, item_id),
        )

    async def resolve_link(
        self, url: str, platform: Optional[str] = None
    ) -> VideoSiteItem:
        """播放页链接 → 作品卡片；结果进作品缓存，下载时才有作品名可取。"""
        item = await resolve_video_site_link(url, hint_platform=platform)
        self._items[item.id] = item
        self._episodes.pop(item.id, None)
        return item

    # ------------------------------------------------------------------ 下载

    async def download(
        self,
        platform: str,
        item_id: str,
        indexes: List[int],
        quality: str = "720p",
        concurrency: int = 1,
    ) -> VideoSiteDownloadTask:
        adapter = self._adapter(platform)
        # 作品名是任务标题和成品文件名的开头，不能拿集标题顶替
        work = self._work_titles.get(item_id, "")
        episodes = self._episodes.get(item_id)
        if not episodes:
            episodes, adapter_title, _ = await adapter.episodes(item_id)
            self._episodes[item_id] = episodes
            work = work or adapter_title
            if adapter_title:
                self._work_titles[item_id] = adapter_title
        picked = [ep for ep in episodes if ep.index in set(indexes)]
        if not picked:
            raise VideoSiteError("没有选中任何一集", status_code=400)
        item = self._items.get(item_id)
        work = work or (item.title if item else "")
        # 作品名实在拿不到时才退到集标题，任务标题不能空着
        title = work or picked[0].title
        task_id = f"vs_{int(time.time() * 1000)}_{abs(hash(item_id)) % 9973}"
        conc = max(1, min(3, int(concurrency or 1)))
        record: Dict[str, Any] = {
            "id": task_id,
            "platform": platform,
            "item_id": item_id,
            "title": title,
            "status": "running",
            "total": len(picked),
            "finished": 0,
            "failed": 0,
            "items": [
                VideoSiteDownloadItem(
                    index=ep.index, title=_episode_display(ep), status="pending"
                )
                for ep in picked
            ],
            "episodes_snapshot": {ep.index: ep for ep in picked},
            "quality": quality or "720p",
            "concurrency": conc,
            "created_at": _now_text(),
            "started_at": "",
            "finished_at": "",
            "notice": "",
            "pause_requested": False,
        }
        self._tasks[task_id] = record
        while len(self._tasks) > MAX_TASKS:
            oldest = next(iter(self._tasks))
            if oldest == task_id or self._tasks[oldest]["status"] == "running":
                break
            self._tasks.pop(oldest, None)
        self._persist()
        worker = asyncio.create_task(self._run_download(record))
        self._workers[task_id] = worker
        return self._public_task(record)

    async def retry_failed(self, task_id: str) -> VideoSiteDownloadTask:
        """仅重试任务中失败或被取消的剧集，已完成剧集保持不动。"""
        record = self._tasks.get(task_id)
        if record is None:
            raise VideoSiteError("下载任务不存在", status_code=404)
        if record["status"] == "running":
            return self._public_task(record)
        retried = 0
        for entry in record["items"]:
            if entry.status in ("failed", "canceled"):
                entry.status = "pending"
                entry.error = ""
                entry.progress = None
                entry.speed = 0
                entry.finished_at = ""
                retried += 1
        if retried == 0:
            raise VideoSiteError("没有需要重试的失败剧集", status_code=400)
        record["failed"] = 0
        record["status"] = "running"
        record["cancel_requested"] = False
        record["pause_requested"] = False
        record["finished_at"] = ""
        self._persist()
        worker = asyncio.create_task(self._run_download(record))
        self._workers[task_id] = worker
        return self._public_task(record)

    def list_tasks(self) -> VideoSiteDownloadTasksResponse:
        return VideoSiteDownloadTasksResponse(
            tasks=[self._public_task(record) for record in reversed(self._tasks.values())]
        )

    def cancel(self, task_id: str) -> VideoSiteDownloadTask:
        record = self._tasks.get(task_id)
        if record is None:
            raise VideoSiteError("下载任务不存在", status_code=404)
        if record["status"] not in ("running", "paused"):
            raise VideoSiteError("该任务已经结束", status_code=409)
        record["cancel_requested"] = True
        record["pause_requested"] = False
        for entry in record["items"]:
            if entry.status == "pending":
                entry.status = "canceled"
        self._persist()
        return self._public_task(record)

    def pause(self, task_id: str) -> VideoSiteDownloadTask:
        """暂停整个下载任务：正在下的那一集停在原地，后面的集保持排队。"""
        record = self._tasks.get(task_id)
        if record is None:
            raise VideoSiteError("下载任务不存在", status_code=404)
        if record["status"] != "running":
            raise VideoSiteError("该任务已经结束", status_code=409)
        record["pause_requested"] = True
        record["status"] = "paused"
        self._persist()
        return self._public_task(record)

    def resume(self, task_id: str) -> VideoSiteDownloadTask:
        record = self._tasks.get(task_id)
        if record is None:
            raise VideoSiteError("下载任务不存在", status_code=404)
        if record["status"] != "paused":
            raise VideoSiteError("该任务没有处于暂停状态", status_code=409)
        record["pause_requested"] = False
        record["status"] = "running"
        if task_id not in self._workers:
            # 服务重启后暂停的任务没有工人了，重新起一个接着跑
            worker = asyncio.create_task(self._run_download(record))
            self._workers[task_id] = worker
        self._persist()
        return self._public_task(record)

    def delete(self, task_id: str) -> None:
        record = self._tasks.get(task_id)
        if record is None:
            raise VideoSiteError("下载任务不存在", status_code=404)
        if record["status"] in ("running", "paused"):
            with contextlib.suppress(Exception):
                self.cancel(task_id)
        self._tasks.pop(task_id, None)
        self._persist()

    def batch_delete(self, task_ids: List[str]) -> int:
        removed = 0
        for tid in task_ids:
            record = self._tasks.get(tid)
            if record is None:
                continue
            if record["status"] in ("running", "paused"):
                with contextlib.suppress(Exception):
                    self.cancel(tid)
            self._tasks.pop(tid, None)
            removed += 1
        if removed > 0:
            self._persist()
        return removed


    async def _run_download(self, record: Dict[str, Any]) -> None:
        episodes = self._episodes.get(record["item_id"]) or []
        by_index = {ep.index: ep for ep in episodes}
        snapshot = record.get("episodes_snapshot") or {}
        record["started_at"] = record.get("started_at") or _now_text()
        record["finished_at"] = ""
        concurrency = max(1, min(3, int(record.get("concurrency") or 1)))
        sem = asyncio.Semaphore(concurrency)

        async def _process_entry(entry: VideoSiteDownloadItem) -> None:
            if entry.status in ("completed", "canceled"):
                return
            async with sem:
                if record.get("cancel_requested") or entry.status == "canceled":
                    entry.status = "canceled"
                    return
                if record.get("pause_requested") and entry.status == "pending":
                    entry.status = "paused"
                    return
                episode = by_index.get(entry.index) or snapshot.get(entry.index)
                if episode is None:
                    entry.status = "failed"
                    entry.error = "选集已失效，请重新点开选集"
                    record["failed"] += 1
                    return
                reuse = ""
                if entry.status == "paused":
                    # 暂停中的那一集：底层下载记录还在就接着下，没了就重新排队
                    reuse = str(entry.job_id or "")
                    if not reuse or self._job(reuse) is None:
                        reuse = ""
                        entry.status = "pending"
                entry.status = "running"
                entry.started_at = entry.started_at or _now_text()
                entry.finished_at = ""
                self._persist()
                try:
                    job_id, quality, path = await self._download_one(
                        record, entry, episode, reuse_job_id=reuse
                    )
                    entry.job_id = job_id
                    entry.quality = quality
                    entry.path = path
                    entry.status = "completed"
                    entry.progress = 100
                    entry.speed = 0
                    entry.finished_at = _now_text()
                    record["finished"] += 1
                    self._persist()
                except _DownloadCanceled:
                    entry.status = "canceled"
                    entry.speed = 0
                    entry.finished_at = _now_text()
                    self._persist()
                except Exception as exc:  # noqa: BLE001 - 失败原因要展示出来
                    entry.speed = 0
                    if record.get("cancel_requested"):
                        entry.status = "canceled"
                    else:
                        entry.status = "failed"
                        entry.error = str(exc)
                        record["failed"] += 1
                        utils.logger.error(
                            f"[VideoSite] 下载失败 {record['id']} "
                            f"{_episode_file_stem(str(record.get('title') or ''), episode)}: {exc}"
                        )
                    entry.finished_at = _now_text()
                    self._persist()

        try:
            if concurrency == 1:
                for entry in record["items"]:
                    await _process_entry(entry)
            else:
                await asyncio.gather(*(_process_entry(e) for e in record["items"]))
        finally:
            end_time = _now_text()
            if record.get("cancel_requested"):
                for entry in record["items"]:
                    if entry.status in ("pending", "running", "merging", "paused"):
                        entry.status = "canceled"
                        entry.finished_at = entry.finished_at or end_time
                record["status"] = "canceled"
            elif record.get("pause_requested"):
                # 暂停中就别把任务标成结束，等用户点继续
                record["status"] = "paused"
            else:
                record["status"] = (
                    "failed" if record["failed"] and not record["finished"] else "completed"
                )
            record["finished_at"] = end_time
            self._workers.pop(record["id"], None)
            self._persist()
            if record["status"] in ("completed", "failed"):
                self._notify_batch_result(record)

    def _notify_batch_result(self, record: Dict[str, Any]) -> None:
        completed = record["status"] == "completed"
        key = "videoBatchCompleted" if completed else "videoBatchFailed"
        params = {
            "title": str(record.get("title") or ""),
            "platform": str(record.get("platform") or ""),
            "finished": int(record.get("finished") or 0),
            "failed": int(record.get("failed") or 0),
            "total": len(record.get("items") or []),
        }
        notifications.emit(
            type="download.batch_completed" if completed else "video.download.failed",
            category="download",
            level="good" if completed else "bad",
            title_key=f"notification.{key}.title",
            title_params={"title": params["title"], "platform": params["platform"]},
            body_key=f"notification.{key}.body",
            body_params=params,
            dedupe_key=f"video:{record.get('id')}:result",
            action={"kind": "video_task", "ref": str(record.get("id") or "")},
            origin="manual",
            toast=True,
        )

    async def _download_one(
        self,
        record: Dict[str, Any],
        entry: VideoSiteDownloadItem,
        episode: VideoSiteEpisode,
        reuse_job_id: str = "",
    ) -> Tuple[str, str, str]:
        quality = ""
        work = str(record.get("title") or "")
        stem = _episode_file_stem(work, episode)
        job = self._job(reuse_job_id) if reuse_job_id else None
        if job is not None:
            # 暂停前的那一条：把底层下载续上，半成品接着用
            await self._resume_job(job.id)
        elif record.get("platform") == "qq":
            # 腾讯 h5 getvinfo 签发的分片被 CDN 限速到 ~4KB/s，改走播放器清单
            job = await link_download_manager.start_tencent_player(
                episode.url,
                title=stem,
                entry="video",
                duration=episode.duration,
                work=work,
            )
        elif record.get("platform") == "iqiyi":
            # 爱奇艺播放页是纯 JS 渲染的，嗅探到的分片是未签名的地址，CDN 一律 405
            job = await link_download_manager.start_iqiyi_player(
                episode.url,
                tvid=episode.tvid,
                vid=episode.vid,
                title=stem,
                entry="video",
                duration=episode.duration,
                work=work,
            )
        elif record.get("platform") == "migu":
            # 咪咕的播放地址在加密的 playurl 响应里，只能让播放页自己先播一次
            job = await link_download_manager.start_migu_player(
                episode.url,
                title=stem,
                entry="video",
                duration=episode.duration,
                work=work,
            )
        elif record.get("platform") == "sohu":
            # 搜狐一集被切成几段 mp4，下载引擎会逐段下完再拼成一整集
            job = await link_download_manager.start_sohu_player(
                episode.url,
                title=stem,
                entry="video",
                duration=episode.duration,
                work=work,
            )
        elif record.get("platform") == "hongguo":
            # 红果没有 web 播放页：匿名协议拿整集加密 mp4，下载引擎里解密
            job = await link_download_manager.start_hongguo_player(
                episode.vid,
                title=stem,
                duration=episode.duration,
                work=work,
            )
        else:
            parsed = await self._parse_cancellable(record, episode, stem)
            option_id, quality = _pick_option(
                parsed, str(record.get("quality") or "720p")
            )
            if not option_id:
                raise VideoSiteError("没有解析到可下载的清晰度")
            job = await link_download_manager.start(
                parsed.parse_id, option_id, entry="video", work=work
            )
        # 先把 job_id 记下来：任务列表要按它取实时进度，结束前也能取消
        entry.job_id = job.id
        entry.quality = quality or job.quality or entry.quality
        entry.size = int(job.size or 0)
        last_time = time.monotonic()
        last_bytes = 0
        while True:
            await asyncio.sleep(1.5)
            if record.get("cancel_requested"):
                with contextlib.suppress(Exception):
                    await link_download_manager.cancel(job.id)
                raise _DownloadCanceled()
            current = self._job(job.id)
            if current is None:
                raise VideoSiteError("下载记录丢失")
            entry.size = int(current.size or 0)
            entry.downloaded = int(current.downloaded or 0)
            entry.progress = current.progress
            entry.quality = current.quality or entry.quality
            if current.status == "rejected":
                raise VideoSiteError(current.error or "队列已满，下载被拒绝")
            if current.status == "queued":
                # 等全局下载槽位，界面按 0% 的进行中显示
                entry.status = "running"
                entry.speed = 0
                self._persist_throttled()
                continue
            # 分片已下完，正在封装/转码：下载速度归零，进度停在 99%，单独给一个阶段
            if current.status == "merging":
                entry.status = "merging"
                entry.speed = 0
                self._persist_throttled()
                continue
            if current.status == "paused":
                # 用户点了暂停：这一集停在原地，等继续
                entry.status = "paused"
                entry.speed = 0
                self._persist_throttled()
                try:
                    await self._wait_resume(record)
                except _DownloadCanceled:
                    with contextlib.suppress(Exception):
                        await link_download_manager.cancel(job.id)
                    raise
                await self._resume_job(job.id)
                entry.status = "running"
                last_time = time.monotonic()
                last_bytes = entry.downloaded
                self._persist_throttled()
                continue
            if record.get("pause_requested") and current.status in ("downloading", "queued"):
                # 先把底层下载停下来，等它真的进入暂停态
                with contextlib.suppress(Exception):
                    await link_download_manager.pause(job.id)
                continue
            now = time.monotonic()
            elapsed = now - last_time
            if elapsed > 0:
                delta = entry.downloaded - last_bytes
                if delta >= 0:
                    instant = delta / elapsed
                    entry.speed = int(
                        instant if not entry.speed else entry.speed * 0.6 + instant * 0.4
                    )
            last_time = now
            last_bytes = entry.downloaded
            self._persist_throttled()
            if current.status == "completed":
                entry.progress = 100
                entry.speed = 0
                return job.id, entry.quality or quality, str(current.path or "")
            if current.status == "canceled":
                raise _DownloadCanceled()
            if current.status == "failed":
                raise VideoSiteError(current.error or "下载失败")

    @staticmethod
    def _job(job_id: str) -> Optional[Any]:
        if not job_id:
            return None
        return next(
            (
                item
                for item in link_download_manager.list_jobs().jobs
                if item.id == job_id
            ),
            None,
        )

    async def _wait_resume(self, record: Dict[str, Any]) -> None:
        """等用户点继续；期间任务保持暂停态。"""
        while record.get("pause_requested"):
            if record.get("cancel_requested"):
                raise _DownloadCanceled()
            await asyncio.sleep(0.8)

    async def _resume_job(self, job_id: str) -> None:
        """把底层下载从暂停续上；还没停下来就等它停。"""
        for _ in range(60):
            job = self._job(job_id)
            if job is None:
                return
            if job.status == "paused":
                with contextlib.suppress(Exception):
                    await link_download_manager.resume(job_id)
                return
            if job.status in ("downloading", "merging"):
                await asyncio.sleep(0.5)
                continue
            return

    async def _parse_cancellable(
        self, record: Dict[str, Any], episode: VideoSiteEpisode, stem: str
    ) -> Any:
        task = asyncio.create_task(
            link_download_manager.parse(
                episode.url,
                allow_gallery=False,
                title=stem,
                timeout=240,
            )
        )
        while True:
            done, _ = await asyncio.wait({task}, timeout=1.0)
            if record.get("cancel_requested"):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                raise _DownloadCanceled()
            if done:
                return task.result()

    # ------------------------------------------------------------------ 内部

    def _adapter(self, platform: str):
        adapter = ADAPTERS.get(platform)
        if adapter is None:
            raise VideoSiteError("不支持的视频站", detail=platform, status_code=400)
        return adapter

    @staticmethod
    def _public_task(record: Dict[str, Any]) -> VideoSiteDownloadTask:
        # 旧记录没有开始时间：任务入队就开跑，用创建时间兜底展示，耗时仍留空
        started_at = record.get("started_at", "") or record.get("created_at", "")
        finished_at = record.get("finished_at", "")
        live = record["status"] == "running"
        return VideoSiteDownloadTask(
            id=record["id"],
            platform=record["platform"],
            item_id=record.get("item_id", ""),
            title=record["title"],
            status=record["status"],
            total=record["total"],
            finished=record["finished"],
            failed=record["failed"],
            items=[
                entry.model_copy(
                    update={
                        "elapsed": _elapsed_seconds(
                            entry.started_at,
                            entry.finished_at,
                            entry.status in ("running", "merging"),
                        )
                    }
                )
                for entry in record["items"]
            ],
            created_at=record["created_at"],
            started_at=started_at,
            finished_at=finished_at,
            elapsed=_elapsed_seconds(started_at, finished_at, live),
            notice=record.get("notice", ""),
            quality=str(record.get("quality") or "720p"),
            concurrency=int(record.get("concurrency") or 1),
        )

    # ------------------------------------------------------------------ 追更订阅

    def _restore_watchlist(self) -> None:
        if self._watchlist_storage is None:
            return
        try:
            with open(self._watchlist_storage, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return
        for item in raw:
            if isinstance(item, dict) and item.get("id"):
                self._watchlist[str(item["id"])] = item

    def _persist_watchlist(self) -> None:
        if self._watchlist_storage is None:
            return
        self._watchlist_storage.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._watchlist_storage.with_name(self._watchlist_storage.name + ".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(list(self._watchlist.values()), handle, ensure_ascii=False)
            os.replace(temp_path, self._watchlist_storage)
        except OSError as exc:
            utils.logger.warning(f"[VideoSite] 写入追更列表失败: {exc}")

    def list_watchlist(self) -> VideoSiteWatchlistResponse:
        items = [
            VideoSiteWatchlistItem(
                **{
                    **entry,
                    "platform_name": PLATFORM_NAMES.get(
                        str(entry.get("platform") or ""), str(entry.get("platform") or "")
                    ),
                }
            )
            for entry in self._watchlist.values()
        ]
        return VideoSiteWatchlistResponse(items=items)

    def add_watchlist(
        self,
        platform: str,
        item_id: str,
        title: str = "",
        cover: str = "",
        quality: str = "720p",
        auto_download: bool = True,
    ) -> VideoSiteWatchlistItem:
        self._adapter(platform)
        entry_id = f"{platform}:{item_id}"
        cached_item = self._items.get(item_id)
        cached_eps = self._episodes.get(item_id) or []
        last_idx = max((ep.index for ep in cached_eps), default=0)
        resolved_title = title or self._work_titles.get(item_id, "") or (
            cached_item.title if cached_item else item_id
        )
        resolved_cover = cover or (cached_item.cover if cached_item else "")
        record = {
            "id": entry_id,
            "platform": platform,
            "item_id": item_id,
            "title": resolved_title,
            "cover": resolved_cover,
            "quality": quality or "720p",
            "auto_download": bool(auto_download),
            "last_episode_index": last_idx,
            "last_episode_total": len(cached_eps) or (cached_item.episode_total if cached_item else 0),
            "updated_at": _now_text(),
        }
        self._watchlist[entry_id] = record
        self._persist_watchlist()
        return VideoSiteWatchlistItem(
            **record, platform_name=PLATFORM_NAMES.get(platform, platform)
        )

    def remove_watchlist(self, entry_id: str) -> bool:
        if entry_id not in self._watchlist:
            return False
        self._watchlist.pop(entry_id, None)
        self._persist_watchlist()
        return True

    async def check_watchlist(self) -> VideoSiteWatchlistCheckResponse:
        checked = 0
        updated = 0
        enqueued: List[str] = []
        for entry in list(self._watchlist.values()):
            checked += 1
            platform = str(entry["platform"])
            item_id = str(entry["item_id"])
            try:
                res = await self.episodes(platform, item_id)
            except Exception as exc:  # noqa: BLE001
                utils.logger.warning(f"[VideoSite] 追更检查失败 {entry['id']}: {exc}")
                continue
            eps = res.episodes
            if not eps:
                continue
            max_idx = max(ep.index for ep in eps)
            prev_idx = int(entry.get("last_episode_index") or 0)
            new_indexes = [ep.index for ep in eps if ep.index > prev_idx]
            entry["last_episode_total"] = len(eps)
            if res.title:
                entry["title"] = res.title
            entry["updated_at"] = _now_text()
            if new_indexes:
                updated += 1
                entry["last_episode_index"] = max_idx
                if entry.get("auto_download", True):
                    try:
                        task = await self.download(
                            platform,
                            item_id,
                            new_indexes,
                            quality=str(entry.get("quality") or "720p"),
                        )
                        enqueued.append(task.id)
                    except Exception as exc:  # noqa: BLE001
                        utils.logger.warning(f"[VideoSite] 追更自动入队失败 {entry['id']}: {exc}")
        self._persist_watchlist()
        return VideoSiteWatchlistCheckResponse(
            checked=checked,
            updated=updated,
            enqueued_tasks=enqueued,
            items=self.list_watchlist().items,
        )


video_site_manager = VideoSiteManager()
