# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""链接下载：yt-dlp 优先解析页面，失败时用浏览器抓取媒体地址。

设计要点：
- 解析结果（含兜底嗅探捕获到的媒体地址与 Cookie）只在服务端缓存，
  下载请求只提交 ``parse_id`` 与选项 id，避免客户端拼出任意下载地址。
- 下载任务跑在事件循环里：mp4 直链用 httpx 流式落盘，网页/分片流交给 yt-dlp，
  取消只置标志位，由各自的循环或进度钩子收尾，不会留下孤儿进程。
- 嗅探优先附着到正在运行的整理浏览器（复用它的登录态），没有整理任务时用独立的
  持久化用户目录；yt-dlp 解析与下载会合并各浏览器 profile 的 cookie。
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import gc
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from collections import OrderedDict, deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import httpx
import yt_dlp
from yt_dlp.cookies import YDLLogger, extract_cookies_from_browser
from yt_dlp.utils import DownloadError

import gallery_dl
from gallery_dl import config as gallery_dl_config
from gallery_dl import util as gallery_dl_util

import config
from media_downloader import m3u8dl
from media_downloader.ffmpeg import (
    SOFTWARE_ENCODER,
    encoder_args,
    ffmpeg_path,
    ffprobe_path,
    video_encoder,
)
from media_platform.youtube.helpers import resolve_proxy
from tools import utils
from tools.console_decode import decode_console
from tools.httpx_util import make_async_client
from tools.ts_to_mp4 import is_mpeg_ts_file, remux_ts_to_mp4

from paths import (
    BROWSER_DATA_DIR,
    DATA_HOME,
    DOWNLOADS_DIR,
    MUSIC_DIR_NAME,
    RUNTIME_DIR,
    is_music_download_path,
)
from . import iqiyi_stream, notifications, video_site_login
from .download_settings import download_settings
from .hongguo_client import HongguoError, derive_content_key, hongguo_client
from .video_site_login import YOUKU_LOGIN_COOKIES
from ..schemas.link_download import (
    LinkDownloadJob,
    LinkDownloadJobsResponse,
    LinkGroup,
    LinkGroupsResponse,
    LinkOption,
    LinkParseResponse,
    SniffedMedia,
)

DOWNLOAD_DIR = DOWNLOADS_DIR
JOBS_PATH = RUNTIME_DIR / "link_downloads.json"
GROUPS_PATH = RUNTIME_DIR / "link_download_groups.json"
# 自媒体素材的分组归属：采集来的笔记是只读的，没法像下载记录那样把 group_id
# 写回原数据，只能单独记一份 `平台:作品ID -> group_id` 的映射
SOCIAL_GROUPS_PATH = RUNTIME_DIR / "social_group_map.json"
BROWSER_PROFILE_DIR = BROWSER_DATA_DIR / "link_download_user_data_dir"
CRAWLER_PROFILE_GLOB = "cdp_*_user_data_dir"

SAVE_DIR_LABEL = "data/downloads/<日期>/<平台>/"
RESTART_INTERRUPTED = "服务重启，下载已中断"


def _media_proxy() -> str:
    """媒体下载代理：设置页显式填写的地址优先，否则沿用环境变量 / 系统代理解析。

    背景：代理客户端换端口后（如 23064 → Clash 的 7897），环境变量里的旧地址
    变成死端口，yt-dlp 握手被掐报 SSL EOF；在设置页填新地址即可恢复。
    """
    return resolve_proxy(str(download_settings.get().get("proxy") or ""))
MAX_GROUP_NAME = 30
MAX_GROUP_LEVEL = 3
PARSE_TTL = 2 * 60 * 60
SNIFF_IDLE_SECONDS = 300
SNIFF_TIMEOUT = 75
# 起驱动 / 起浏览器的上限：驱动死掉时这两个 await 会永远不返回，
# 不设限会把整次嗅探的 75 秒预算全耗在启动上
BROWSER_LAUNCH_TIMEOUT = 20
# 等 domcontentloaded 的上限（毫秒，Playwright 的 timeout 单位是毫秒）。
# 纯前端应用（Flutter / SPA）永远不触发这个事件，到点没等到就当「没等到」继续嗅探，不当失败
PAGE_GOTO_TIMEOUT = 45_000
# 嗅探时顺手读的 JSON 响应体上限（秒）。有站点会下发不结束的 JSON 流（长连接 / 埋点），
# 无上限的 response.text() 会一直挂着，把整次嗅探耗到超时
JSON_BODY_TIMEOUT = 6
JSON_GATHER_TIMEOUT = 10
GALLERY_MAX_ITEMS = 200
GALLERY_TIMEOUT = 60
# 优酷匿名请求 ups 会返回约 3 分钟的试看清单：地址里的 duration 仍是整集时长，
# 但播放列表只有试看段。下载前按清单实际时长拦下来，别把试看当正片存盘。
YOUKU_PREVIEW_NOTE = "优酷只返回了试看片段"
YOUKU_PREVIEW_RATIO = 0.85
YOUKU_PREVIEW_MIN_GAP = 60
# 直连 ups 被风控时改截播放页里播放器自己的签名取流响应，等它有结果的上限（秒）
YOUKU_PLAYER_WAIT_SEC = 10
# 打开播放页只等导航提交：等 DOM 在优酷经常卡满超时，界面会一直转圈
YOUKU_NAV_TIMEOUT_MS = 15_000
# 登录窗口开着时轮询内存 Cookie 的时长与间隔：扫码/输账号一般几分钟内完成
LOGIN_WATCH_SECONDS = 600
LOGIN_WATCH_INTERVAL = 2.0

# 腾讯：getvinfo(h5) 签发的分片被 CDN 限速到几 KB/s，
# 只有播放器从 vinfo_proxy 拿到的 svp 分片是全速的，所以走页面取播放器清单。
QQ_PLAYER_DEFNS = ("fhd", "shd")
QQ_PLAYER_WAIT = 30
QQ_SEGMENT_WORKERS = 16
QQ_VINFO_HOOK = """
(() => {
  if (window.__mwVin) return;
  window.__mwVin = [];
  const parse = JSON.parse;
  JSON.parse = function (text, reviver) {
    const value = parse.call(this, text, reviver);
    try {
      if (value && typeof value === 'object' && value.vl && value.vl.vi && value.vl.vi.length) {
        window.__mwVin.push(value);
      }
    } catch (e) {}
    return value;
  };
})();
"""

# 封面一律落到本地：远端能访问就存下来，访问不了就从成品抽帧，界面不再直连图床
COVER_SUFFIX = ".cover.jpg"
COVER_FETCH_TIMEOUT = 8.0
COVER_EXTRACT_TIMEOUT = 30.0
# 去水印成品的文件名后缀（与 services/watermark.py 的 OUTPUT_SUFFIX 一致；
# 不直接 import 是为了避免循环依赖）
WATERMARK_SUFFIX = "-去水印"
# 素材源去水印成品的存放目录（与 services/watermark.py 的 MATERIAL_OUTPUT_DIR 一致）
WATERMARK_DIR_NAME = "去水印"
COVER_MAX_BYTES = 20 * 1024 * 1024
COVER_WIDTH = 320
# 片头常有广告卡或黑帧，抽帧先取全片 10% 处，再退到 2% 与 0
COVER_SAMPLE_RATIOS = (0.1, 0.02, 0.0)
COVER_FALLBACK_OFFSETS = ("3", "0")

_ILLEGAL_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# 半成品：base.part / base.part.mp4 / base.ytdl 和分轨 base.f137.mp4
_PART_FILE = re.compile(r"\.(part|ytdl)(\.[A-Za-z0-9]+)?$", re.IGNORECASE)
_GENERIC_STEMS = {"master", "index", "playlist", "video", "media", "manifest", "stream"}
_VIDEO_SUFFIXES = {".mp4", ".webm", ".mov", ".mkv", ".flv"}
_AUDIO_SUFFIXES = {".m4a", ".mp3"}
_MUSIC_SUFFIXES = {".m4a", ".mp3", ".flac", ".ape", ".aac", ".ogg", ".wav"}
_QQMUSIC_PLAY_SCRIPT = """() => {
  const selectors = [
    '.song_detail .btn__play',
    '.btn__play',
    '[class*="btn__play"]',
    '[class*="play_btn"]',
    '[class*="play-button"]',
    '[class*="sprite_play"]',
    'a[title="播放"]',
    'button[title="播放"]',
  ];
  for (const selector of selectors) {
    const node = document.querySelector(selector);
    if (node && !node.disabled) {
      node.click();
      return selector;
    }
  }
  const nodes = Array.from(document.querySelectorAll('a,button,div,span,i'));
  const target = nodes.find((node) => (node.textContent || '').trim() === '播放');
  if (target) {
    target.click();
    return 'text';
  }
  return '';
}"""
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}
_MEDIA_SUFFIXES = {
    ".mp4": "MP4",
    ".webm": "WEBM",
    ".mov": "MOV",
    ".mkv": "MKV",
    ".flv": "FLV",
    ".m4a": "M4A",
    ".mp3": "MP3",
    ".jpg": "JPG",
    ".jpeg": "JPG",
    ".png": "PNG",
    ".webp": "WEBP",
    ".gif": "GIF",
    ".bmp": "BMP",
    ".avif": "AVIF",
}
_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 视频站入口下载的记录没写过 entry（旧版本），按 URL 域名回推来源
_VIDEO_SITE_GROUPS = {
    "v.qq.com": "腾讯视频",
    "youku.com": "优酷",
    "iqiyi.com": "爱奇艺",
    "mgtv.com": "芒果TV",
    "miguvideo.com": "咪咕视频",
    # 只认播放站：sohu.com 下还有新闻站，不能整域算视频站
    "tv.sohu.com": "搜狐视频",
    # 红果没有 web 播放页，任务 url 用图床域伪链接承载 vid
    "fqnovelpic.com": "红果短剧",
}
_VIDEO_SITE_SUFFIXES = tuple(_VIDEO_SITE_GROUPS)
_VIDEO_SITE_PLATFORM_NAMES = frozenset(_VIDEO_SITE_GROUPS.values())
# 视频站入口启动就把每个平台的分组建好；单测里关掉，免得无关用例多出四个分组
SEED_VIDEO_PLATFORM_GROUPS = True

# 手机端投递的作品链接与「补下载」走的是同一条链接下载通道（entry 固定 web），
# 但作品本身属于自媒体平台。素材库与采集结果都按这张表把域名认回平台码，
# 避免同一批作品同时出现在「自媒体」和「网页」两个来源里。
SOCIAL_URL_PLATFORM_RULES = (
    ("douyin.com", "dy"),
    ("iesdouyin.com", "dy"),
    ("xiaohongshu.com", "xhs"),
    ("xhslink.com", "xhs"),
    ("bilibili.com", "bili"),
    ("b23.tv", "bili"),
    ("kuaishou.com", "ks"),
    ("chenzhongtech.com", "ks"),
    ("weibo.com", "wb"),
    ("weibo.cn", "wb"),
    ("zhihu.com", "zhihu"),
    ("tieba.baidu.com", "tieba"),
    ("youtube.com", "yt"),
    ("youtu.be", "yt"),
    ("tiktok.com", "tk"),
    ("instagram.com", "ig"),
    ("twitter.com", "x"),
    ("x.com", "x"),
    ("facebook.com", "fb"),
    ("fb.watch", "fb"),
    ("reddit.com", "rdt"),
    ("redd.it", "rdt"),
)


def social_platform_of_url(url: str) -> str:
    """按域名认自媒体平台；普通网页返回空串。"""
    host = (urlsplit(str(url or "")).hostname or "").lower()
    if not host:
        return ""
    for suffix, code in SOCIAL_URL_PLATFORM_RULES:
        if host == suffix or host.endswith(f".{suffix}"):
            return code
    return ""


def _job_entry(job: Dict[str, Any]) -> str:
    entry = str(job.get("entry") or "")
    if entry in ("web", "video", "pan"):
        return entry
    host = (urlsplit(str(job.get("url") or "")).hostname or "").lower()
    if any(host == suffix or host.endswith(f".{suffix}") for suffix in _VIDEO_SITE_SUFFIXES):
        return "video"
    return "web"


def _job_site(job: Dict[str, Any]) -> str:
    """同站并发按媒体来源站点算；拿不到站点时视为不限。"""
    request = job.get("request") or {}
    raw = str(request.get("page_url") or job.get("url") or "")
    return (urlsplit(raw).hostname or "").lower()


QUEUE_CLOSED = "排队已关闭，任务被拒绝"
QUEUE_TIMEOUT = "排队超时，任务已自动取消"
QUEUE_CLEARED = "已取消排队"
RESTART_QUEUED = "服务重启，排队任务已取消"


def _video_site_group_name(url: str) -> str:
    """视频站下载默认归到平台同名分组，分不出平台就返回空。"""
    host = (urlsplit(str(url or "")).hostname or "").lower()
    for suffix, name in _VIDEO_SITE_GROUPS.items():
        if host == suffix or host.endswith(f".{suffix}"):
            return name
    return ""


_EP_HEAD_RE = re.compile(
    r"^(?P<work>.+?)[\s\-_·]+第\s*[0-9一二三四五六七八九十百千零〇两]+\s*[集期话回章节]"
)


def _derive_work_name(job: Dict[str, Any]) -> str:
    """作品名：下载时带下来的 work 优先，否则从『剧名-第N集』标题里剥出来。"""
    work = " ".join(str(job.get("work") or "").split()).strip()
    if work:
        return work[:MAX_GROUP_NAME]
    for field in (job.get("title"), Path(str(job.get("filename") or "")).stem):
        text = " ".join(str(field or "").split()).strip()
        if not text:
            continue
        matched = _EP_HEAD_RE.match(text)
        if matched:
            base = matched.group("work").strip()
            if base:
                return base[:MAX_GROUP_NAME]
    return ""


# 采集结果展示用的平台名；码表与 routers/library.py 的 PLATFORM_LABELS 同口径，
# 这里只收下载通道会出现的那部分
_SOCIAL_PLATFORM_NAMES = {
    "dy": "抖音",
    "xhs": "小红书",
    "bili": "哔哩哔哩",
    "ks": "快手",
    "wb": "微博",
    "zhihu": "知乎",
    "tieba": "贴吧",
    "yt": "YouTube",
    "tk": "TikTok",
    "ig": "Instagram",
    "x": "X",
    "fb": "Facebook",
    "rdt": "Reddit",
}


def job_platform_name(url: str) -> str:
    """采集结果展示的平台名：视频站与自媒体给中文名，普通网页留空（前端回退域名）。"""
    name = _video_site_group_name(url)
    if name:
        return name
    return _SOCIAL_PLATFORM_NAMES.get(social_platform_of_url(url), "")


def _platform_folder(url: str) -> str:
    """成品目录的平台层：视频站用中文平台名，链接下载用来源域名。"""
    name = _video_site_group_name(url)
    if name:
        return name
    host = (urlsplit(str(url or "")).hostname or "").strip().lower()
    return host or "其他"


def _download_subdir(url: str, work: str = "") -> Path:
    """成品目录（相对 downloads 根）：``<日期>/<平台>[/<作品>]``"""
    parts = [
        datetime.now().strftime("%Y-%m-%d"),
        _safe_name(_platform_folder(url), "其他"),
    ]
    if work:
        parts.append(_safe_name(work, "作品"))
    return Path(*parts)


def _target_dir(url: str, work: str = "") -> Tuple[Path, Path]:
    """返回 (相对子目录, 绝对落盘目录)，目录不存在就建好。"""
    subdir = _download_subdir(url, work)
    target = DOWNLOAD_DIR / subdir
    target.mkdir(parents=True, exist_ok=True)
    return subdir, target


def _relative_download_base(base: str) -> str:
    """记录里的 base 相对 downloads 根；重启后据此还原落盘目录。"""
    path = Path(base)
    try:
        return path.resolve().relative_to(DOWNLOAD_DIR.resolve()).as_posix()
    except (OSError, ValueError):
        return path.name


class LinkDownloadError(Exception):
    """可直接展示给用户的下载页错误"""

    def __init__(self, message: str, detail: str = "", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.status_code = status_code


class LinkParseExpired(LinkDownloadError):
    def __init__(self) -> None:
        super().__init__("解析结果已过期，请重新解析", status_code=410)


class LinkJobBusy(LinkDownloadError):
    def __init__(self) -> None:
        super().__init__("下载进行中，请先停止下载再删除", status_code=409)


class DownloadCanceled(Exception):
    """下载被用户取消"""


class DownloadPaused(Exception):
    """下载被用户暂停：半成品要留着，继续时接着下"""


class LinkSniffError(Exception):
    """兜底嗅探无法运行"""


class LinkVerifyRequired(Exception):
    """页面被站点的人机验证拦住，需要用户在浏览器里手动完成"""


class GalleryJob(gallery_dl.job.Job):
    """只收集 gallery-dl 解析出的媒体直链，不落盘。

    gallery-dl 自带的 DownloadJob 会直接写文件，这里改成把每个文件的
    kwdict 收起来，让下载页沿用现有的「解析→预览→下载」流程。
    """

    def __init__(self, url: str, limit: int) -> None:
        super().__init__(url)
        self.limit = limit
        self.files: List[Dict[str, Any]] = []
        self.title = ""

    def handle_directory(self, kwdict: Dict[str, Any]) -> None:
        if not self.title:
            self.title = _gallery_title(kwdict)

    def handle_url(self, url: str, kwdict: Dict[str, Any]) -> None:
        self.files.append({"url": url, "kwdict": dict(kwdict)})
        if not self.title:
            self.title = _gallery_title(kwdict)
        if len(self.files) >= self.limit:
            raise gallery_dl.exception.StopExtraction("达到数量上限")


def _gallery_title(kwdict: Dict[str, Any]) -> str:
    for key in ("title", "content", "description", "text"):
        value = str(kwdict.get(key) or "").strip()
        if value:
            return value
    return ""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _reject_code(reason: str) -> str:
    if reason == QUEUE_CLOSED:
        return "queue_closed"
    if reason.startswith("队列已满"):
        return "queue_full"
    if reason.startswith("排队上限已调小"):
        return "capacity_reduced"
    return "rejected"


# 按失败文本归类：前端据此给出「去登录 / 换代理 / 退避重试」等动作。
_ERROR_CODE_RULES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("unsupported", ("unsupported url", "no suitable extractor", "not a valid url", "不支持")),
    (
        "login_required",
        (
            "sign in",
            "login required",
            "log in",
            "cookies",
            "private video",
            "this video is private",
            "需要登录",
            "登录",
        ),
    ),
    (
        "forbidden",
        ("403", "forbidden", "access denied", "被拒绝", "拒绝访问"),
    ),
    (
        "geo_blocked",
        ("not available in your country", "geo restrict", "geo-block", "地区限制", "区域限制"),
    ),
    ("rate_limited", ("429", "too many requests", "rate limit", "限流")),
    ("disk_full", ("no space left", "disk full", "空间不足", "磁盘已满")),
    (
        "network",
        (
            "timed out",
            "timeout",
            "connection reset",
            "connection aborted",
            "connection refused",
            "network is unreachable",
            "getaddrinfo",
            "temporary failure in name resolution",
            "超时",
            "网络",
        ),
    ),
)


def _error_code(text: str) -> Optional[str]:
    lowered = (text or "").lower()
    if not lowered:
        return None
    for code, needles in _ERROR_CODE_RULES:
        if any(needle in lowered for needle in needles):
            return code
    return None


class _ProgressMeter:
    """2 秒滑动窗口测速 + EMA 平滑；分轨切换时清空窗口，避免跨轨速度尖峰。"""

    WINDOW_SECONDS = 2.0

    def __init__(self) -> None:
        self._track = ""
        self._samples: "deque[Tuple[float, int]]" = deque()
        self._speed = 0.0

    def update(
        self, track: str, downloaded: int, total: Optional[int]
    ) -> Tuple[int, Optional[int]]:
        now = time.monotonic()
        if track != self._track:
            self._track = track
            self._samples.clear()
            self._speed = 0.0
        self._samples.append((now, max(0, int(downloaded))))
        cutoff = now - self.WINDOW_SECONDS
        while len(self._samples) > 1 and self._samples[0][0] < cutoff:
            self._samples.popleft()
        if len(self._samples) >= 2:
            first_at, first_bytes = self._samples[0]
            last_at, last_bytes = self._samples[-1]
            elapsed = last_at - first_at
            if elapsed > 0 and last_bytes >= first_bytes:
                instant = (last_bytes - first_bytes) / elapsed
                self._speed = instant if self._speed <= 0 else self._speed * 0.6 + instant * 0.4
        self._speed = max(0.0, self._speed)
        speed = int(self._speed)
        eta = None
        if total and total > downloaded and speed > 0:
            eta = max(1, int((total - downloaded) / speed))
        return speed, eta


# 站点健康度：连续失败（429/超时等）会临时压低分片并发，成功后逐步恢复。
_SITE_STRIKES: Dict[str, int] = {}


def _note_site_result(site: str, ok: bool) -> None:
    if not site:
        return
    strikes = _SITE_STRIKES.get(site, 0)
    strikes = max(0, strikes - 1) if ok else min(3, strikes + 1)
    if strikes:
        _SITE_STRIKES[site] = strikes
    else:
        _SITE_STRIKES.pop(site, None)


def _fragment_concurrency(site: str) -> int:
    if not download_settings.get().get("adaptive_concurrency"):
        return 4
    return max(1, 4 - _SITE_STRIKES.get(site, 0))


def _track_meta(info: Dict[str, Any]) -> Tuple[str, Optional[int], Optional[int]]:
    """当前轨的标签与序号：音视频分离下载时给出「视频轨 1/2」这类信息。"""
    vcodec = str(info.get("vcodec") or "")
    acodec = str(info.get("acodec") or "")
    if vcodec == "none" and acodec not in ("", "none"):
        label = "音频轨"
    elif acodec == "none" and vcodec not in ("", "none"):
        label = "视频轨"
    else:
        label = ""
    formats = info.get("requested_formats")
    if isinstance(formats, list) and len(formats) > 1:
        ids = [str(item.get("format_id") or "") for item in formats if isinstance(item, dict)]
        current = str(info.get("format_id") or "")
        index = ids.index(current) + 1 if current in ids else None
        return label, index, len(formats)
    return label, None, None


def _notification_platform(job: Dict[str, Any]) -> str:
    """通知标题里的平台：优先自媒体平台码，其次视频站名，最后来源域名。"""
    url = str(job.get("url") or "")
    code = social_platform_of_url(url)
    if code:
        return code
    name = _video_site_group_name(url)
    if name:
        return name
    explicit = str(job.get("platform") or "").strip()
    if explicit:
        return explicit
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _notify_job(job: Dict[str, Any], status: str, error: str = "") -> None:
    """任务终态通知；视频站整批任务由批量汇总统一发，单集不弹。"""
    if job.get("batch"):
        return
    job_id = str(job.get("id") or "").strip()
    if not job_id:
        return
    title = str(job.get("title") or "")
    if status == "completed":
        event, level, key, body_params = "download.completed", "good", "downloadCompleted", {
            "title": title,
            "quality": str(job.get("quality") or ""),
            "size": int(job.get("size") or 0),
        }
    elif status == "failed":
        event, level, key, body_params = "download.failed", "bad", "downloadFailed", {
            "title": title,
        }
    else:
        event, level, key, body_params = "download.rejected", "warn", "downloadRejected", {
            "title": title,
            "reason": _reject_code(error),
        }
    notifications.emit(
        type=event,
        category="download",
        level=level,
        title_key=f"notification.{key}.title",
        title_params={
            "title": title,
            "platform": _notification_platform(job),
        },
        body_key=f"notification.{key}.body",
        body_params=body_params,
        detail=error if status == "failed" else "",
        dedupe_key=f"download:{job_id}:{status}",
        action={"kind": "download_job", "ref": job_id},
        origin="manual" if job.get("manual") else "auto",
        toast=True,
    )


def _prefix_files(base: Path, tail: str = "") -> List[Path]:
    """同目录下文件名为「base 名 + tail + 任意后缀」的文件。

    基名来自视频标题，可能带 [2]、*、? 这类字符。glob() 会把这些当通配符
    （[2] 只匹配单个字符 2），刚下好的成品会找不到、重试时也删不掉。
    """
    prefix = base.name + tail
    if not prefix or not base.parent.is_dir():
        return []
    return [
        item
        for item in base.parent.iterdir()
        if item.is_file() and item.name.startswith(prefix)
    ]


def _safe_name(text: str, fallback: str = "video") -> str:
    name = _ILLEGAL_NAME_CHARS.sub(" ", text or "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:80].strip(" .") or fallback


def _safe_slug(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", text or "").strip("-._")
    return slug[:40] or "best"


def _fmt_quality(label: str, height: Optional[int]) -> str:
    if height:
        return f"{height}p"
    if label == "仅音频":
        return "audio"
    return _safe_slug(label)


def _info_height(info: Any) -> Optional[int]:
    """从 yt-dlp 的返回里取视频高度，播放列表取第一条。"""
    if not isinstance(info, dict):
        return None
    entries = info.get("entries")
    if isinstance(entries, list) and entries:
        info = next((e for e in entries if isinstance(e, dict)), {})
    try:
        height = int(info.get("height"))
    except (TypeError, ValueError):
        return None
    return height if height > 0 else None


def normalize_url(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        raise LinkDownloadError("请输入网页链接")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        text = f"https://{text}"
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise LinkDownloadError("请输入有效的网页链接")
    return text


def _codec_label(value: Optional[str]) -> str:
    codec = (value or "").lower()
    if not codec or codec == "none":
        return ""
    if codec.startswith(("avc", "h264")):
        return "H.264"
    if codec.startswith(("hev", "hvc", "h265")):
        return "H.265"
    if codec.startswith("av01"):
        return "AV1"
    if codec.startswith("vp9"):
        return "VP9"
    if codec.startswith("vp8"):
        return "VP8"
    if codec.startswith(("mp4a", "aac")):
        return "AAC"
    if codec.startswith("opus"):
        return "Opus"
    if codec.startswith("vorbis"):
        return "Vorbis"
    return codec.split(".")[0].upper()[:8]


def _int_size(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _hls_seconds(text: str) -> float:
    """播放列表各分片时长之和；没有 #EXTINF 时返回 0（表示不知道）。"""
    total = 0.0
    for line in str(text or "").splitlines():
        if not line.startswith("#EXTINF:"):
            continue
        try:
            total += float(line.split(":", 1)[1].split(",", 1)[0])
        except ValueError:
            continue
    return total


def _range_total(content_range: Any) -> int:
    """Content-Range: bytes 100-999/1000 → 整个文件 1000 字节"""
    text = str(content_range or "")
    if "/" not in text:
        return 0
    total = text.rsplit("/", 1)[-1].strip()
    return int(total) if total.isdigit() else 0


def _range_span(content_range: Any) -> Optional[Tuple[int, int, int]]:
    """RFC 9110 的 Content-Range → (起点, 终点, 总长)，不合规返回 None。"""
    text = str(content_range or "").strip()
    unit, _, spec = text.partition(" ")
    span, _, size = spec.partition("/")
    first, _, last = span.partition("-")
    if (
        unit.lower() != "bytes"
        or not (first.isdigit() and last.isdigit() and size.isdigit())
    ):
        return None
    start, end, total = int(first), int(last), int(size)
    if start > end or end >= total or total <= 0:
        return None
    return start, end, total


# 直链多连接下载：小于这个体积单连接就够快，多开的连接只是给服务端添麻烦
_SEGMENT_MIN_BYTES = 8 * 1024 * 1024
_SEGMENT_MIN_CHUNK = 2 * 1024 * 1024
_SEGMENT_MAX_CHUNKS = 64
_SEGMENT_READ_BYTES = 256 * 1024
_SEGMENT_RETRIES = 6
_SEGMENT_PERMANENT_STATUS = frozenset({400, 401, 404, 405, 410, 451})
_FATAL_IO_ERRNO = frozenset({errno.ENOSPC, errno.EIO, errno.EROFS})


class _RangeUnsupported(Exception):
    """服务器没按请求的区间回 206：整次分段作废，退回单连接。"""


def _segment_plan(total: int, connections: int) -> List[Tuple[int, int]]:
    """把文件切成约「连接数 × 4」块，块越小尾部的慢连接越好被追平。"""
    if total <= 0 or connections <= 0:
        return []
    chunks = max(connections, min(_SEGMENT_MAX_CHUNKS, -(-total // _SEGMENT_MIN_CHUNK)))
    chunk = -(-total // chunks)
    spans: List[Tuple[int, int]] = []
    start = 0
    while start < total:
        end = min(total - 1, start + chunk - 1)
        spans.append((start, end))
        start = end + 1
    return spans


def _direct_connections() -> int:
    """单文件并发连接数：1 表示沿用旧的单连接流式下载。"""
    try:
        number = int(download_settings.get().get("direct_connections"))
    except (TypeError, ValueError):
        number = 4
    return max(1, min(8, number))


def _segment_record_path(part_path: Path) -> Path:
    return Path(str(part_path) + ".segments.json")


def _load_segment_record(part_path: Path) -> Optional[Dict[str, Any]]:
    """读分片位点表；文件坏了就当没有，绝不让残表毁掉整次下载。"""
    path = _segment_record_path(part_path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1:
        return None
    positions = data.get("positions")
    if not isinstance(positions, list) or not all(
        isinstance(item, int) for item in positions
    ):
        return None
    return data


def _save_segment_record(part_path: Path, record: Dict[str, Any]) -> None:
    path = _segment_record_path(part_path)
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except OSError as exc:
        utils.logger.warning(f"[LinkDownload] 写分片位点失败: {exc}")
        with contextlib.suppress(OSError):
            temp.unlink()


def _delete_segment_record(part_path: Path) -> None:
    with contextlib.suppress(OSError):
        _segment_record_path(part_path).unlink()


def _record_spans(record: Dict[str, Any]) -> Optional[List[Tuple[int, int]]]:
    """按记录里的总长/块大小还原区间；与位点表对不上就返回 None。"""
    total = _int_size(record.get("total"))
    chunk = _int_size(record.get("chunk"))
    if not total or not chunk:
        return None
    spans: List[Tuple[int, int]] = []
    start = 0
    while start < total:
        end = min(total - 1, start + chunk - 1)
        spans.append((start, end))
        start = end + 1
    positions = record.get("positions") or []
    if len(positions) != len(spans):
        return None
    for (start, end), position in zip(spans, positions):
        if not isinstance(position, int) or not (start <= position <= end + 1):
            return None
    return spans


def _record_matches(record: Dict[str, Any], total: int, etag: str) -> bool:
    if int(record.get("total") or 0) != total:
        return False
    recorded_etag = str(record.get("etag") or "")
    if recorded_etag and etag and recorded_etag != etag:
        return False
    return _record_spans(record) is not None


def _new_segment_record(total: int, spans: List[Tuple[int, int]], etag: str) -> Dict[str, Any]:
    return {
        "version": 1,
        "total": total,
        "chunk": spans[0][1] - spans[0][0] + 1 if spans else 0,
        "etag": etag,
        "positions": [start for start, _ in spans],
    }


async def _segmented_download(
    client: httpx.AsyncClient,
    url: str,
    headers: Dict[str, str],
    part_path: Path,
    record: Dict[str, Any],
    connections: int,
    on_progress: Callable[[int], None],
    check_stop: Callable[[], None],
) -> int:
    """按区间并发下载到预分配文件；位点表每秒落盘，暂停后可从断点继续。

    ``check_stop`` 在每次收数据前调用，取消/暂停时由它抛异常；抛之前本函数
    会把当前位点写好，下次 resume 接着这些偏移拉剩余字节。
    """
    total = int(record["total"])
    spans = _record_spans(record)
    if spans is None:
        raise _RangeUnsupported()
    positions = [int(item) for item in record["positions"]]

    existing = part_path.is_file() and part_path.stat().st_size == total
    handle = open(part_path, "r+b" if existing else "w+b")
    if not existing:
        handle.truncate(total)
    received = sum(
        position - start for position, (start, _) in zip(positions, spans)
    )
    on_progress(received)

    queue: "asyncio.Queue[int]" = asyncio.Queue()
    for index in range(len(spans)):
        if positions[index] <= spans[index][1]:
            queue.put_nowait(index)

    stop = asyncio.Event()

    async def pause_wait(seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while True:
            check_stop()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            await asyncio.sleep(min(0.5, remaining))

    async def worker() -> None:
        nonlocal received
        while not stop.is_set():
            try:
                index = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            start, end = spans[index]
            pos = positions[index]
            attempts = 0
            while pos <= end and not stop.is_set():
                check_stop()
                try:
                    request_headers = {
                        **headers,
                        "Range": f"bytes={pos}-{end}",
                        "Accept-Encoding": "identity",
                    }
                    async with client.stream(
                        "GET", url, headers=request_headers
                    ) as response:
                        if response.status_code == 200:
                            raise _RangeUnsupported()
                        if response.status_code in _SEGMENT_PERMANENT_STATUS:
                            raise RuntimeError(
                                f"媒体地址返回 HTTP {response.status_code}"
                            )
                        if response.status_code != 206:
                            raise RuntimeError(
                                f"服务器拒绝了范围请求（HTTP {response.status_code}）"
                            )
                        span = _range_span(response.headers.get("content-range"))
                        if span is None or span[0] != pos or span[2] != total:
                            raise _RangeUnsupported()
                        before = pos
                        async for data in response.aiter_bytes(_SEGMENT_READ_BYTES):
                            check_stop()
                            if not data:
                                continue
                            remaining = end - pos + 1
                            if len(data) > remaining:
                                data = data[:remaining]
                            handle.seek(pos)
                            handle.write(data)
                            pos += len(data)
                            positions[index] = pos
                            received += len(data)
                            on_progress(received)
                            if pos > end:
                                break
                        if pos <= end and pos == before:
                            raise RuntimeError("直链流被远端提前截断")
                    attempts = 0
                except (_RangeUnsupported, DownloadCanceled, DownloadPaused):
                    raise
                except RuntimeError:
                    raise
                except (httpx.HTTPError, OSError) as exc:
                    if isinstance(exc, OSError) and exc.errno in _FATAL_IO_ERRNO:
                        raise RuntimeError(f"写入下载文件失败：{exc}") from exc
                    attempts += 1
                    if attempts > _SEGMENT_RETRIES:
                        raise RuntimeError(
                            f"分片下载失败（已重试 {_SEGMENT_RETRIES} 次）：{exc}"
                        ) from exc
                    utils.logger.info(
                        f"[LinkDownload] 分片 {index} 下载中断，第 {attempts} 次重试：{exc}"
                    )
                    await pause_wait(1.5)
            if pos <= end:
                raise _RangeUnsupported()

    async def persist_loop() -> None:
        while not stop.is_set():
            await asyncio.sleep(1.0)
            if stop.is_set():
                return
            with contextlib.suppress(OSError):
                handle.flush()
            _save_segment_record(
                part_path, {**record, "positions": list(positions)}
            )

    persister = asyncio.create_task(persist_loop())
    workers = [
        asyncio.create_task(worker())
        for _ in range(min(connections, max(1, queue.qsize())))
    ]
    try:
        await asyncio.gather(*workers)
    except BaseException:
        stop.set()
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        raise
    finally:
        stop.set()
        persister.cancel()
        with contextlib.suppress(BaseException):
            await persister
        with contextlib.suppress(OSError):
            handle.flush()
        _save_segment_record(part_path, {**record, "positions": list(positions)})
        handle.close()

    if any(position <= end for position, (_, end) in zip(positions, spans)):
        raise RuntimeError("分片下载未完成，但连接已全部退出")
    return received


def _format_size(fmt: Dict[str, Any]) -> Optional[int]:
    return _int_size(fmt.get("filesize")) or _int_size(fmt.get("filesize_approx"))


def _first_entry(info: Any) -> Optional[Dict[str, Any]]:
    """页面可能被抽成播放列表，这里只取第一个有媒体信息的条目。"""
    current = info
    for _ in range(5):
        if not isinstance(current, dict):
            return None
        if current.get("formats") or current.get("url"):
            return current
        entries = current.get("entries")
        if not isinstance(entries, list):
            return None
        next_entry = next((item for item in entries if isinstance(item, dict)), None)
        if next_entry is None:
            return None
        current = next_entry
    return current if isinstance(current, dict) else None


def _cookie_profile_dirs() -> List[Path]:
    """嗅探浏览器与整理浏览器的 Chrome profile 目录（Cookies 库所在层）"""
    targets: List[Path] = [
        BROWSER_PROFILE_DIR / "Default"
        if (BROWSER_PROFILE_DIR / "Default").is_dir()
        else BROWSER_PROFILE_DIR
    ]
    for root in sorted(BROWSER_DATA_DIR.glob(CRAWLER_PROFILE_GLOB)):
        targets.append(root / "Default" if (root / "Default").is_dir() else root)
    return [item for item in targets if item.is_dir()]


def _login_cookie_jar():
    """合并各浏览器 profile 的 cookie；整理 profile 排在后，同名 cookie 以它为准"""
    jar = None
    for profile in _cookie_profile_dirs():
        try:
            current = extract_cookies_from_browser(
                "chrome", profile=str(profile), logger=YDLLogger()
            )
        except Exception as exc:  # noqa: BLE001 - 单个 profile 读失败不能影响下载
            utils.logger.info(f"[LinkDownload] 读取登录态失败 {profile.name}: {exc}")
            continue
        if not len(current):
            continue
        if jar is None:
            jar = current
        else:
            for cookie in current:
                jar.set_cookie(cookie)
    return jar


@contextlib.contextmanager
def _cookie_file():
    """把合并后的登录态写成 yt-dlp 可读的临时 cookie 文件"""
    path = _prepare_cookie_file()
    try:
        yield path
    finally:
        if path is not None:
            with contextlib.suppress(OSError):
                path.unlink()


def _prepare_cookie_file() -> Optional[Path]:
    """解密浏览器 cookie 并落成 Netscape 格式临时文件（阻塞操作，异步侧要丢进线程）"""
    jar = _login_cookie_jar()
    if jar is None:
        return None
    handle, name = tempfile.mkstemp(prefix="mw-cookies-", suffix=".txt")
    os.close(handle)
    path = Path(name)
    try:
        jar.save(str(path), ignore_discard=True, ignore_expires=True)
    except OSError as exc:
        utils.logger.info(f"[LinkDownload] 写入登录态失败: {exc}")
        with contextlib.suppress(OSError):
            path.unlink()
        return None
    utils.logger.info(f"[LinkDownload] 复用登录态: {len(jar)} 个 cookie")
    return path


def _login_cookie_dicts() -> List[Dict[str, Any]]:
    jar = _login_cookie_jar()
    if jar is None:
        return []
    return [
        {
            "name": cookie.name,
            "value": cookie.value or "",
            "domain": cookie.domain,
            "path": cookie.path,
        }
        for cookie in jar
    ]


class LinkDownloadManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self._parses: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._groups: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        # 自媒体素材归属：`平台:作品ID` -> group_id
        self._social_groups: Dict[str, str] = {}
        self._cover_locks: Dict[str, asyncio.Lock] = {}
        # 下载完成后台的封面 / 缩略图预热任务；持有引用防止被 GC 提前回收
        self._warm_tasks: set[asyncio.Task] = set()
        # 排队等槽位的任务：键序就是出队顺序，手动任务插到最前面
        self._queue: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._watchdog: Optional[asyncio.Task] = None
        self._sniffer = LinkSniffer()
        self._load_jobs()
        self._repair_watermark_covers()
        self._hide_material_watermark_outputs()
        self._adopt_orphan_files()
        self._load_groups()
        self._load_social_groups()
        if SEED_VIDEO_PLATFORM_GROUPS:
            self._ensure_platform_groups()
        self._adopt_platform_groups()
        self._merge_platform_group_fragments()
        self._regroup_video_site_works()
        self._repair_episode_jobs()
        self._drop_social_auto_groups()
        self._prune_empty_series_groups()

    def reload_paths(self) -> None:
        """当用户动态修改 MW_DATA_HOME 存储目录时，热切换下载目录与任务记录库。"""
        global DATA_HOME, DOWNLOAD_DIR, JOBS_PATH, GROUPS_PATH, SOCIAL_GROUPS_PATH, BROWSER_PROFILE_DIR
        import paths

        DATA_HOME = paths.DATA_HOME
        DOWNLOAD_DIR = paths.DOWNLOADS_DIR
        JOBS_PATH = paths.RUNTIME_DIR / "link_downloads.json"
        GROUPS_PATH = paths.RUNTIME_DIR / "link_download_groups.json"
        SOCIAL_GROUPS_PATH = paths.RUNTIME_DIR / "social_group_map.json"
        BROWSER_PROFILE_DIR = paths.BROWSER_DATA_DIR / "link_download_user_data_dir"
        download_settings.reload()
        self._queue.clear()
        self._jobs.clear()
        self._groups.clear()
        self._social_groups.clear()
        self._load_jobs()
        self._repair_watermark_covers()
        self._hide_material_watermark_outputs()
        self._adopt_orphan_files()
        self._load_groups()
        self._load_social_groups()
        if SEED_VIDEO_PLATFORM_GROUPS:
            self._ensure_platform_groups()
        self._adopt_platform_groups()
        self._merge_platform_group_fragments()
        self._regroup_video_site_works()
        self._repair_episode_jobs()
        self._drop_social_auto_groups()
        self._prune_empty_series_groups()

    # ------------------------------------------------------------------ 任务存储

    def _load_jobs(self) -> None:
        try:
            with open(JOBS_PATH, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, list):
            return
        entries = [
            item
            for item in data
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        ]
        # 落盘的顺序是插入序，跨版本可能乱 ⇒ 按创建时间排序；记录不裁剪，
        # 「最近 10 条」只是解析页最近下载的显示条数
        entries.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        pruned_internal = False
        for item in entries:
            job_id = str(item.get("id") or "").strip()
            rel_p = str(item.get("path") or item.get("base") or "")
            fname = str(item.get("filename") or "")
            if (
                "/_covers/" in f"/{rel_p}/"
                or "/_wan_cache/" in f"/{rel_p}/"
                or "/_wan_b64_cache/" in f"/{rel_p}/"
                or rel_p.startswith(("_covers/", "_wan_cache/", "_wan_b64_cache/"))
                or (item.get("source") == "local" and fname.startswith("vault_"))
            ):
                pruned_internal = True
                continue
            item.pop("_cancel", None)
            self._ensure_base(item)
            if item.get("status") == "queued":
                # 上个进程的排队没法接着执行：留一条记录，用户可重新排队
                item["status"] = "canceled"
                item["error"] = RESTART_QUEUED
                item["finished_at"] = item.get("finished_at") or _now()
            # 完成状态若没来得及落盘，磁盘上有成品文件就以文件为准
            recoverable = item.get("status") in ("downloading", "merging") or (
                item.get("status") == "failed"
                and item.get("error") == RESTART_INTERRUPTED
            )
            if recoverable:
                if not self._adopt_output(item) and not self._adopt_transcoded(item):
                    if item.get("status") in ("downloading", "merging"):
                        item["status"] = "failed"
                        item["error"] = RESTART_INTERRUPTED
                        item["finished_at"] = _now()
            self._jobs[job_id] = item
        if pruned_internal:
            self._persist()

    def _repair_watermark_covers(self) -> None:
        """历史去水印记录的 thumbnail 存的是空串，封面曾被 ffmpeg 抽成第一帧。

        启动时按「base 减去 -去水印 后缀」找回原片记录继承海报地址，并清掉
        抽错帧的旧封面，让 cover_path 重新从海报地址拉取。只修一次：thumbnail
        有值后这里不再动它。"""
        changed = False
        by_base: Dict[str, Dict[str, Any]] = {}
        for job in self._jobs.values():
            base = str(job.get("_base") or "")
            if base and job.get("source") != "watermark":
                by_base.setdefault(base, job)
        for job in self._jobs.values():
            if (
                job.get("source") != "watermark"
                or str(job.get("thumbnail") or "")
                or str(job.get("cover_path") or "")
            ):
                continue
            base = str(job.get("_base") or "")
            if not base.endswith(WATERMARK_SUFFIX):
                continue
            source = by_base.get(base[: -len(WATERMARK_SUFFIX)])
            if source is None or not str(source.get("thumbnail") or ""):
                continue
            job["thumbnail"] = str(source.get("thumbnail"))
            changed = True
            stale_cover = self._cover_file(job)
            if stale_cover is not None and stale_cover.exists():
                try:
                    stale_cover.unlink()
                except OSError:
                    pass
        if changed:
            self._persist()

    def _hide_material_watermark_outputs(self) -> None:
        """素材源去水印成品曾被当普通成品登记，标题是文件名、entry 猜成视频/网页，
        于是在「未分组」里冒出一张莫名其妙的卡片。

        素材源没有原片记录可继承（`url` 为空是判据：下载源成品会继承原片链接），
        启动时把它们标成隐藏——记录和文件都留着，下次重跑去水印还会复用这条。
        """
        changed = False
        for job in self._jobs.values():
            if job.get("source") != "watermark" or job.get("hidden"):
                continue
            if str(job.get("url") or "").strip():
                continue
            job["hidden"] = True
            job["material_source"] = True
            changed = True
        if changed:
            self._persist()

    def _adopt_orphan_files(self) -> None:
        """把 data/downloads 里没有记录的成品补成记录。

        「最近 10 条」的裁剪曾把旧任务的记录挤掉，文件还在盘上却从库里消失；
        启动时按相对路径对账（成品按日期/平台分层，文件名会重样），漏了的一律补成已完成。
        音乐成品归音乐库管，对账跳过整个「音乐」目录；早期版本误收的本地记录在这里一并清掉。"""
        dropped = 0
        for job_id, job in list(self._jobs.items()):
            if str(job.get("source") or "") == "local" and is_music_download_path(
                str(job.get("path") or "")
            ):
                self._jobs.pop(job_id, None)
                dropped += 1
        if dropped:
            utils.logger.info(f"[LinkDownload] 移除 {dropped} 条误收的音乐成品记录")
        if not DOWNLOAD_DIR.is_dir():
            if dropped:
                self._persist()
            return
        known_stems: set[str] = set()
        for job in self._jobs.values():
            base = str(job.get("_base") or "")
            if not base:
                continue
            try:
                known_stems.add(
                    Path(base).resolve().relative_to(DOWNLOAD_DIR.resolve()).as_posix()
                )
            except (OSError, ValueError):
                continue
        adopted = 0
        for item in sorted(DOWNLOAD_DIR.rglob("*")):
            if not item.is_file():
                continue
            name = item.name
            if _PART_FILE.search(name) or name.endswith(COVER_SUFFIX):
                continue
            if item.suffix.lower() not in _MEDIA_SUFFIXES:
                continue
            rel = item.relative_to(DOWNLOAD_DIR)
            # 三条过滤各管一类：音乐成品不进下载库（1.1 线），隐藏目录/下划线目录与
            # vault_ 暂存文件也要跳过（web 线）。合并时是互补关系，别只留一条。
            if rel.parts and rel.parts[0] == MUSIC_DIR_NAME:
                continue
            # 去水印成品只由 watermark 登记（素材源那条不进列表），
            # 目录里捡回来只会凭空多出一张「未分组」卡片
            if rel.parts and rel.parts[0] == WATERMARK_DIR_NAME:
                continue
            if any(part.startswith(("_", ".")) for part in rel.parts):
                continue
            if name.startswith("vault_"):
                continue
            stem = rel.with_suffix("").as_posix()
            if stem in known_stems:
                continue
            stat = item.stat()
            if stat.st_size <= 0:
                continue
            stamp = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
            job: Dict[str, Any] = {
                "id": f"dl_{hashlib.md5(rel.as_posix().encode('utf-8')).hexdigest()[:10]}",
                "title": item.stem,
                "filename": name,
                "path": _relative_path(item),
                "quality": "",
                "source": "local",
                "status": "completed",
                "progress": 100,
                "error": None,
                "url": "",
                "thumbnail": "",
                "group_id": None,
                "created_at": stamp,
                "finished_at": stamp,
                "size": stat.st_size,
                "downloaded": stat.st_size,
                "base": stem,
                "task_dismissed": True,
                # 磁盘上还有文件、只是没有记录：这不是用户主动移除，素材库照样要展示
                "adopted": True,
            }
            self._ensure_base(job)
            self._jobs[job["id"]] = job
            adopted += 1
        if adopted:
            utils.logger.info(f"[LinkDownload] 从磁盘补录 {adopted} 个没有记录的成品")
        if dropped or adopted:
            self._persist()

    def _ensure_base(self, job: Dict[str, Any]) -> None:
        if job.get("_base"):
            return
        base = str(job.pop("base", "") or "")
        if not base:
            filename = str(job.get("filename") or "")
            if filename:
                base = Path(filename).stem
        if base:
            job["_base"] = str(DOWNLOAD_DIR / base)

    def _adopt_output(self, job: Dict[str, Any]) -> bool:
        """磁盘上已有成品文件时，把任务纠正为已完成（完成状态可能没来得及落盘）"""
        base = Path(str(job.get("_base") or ""))
        if not base.name:
            return False
        siblings = _prefix_files(base)
        # 还在下载/封装时必然带着 .part/.ytdl；分轨临时文件形如 base.f137.mp4
        if any(_PART_FILE.search(item.name) for item in siblings):
            return False
        candidates = [
            item
            for item in siblings
            if item.is_file()
            and (
                item.suffix.lower() in _MEDIA_SUFFIXES
                or _job_entry(job) == "pan"
            )
            and not item.name.endswith(COVER_SUFFIX)
            and not re.fullmatch(re.escape(base.name) + r"\.f\d+\..+", item.name)
            and item.stat().st_size > 0
        ]
        if not candidates:
            return False
        produced = max(candidates, key=lambda item: item.stat().st_mtime)
        size = produced.stat().st_size
        job["status"] = "completed"
        job["progress"] = 100
        job["error"] = None
        job["finished_at"] = datetime.fromtimestamp(
            produced.stat().st_mtime
        ).isoformat(timespec="seconds")
        job["filename"] = produced.name
        job["path"] = _relative_path(produced)
        job["size"] = size
        job["downloaded"] = size
        return True

    def _adopt_transcoded(self, job: Dict[str, Any]) -> bool:
        """转码在服务重启后自己跑完了：成品还挂在 .part.mp4 上，验过就转正。

        ffmpeg 是独立进程，服务重启不会带走它；但它也不负责改名，
        没人收尾就会留下一个完好的 .part.mp4 和一条"已中断"的失败记录。"""
        base = Path(str(job.get("_base") or ""))
        if not base.name:
            return False
        part = Path(str(base) + ".part.mp4")
        if not part.is_file() or part.stat().st_size <= 0:
            return False
        ffmpeg = ffmpeg_path()
        if not ffmpeg or not _qq_probe_duration(ffmpeg, part):
            return False
        target = Path(str(base) + ".mp4")
        try:
            part.replace(target)
        except OSError:
            # ffmpeg 还握着文件 ⇒ 让它自己跑完，下次启动再收
            return False
        size = target.stat().st_size
        job["status"] = "completed"
        job["progress"] = 100
        job["error"] = None
        job["finished_at"] = datetime.fromtimestamp(target.stat().st_mtime).isoformat(
            timespec="seconds"
        )
        job["filename"] = target.name
        job["path"] = _relative_path(target)
        job["size"] = size
        job["downloaded"] = size
        job["_output"] = str(target)
        utils.logger.info(f"[LinkDownload] 收编重启前跑完的转码成品: {target.name}")
        return True

    def _persist(self) -> None:
        # 记录不裁剪：「最近 10 条」只是解析页最近下载的显示条数，已下载库要显示全部成品
        payload = []
        for job in self._jobs.values():
            item = {
                key: value for key, value in job.items() if not key.startswith("_")
            }
            base = str(job.get("_base") or "")
            if base:
                item["base"] = _relative_download_base(base)
            payload.append(item)
        JOBS_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp_path = JOBS_PATH.with_name(JOBS_PATH.name + ".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(temp_path, JOBS_PATH)
        except OSError as exc:
            utils.logger.warning(f"[LinkDownload] 写入下载记录失败: {exc}")

    def _persist_throttled(self, job: Dict[str, Any]) -> None:
        now = time.monotonic()
        if now - float(job.get("_last_persist") or 0) < 1.0:
            return
        job["_last_persist"] = now
        self._persist()

    def _load_groups(self) -> None:
        try:
            with open(GROUPS_PATH, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, list):
            return
        for item in data:
            if not isinstance(item, dict):
                continue
            group_id = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            if not group_id or not name or group_id in self._groups:
                continue
            self._groups[group_id] = {
                "id": group_id,
                "name": name[:MAX_GROUP_NAME],
                "created_at": str(item.get("created_at") or _now()),
            }
            series_name = str(item.get("series_name") or "").strip()
            if series_name:
                self._groups[group_id]["series_name"] = series_name[:MAX_GROUP_NAME]
            entry = str(item.get("entry") or "").strip()
            if entry in ("web", "video", "pan", "social"):
                self._groups[group_id]["entry"] = entry
            parent = str(item.get("parent_id") or "").strip()
            if parent:
                self._groups[group_id]["parent_id"] = parent
        # 上级没了就当作顶层，不让一条坏引用把整棵树挂死
        for group in self._groups.values():
            parent = str(group.get("parent_id") or "")
            if parent and parent not in self._groups:
                group["parent_id"] = None
        # 老数据没有 entry：按组里文件多数来源补一次，补完落盘
        missing = [gid for gid, item in self._groups.items() if not item.get("entry")]
        if not missing:
            return
        for group_id in missing:
            tally: Dict[str, int] = {}
            for job in self._jobs.values():
                if str(job.get("group_id") or "") != group_id:
                    continue
                entry = _job_entry(job)
                tally[entry] = tally.get(entry, 0) + 1
            self._groups[group_id]["entry"] = (
                max(tally.items(), key=lambda pair: pair[1])[0] if tally else "web"
            )
        self._persist_groups()

    def _persist_groups(self) -> None:
        GROUPS_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp_path = GROUPS_PATH.with_name(GROUPS_PATH.name + ".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(
                    list(self._groups.values()), handle, ensure_ascii=False
                )
            os.replace(temp_path, GROUPS_PATH)
        except OSError as exc:
            utils.logger.warning(f"[LinkDownload] 写入分组失败: {exc}")

    # ------------------------------------------------------------------ 自媒体分组归属

    def _load_social_groups(self) -> None:
        try:
            with open(SOCIAL_GROUPS_PATH, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        for key, group_id in data.items():
            clean_key = str(key or "").strip()
            clean_group = str(group_id or "").strip()
            # 分组已经不在了就丢掉这条归属，不让坏引用一直挂在文件里
            if clean_key and clean_group and clean_group in self._groups:
                self._social_groups[clean_key] = clean_group
        # 被自媒体引用的组一律算自媒体入口，避免老数据迁移时按下载记录误补成 web
        for group_id in self._social_groups.values():
            group = self._groups.get(group_id)
            if group is not None and not str(group.get("entry") or "").strip():
                group["entry"] = "social"

    def _persist_social_groups(self) -> None:
        SOCIAL_GROUPS_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp_path = SOCIAL_GROUPS_PATH.with_name(SOCIAL_GROUPS_PATH.name + ".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(self._social_groups, handle, ensure_ascii=False)
            os.replace(temp_path, SOCIAL_GROUPS_PATH)
        except OSError as exc:
            utils.logger.warning(f"[LinkDownload] 写入自媒体分组归属失败: {exc}")

    @staticmethod
    def social_key(platform: str, note_id: str) -> str:
        return f"{str(platform or '').strip()}:{str(note_id or '').strip()}"

    def social_group_map(self) -> Dict[str, str]:
        return dict(self._social_groups)

    def assign_social_group(
        self, platform: str, note_id: str, group_id: Optional[str]
    ) -> Dict[str, str]:
        """把一条自媒体素材挂进分组；group_id 为空即移出分组。"""
        key = self.social_key(platform, note_id)
        if not key or key == ":":
            raise LinkDownloadError("缺少素材标识", status_code=400)
        target = (group_id or "").strip()
        if target:
            group = self._groups.get(target)
            if group is None:
                raise LinkDownloadError("分组不存在", status_code=404)
            if str(group.get("entry") or "web") != "social":
                raise LinkDownloadError("这个分组属于另一个入口，不能放自媒体素材")
            self._social_groups[key] = target
        else:
            self._social_groups.pop(key, None)
        self._persist_social_groups()
        return dict(self._social_groups)

    def _queue_position(self, job_id: str) -> Optional[int]:
        for index, queued_id in enumerate(self._queue.keys(), start=1):
            if queued_id == job_id:
                return index
        return None

    def _public(self, job: Dict[str, Any]) -> LinkDownloadJob:
        raw_quality = str(job.get("quality") or "")
        clean_quality = re.sub(r"\s*·?\s*AES-128\s*自动解密\s*", "", raw_quality).strip(" ·")
        error = job.get("error")
        if error and _TOOL_NAME_RE.search(str(error)):
            error = "下载失败，请稍后重试；反复失败时可以重新解析链接后再试"
        status = job.get("status") or "downloading"
        error_code = job.get("error_code")
        if not error_code and error:
            error_code = (
                _reject_code(str(error)) if status == "rejected" else _error_code(str(error))
            )
        return LinkDownloadJob(
            id=job["id"],
            title=job.get("title") or "",
            filename=job.get("filename") or "",
            path=job.get("path") or "",
            quality=clean_quality,
            source=job.get("source") or "",
            entry=_job_entry(job),
            catalog=(
                str(job.get("catalog") or "")
                or (
                    "social"
                    if social_platform_of_url(job.get("url") or "")
                    else _job_entry(job)
                )
            ),
            status=status,
            size=job.get("size"),
            downloaded=int(job.get("downloaded") or 0),
            progress=job.get("progress"),
            error=error,
            phase=job.get("phase"),
            speed_bps=int(job.get("speed_bps") or 0),
            eta_seconds=job.get("eta_seconds"),
            track_index=job.get("track_index"),
            track_total=job.get("track_total"),
            track_label=str(job.get("track_label") or ""),
            error_code=error_code,
            download_mode=str((job.get("request") or {}).get("mode") or ""),
            fragment_concurrency=_fragment_concurrency(_job_site(job)),
            url=job.get("url") or "",
            platform=job_platform_name(job.get("url") or ""),
            # 旧记录没有单独的 media_url 字段，request 里一直存着，回填一下
            media_url=str(
                job.get("media_url")
                or (job.get("request") or {}).get("media_url")
                or ""
            ),
            thumbnail=job.get("thumbnail") or "",
            group_id=job.get("group_id") or None,
            created_at=job.get("created_at") or _now(),
            finished_at=job.get("finished_at"),
            queued_at=job.get("queued_at"),
            queue_position=self._queue_position(job["id"]),
            attempts=int(job.get("attempts") or 0),
            manual=bool(job.get("manual")),
            task_dismissed=bool(job.get("task_dismissed")),
        )

    def list_jobs(self, entry: Optional[str] = None) -> LinkDownloadJobsResponse:
        jobs = sorted(
            self._jobs.values(),
            key=lambda item: str(item.get("created_at") or ""),
            reverse=True,
        )
        # 用户主动「移除记录（保留文件）」过的条目不再当素材库条目展示；
        # 从磁盘补录的成品带 adopted，仍然要看得到。
        jobs = [item for item in jobs if not item.get("hidden")]
        if entry:
            jobs = [item for item in jobs if _job_entry(item) == entry]
        return LinkDownloadJobsResponse(
            jobs=[self._public(job) for job in jobs],
            save_dir=SAVE_DIR_LABEL,
        )

    # ------------------------------------------------------------------ 分组

    def list_groups(self, entry: Optional[str] = None) -> LinkGroupsResponse:
        groups = self._groups.values()
        if entry:
            groups = [item for item in groups if str(item.get("entry") or "web") == entry]
        return LinkGroupsResponse(groups=[self._public_group(item) for item in groups])

    def create_group(
        self, raw_name: str, parent_id: Optional[str] = None, entry: str = "web"
    ) -> LinkGroup:
        name = self._clean_group_name(raw_name)
        parent = self._resolve_group_parent(parent_id)
        self._ensure_group_name_free(name, parent_id=parent)
        group = {
            "id": f"g_{uuid.uuid4().hex[:10]}",
            "name": name,
            # 下级分组跟随上级入口，不给同一个分组混进两个入口的文件
            "entry": str(self._groups[parent].get("entry") or "web") if parent else entry,
            "created_at": _now(),
        }
        if parent:
            group["parent_id"] = parent
        self._groups[group["id"]] = group
        self._persist_groups()
        return self._public_group(group)

    def rename_group(self, group_id: str, raw_name: str) -> LinkGroup:
        group = self._groups.get(group_id)
        if group is None:
            raise LinkDownloadError("分组不存在", status_code=404)
        name = self._clean_group_name(raw_name)
        self._ensure_group_name_free(
            name, exclude=group_id, parent_id=str(group.get("parent_id") or "")
        )
        group["name"] = name
        self._persist_groups()
        return self._public_group(group)

    def move_group(self, group_id: str, parent_id: Optional[str] = None) -> LinkGroup:
        """把分组挪到另一个上级下面；parent_id 为空表示挪到顶层。"""
        group = self._groups.get(group_id)
        if group is None:
            raise LinkDownloadError("分组不存在", status_code=404)
        target = (parent_id or "").strip()
        current_parent = str(group.get("parent_id") or "")
        if target == current_parent:
            return self._public_group(group)
        if target:
            parent = self._groups.get(target)
            if parent is None:
                raise LinkDownloadError("上级分组不存在", status_code=404)
            # 挪进自己或自己的子孙会让树上出现环，就地拦住
            cursor = target
            seen: set = set()
            while cursor and cursor not in seen:
                if cursor == group_id:
                    raise LinkDownloadError("不能把分组移到它自己或它的下级里")
                seen.add(cursor)
                cursor = str(self._groups.get(cursor, {}).get("parent_id") or "")
            parent_entry = str(parent.get("entry") or "")
            if parent_entry and str(group.get("entry") or "") != parent_entry:
                raise LinkDownloadError("不能把分组移到另一个页签的分组里")
            # 目标层级 + 本组子树高度不能越过上限
            if self._group_level(target) + self._group_height(group_id) - 1 > MAX_GROUP_LEVEL:
                raise LinkDownloadError(f"分组最多分 {MAX_GROUP_LEVEL} 层")
        self._ensure_group_name_free(
            str(group.get("name") or ""), exclude=group_id, parent_id=target
        )
        if target:
            group["parent_id"] = target
        else:
            group.pop("parent_id", None)
        self._persist_groups()
        return self._public_group(group)

    def _group_height(self, group_id: str) -> int:
        """以该组为根的子树层数：叶子为 1。"""
        children = [
            child_id
            for child_id, item in self._groups.items()
            if str(item.get("parent_id") or "") == group_id
        ]
        if not children:
            return 1
        return 1 + max(self._group_height(child) for child in children)

    def delete_group(self, group_id: str) -> int:
        group = self._groups.pop(group_id, None)
        if group is None:
            raise LinkDownloadError("分组不存在", status_code=404)
        # 下级分组和组里的文件一起上提一层，删父级不该把它们带走
        fallback = str(group.get("parent_id") or "") or None
        for child in self._groups.values():
            if str(child.get("parent_id") or "") == group_id:
                child["parent_id"] = fallback
        moved = 0
        for job in self._jobs.values():
            if job.get("group_id") == group_id:
                job["group_id"] = fallback
                moved += 1
        # 自媒体素材的归属同样上提一层，删父级不能把组里的笔记一起带走
        social_moved = 0
        for key, gid in list(self._social_groups.items()):
            if gid != group_id:
                continue
            if fallback:
                self._social_groups[key] = fallback
            else:
                self._social_groups.pop(key, None)
            social_moved += 1
        if social_moved:
            self._persist_social_groups()
        self._persist_groups()
        if moved:
            self._persist()
        return moved

    def assign_job_group(self, job_id: str, group_id: Optional[str]) -> LinkDownloadJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载记录不存在", status_code=404)
        target = (group_id or "").strip()
        if target:
            group = self._groups.get(target)
            if group is None:
                raise LinkDownloadError("分组不存在", status_code=404)
            if str(group.get("entry") or "web") != _job_entry(job):
                raise LinkDownloadError("这个分组属于另一个入口，不能放这条记录")
            job["group_id"] = target
        else:
            job["group_id"] = None
        self._persist()
        return self._public(job)

    def _platform_group_base(self, group: Dict[str, Any]) -> str:
        """识别平台默认分组：顶层、视频入口，名称去掉集数后缀后命中平台表。

        历史版本把平台分组当成剧集分组改名成『红果短剧（1-3集）』，
        所以这里按剥离后的名称认，别让它们再被当成剧集分组。
        """
        if group.get("parent_id"):
            return ""
        if str(group.get("entry") or "web") != "video":
            return ""
        marked = str(group.get("platform") or "")
        if marked in _VIDEO_SITE_PLATFORM_NAMES:
            return marked
        base = self._strip_group_ep_suffix(str(group.get("name") or ""))
        return base if base in _VIDEO_SITE_PLATFORM_NAMES else ""

    def _find_platform_group_id(self, name: str) -> str:
        return next(
            (
                gid
                for gid, group in self._groups.items()
                if self._platform_group_base(group) == name
            ),
            "",
        )

    def _platform_group_id(self, name: str) -> str:
        """找本入口的平台同名顶层分组，没有就建一个"""
        group_id = self._find_platform_group_id(name)
        if group_id:
            if self._groups[group_id].get("platform") != name:
                self._groups[group_id]["platform"] = name
                self._persist_groups()
            return group_id
        group_id = f"g_{uuid.uuid4().hex[:10]}"
        self._groups[group_id] = {
            "id": group_id,
            "name": name,
            "platform": name,
            "entry": "video",
            "created_at": _now(),
        }
        self._persist_groups()
        return group_id

    def _merge_platform_group_fragments(self) -> None:
        """把被历史版本拆散的平台分组并回一个。

        旧逻辑每次下载都在『红果短剧』下建组、随后被剧集后缀改名，
        下一批找不到同名组又建一个，几十集散成十几个分组。这里按平台
        名归并：保留一个（优先原名未被改的那个）作主组，其余组里的
        记录与下级分组都挪过来后删掉空壳。
        """
        by_name: Dict[str, List[str]] = {}
        for gid, group in self._groups.items():
            base = self._platform_group_base(group)
            if base:
                by_name.setdefault(base, []).append(gid)
        changed = False
        moved_jobs = False
        for name, gids in by_name.items():
            canonical = next(
                (
                    gid
                    for gid in gids
                    if str(self._groups[gid].get("name") or "") == name
                ),
                gids[0],
            )
            group = self._groups[canonical]
            if (
                group.get("name") != name
                or group.get("series_name")
                or group.get("platform") != name
            ):
                group["name"] = name
                group.pop("series_name", None)
                group["platform"] = name
                changed = True
            fragments = [gid for gid in gids if gid != canonical]
            if not fragments:
                continue
            for gid in fragments:
                for child in self._groups.values():
                    if str(child.get("parent_id") or "") == gid:
                        child["parent_id"] = canonical
                        changed = True
                self._groups.pop(gid, None)
                changed = True
            stale = set(fragments)
            for job in self._jobs.values():
                if str(job.get("group_id") or "") in stale:
                    job["group_id"] = canonical
                    moved_jobs = True
        if changed:
            self._persist_groups()
        if moved_jobs:
            self._persist()

    def _ensure_platform_groups(self) -> None:
        """视频站支持的平台一进来就有默认分组，不必等第一条下载"""
        for name in _VIDEO_SITE_GROUPS.values():
            self._platform_group_id(name)

    def _file_platform_group(self, job: Dict[str, Any]) -> bool:
        """视频站记录落在平台同名分组里；同一部作品的多集再收进它的
        子分组（红果短剧 / 困兽之战），分组不存在就建一个（顶层、本入口）。"""
        name = _video_site_group_name(job.get("url"))
        if not name or _job_entry(job) != "video":
            return False
        parent_id = self._platform_group_id(name)
        # 只有显式带下来的作品名才再分一层；直接点一集下载的仍归平台分组
        work = " ".join(str(job.get("work") or "").split()).strip()
        job["group_id"] = (
            self._work_subgroup_id(parent_id, work) if work else parent_id
        )
        # 标记自动归过组：用户把文件挪走后，重启不再拉回
        job["auto_group"] = name
        return True

    def _is_platform_child(self, group: Dict[str, Any]) -> bool:
        parent = self._groups.get(str(group.get("parent_id") or ""))
        return bool(parent and self._platform_group_base(parent))

    def _work_subgroup_id(self, parent_id: str, work: str) -> str:
        """平台分组下按作品名找/建子分组，同一部剧的多集都收进来。"""
        parent = self._groups.get(parent_id)
        if parent is None:
            return parent_id
        name = self._strip_group_ep_suffix(
            " ".join(str(work or "").split())
        )[:MAX_GROUP_NAME].strip()
        if not name or name == str(parent.get("name") or ""):
            return parent_id
        folded = name.casefold()
        for gid, group in self._groups.items():
            if str(group.get("parent_id") or "") != parent_id:
                continue
            if str(group.get("entry") or "web") != "video":
                continue
            series = str(group.get("series_name") or "")
            if series.casefold() == folded or self._strip_group_ep_suffix(
                str(group.get("name") or "")
            ).casefold() == folded:
                if not series:
                    group["series_name"] = name
                    self._persist_groups()
                return gid
        group_id = f"g_{uuid.uuid4().hex[:10]}"
        self._groups[group_id] = {
            "id": group_id,
            "name": name,
            "series_name": name,
            "entry": "video",
            "parent_id": parent_id,
            "created_at": _now(),
        }
        self._persist_groups()
        return group_id

    def _regroup_video_site_works(self) -> None:
        """存量视频站记录：还直接挂在平台分组下的分集，挪进各自的作
        品子分组。只动仍指向平台分组的记录，用户挪走的不拉回。"""
        moved = False
        for job in self._jobs.values():
            if _job_entry(job) != "video":
                continue
            platform_name = _video_site_group_name(job.get("url"))
            if not platform_name:
                continue
            parent_id = self._find_platform_group_id(platform_name)
            if not parent_id or str(job.get("group_id") or "") != parent_id:
                continue
            work = _derive_work_name(job)
            if not work or work == platform_name:
                continue
            subgroup_id = self._work_subgroup_id(parent_id, work)
            if subgroup_id and subgroup_id != parent_id:
                job["group_id"] = subgroup_id
                job["auto_group"] = platform_name
                moved = True
        if moved:
            self._persist()

    def _adopt_platform_groups(self) -> None:
        """存量视频站记录没分组的补进平台分组，补完落盘"""
        changed = False
        for job in self._jobs.values():
            if job.get("group_id") or job.get("auto_group"):
                continue
            changed = self._file_platform_group(job) or changed
        if changed:
            self._persist()

    def _drop_social_auto_groups(self) -> None:
        """手机分享的作品改归自媒体后，早期按标题自动建的「网页」分组只剩空壳，
        启动时清掉，避免这些标题继续挂在网页分组里。用户自己建的分组或
        还混着别的作品的分组一律不动。"""
        members: Dict[str, list] = {}
        for job in self._jobs.values():
            gid = str(job.get("group_id") or "")
            if gid:
                members.setdefault(gid, []).append(job)
        parent_ids = {
            str(group.get("parent_id") or "")
            for group in self._groups.values()
            if group.get("parent_id")
        }
        stale = [
            gid
            for gid, jobs in members.items()
            if gid in self._groups
            and gid not in parent_ids
            and str(self._groups[gid].get("entry") or "web") == "web"
            # 只有自动按标题建的分组带 series_name，用户手建的分组不动
            and self._groups[gid].get("series_name")
            and all(
                job.get("auto_group") and social_platform_of_url(str(job.get("url") or ""))
                for job in jobs
            )
        ]
        if not stale:
            return
        for gid in stale:
            self._groups.pop(gid, None)
            for job in members[gid]:
                job["group_id"] = None
                job.pop("auto_group", None)
        self._persist()
        self._persist_groups()

    def _prune_empty_series_groups(self) -> bool:
        """删除组里最后一条文件后，按作品标题自动建的分组要一起消失，
        不能只留一个 0 条记录的壳挂在分组列表里。只清带 series_name 的分组：
        用户手建的分组、平台默认分组、还有下级的分组都不动。"""
        removed = False
        while True:
            used = {str(job.get("group_id") or "") for job in self._jobs.values()}
            parents = {
                str(group.get("parent_id") or "")
                for group in self._groups.values()
                if group.get("parent_id")
            }
            stale = [
                gid
                for gid, group in self._groups.items()
                if group.get("series_name") and gid not in used and gid not in parents
            ]
            if not stale:
                break
            for gid in stale:
                self._groups.pop(gid, None)
            removed = True
        if removed:
            self._persist_groups()
        return removed

    @staticmethod
    def _strip_group_ep_suffix(name: str) -> str:
        """剥离分组名尾部的『（1-15集）』或『（第1集）』后缀，还原剧集基础名称。"""
        text = str(name or "").strip()
        return re.sub(
            r"\s*[（(]\s*(?:第\s*)?\d+(?:\s*-\s*\d+)?\s*[集期话回章节]\s*[）)]$",
            "",
            text,
        ).strip() or text

    @staticmethod
    def _parse_cn_or_int(raw: str) -> Optional[int]:
        txt = str(raw or "").strip()
        if not txt:
            return None
        if txt.isdigit():
            return int(txt)
        cn_map = {
            "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
            "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
        }
        unit_map = {"十": 10, "百": 100, "千": 1000}
        total = 0
        current = 0
        for ch in txt:
            if ch in cn_map:
                current = cn_map[ch]
            elif ch in unit_map:
                unit = unit_map[ch]
                if current == 0:
                    current = 1
                total += current * unit
                current = 0
            else:
                return None
        return total + current

    @classmethod
    def _extract_job_episode_num(cls, job: Dict[str, Any]) -> Optional[int]:
        """从任务的 quality / title / filename 中提取集数序号（如『第15集』-> 15）。"""
        for field in (job.get("quality"), job.get("title"), job.get("filename")):
            text = str(field or "").strip()
            if not text:
                continue
            m = re.search(
                r"第\s*([0-9一二三四五六七八九十百千零〇两]+)\s*[集期话回章节]",
                text,
            )
            if m:
                val = cls._parse_cn_or_int(m.group(1))
                if val is not None and val > 0:
                    return val
            m_ep = re.search(r"(?:^|[\s\-_·])[Ee][Pp]?\.?\s*(\d{1,4})(?:\b|$)", text)
            if m_ep:
                return int(m_ep.group(1))
        return None

    def _work_group_id(self, raw_name: str, entry: str = "web") -> str:
        """找或创建多集剧目/图集的同名分组（按入口隔离），用于将同剧多集自动聚合展示。"""
        base_clean = self._strip_group_ep_suffix(
            " ".join(str(raw_name or "").split())
        )[:MAX_GROUP_NAME].strip()
        if not base_clean:
            return ""
        folded = base_clean.casefold()
        existing = next(
            (
                gid
                for gid, group in self._groups.items()
                if not group.get("parent_id")
                and str(group.get("entry") or "web") == entry
                and (
                    str(group.get("series_name") or "").casefold() == folded
                    or self._strip_group_ep_suffix(str(group.get("name") or "")).casefold() == folded
                )
            ),
            "",
        )
        if existing:
            if not self._groups[existing].get("series_name"):
                self._groups[existing]["series_name"] = base_clean
            return existing
        group_id = f"g_{uuid.uuid4().hex[:10]}"
        self._groups[group_id] = {
            "id": group_id,
            "name": base_clean,
            "series_name": base_clean,
            "entry": entry,
            "created_at": _now(),
        }
        self._persist_groups()
        return group_id

    def _sync_work_group_labels(self) -> None:
        """动态同步所有剧集分组的展示文案为『剧集名称（1-15集）』格式。"""
        groups_changed = False
        for gid, group in self._groups.items():
            platform_name = self._platform_group_base(group)
            if platform_name:
                # 平台分组按平台名固定展示，别套『（1-15集）』后缀，
                # 否则下一批下载找不到同名组会另建一个，越下越散
                if group.get("name") != platform_name:
                    group["name"] = platform_name
                    groups_changed = True
                if group.get("series_name"):
                    group.pop("series_name", None)
                    groups_changed = True
                continue
            if self._is_platform_child(group):
                # 平台分组下的作品子分组只显示剧名（『红果短剧 / 困兽之战』），
                # 集数已在右侧计数里，不再套『（1-18集）』
                base_name = self._strip_group_ep_suffix(
                    str(group.get("series_name") or group.get("name") or "")
                ).strip()
                if base_name:
                    if group.get("series_name") != base_name:
                        group["series_name"] = base_name
                        groups_changed = True
                    if group.get("name") != base_name:
                        group["name"] = base_name
                        groups_changed = True
                continue
            base_name = self._strip_group_ep_suffix(
                str(group.get("series_name") or group.get("name") or "")
            ).strip()
            if not base_name:
                continue
            group_jobs = [
                job
                for job in self._jobs.values()
                if str(job.get("group_id") or "") == gid
            ]
            if not group_jobs:
                continue
            completed_jobs = [
                job for job in group_jobs if job.get("status") == "completed"
            ]
            sample_jobs = completed_jobs if completed_jobs else group_jobs
            ep_nums = sorted(
                {
                    ep
                    for job in sample_jobs
                    for ep in (self._extract_job_episode_num(job),)
                    if ep is not None and ep > 0
                }
            )
            if not ep_nums:
                continue
            min_ep = ep_nums[0]
            max_ep = ep_nums[-1]
            if min_ep == max_ep and min_ep == 1 and len(ep_nums) == 1:
                suffix = f"（1-{max_ep}集）" if len(sample_jobs) > 1 else f"（第{min_ep}集）"
            else:
                suffix = f"（{min_ep}-{max_ep}集）" if min_ep != max_ep else f"（1-{max_ep}集）"
            max_base_len = max(4, MAX_GROUP_NAME - len(suffix))
            new_name = f"{base_name[:max_base_len]}{suffix}"
            if group.get("series_name") != base_name:
                group["series_name"] = base_name
                groups_changed = True
            if group.get("name") != new_name:
                group["name"] = new_name
                groups_changed = True
        if groups_changed:
            self._persist_groups()

    def _repair_episode_jobs(self) -> None:
        """自动修正历史网页多集下载记录中「所有分集都存成 第1集-1 / 第1集 (2) / 第1集 (3)」的标题、文件名与剧集分组，并清理重复记录与重复文件。"""
        changed = False
        ep_pat = re.compile(r"^(第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[集期话回章节])")
        any_ep_pat = re.compile(
            r"^(?P<series>.+?)[\s\-_·]+(?P<ep>第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[集期话回章节])(?:\s*(?:-\d+|\(\d+\)))*$"
        )
        suffix_pat = re.compile(
            r"(?:[\s\-_·]+第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[集期话回章节])?(?:\s*(?:-\d+|\(\d+\)))+$"
        )
        ep_tail_pat = re.compile(
            r"[\s\-_·]+第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[集期话回章节](?:\s*(?:-\d+|\(\d+\)))*$"
        )

        # 1. 先清理磁盘上残留的「剧名-第X集 (2).mp4」「剧名-第X集 (3).mp4」副本文件
        dup_stem_pat = re.compile(
            r"^(?P<clean>.+?[\s\-_·]*第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[集期话回章节])\s*\(\d+\)$"
        )
        if DOWNLOAD_DIR.is_dir():
            for item in sorted(DOWNLOAD_DIR.rglob("*")):
                if not item.is_file() or _PART_FILE.search(item.name):
                    continue
                if item.name.endswith(COVER_SUFFIX):
                    stem_no_cover = item.name[: -len(COVER_SUFFIX)]
                    m_cov = dup_stem_pat.match(stem_no_cover)
                    if m_cov:
                        clean_cov = item.with_name(m_cov.group("clean").strip() + COVER_SUFFIX)
                        with contextlib.suppress(OSError):
                            if not clean_cov.exists():
                                item.replace(clean_cov)
                            else:
                                item.unlink(missing_ok=True)
                    continue
                if item.suffix.lower() not in _MEDIA_SUFFIXES:
                    continue
                m_dup = dup_stem_pat.match(item.stem)
                if not m_dup:
                    continue
                clean_stem = m_dup.group("clean").strip()
                m_ep = any_ep_pat.match(clean_stem)
                if m_ep:
                    ep_clean = re.sub(r"\\s+", "", m_ep.group("ep"))
                    clean_stem = _safe_name(
                        f"{m_ep.group('series').strip()}-{ep_clean}",
                        "video",
                    )
                clean_file = item.with_name(f"{clean_stem}{item.suffix}")
                if clean_file == item:
                    continue
                with contextlib.suppress(OSError):
                    if not clean_file.exists() or (
                        item.stat().st_size > 0
                        and item.stat().st_size >= clean_file.stat().st_size
                    ):
                        item.replace(clean_file)
                    else:
                        item.unlink(missing_ok=True)

        # 2. 修正任务标题、文件名与分组
        for job in self._jobs.values():
            quality = str(job.get("quality") or "").strip()
            cleaned_q = re.sub(r"\s*·?\s*AES-128\s*自动解密\s*", "", quality).strip(" ·")
            if cleaned_q != quality:
                job["quality"] = cleaned_q
                quality = cleaned_q
                changed = True
            head = quality.split("·")[0].strip()
            raw_title = str(job.get("title") or "").strip()
            stem_title = Path(str(job.get("filename") or "")).stem.strip()

            series_name = ""
            ep_label = ""
            if ep_pat.match(head):
                ep_label = re.sub(r"\s+", "", head)
                cleaned_title = ep_tail_pat.sub("", raw_title).strip()
                cleaned_title = suffix_pat.sub("", cleaned_title).strip()
                series_name = cleaned_title or raw_title
            else:
                for candidate in (raw_title, stem_title):
                    m = any_ep_pat.match(candidate)
                    if m:
                        raw_series = m.group("series").strip()
                        raw_series = ep_tail_pat.sub("", raw_series).strip()
                        series_name = suffix_pat.sub("", raw_series).strip() or raw_series
                        ep_label = re.sub(r"\s+", "", m.group("ep"))
                        break

            if not series_name or not ep_label:
                continue

            if quality != ep_label:
                job["quality"] = ep_label
                changed = True

            expected_title = f"{series_name}-{ep_label}"
            if raw_title != expected_title:
                job["title"] = expected_title
                changed = True

            # 若文件名带有 (2)/(3) 或旧格式「XXX 第1集-2.mp4」，统一修正为「XXX-第X集.mp4」
            cur_filename = str(job.get("filename") or "")
            expected_stem = _safe_name(expected_title, "video")
            ext = Path(cur_filename).suffix or ".mp4"
            expected_filename = f"{expected_stem}{ext}"
            if cur_filename != expected_filename:
                rel_path = str(job.get("path") or "")
                old_file: Optional[Path] = None
                target_dir: Optional[Path] = None
                if rel_path:
                    cand = DATA_HOME / rel_path
                    target_dir = cand.parent
                    if cand.is_file():
                        old_file = cand
                if job.get("_base"):
                    cand_base = Path(str(job["_base"]) + ext)
                    if target_dir is None:
                        target_dir = cand_base.parent
                    if old_file is None and cand_base.is_file():
                        old_file = cand_base
                if old_file is not None:
                    new_file = old_file.with_name(expected_filename)
                    if new_file != old_file:
                        with contextlib.suppress(OSError):
                            if not new_file.exists() or (
                                old_file.stat().st_size > 0
                                and old_file.stat().st_size >= new_file.stat().st_size
                            ):
                                old_file.replace(new_file)
                            else:
                                old_file.unlink(missing_ok=True)
                            old_cover = old_file.with_name(old_file.stem + COVER_SUFFIX)
                            new_cover = new_file.with_name(new_file.stem + COVER_SUFFIX)
                            if old_cover.is_file():
                                if not new_cover.exists():
                                    old_cover.replace(new_cover)
                                else:
                                    old_cover.unlink(missing_ok=True)
                    if new_file.is_file():
                        job["filename"] = new_file.name
                        job["path"] = _relative_path(new_file)
                        job["_base"] = str(new_file.with_suffix(""))
                        changed = True
                elif target_dir is not None and (target_dir / expected_filename).is_file():
                    new_file = target_dir / expected_filename
                    job["filename"] = new_file.name
                    job["path"] = _relative_path(new_file)
                    job["_base"] = str(new_file.with_suffix(""))
                    changed = True
                else:
                    job["filename"] = expected_filename
                    changed = True

            if not job.get("group_id") and not social_platform_of_url(str(job.get("url") or "")):
                gid = self._work_group_id(series_name, entry=_job_entry(job))
                if gid:
                    job["group_id"] = gid
                    job["auto_group"] = series_name
                    changed = True

        # 3. 合并同一剧集同一集（或同一本地路径）的重复任务记录，避免因历史 (2)/(3) 产生多条同集记录
        def _job_priority(item: Dict[str, Any]) -> tuple[int, int, int, str]:
            st = str(item.get("status") or "")
            is_active = 1 if st in ("downloading", "merging", "queued", "paused") else 0
            is_completed = 1 if st == "completed" else 0
            not_orphan = 0 if str(item.get("source") or "") == "local" else 1
            stamp = str(item.get("finished_at") or item.get("created_at") or "")
            return (is_active, is_completed, not_orphan, stamp)

        kept_by_ep_key: Dict[str, str] = {}
        duplicate_ids: list[str] = []
        for jid, job in list(self._jobs.items()):
            gid = str(job.get("group_id") or "")
            ep_num = self._extract_job_episode_num(job)
            rel_p = str(job.get("path") or "")
            if gid and ep_num is not None:
                dedup_key = f"ep::{gid}::{ep_num}"
            elif rel_p:
                dedup_key = f"path::{rel_p}"
            else:
                continue
            prev_id = kept_by_ep_key.get(dedup_key)
            if prev_id is None:
                kept_by_ep_key[dedup_key] = jid
                continue
            prev_job = self._jobs.get(prev_id)
            if prev_job is None or _job_priority(job) > _job_priority(prev_job):
                if prev_id:
                    duplicate_ids.append(prev_id)
                kept_by_ep_key[dedup_key] = jid
            else:
                duplicate_ids.append(jid)

        for dup_id in duplicate_ids:
            if self._jobs.pop(dup_id, None) is not None:
                changed = True

        if changed:
            self._persist()
        self._sync_work_group_labels()

    def _clean_group_name(self, raw_name: str) -> str:
        name = " ".join(str(raw_name or "").split())
        if not name:
            raise LinkDownloadError("分组名称不能为空")
        if len(name) > MAX_GROUP_NAME:
            raise LinkDownloadError(f"分组名称最多 {MAX_GROUP_NAME} 个字符")
        return name

    def _resolve_group_parent(self, parent_id: Optional[str]) -> str:
        """校验上级分组存在且还能再挂一层，返回其 id（顶层返回空串）。"""
        parent = (parent_id or "").strip()
        if not parent:
            return ""
        group = self._groups.get(parent)
        if group is None:
            raise LinkDownloadError("上级分组不存在", status_code=404)
        if self._group_level(parent) >= MAX_GROUP_LEVEL:
            raise LinkDownloadError(f"分组最多分 {MAX_GROUP_LEVEL} 层")
        return parent

    def _group_level(self, group_id: str) -> int:
        level = 1
        seen = {group_id}
        current = self._groups.get(group_id)
        while current is not None:
            parent = str(current.get("parent_id") or "")
            if not parent or parent in seen:
                break
            seen.add(parent)
            current = self._groups.get(parent)
            level += 1
        return level

    def _ensure_group_name_free(
        self, name: str, exclude: str = "", parent_id: str = ""
    ) -> None:
        """同一层级里不重名；不同上级下可以都叫「精选」。"""
        folded = name.casefold()
        for group_id, group in self._groups.items():
            if group_id == exclude:
                continue
            if str(group.get("parent_id") or "") != parent_id:
                continue
            if str(group.get("name") or "").casefold() == folded:
                raise LinkDownloadError("同级已有同名分组")

    @staticmethod
    def _public_group(group: Dict[str, Any]) -> LinkGroup:
        return LinkGroup(
            id=str(group["id"]),
            name=str(group.get("name") or ""),
            parent_id=str(group.get("parent_id") or "") or None,
            entry=str(group.get("entry") or "web"),
            created_at=str(group.get("created_at") or ""),
        )

    # ------------------------------------------------------------------ 解析

    async def parse(
        self,
        raw_url: str,
        allow_gallery: bool = True,
        title: str = "",
        timeout: int = 70,
        http_headers: Optional[Dict[str, str]] = None,
    ) -> LinkParseResponse:
        """解析页面。

        ``allow_gallery=False`` 时跳过 gallery-dl（图片站解析只属于链接下载页签）；
        ``title`` 用来覆盖文件名，比如视频站整理按「第 N 集」命名；
        ``timeout`` 是 yt-dlp 解析的等待上限，视频站的页面要探 8 条清晰度，给得比默认久；
        ``http_headers`` 是给 yt-dlp 的额外请求头，搜狐不带头会当成爬虫返 429。
        """
        url = normalize_url(raw_url)
        started = time.monotonic()
        # 调用方（视频站整理）常按「作品 集号 集标题」给标题；后面分片地址里的
        # 文件名多是 CDN 哈希，不能拿它覆盖掉这份明确命名
        title_locked = bool(title.strip())

        # 短剧/影视 Flutter SPA 站点（如 lgdj*.best /p/<id>?ep=<idx>）：
        # 其前端强依赖 gstatic.com 的 CanvasKit WASM，无代理时浏览器嗅探极易卡死；
        # 直接请求其 /get-detail 与 /get-play 接口并自动透传本地浏览器登录态/会话凭证，
        # 可在 0.5s 内拿到全集 AES-128 播放清单。
        drama_parsed = await self._try_flutter_drama_api(url, http_headers=http_headers)
        if drama_parsed is not None:
            (
                drama_items,
                drama_title,
                drama_cover,
                drama_duration,
                drama_notice,
                drama_cookies,
                drama_headers,
            ) = drama_parsed
            return self._store_parse(
                url=url,
                source="sniff",
                entry={"duration": drama_duration} if drama_duration else None,
                options=[],
                sniffed=drama_items,
                elapsed=time.monotonic() - started,
                cookies=drama_cookies,
                user_agent=_DEFAULT_UA,
                title_override=title or drama_title,
                title_locked=title_locked,
                thumbnail_override=drama_cover,
                notice=drama_notice,
                http_headers=drama_headers,
            )

        ytdlp_error = ""
        try:
            info = await asyncio.wait_for(
                asyncio.to_thread(self._extract, url, http_headers), timeout=timeout
            )
            entry = _first_entry(info)
            if entry is not None:
                options = self._build_options(entry)
                if options:
                    is_playlist = isinstance(info, dict) and info.get("_type") in (
                        "playlist",
                        "multi_video",
                    )
                    return self._store_parse(
                        url=url,
                        source="ytdlp",
                        entry=entry,
                        options=options,
                        sniffed=[],
                        elapsed=time.monotonic() - started,
                        cookies=[],
                        user_agent="",
                        title_override=title,
                        notice="页面包含多个视频，已选择第一个" if is_playlist else "",
                        http_headers=http_headers,
                    )
            ytdlp_error = "yt-dlp 未返回可下载的视频格式"
        except asyncio.TimeoutError:
            ytdlp_error = "yt-dlp 解析超时"
        except DownloadError as exc:
            ytdlp_error = str(exc)
        except Exception as exc:  # noqa: BLE001 - 任何解析异常都走兜底
            ytdlp_error = f"{type(exc).__name__}: {exc}"
        utils.logger.info(f"[LinkDownload] yt-dlp 解析失败，转兜底嗅探: {ytdlp_error[:200]}")

        gallery = await self._try_gallery(url) if allow_gallery else None
        if gallery is not None:
            items, title = gallery
            return self._store_parse(
                url=url,
                source="gallery",
                entry=None,
                options=[],
                sniffed=items,
                elapsed=time.monotonic() - started,
                cookies=[],
                user_agent="",
                title_override=title,
                notice=f"已识别到 {len(items)} 个图片或动图",
            )

        youku_note = ""
        if _youku_vid(url):
            try:
                (
                    youku_items,
                    youku_meta,
                    youku_cookies,
                    youku_note,
                ) = await asyncio.wait_for(
                    self._sniffer.youku_streams(url), timeout=25
                )
            except Exception as exc:  # noqa: BLE001
                utils.logger.info(f"[LinkDownload] 优酷清晰度接口不可用: {exc}")
                youku_items, youku_meta, youku_cookies = [], {}, []
            if youku_items:
                return self._store_parse(
                    url=url,
                    source="sniff",
                    entry=None,
                    options=[],
                    sniffed=youku_items,
                    elapsed=time.monotonic() - started,
                    cookies=youku_cookies,
                    user_agent="",
                    title_override=title or str(youku_meta.get("title") or ""),
                    title_locked=title_locked,
                    thumbnail_override=str(youku_meta.get("image") or ""),
                )
            # 试看片段 / 账号被限播：兜底页面嗅探同样拿不到正片，直接如实报错，
            # 否则会把 3 分钟试看当成整集存下来。
            if youku_note.startswith(YOUKU_PREVIEW_NOTE) or "限制播放" in youku_note:
                raise LinkDownloadError(youku_note, detail="", status_code=422)

        try:
            sniffed, cookies, user_agent, page_meta = await asyncio.wait_for(
                self._sniffer.capture(url), timeout=SNIFF_TIMEOUT
            )
        except LinkVerifyRequired as exc:
            message = str(exc)
            if youku_note:
                message += f"（优酷提示：{youku_note}）"
            raise LinkDownloadError(message, detail="", status_code=422) from exc
        except LinkSniffError as exc:
            raise LinkDownloadError(
                "这个页面暂时无法直接解析，兜底浏览器也启动失败。",
                detail=str(exc),
                status_code=422,
            ) from exc
        except asyncio.TimeoutError as exc:
            raise LinkDownloadError(
                "这个页面暂时无法直接解析，浏览器嗅探超时。",
                detail="页面加载时间过长，请稍后重试。",
                status_code=422,
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise LinkDownloadError(
                "这个页面暂时无法直接解析，浏览器嗅探也失败了。",
                detail="请稍后重试，或换一条链接再试。",
                status_code=422,
            ) from exc

        if not sniffed:
            raise LinkDownloadError(
                _empty_sniff_message(page_meta, youku_note),
                detail="",
                status_code=422,
            )

        sniffed = await self._resolve_sniffed_streams(sniffed, url)

        return self._store_parse(
            url=url,
            source="sniff",
            entry=None,
            options=[],
            sniffed=sniffed,
            elapsed=time.monotonic() - started,
            cookies=cookies,
            user_agent=user_agent,
            title_override=title or str(page_meta.get("title") or ""),
            title_locked=title_locked,
            thumbnail_override=str(page_meta.get("image") or ""),
        )

    async def sniffer_context(self):
        """给同进程其它模块用的浏览器上下文（复用同一登录态与 profile）。"""
        return await self._sniffer.ensure_context()

    @staticmethod
    def _extract_origin_local_storage(origin: str) -> Dict[str, str]:
        """从本地持久化 Chromium Profile 的 Local Storage LevelDB 中读取指定站点的会话凭证（如 yg_fp / token）。"""
        found: Dict[str, str] = {}
        origin_bytes = f"_{origin}".encode("utf-8", errors="ignore")
        for profile in _cookie_profile_dirs():
            leveldb_dir = profile / "Local Storage" / "leveldb"
            if not leveldb_dir.is_dir():
                continue
            for file_path in sorted(leveldb_dir.iterdir()):
                if file_path.suffix.lower() not in (".ldb", ".log"):
                    continue
                try:
                    raw = file_path.read_bytes()
                except OSError:
                    continue
                if origin_bytes not in raw:
                    continue
                text = raw.decode("latin-1", errors="ignore")
                for key in ("yg_fp", "token", "auth_token", "access_token", "authorization"):
                    patterns = [
                        rf"flutter\.{key}[\x00-\x20]+([A-Za-z0-9._\-]{{6,256}})",
                        rf"\b{key}[\x00-\x20\"':=]+([A-Za-z0-9._\-]{{8,256}})",
                    ]
                    for pat in patterns:
                        matches = re.findall(pat, text, flags=re.IGNORECASE)
                        if matches:
                            val = matches[-1].strip().strip('"\'')
                            if val:
                                found[key.lower()] = val
        return found

    async def _try_flutter_drama_api(
        self, url: str, http_headers: Optional[Dict[str, str]] = None
    ) -> Optional[
        Tuple[
            List[SniffedMedia],
            str,
            str,
            Optional[int],
            str,
            List[Dict[str, Any]],
            Dict[str, str],
        ]
    ]:
        """解析基于 `/p/<id>?ep=<idx>` 或 `/drama/video/<id>` 结构的短剧/影视站点（如 lgdj*.best）：
        自动透传本地浏览器登录态 Cookie 与 LocalStorage 会话标识，请求 `/get-detail` 与 `/get-play`
        秒级提取当前集与全集 AES-128 HLS 播放清单。
        """
        parts = urlsplit(url)
        match = re.match(r"^/(?:p|drama/video)/(\d+)/?$", parts.path or "")
        if not match or not parts.scheme or not parts.netloc:
            return None
        drama_id = match.group(1)
        qs = parse_qs(parts.query or "")
        try:
            ep_index = int((qs.get("ep") or ["0"])[0])
        except (TypeError, ValueError):
            ep_index = 0

        origin = f"{parts.scheme}://{parts.netloc}"
        cookies = await asyncio.to_thread(_login_cookie_dicts)
        local_tokens = await asyncio.to_thread(self._extract_origin_local_storage, origin)

        headers = _download_headers(url, cookies, _DEFAULT_UA)
        headers.update(
            {
                "User-Agent": _DEFAULT_UA,
                "Referer": url,
                "Origin": origin,
                "Accept": "application/json, text/plain, */*",
            }
        )
        bearer = (
            local_tokens.get("authorization")
            or local_tokens.get("token")
            or local_tokens.get("access_token")
            or local_tokens.get("auth_token")
        )
        if bearer and "Authorization" not in headers:
            headers["Authorization"] = (
                bearer if bearer.lower().startswith("bearer ") else f"Bearer {bearer}"
            )
        if http_headers:
            for k, v in http_headers.items():
                if k and v:
                    headers[str(k)] = str(v)

        yg_fp = str((qs.get("fp") or [local_tokens.get("yg_fp") or ""])[0]).strip()
        proxy = _media_proxy()
        client_kwargs: Dict[str, Any] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(8.0, read=12.0),
            "headers": headers,
        }
        if proxy:
            client_kwargs["proxy"] = proxy

        try:
            async with make_async_client(**client_kwargs) as client:
                detail_params: Dict[str, Any] = {"id": drama_id}
                if yg_fp:
                    detail_params["fp"] = yg_fp
                resp = await client.get(f"{origin}/get-detail", params=detail_params)
                if resp.status_code != 200:
                    return None
                payload = resp.json()
                if not isinstance(payload, dict):
                    return None
                ok_code = payload.get("errcode") == 0 or payload.get("code") in (0, 200, 20000)
                if not ok_code:
                    return None
                data = payload.get("data")
                if not isinstance(data, dict):
                    return None

                drama_name = str(
                    data.get("drama_name")
                    or data.get("video_title")
                    or data.get("name")
                    or f"短剧-{drama_id}"
                ).strip()
                cover_url = str(
                    data.get("cover_img")
                    or data.get("image")
                    or data.get("social_cover")
                    or ""
                ).strip()
                default_play_url = str(
                    data.get("video_url") or data.get("playUrl") or ""
                ).strip()
                raw_eps = (
                    data.get("episodes")
                    or data.get("episodeAll")
                    or data.get("list")
                    or []
                )
                ep_list = raw_eps if isinstance(raw_eps, list) else []

                def _clean_ep_title(raw_title: str, idx: int) -> str:
                    txt = (raw_title or "").strip()
                    if "\n" in txt:
                        txt = txt.splitlines()[-1].strip()
                    if drama_name and txt.startswith(drama_name):
                        rest = txt[len(drama_name) :].strip(" -_·:：")
                        if rest:
                            txt = rest
                    return txt or f"第{idx + 1}集"

                resolved_eps: List[Tuple[int, str, str]] = []
                if ep_list:
                    sem = asyncio.Semaphore(6)

                    async def _fetch_ep(
                        idx: int, ep_item: Dict[str, Any]
                    ) -> Optional[Tuple[int, str, str]]:
                        ep_id = ep_item.get("id")
                        ep_name = _clean_ep_title(
                            str(
                                ep_item.get("episode_title")
                                or ep_item.get("name")
                                or ep_item.get("title")
                                or ""
                            ),
                            idx,
                        )
                        direct_ep_url = str(
                            ep_item.get("video_url") or ep_item.get("playUrl") or ""
                        ).strip()
                        if direct_ep_url.startswith("http"):
                            return (idx, ep_name, direct_ep_url)
                        if idx == 0 and default_play_url.startswith("http"):
                            return (idx, ep_name, default_play_url)
                        if not ep_id:
                            return None
                        async with sem:
                            try:
                                play_params: Dict[str, Any] = {
                                    "id": drama_id,
                                    "ep": ep_id,
                                }
                                if yg_fp:
                                    play_params["fp"] = yg_fp
                                r = await client.get(
                                    f"{origin}/get-play",
                                    params=play_params,
                                )
                                if r.status_code == 200:
                                    j = r.json()
                                    if isinstance(j, dict):
                                        j_data = j.get("data")
                                        if isinstance(j_data, dict):
                                            play_u = str(
                                                j_data.get("video_url")
                                                or j_data.get("playUrl")
                                                or j_data.get("url")
                                                or ""
                                            ).strip()
                                        else:
                                            play_u = str(j_data or "").strip()
                                        if play_u.startswith("http"):
                                            return (idx, ep_name, play_u)
                            except Exception:
                                pass
                        return None

                    tasks = [
                        _fetch_ep(i, item)
                        for i, item in enumerate(ep_list[:100])
                        if isinstance(item, dict)
                    ]
                    results = await asyncio.gather(*tasks)
                    resolved_eps = [r for r in results if r is not None]

                if not resolved_eps and default_play_url.startswith("http"):
                    resolved_eps = [(0, "第1集", default_play_url)]

                if not resolved_eps:
                    return None

                # 将 URL 中指定的 ?ep=<idx> 排在第一位，方便默认一键下载当前集，其余分集紧随其后
                resolved_eps.sort(
                    key=lambda item: (0 if item[0] == ep_index else 1, item[0])
                )
                primary_idx, primary_ep_name, primary_m3u8 = resolved_eps[0]

                # 探测主选集 m3u8 清单的时长与是否含 AES-128 加密
                duration_sec: Optional[int] = None
                is_encrypted = False
                try:
                    m3u_resp = await client.get(primary_m3u8)
                    if m3u_resp.status_code == 200 and "#EXTM3U" in m3u_resp.text:
                        m3u_text = m3u_resp.text
                        is_encrypted = "#EXT-X-KEY" in m3u_text
                        extinfs = [
                            float(m.group(1))
                            for m in re.finditer(r"#EXTINF:([0-9.]+)", m3u_text)
                        ]
                        if extinfs:
                            duration_sec = int(round(sum(extinfs)))
                except Exception:
                    pass

                sniffed: List[SniffedMedia] = []
                for idx, ep_name, m3u_url in resolved_eps:
                    sniffed.append(
                        SniffedMedia(
                            id=f"s{idx + 1}",
                            url=m3u_url,
                            name=f"{drama_name}-{ep_name}.mp4",
                            kind="stream",
                            label=ep_name,
                            size=None,
                            format="M3U8",
                            merge=True,
                        )
                    )

                full_title = (
                    f"{drama_name}-{primary_ep_name}"
                    if len(resolved_eps) == 1
                    else drama_name
                )
                notice = (
                    f"已解析全剧共 {len(resolved_eps)} 集，当前默认选中 {primary_ep_name}"
                    if len(resolved_eps) > 1
                    else ""
                )
                return (
                    sniffed,
                    full_title,
                    cover_url,
                    duration_sec,
                    notice,
                    cookies,
                    headers,
                )
        except Exception as exc:  # noqa: BLE001
            utils.logger.info(f"[LinkDownload] 短剧直连协议探测跳过: {exc}")
            return None

    def _extract(self, url: str, http_headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "socket_timeout": 20,
            "retries": 2,
            "extractor_retries": 1,
            "noplaylist": True,
            "cachedir": False,
        }
        if http_headers:
            opts["http_headers"] = dict(http_headers)
        proxy = _media_proxy()
        if proxy:
            opts["proxy"] = proxy
        ffmpeg = ffmpeg_path()
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg
        with _cookie_file() as cookie_path:
            if cookie_path is not None:
                opts["cookiefile"] = str(cookie_path)
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        return info if isinstance(info, dict) else {}

    async def _try_gallery(self, url: str) -> Optional[Tuple[List[SniffedMedia], str]]:
        """gallery-dl 兜底：它只认图片/图集类站点，认不出就直接跳过。"""
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._extract_gallery, url), timeout=GALLERY_TIMEOUT
            )
        except asyncio.TimeoutError:
            utils.logger.info("[LinkDownload] gallery-dl 解析超时")
            return None
        files = result.get("files") or []
        items = self._build_gallery_items(files)
        if not items:
            utils.logger.info(
                f"[LinkDownload] gallery-dl 没有解析到图片或视频: {result.get('error') or '无匹配站点'}"
            )
            return None
        utils.logger.info(f"[LinkDownload] gallery-dl 解析到 {len(items)} 个文件")
        return items, str(result.get("title") or "")

    def _extract_gallery(self, url: str) -> Dict[str, Any]:
        """跑一次 gallery-dl，只收直链不落盘（阻塞操作，要丢进线程）。"""
        if not gallery_dl.extractor.find(url):
            return {"files": [], "title": "", "error": "站点不支持"}
        proxy = _media_proxy()
        if proxy:
            gallery_dl_config.set((), "proxy", proxy)
        job = GalleryJob(url, GALLERY_MAX_ITEMS)
        try:
            with _cookie_file() as cookie_path:
                if cookie_path is not None:
                    gallery_dl_config.set((), "cookies", str(cookie_path))
                try:
                    job.run()
                finally:
                    gallery_dl_config.unset((), "cookies")
        except gallery_dl.exception.StopExtraction:
            pass
        except Exception as exc:  # noqa: BLE001 - 站点失败不该炸掉整个解析
            return {"files": [], "title": "", "error": f"{type(exc).__name__}: {exc}"}
        return {"files": job.files, "title": job.title, "error": ""}

    def _build_gallery_items(self, files: List[Dict[str, Any]]) -> List[SniffedMedia]:
        kept: List[Tuple[str, Dict[str, Any]]] = []
        for entry in files:
            kwdict = entry.get("kwdict") or {}
            extension = str(kwdict.get("extension") or "").strip().lower().lstrip(".")
            suffix = f".{extension}" if extension else ""
            if suffix not in _MEDIA_SUFFIXES:
                continue
            kept.append((str(entry.get("url") or ""), kwdict))
        total = len(kept)
        items: List[SniffedMedia] = []
        for index, (media_url, kwdict) in enumerate(kept, start=1):
            extension = str(kwdict.get("extension") or "").strip().lower().lstrip(".")
            suffix = f".{extension}" if extension else ""
            stem = str(kwdict.get("filename") or "").strip() or f"{index:03d}"
            width = kwdict.get("width") or kwdict.get("image_width")
            height = kwdict.get("height") or kwdict.get("image_height")
            if suffix in _VIDEO_SUFFIXES:
                kind_label = "视频"
            elif suffix in _AUDIO_SUFFIXES:
                kind_label = "音频"
            else:
                kind_label = "图片"
            label = f"{kind_label} {index}/{total}"
            if isinstance(width, int) and isinstance(height, int) and width and height:
                label += f" · {width}×{height}"
            items.append(
                SniffedMedia(
                    id=f"g{index}",
                    url=media_url,
                    name=f"{stem}{suffix}",
                    kind="direct",
                    label=label,
                    size=_int_size(kwdict.get("file_size")),
                    format=_MEDIA_SUFFIXES.get(suffix, suffix.lstrip(".").upper()),
                    merge=False,
                )
            )
        return items

    def _build_options(self, info: Dict[str, Any]) -> List[LinkOption]:
        formats = [fmt for fmt in info.get("formats") or [] if isinstance(fmt, dict)]
        audio_formats = [
            fmt
            for fmt in formats
            if fmt.get("vcodec") in (None, "none")
            and fmt.get("acodec") not in (None, "none")
            and "storyboard" not in str(fmt.get("format_id") or "").lower()
        ]
        best_audio = max(
            audio_formats,
            key=lambda fmt: (
                fmt.get("abr") or 0,
                fmt.get("tbr") or 0,
                _format_size(fmt) or 0,
            ),
            default=None,
        )
        best_audio_size = _format_size(best_audio) if best_audio else None

        video_formats = [
            fmt
            for fmt in formats
            if fmt.get("vcodec") not in (None, "none")
            and isinstance(fmt.get("height"), int)
            and int(fmt["height"]) > 0
            and "storyboard" not in str(fmt.get("format_id") or "").lower()
            and fmt.get("ext") not in ("mhtml", "none")
        ]
        by_height: Dict[int, Dict[str, Any]] = {}
        for fmt in video_formats:
            height = int(fmt["height"])
            current = by_height.get(height)
            score = (
                fmt.get("tbr") or fmt.get("vbr") or 0,
                _format_size(fmt) or 0,
            )
            if current is None:
                by_height[height] = fmt
                continue
            current_score = (
                current.get("tbr") or current.get("vbr") or 0,
                _format_size(current) or 0,
            )
            if score > current_score:
                by_height[height] = fmt

        options: List[LinkOption] = []
        for height in sorted(by_height, reverse=True)[:5]:
            fmt = by_height[height]
            size = _format_size(fmt)
            if fmt.get("acodec") in (None, "none") and size and best_audio_size:
                size += best_audio_size
            ext = str(fmt.get("ext") or "mp4")
            options.append(
                LinkOption(
                    id=f"h{height}",
                    label=f"{height}p",
                    format=ext.upper(),
                    codec=_codec_label(fmt.get("vcodec")),
                    size=size,
                    height=height,
                    source="ytdlp",
                )
            )

        if best_audio is not None:
            ext = str(best_audio.get("ext") or "m4a")
            options.append(
                LinkOption(
                    id="audio",
                    label="仅音频",
                    format=ext.upper(),
                    codec=_codec_label(best_audio.get("acodec")),
                    size=_format_size(best_audio),
                    height=None,
                    source="ytdlp",
                )
            )

        if not options and formats:
            best = max(
                formats,
                key=lambda fmt: (
                    fmt.get("tbr") or 0,
                    _format_size(fmt) or 0,
                ),
            )
            ext = str(best.get("ext") or info.get("ext") or "mp4")
            options.append(
                LinkOption(
                    id="best",
                    label="最佳画质",
                    format=ext.upper(),
                    codec=_codec_label(best.get("vcodec")),
                    size=_format_size(best),
                    height=best.get("height") if isinstance(best.get("height"), int) else None,
                    source="ytdlp",
                )
            )
        elif not options and info.get("url"):
            ext = str(info.get("ext") or "mp4")
            options.append(
                LinkOption(
                    id="best",
                    label="最佳画质",
                    format=ext.upper(),
                    codec=_codec_label(info.get("vcodec")),
                    size=_int_size(info.get("filesize")) or _int_size(info.get("filesize_approx")),
                    height=info.get("height") if isinstance(info.get("height"), int) else None,
                    source="ytdlp",
                )
            )
        return options

    def _store_parse(
        self,
        *,
        url: str,
        source: str,
        entry: Optional[Dict[str, Any]],
        options: List[LinkOption],
        sniffed: List[SniffedMedia],
        elapsed: float,
        cookies: List[Dict[str, Any]],
        user_agent: str,
        notice: str = "",
        title_override: str = "",
        title_locked: bool = False,
        thumbnail_override: str = "",
        http_headers: Optional[Dict[str, str]] = None,
    ) -> LinkParseResponse:
        parse_id = uuid.uuid4().hex
        page_url = url
        if entry is not None:
            page_url = str(entry.get("webpage_url") or url)
        host = urlsplit(page_url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]

        duration = None
        if entry is not None:
            raw_duration = entry.get("duration")
            if isinstance(raw_duration, (int, float)) and raw_duration > 0:
                duration = int(raw_duration)
        title = ""
        thumbnail = ""
        if entry is not None:
            title = str(entry.get("title") or entry.get("id") or "").strip()
            thumbnail = str(entry.get("thumbnail") or "")
            if not thumbnail:
                thumbs = entry.get("thumbnails") or []
                if isinstance(thumbs, list) and thumbs:
                    last = thumbs[-1]
                    if isinstance(last, dict):
                        thumbnail = str(last.get("url") or "")
        if not title:
            stem = Path(urlsplit(page_url).path).stem
            title = unquote(stem) if stem else host
        if title_override.strip():
            title = title_override.strip()
        if thumbnail_override.strip():
            thumbnail = thumbnail_override.strip()

        self._parses[parse_id] = {
            "url": page_url,
            "title": title,
            "title_locked": bool(title_locked and title),
            "thumbnail": thumbnail,
            "source": source,
            "options": [option.model_dump() for option in options],
            "sniffed": [item.model_dump() for item in sniffed],
            "cookies": cookies,
            "user_agent": user_agent,
            "http_headers": dict(http_headers or {}),
            "created": time.time(),
        }
        while len(self._parses) > 50:
            self._parses.popitem(last=False)

        return LinkParseResponse(
            parse_id=parse_id,
            url=page_url,
            source=source,
            title=title,
            site=host,
            duration=duration,
            thumbnail=thumbnail,
            options=options,
            sniffed=sniffed,
            notice=notice,
            elapsed=round(elapsed, 1),
            save_dir=SAVE_DIR_LABEL,
        )

    # ------------------------------------------------------------------ 下载

    async def start(
        self, parse_id: str, option_id: str, entry: str = "web", work: str = ""
    ) -> LinkDownloadJob:
        cached = self._parses.get(parse_id)
        if cached is None or time.time() - float(cached.get("created") or 0) > PARSE_TTL:
            self._parses.pop(parse_id, None)
            raise LinkParseExpired()

        option = next(
            (item for item in cached["options"] if item.get("id") == option_id), None
        )
        sniffed = next(
            (item for item in cached["sniffed"] if item.get("id") == option_id), None
        )
        if option is None and sniffed is None:
            raise LinkDownloadError("下载选项不存在，请重新解析", status_code=400)

        raw_title = str(cached.get("title") or "video").strip()
        series_name = (
            re.sub(
                r"[\s\-_·]+第\s*[0-9一二三四五六七八九十百千万]+\s*[集期话回章节]$",
                "",
                raw_title,
            ).strip()
            or raw_title
        )
        is_multi_sniff = len(cached.get("sniffed") or []) > 1
        title = raw_title
        custom_base_stem = ""
        if option is not None:
            height = option.get("height")
            quality = str(option.get("label") or "")
            slug = _fmt_quality(quality, height if isinstance(height, int) else None)
            ext_hint = "m4a" if option.get("id") == "audio" else "mp4"
            request = {
                "mode": "ytdlp",
                "page_url": cached["url"],
                "height": height if isinstance(height, int) else None,
                "audio": option.get("id") == "audio",
                "quality": quality,
                "headers": dict(cached.get("http_headers") or {}),
            }
            source = "yt-dlp"
        else:
            media_url = str(sniffed.get("url") or "")
            file_name = str(sniffed.get("name") or "").strip()
            file_stem = Path(file_name).stem.strip() if file_name else ""
            if sniffed.get("kind") == "stream":
                head = str(sniffed.get("label") or "").split("·")[0].strip()
                ext_hint = "mp4"
                if cached.get("title_locked") or _hash_like_stem(file_stem):
                    # 调用方已按「作品 集号 集标题」命名，或者分片地址里只有
                    # CDN 哈希名（优酷 m3u8）：都用解析出的标题，别被哈希覆盖
                    title = raw_title
                    custom_base_stem = _safe_name(title, "video")
                    slug = ""
                elif file_stem and not _is_generic_stem(file_stem):
                    # 嗅探项已携带明确分集文件名（如「为母则淫-第2集.mp4」），直接存为对应分集名
                    title = file_stem
                    custom_base_stem = _safe_name(file_stem, "video")
                    slug = ""
                else:
                    ep_part = _safe_name(head or "stream", "stream")
                    title = (
                        f"{series_name}-{ep_part}"
                        if ep_part and ep_part not in series_name
                        else series_name
                    )
                    custom_base_stem = _safe_name(title, "video")
                    slug = ""
            elif cached.get("source") == "gallery":
                slug = _safe_slug(file_stem or "image")
                ext_hint = (
                    Path(file_name).suffix.lstrip(".").lower()
                    or str(sniffed.get("format") or "").lower()
                    or "jpg"
                )
            else:
                slash_name = Path(urlsplit(media_url).path).stem
                if slash_name and not _is_generic_stem(slash_name):
                    slug = _safe_slug(unquote(slash_name))
                else:
                    slug = _safe_slug(sniffed.get("label") or "video")
                ext_hint = _extension_from(media_url, "").lstrip(".")
            cookies = list(cached.get("cookies") or []) + await asyncio.to_thread(
                _login_cookie_dicts
            )
            user_agent = str(cached.get("user_agent") or "")
            fallback_ua = ""
            if cached.get("source") == "gallery":
                # 站点 CDN 常按 UA 挑客（danbooru 直接挡浏览器 UA），
                # 先用 gallery-dl 的身份，被挡再退回浏览器 UA 重试。
                user_agent = gallery_dl_util.USERAGENT_GALLERYDL
                fallback_ua = _DEFAULT_UA
            headers = _download_headers(media_url, cookies, user_agent)
            for hk, hv in (cached.get("http_headers") or {}).items():
                if hk and hv and hk.lower() not in ("cookie", "user-agent"):
                    headers[str(hk)] = str(hv)
            headers["Referer"] = cached["url"]
            request = {
                "mode": "direct" if sniffed.get("kind") == "direct" else "stream",
                "media_url": media_url,
                "page_url": cached["url"],
                "source": str(cached.get("source") or ""),
                "headers": headers,
                "fallback_user_agent": fallback_ua,
                "quality": str(sniffed.get("label") or ""),
                # 双轨站点：视频项带着配套音轨地址，下载完要合流，否则成片无声
                "audio_url": str(sniffed.get("audio_url") or ""),
            }
            source = "gallery-dl" if cached.get("source") == "gallery" else "浏览器嗅探"

        # 防止重复点击同一选项重复入队：若当前已在下载/排队/暂停中，直接返回已有任务
        for existing in self._jobs.values():
            if existing.get("status") not in ("queued", "downloading", "merging", "paused"):
                continue
            ex_req = existing.get("request") or {}
            if ex_req.get("page_url") != cached["url"]:
                continue
            if request.get("media_url") and ex_req.get("media_url") == request.get("media_url"):
                return self._public(existing)
            if not request.get("media_url") and ex_req.get("quality") == request.get("quality") and ex_req.get("audio") == request.get("audio"):
                return self._public(existing)

        effective_work = work or (series_name if (is_multi_sniff or custom_base_stem) else "")
        subdir, target_dir = _target_dir(cached["url"], effective_work)
        raw_base = custom_base_stem or _safe_name(f"{title}-{slug}" if slug else title)
        active_bases = {
            Path(str(j.get("_base") or "")).name
            for j in self._jobs.values()
            if j.get("status") in ("queued", "downloading", "merging", "paused")
        }
        if custom_base_stem and raw_base not in active_bases:
            base = raw_base
            target_base_str = str(target_dir / base)
            for old_id, old_job in list(self._jobs.items()):
                if old_job.get("status") in ("queued", "downloading", "merging", "paused"):
                    continue
                if str(old_job.get("_base") or "") == target_base_str or (
                    str(old_job.get("title") or "") == title
                    and str(old_job.get("url") or "") == cached["url"]
                ):
                    self._jobs.pop(old_id, None)
            with contextlib.suppress(OSError):
                for existing_file in _prefix_files(target_dir / base, "."):
                    if existing_file.is_file() and not _PART_FILE.search(existing_file.name):
                        existing_file.unlink(missing_ok=True)
        else:
            base = _unique_base(raw_base, target_dir, reserved=active_bases)
        filename = f"{base}.{ext_hint}"
        job_id = f"dl_{uuid.uuid4().hex[:10]}"
        job_entry = "video" if entry == "video" else "web"
        job: Dict[str, Any] = {
            "id": job_id,
            "title": title,
            "filename": filename,
            "path": "",
            "quality": request["quality"],
            "source": source,
            "entry": job_entry,
            "status": "downloading",
            "size": (option or sniffed or {}).get("size"),
            "downloaded": 0,
            "progress": 0,
            "error": None,
            "url": cached["url"],
            "media_url": str(request.get("media_url") or ""),
            "thumbnail": str(cached.get("thumbnail") or ""),
            "created_at": _now(),
            "finished_at": None,
            "request": request,
            "base": (subdir / base).as_posix(),
            "batch": bool(str(work or "").strip()),
            "work": str(work or "").strip(),
            "_base": str(target_dir / base),
        }
        if not self._file_platform_group(job) and (is_multi_sniff or custom_base_stem) and series_name:
            gid = self._work_group_id(series_name, entry=job_entry)
            if gid:
                job["group_id"] = gid
                job["auto_group"] = series_name
        self._jobs[job_id] = job
        self._sync_work_group_labels()
        self._persist()
        self._enqueue(job)
        return self._public(job)

    async def start_extension(
        self,
        items: List[Dict[str, Any]],
        *,
        page_url: str = "",
        title: str = "",
        user_agent: str = "",
        cookies: Optional[List[Dict[str, Any]]] = None,
        entry: str = "web",
    ) -> List[LinkDownloadJob]:
        """浏览器扩展投递：把页面里的媒体项当成一次嗅探结果直接入队。

        与网页解析的区别只在入口——媒体地址、Referer、UA 与 cookie 都由扩展
        从用户浏览器里带过来，服务端不再自己起浏览器，也不会去读本机 cookie 库。
        """
        sniffed: List[SniffedMedia] = []
        for index, raw in enumerate(items[:50]):
            if not isinstance(raw, dict):
                continue
            url = str(raw.get("url") or "").strip()
            if not url.lower().startswith(("http://", "https://")):
                continue
            name = str(raw.get("name") or "").strip()
            size = raw.get("size")
            kind = "stream" if str(raw.get("kind") or "") == "stream" else "direct"
            sniffed.append(
                SniffedMedia(
                    id=f"ext{index}",
                    url=url,
                    name=name,
                    kind=kind,
                    label=name or f"媒体 {index + 1}",
                    format=str(raw.get("mime") or ""),
                    size=int(size) if isinstance(size, (int, float)) and size > 0 else None,
                    audio_url=str(raw.get("audio_url") or "").strip(),
                )
            )
        if not sniffed:
            raise LinkDownloadError("没有可下载的媒体地址", status_code=400)

        referer = str(page_url or "").strip() or sniffed[0].url
        parsed = self._store_parse(
            url=referer,
            source="sniff",
            entry=None,
            options=[],
            sniffed=sniffed,
            elapsed=0.0,
            cookies=list(cookies or []),
            user_agent=user_agent,
            title_override=title,
        )
        jobs: List[LinkDownloadJob] = []
        for item in sniffed:
            jobs.append(await self.start(parsed.parse_id, item.id, entry=entry))
        return jobs

    def start_pan_file(
        self,
        *,
        page_url: str,
        provider: str,
        provider_name: str,
        pwd_id: str,
        stoken: str,
        passcode: str,
        share_token: str,
        fid: str,
        filename: str,
        size: int = 0,
        share_title: str = "",
        rel_parts: Optional[List[str]] = None,
    ) -> LinkDownloadJob:
        """网盘分享里的一个文件：直链等开跑时再签，避免排队期间签名过期。"""
        for existing in self._jobs.values():
            request = existing.get("request") or {}
            if request.get("mode") != "pan":
                continue
            if request.get("pwd_id") != pwd_id or request.get("fid") != fid:
                continue
            if existing.get("status") in ("queued", "downloading", "merging", "paused"):
                return self._public(existing)
        from .pan_settings import pan_settings

        cfg = pan_settings.get()
        parts: List[str] = []
        if cfg.get("include_date_dir", True):
            parts.append(datetime.now().strftime("%Y-%m-%d"))
        parts.extend([
            "网盘",
            _safe_name(provider_name, "网盘"),
            _safe_name(share_title, "分享"),
        ])
        for part in rel_parts or []:
            if str(part or "").strip():
                parts.append(_safe_name(part, "目录"))
        custom_dir = str(cfg.get("custom_dir") or "").strip()
        if custom_dir:
            base_root = Path(custom_dir)
            if not base_root.is_absolute():
                base_root = DOWNLOAD_DIR / base_root
        else:
            base_root = DOWNLOAD_DIR
        target_dir = base_root / Path(*parts)
        target_dir.mkdir(parents=True, exist_ok=True)
        suffix = Path(filename).suffix
        stem = Path(filename).stem or filename or "文件"
        base = _unique_base(_safe_name(stem, "文件"), target_dir)
        job_id = f"dl_{uuid.uuid4().hex[:10]}"
        job: Dict[str, Any] = {
            "id": job_id,
            "title": filename,
            "filename": base + suffix,
            "path": "",
            "quality": "",
            "source": provider_name,
            "entry": "pan",
            "status": "downloading",
            "size": int(size or 0),
            "downloaded": 0,
            "progress": 0,
            "error": None,
            "url": page_url,
            "thumbnail": "",
            "created_at": _now(),
            "finished_at": None,
            "request": {
                "mode": "pan",
                "page_url": page_url,
                "provider": provider,
                "pwd_id": pwd_id,
                "stoken": stoken,
                "passcode": passcode or "",
                "fid": fid,
                "share_token": share_token or "",
                # 直链有效期很短，落盘时以服务端返回的文件名为准
                "expected_ext": suffix,
            },
            "base": (Path(*parts) / base).as_posix(),
            "batch": False,
            "_base": str(target_dir / base),
            "manual": True,
        }
        self._jobs[job_id] = job
        self._persist()
        self._enqueue(job, manual=True)
        return self._public(job)

    async def start_tencent_player(
        self,
        page_url: str,
        title: str,
        entry: str = "video",
        duration: int = 0,
        work: str = "",
    ) -> LinkDownloadJob:
        """腾讯走播放器清单：h5 getvinfo 签发的分片被限速到几 KB/s，
        播放器从 vinfo_proxy 拿到的那份 svp 清单才是全速的。"""
        vid = Path(urlsplit(page_url).path).stem or "video"
        subdir, target_dir = _target_dir(page_url, work)
        base = _unique_base(_safe_name(f"{title}-{vid}"), target_dir)
        job_id = f"dl_{uuid.uuid4().hex[:10]}"
        job: Dict[str, Any] = {
            "id": job_id,
            "title": title,
            "filename": f"{base}.mp4",
            "path": "",
            "quality": "",
            "source": "腾讯播放器",
            "entry": "video" if entry == "video" else "web",
            "status": "downloading",
            "size": 0,
            "downloaded": 0,
            "progress": 0,
            "error": None,
            "url": page_url,
            "thumbnail": "",
            "created_at": _now(),
            "finished_at": None,
            "request": {
                "mode": "qqplayer",
                "page_url": page_url,
                "duration": int(duration or 0),
            },
            "base": (subdir / base).as_posix(),
            "batch": bool(str(work or "").strip()),
            "work": str(work or "").strip(),
            "_base": str(target_dir / base),
        }
        self._file_platform_group(job)
        self._jobs[job_id] = job
        self._persist()
        self._enqueue(job)
        return self._public(job)

    async def start_iqiyi_player(
        self,
        page_url: str,
        tvid: str,
        vid: str,
        title: str,
        entry: str = "video",
        duration: int = 0,
        work: str = "",
    ) -> LinkDownloadJob:
        """爱奇艺走遗留 tmts 清单：播放页是纯 JS 渲染的，yt-dlp 提取器读不到
        tvid，嗅探到的清单又只含未签名的源站分片（CDN 一律 405），下下来是空文件。"""
        stream = await iqiyi_stream.resolve(tvid, vid, expected_duration=duration)
        subdir, target_dir = _target_dir(page_url, work)
        base = _unique_base(_safe_name(f"{title}-{stream['slug']}"), target_dir)
        job_id = f"dl_{uuid.uuid4().hex[:10]}"
        job: Dict[str, Any] = {
            "id": job_id,
            "title": title,
            "filename": f"{base}.mp4",
            "path": "",
            "quality": stream["label"],
            "source": "爱奇艺播放器",
            "entry": "video" if entry == "video" else "web",
            "status": "downloading",
            "size": 0,
            "downloaded": 0,
            "progress": 0,
            "error": None,
            "url": page_url,
            "thumbnail": "",
            "created_at": _now(),
            "finished_at": None,
            "request": {
                "mode": "iqiyi",
                "page_url": page_url,
                "media_url": stream["m3u"],
                "tvid": tvid,
                "vid": vid,
                "headers": {
                    "User-Agent": _DEFAULT_UA,
                    "Referer": "https://www.iqiyi.com/",
                },
                "quality": stream["label"],
            },
            "base": (subdir / base).as_posix(),
            "batch": bool(str(work or "").strip()),
            "work": str(work or "").strip(),
            "_base": str(target_dir / base),
        }
        self._file_platform_group(job)
        self._jobs[job_id] = job
        self._persist()
        self._enqueue(job)
        return self._public(job)

    async def start_migu_player(
        self,
        page_url: str,
        title: str,
        entry: str = "video",
        duration: int = 0,
        work: str = "",
    ) -> LinkDownloadJob:
        """咪咕走播放器清单：播放地址藏在加密的 playurl 响应里，
        只能让播放页自己播一次，把它请求到的那份 m3u8 接过来。"""
        media_url = await self._sniff_migu_stream(page_url)
        subdir, target_dir = _target_dir(page_url, work)
        base = _unique_base(_safe_name(f"{title}-{_migu_stream_slug(media_url)}"), target_dir)
        job_id = f"dl_{uuid.uuid4().hex[:10]}"
        job: Dict[str, Any] = {
            "id": job_id,
            "title": title,
            "filename": f"{base}.mp4",
            "path": "",
            "quality": "",
            "source": "咪咕播放器",
            "entry": "video" if entry == "video" else "web",
            "status": "downloading",
            "size": 0,
            "downloaded": 0,
            "progress": 0,
            "error": None,
            "url": page_url,
            "thumbnail": "",
            "created_at": _now(),
            "finished_at": None,
            "request": {
                "mode": "stream",
                "page_url": page_url,
                "media_url": media_url,
                "source": "migu",
                "headers": {
                    "User-Agent": _DEFAULT_UA,
                    "Referer": "https://www.miguvideo.com/",
                },
                "quality": "",
                "label_quality": True,
                "duration": int(duration or 0),
            },
            "base": (subdir / base).as_posix(),
            "batch": bool(str(work or "").strip()),
            "work": str(work or "").strip(),
            "_base": str(target_dir / base),
        }
        self._file_platform_group(job)
        self._jobs[job_id] = job
        self._persist()
        self._enqueue(job)
        return self._public(job)

    async def _sniff_migu_stream(self, page_url: str) -> str:
        """打开咪咕播放页，接住播放器自己请求的那条 m3u8。"""
        context = await self._sniffer.ensure_context()
        page = await context.new_page()
        hits: List[str] = []

        def on_response(response) -> None:
            try:
                if ".m3u8" in response.url and response.url not in hits:
                    hits.append(response.url)
            except Exception:  # noqa: BLE001 - 事件回调不能抛
                pass

        page.on("response", on_response)
        try:
            await page.goto(page_url, wait_until="domcontentloaded", timeout=45000)
            for tick in range(40):
                if hits:
                    break
                await page.wait_for_timeout(1000)
                if tick == 6:
                    # 自动播被拦时点一下播放区，把播放器叫起来
                    with contextlib.suppress(Exception):
                        await page.locator("video").first.click(timeout=1500)
        finally:
            with contextlib.suppress(Exception):
                await page.close()
        if not hits:
            raise LinkDownloadError(
                "咪咕播放页没有发出播放清单，可能触发了站点校验。",
                detail="在链接下载页先打开一次咪咕视频，确认能正常播放后重试。",
                status_code=422,
            )
        return await _resolve_migu_playlist(hits[0])

    async def _resolve_sniffed_streams(
        self, sniffed: List[SniffedMedia], page_url: str
    ) -> List[SniffedMedia]:
        """嗅探到的分片流地址有时只是一条跳转地址（响应体里没有 ``#EXTM3U``），
        直接交给 yt-dlp 会报「no m3u header」；这里先顺着跳到真正的清单。"""
        parts = urlsplit(page_url)
        referer = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
        resolved: List[SniffedMedia] = []
        for item in sniffed:
            if item.kind != "stream" or ".m3u8" not in item.url.lower():
                resolved.append(item)
                continue
            try:
                url = await _resolve_playlist_pointer(item.url, referer)
            except Exception:  # noqa: BLE001 - 探测失败就按原地址下载
                resolved.append(item)
                continue
            if url != item.url:
                utils.logger.info(
                    "[LinkDownload] 分片流地址是跳转地址，已换成真正的播放清单"
                )
                resolved.append(item.model_copy(update={"url": url}))
            else:
                resolved.append(item)
        return resolved

    async def start_sohu_player(
        self,
        page_url: str,
        title: str,
        entry: str = "video",
        duration: int = 0,
        height: Optional[int] = None,
        work: str = "",
    ) -> LinkDownloadJob:
        """搜狐一集被切成几段 mp4，yt-dlp 把它们当成 playlist 的多个条目；
        逐段下完再用 ffmpeg 拼成一整集。"""
        subdir, target_dir = _target_dir(page_url, work)
        base = _unique_base(_safe_name(f"{title}-{_sohu_page_id(page_url)}"), target_dir)
        job_id = f"dl_{uuid.uuid4().hex[:10]}"
        quality = _quality_label(height) if height else ""
        job: Dict[str, Any] = {
            "id": job_id,
            "title": title,
            "filename": f"{base}.mp4",
            "path": "",
            "quality": quality,
            "source": "搜狐播放器",
            "entry": "video" if entry == "video" else "web",
            "status": "downloading",
            "size": 0,
            "downloaded": 0,
            "progress": 0,
            "error": None,
            "url": page_url,
            "thumbnail": "",
            "created_at": _now(),
            "finished_at": None,
            "request": {
                "mode": "sohu",
                "page_url": page_url,
                "height": height if isinstance(height, int) and height > 0 else None,
                "headers": {"Referer": "https://tv.sohu.com/"},
                "quality": quality,
                "duration": int(duration or 0),
            },
            "base": (subdir / base).as_posix(),
            "batch": bool(str(work or "").strip()),
            "work": str(work or "").strip(),
            "_base": str(target_dir / base),
        }
        self._file_platform_group(job)
        self._jobs[job_id] = job
        self._persist()
        self._enqueue(job)
        return self._public(job)

    async def start_hongguo_player(
        self,
        vid: str,
        title: str,
        duration: int = 0,
        height: Optional[int] = None,
        work: str = "",
    ) -> LinkDownloadJob:
        """红果一集：匿名协议换播放模型拿整集加密 mp4，下完本地解出成片。
        红果没有 web 播放页，url 用图床域伪链接承载 vid，让平台分组、
        成品目录和同站限流都按「红果短剧」走。"""
        page_url = f"https://www.fqnovelpic.com/hongguo/{vid}"
        subdir, target_dir = _target_dir(page_url, work)
        base = _unique_base(_safe_name(title), target_dir)
        job_id = f"dl_{uuid.uuid4().hex[:10]}"
        quality = _quality_label(height) if height else ""
        job: Dict[str, Any] = {
            "id": job_id,
            "title": title,
            "filename": f"{base}.mp4",
            "path": "",
            "quality": quality,
            "source": "红果短剧",
            "entry": "video",
            "status": "downloading",
            "size": 0,
            "downloaded": 0,
            "progress": 0,
            "error": None,
            "url": page_url,
            "thumbnail": "",
            "created_at": _now(),
            "finished_at": None,
            "request": {
                "mode": "hongguo",
                "vid": str(vid),
                "height": height if isinstance(height, int) and height > 0 else None,
                "duration": int(duration or 0),
            },
            "base": (subdir / base).as_posix(),
            "batch": bool(str(work or "").strip()),
            "work": str(work or "").strip(),
            "_base": str(target_dir / base),
        }
        self._file_platform_group(job)
        self._jobs[job_id] = job
        self._persist()
        self._enqueue(job)
        return self._public(job)

    def _spawn(self, job_id: str) -> None:
        task = asyncio.create_task(self._run(job_id))
        self._tasks[job_id] = task

        def _cleanup(_task: asyncio.Task, jid: str = job_id) -> None:
            self._tasks.pop(jid, None)
            # 槽位要等任务真的结束后才释放，顺手把排队中的下一个补上
            self._dispatch()

        task.add_done_callback(_cleanup)

    # ------------------------------------------------------------------ 队列调度

    def _active_ids(self) -> List[str]:
        return [jid for jid, task in self._tasks.items() if not task.done()]

    def _site_active_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for job_id in self._active_ids():
            job = self._jobs.get(job_id)
            site = _job_site(job) if job else ""
            if site:
                counts[site] = counts.get(site, 0) + 1
        return counts

    def _can_start(self, job: Dict[str, Any]) -> bool:
        if download_settings.paused:
            return False
        settings = download_settings.get()
        if len(self._active_ids()) >= int(settings.get("concurrency") or 1):
            return False
        same_site = int(settings.get("same_site") or 0)
        site = _job_site(job)
        if same_site > 0 and site and self._site_active_counts().get(site, 0) >= same_site:
            return False
        return True

    def _start_job(self, job: Dict[str, Any]) -> None:
        job_id = str(job.get("id") or "")
        job["status"] = "downloading"
        job["queued_at"] = None
        job["error"] = None
        self._queue.pop(job_id, None)
        self._persist()
        self._spawn(job_id)

    def _enqueue(
        self,
        job: Dict[str, Any],
        manual: bool = False,
        front: bool = False,
        bypass_capacity: bool = False,
    ) -> None:
        job_id = str(job.get("id") or "")
        if not job_id:
            return
        manual = bool(
            manual or job.get("manual") or _job_entry(job) in ("web", "pan")
        )
        job["manual"] = manual
        if self._can_start(job):
            self._start_job(job)
            return
        if not manual and not bypass_capacity:
            capacity = int(download_settings.get().get("queue_capacity") or 0)
            pending = sum(
                1
                for queued_id in self._queue
                if not self._jobs.get(queued_id, {}).get("manual")
            )
            if capacity <= 0:
                self._reject(job, QUEUE_CLOSED)
                return
            if pending >= capacity:
                self._reject(job, f"队列已满（{pending}/{capacity}）")
                return
        job["status"] = "queued"
        job["queued_at"] = _now()
        job["finished_at"] = None
        job["error"] = None
        self._queue.pop(job_id, None)
        self._queue[job_id] = {"queued_at": job["queued_at"]}
        if manual or front:
            self._queue.move_to_end(job_id, last=False)
        self._persist()
        self._ensure_watchdog()
        self._dispatch()

    def _reject(self, job: Dict[str, Any], reason: str) -> None:
        job_id = str(job.get("id") or "")
        self._queue.pop(job_id, None)
        job["status"] = "rejected"
        job["error"] = reason
        job["error_code"] = _reject_code(reason)
        job["phase"] = None
        job["speed_bps"] = 0
        job["eta_seconds"] = None
        job["queued_at"] = None
        job["finished_at"] = _now()
        utils.logger.info(f"[LinkDownload] 任务被拒绝 {job_id}: {reason}")
        self._persist()
        _notify_job(job, "rejected", reason)

    def _dispatch(self) -> None:
        if download_settings.paused:
            return
        settings = download_settings.get()
        limit = max(1, int(settings.get("concurrency") or 1))
        same_site = int(settings.get("same_site") or 0)
        active = len(self._active_ids())
        sites = self._site_active_counts()
        while self._queue and active < limit:
            picked: Optional[str] = None
            for job_id in list(self._queue.keys()):
                job = self._jobs.get(job_id)
                if job is None or job.get("status") != "queued":
                    self._queue.pop(job_id, None)
                    continue
                site = _job_site(job)
                if same_site > 0 and site and sites.get(site, 0) >= same_site:
                    continue
                picked = job_id
                break
            if picked is None:
                break
            self._queue.pop(picked, None)
            job = self._jobs[picked]
            job["status"] = "downloading"
            job["queued_at"] = None
            job["error"] = None
            self._persist()
            self._spawn(picked)
            active += 1
            site = _job_site(job)
            if site:
                sites[site] = sites.get(site, 0) + 1

    def _ensure_watchdog(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._watchdog is not None and not self._watchdog.done():
            return
        self._watchdog = loop.create_task(self._watch_queue())

    async def _watch_queue(self) -> None:
        try:
            while self._queue:
                await asyncio.sleep(5)
                self._expire_queued()
                self._dispatch()
        except asyncio.CancelledError:
            pass
        finally:
            self._watchdog = None

    def _expire_queued(self) -> None:
        timeout = int(download_settings.get().get("queue_timeout_minutes") or 0)
        if timeout <= 0:
            return
        cutoff = datetime.now() - timedelta(minutes=timeout)
        changed = False
        for job_id in list(self._queue.keys()):
            job = self._jobs.get(job_id)
            if job is None or job.get("status") != "queued":
                self._queue.pop(job_id, None)
                continue
            try:
                queued_at = datetime.fromisoformat(str(job.get("queued_at") or ""))
            except ValueError:
                continue
            if queued_at > cutoff:
                continue
            self._queue.pop(job_id, None)
            job["status"] = "canceled"
            job["error"] = QUEUE_TIMEOUT
            job["queued_at"] = None
            job["finished_at"] = _now()
            changed = True
            utils.logger.info(f"[LinkDownload] 排队超时已取消: {job_id}")
        if changed:
            self._persist()

    def _trim_queue(self, settings: Dict[str, Any]) -> None:
        capacity = int(settings.get("queue_capacity") or 0)
        pending = [
            job_id
            for job_id in self._queue
            if not self._jobs.get(job_id, {}).get("manual")
        ]
        if capacity <= 0:
            overflow = pending
            reason = QUEUE_CLOSED
        else:
            overflow = pending[capacity:]
            reason = f"排队上限已调小（{capacity}），任务被拒绝"
        for job_id in overflow:
            job = self._jobs.get(job_id)
            if job is not None:
                self._reject(job, reason)
        if overflow:
            self._persist()

    def apply_settings(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        settings = download_settings.update(payload)
        self._trim_queue(settings)
        self._dispatch()
        return settings

    def set_paused(self, paused: bool) -> bool:
        value = download_settings.set_paused(paused)
        if not value:
            self._dispatch()
        return value

    def move_to_front(self, job_id: str) -> LinkDownloadJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") != "queued" or job_id not in self._queue:
            raise LinkDownloadError("该任务不在排队中", status_code=409)
        self._queue.move_to_end(job_id, last=False)
        self._persist()
        return self._public(job)

    def clear_queue(self) -> int:
        changed = 0
        now = _now()
        for job_id in list(self._queue.keys()):
            job = self._jobs.get(job_id)
            self._queue.pop(job_id, None)
            if job is None or job.get("status") != "queued":
                continue
            job["status"] = "canceled"
            job["error"] = QUEUE_CLEARED
            job["queued_at"] = None
            job["finished_at"] = now
            changed += 1
        if changed:
            self._persist()
        return changed

    def requeue(self, job_id: str) -> LinkDownloadJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") not in ("rejected", "canceled"):
            raise LinkDownloadError("只有被拒绝或已取消的任务可以重新排队", status_code=409)
        capacity = int(download_settings.get().get("queue_capacity") or 0)
        manual = bool(job.get("manual"))
        pending = sum(
            1 for queued_id in self._queue if not self._jobs.get(queued_id, {}).get("manual")
        )
        if capacity <= 0:
            raise LinkDownloadError("排队已关闭，请先在整理设置中开启排队", status_code=409)
        if not manual and pending >= capacity:
            raise LinkDownloadError("排队仍然已满，无法重新排队", status_code=409)
        job.update(
            {
                "status": "queued",
                "error": None,
                "finished_at": None,
                "queued_at": _now(),
                "attempts": 0,
            }
        )
        self._queue.pop(job_id, None)
        self._queue[job_id] = {"queued_at": job["queued_at"]}
        self._queue.move_to_end(job_id, last=False)
        self._persist()
        self._ensure_watchdog()
        self._dispatch()
        return self._public(job)

    def queue_snapshot(self) -> Dict[str, Any]:
        self._expire_queued()
        settings = download_settings.get()
        jobs = list(self._jobs.values())
        running = [
            job for job in jobs if job.get("status") in ("downloading", "merging")
        ]
        running.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        queued = [
            self._jobs[job_id]
            for job_id in self._queue
            if self._jobs.get(job_id, {}).get("status") == "queued"
        ]
        rejected = [job for job in jobs if job.get("status") == "rejected"]
        rejected.sort(
            key=lambda item: str(item.get("finished_at") or ""), reverse=True
        )
        today = datetime.now().date().isoformat()
        rejected_today = sum(
            1
            for job in rejected
            if str(job.get("finished_at") or "").startswith(today)
        )
        return {
            "settings": settings,
            "paused": download_settings.paused,
            "running": [self._public(job) for job in running],
            "queued": [self._public(job) for job in queued],
            "rejected": [self._public(job) for job in rejected[:50]],
            "stats": {
                "running": len(running),
                "queued": len(queued),
                "concurrency": int(settings.get("concurrency") or 1),
                "capacity": int(settings.get("queue_capacity") or 0),
                "same_site": int(settings.get("same_site") or 0),
                "rejected_today": rejected_today,
            },
        }

    async def _run(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        request = job.get("request") or {}
        try:
            self._ensure_base(job)
            if not job.get("_base"):
                raise RuntimeError("下载记录缺少输出路径")
            job["phase"] = "parsing"
            job["speed_bps"] = 0
            job["eta_seconds"] = None
            job["error_code"] = None
            if request.get("mode") == "pan":
                # 网盘直链有效期很短，开跑前现签一次；排队期间过期的也不会白跑
                if not await self._refresh_request(job):
                    raise RuntimeError(
                        str(request.get("_sign_error") or "网盘直链签发失败，请重新解析分享")
                    )
                await self._download_direct(job, request)
            elif request.get("mode") == "direct":
                await self._download_direct(job, request)
            elif request.get("mode") == "qqplayer":
                await self._download_qqplayer(job, request)
            elif request.get("mode") == "iqiyi":
                await self._download_iqiyi(job, request)
            elif request.get("mode") == "sohu":
                await self._download_sohu(job, request)
            elif request.get("mode") == "hongguo":
                await self._download_hongguo(job, request)
            else:
                await self._download_ytdlp(job, request)
            if job.get("_cancel"):
                raise DownloadCanceled()
            job["phase"] = "verifying"
            job["speed_bps"] = 0
            job["eta_seconds"] = None
            produced = self._locate_output(job)
            if produced is not None and is_mpeg_ts_file(produced):
                job["status"] = "merging"
                job["phase"] = "merging"
                self._persist_throttled(job)
                remux_target = (
                    produced.with_suffix(".mp4")
                    if produced.suffix.lower() == ".ts"
                    else produced
                )
                ok = await asyncio.to_thread(remux_ts_to_mp4, produced, remux_target)
                if ok and remux_target != produced:
                    with contextlib.suppress(OSError):
                        produced.unlink()
                    produced = remux_target
                    job["_output"] = str(produced)
            if produced is not None and produced.suffix.lower() == ".mp4":
                with contextlib.suppress(Exception):
                    from media_platform.youtube.client import YoutubeClient

                    await asyncio.to_thread(YoutubeClient._ensure_h264_mp4, produced)
            if (
                produced is not None
                and not job.get("quality")
                and produced.suffix.lower() in _MEDIA_SUFFIXES
            ):
                # 播放器这条链路拿不到高度，量一下成片，任务列表才有清晰度
                height = await asyncio.to_thread(_media_height, produced)
                if height:
                    job["quality"] = _quality_label(height)
            job["status"] = "completed"
            job["phase"] = "done"
            job["speed_bps"] = 0
            job["eta_seconds"] = None
            job["track_index"] = None
            job["track_total"] = None
            job["track_label"] = ""
            job["progress"] = 100
            job["finished_at"] = _now()
            job["error"] = None
            job["error_code"] = None
            _note_site_result(_job_site(job), True)
            if produced is not None:
                job["filename"] = produced.name
                job["path"] = _relative_path(produced)
                size = produced.stat().st_size
                job["size"] = size
                job["downloaded"] = size
                # 落盘即入素材规格索引：后台 ffprobe，不阻塞下载收尾
                try:
                    from . import media_specs

                    media_specs.schedule(produced)
                except Exception:  # noqa: BLE001 - 索引失败不影响下载结果
                    pass
                # 网盘下载的电子书自动归档进书架，支持直接在线阅读
                if (
                    job.get("entry") == "pan"
                    and produced.suffix.lower() in {".epub", ".pdf", ".txt", ".md", ".markdown"}
                ):
                    try:
                        from . import ebook_store

                        await asyncio.to_thread(
                            ebook_store.ingest_file,
                            produced,
                            original_filename=produced.name,
                            source_type="pan",
                            source_url=str(job.get("url") or ""),
                            copy_mode=True,
                        )
                    except Exception:  # noqa: BLE001 - 书架入库失败不影响网盘下载结果
                        pass
                # 网盘下载的压缩包在开启 auto_extract_archive 时自动解压
                if job.get("entry") == "pan":
                    try:
                        from .pan_postprocess import extract_archive, is_supported_archive
                        from .pan_settings import pan_settings

                        pcfg = pan_settings.get()
                        if pcfg.get("auto_extract_archive") and is_supported_archive(produced):
                            await asyncio.to_thread(
                                extract_archive,
                                produced,
                                clean_source=bool(pcfg.get("auto_clean_archive")),
                            )
                    except Exception:  # noqa: BLE001 - 解压失败不影响下载完成状态
                        pass
            else:
                raise RuntimeError("下载进程结束但没有生成文件")
            _notify_job(job, "completed")
            self.schedule_cover_warmup(job_id)
            self._sync_work_group_labels()
            utils.logger.info(f"[LinkDownload] 下载完成: {job.get('path')}")
        except DownloadPaused:
            # 暂停要留着半成品，继续时才能接着下
            job["status"] = "paused"
            job["phase"] = None
            job["speed_bps"] = 0
            job["eta_seconds"] = None
            job["error"] = None
            job["error_code"] = None
            job["finished_at"] = None
            utils.logger.info(f"[LinkDownload] 下载已暂停: {job_id}")
        except DownloadCanceled:
            job["status"] = "canceled"
            job["phase"] = None
            job["speed_bps"] = 0
            job["eta_seconds"] = None
            job["error"] = None
            job["error_code"] = None
            job["finished_at"] = _now()
            self._remove_partials(job)
            utils.logger.info(f"[LinkDownload] 下载已取消: {job_id}")
        except asyncio.CancelledError:
            job["status"] = "canceled"
            job["phase"] = None
            job["speed_bps"] = 0
            job["eta_seconds"] = None
            job["error"] = None
            job["error_code"] = None
            job["finished_at"] = _now()
            self._remove_partials(job)
        except Exception as exc:  # noqa: BLE001 - 失败信息要展示在列表里
            if job.get("_cancel"):
                job["status"] = "canceled"
                job["phase"] = None
                job["speed_bps"] = 0
                job["eta_seconds"] = None
                job["error"] = None
                job["error_code"] = None
                job["finished_at"] = _now()
                self._remove_partials(job)
                utils.logger.info(f"[LinkDownload] 下载已取消: {job_id}")
            else:
                error_text = _clean_error(exc)
                failure_code = _error_code(error_text)
                if failure_code in ("rate_limited", "network"):
                    _note_site_result(_job_site(job), False)
                attempts = int(job.get("attempts") or 0)
                retry_limit = int(download_settings.get().get("retry") or 0)
                if attempts < retry_limit:
                    # 自动重试排到队首，不额外占槽位；半成品留着接着下
                    job["attempts"] = attempts + 1
                    job["status"] = "queued"
                    job["phase"] = None
                    job["speed_bps"] = 0
                    job["eta_seconds"] = None
                    job["error"] = None
                    job["error_code"] = None
                    job["finished_at"] = None
                    job["retry_reason"] = error_text
                    job["queued_at"] = _now()
                    self._queue.pop(job_id, None)
                    self._queue[job_id] = {"queued_at": job["queued_at"]}
                    self._queue.move_to_end(job_id, last=False)
                    self._ensure_watchdog()
                    utils.logger.warning(
                        f"[LinkDownload] 下载失败，自动重试 "
                        f"({attempts + 1}/{retry_limit}) {job_id}: {error_text}"
                    )
                else:
                    job["status"] = "failed"
                    job["phase"] = "failed"
                    job["speed_bps"] = 0
                    job["eta_seconds"] = None
                    job["error"] = error_text
                    job["error_code"] = failure_code
                    job["finished_at"] = _now()
                    self._remove_partials(job)
                    _notify_job(job, "failed", error_text)
                    utils.logger.error(
                        f"[LinkDownload] 下载失败 {job_id}: {job['error']}"
                    )
        finally:
            job.pop("_cancel", None)
            job.pop("_pause", None)
            job["_last_persist"] = 0
            if job.get("status") in ("canceled", "failed"):
                # yt-dlp 中止时文件句柄留在异常回溯环里，回收后才能删掉 .part
                gc.collect()
                self._remove_partials(job)
            self._persist()

    def record_failed_dispatch_job(
        self,
        job_id: str,
        url: str,
        title: str,
        error: str,
        entry: str = "web",
    ) -> LinkDownloadJob:
        """记录手机端投递在解析阶段即失败的任务记录（仅保留在任务列表中，size=0、无关联素材，绝不进入素材库）。"""
        now = _now()
        clean_id = str(job_id or f"job_{uuid.uuid4().hex[:10]}")
        job_entry = "video" if entry == "video" else "web"
        job: Dict[str, Any] = {
            "id": clean_id,
            "title": str(title or url or clean_id),
            "filename": "",
            "path": "",
            "quality": "高清",
            "source": "手机投递",
            "entry": job_entry,
            "status": "failed",
            "size": 0,
            "downloaded": 0,
            "progress": 0.0,
            "speed": "解析失败",
            "error": str(error or "解析或下载失败"),
            "url": str(url or ""),
            "thumbnail": "",
            "created_at": now,
            "finished_at": now,
            "vault_deleted": True,
        }
        self._file_platform_group(job)
        self._jobs[clean_id] = job
        self._persist()
        return self._public(job)

    async def _download_direct(self, job: Dict[str, Any], request: Dict[str, Any]) -> None:
        runner = asyncio.create_task(self._stream_direct(job, request))
        try:
            while not runner.done():
                await asyncio.sleep(0.3)
                if job.get("_cancel"):
                    runner.cancel()
                    with contextlib.suppress(BaseException):
                        await runner
                    raise DownloadCanceled()
                if job.get("_pause"):
                    runner.cancel()
                    with contextlib.suppress(BaseException):
                        await runner
                    raise DownloadPaused()
                self._persist_throttled(job)
            await runner
        finally:
            if not runner.done():
                runner.cancel()
                with contextlib.suppress(BaseException):
                    await runner

    async def _merge_track_audio(
        self, job: Dict[str, Any], request: Dict[str, Any], video_path: Path
    ) -> Path:
        """把分开下发的音轨合回视频。

        抖音这类站点的播放器走双轨推送，直接文件（media-video）只有画面，
        不补音轨的成品在播放器里就是整段静音。音轨失败不判整单失败：
        保留无声成片并记日志，用户至少还能拿到画面。
        """
        audio_url = str(request.get("audio_url") or "")
        if not audio_url:
            return video_path
        has_audio = await asyncio.to_thread(_has_audio_stream, video_path)
        if has_audio is not False:
            # True：这本身就是带音的整片；None：探不出来，不擅自替换
            return video_path
        if not ffmpeg_path() or not ffprobe_path():
            utils.logger.warning(
                "[LinkDownload] 缺少 ffmpeg/ffprobe，无法补齐音轨，成片会是无声的"
            )
            return video_path
        job["status"] = "merging"
        job["phase"] = "merging"
        job["speed_bps"] = 0
        job["eta_seconds"] = None
        job["track_label"] = "音轨"
        job["track_index"] = 1
        job["track_total"] = 1
        self._persist_throttled(job)
        audio_part = Path(f"{video_path}.audio.part")
        audio_path = Path(f"{video_path}.audio.m4a")
        headers = dict(request.get("headers") or {})
        headers.setdefault("Accept-Encoding", "identity")
        client_kwargs: Dict[str, Any] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(20.0, read=45.0),
        }
        proxy = _media_proxy()
        if proxy:
            client_kwargs["proxy"] = proxy
        try:
            async with make_async_client(**client_kwargs) as client:
                async with client.stream("GET", audio_url, headers=headers) as response:
                    if response.status_code >= 400:
                        raise RuntimeError(f"音轨地址返回 HTTP {response.status_code}")
                    with open(audio_part, "wb") as handle:
                        async for chunk in response.aiter_bytes(64 * 1024):
                            if job.get("_cancel"):
                                raise DownloadCanceled()
                            if chunk:
                                handle.write(chunk)
            if job.get("_cancel"):
                raise DownloadCanceled()
            if not audio_part.is_file() or audio_part.stat().st_size <= 0:
                raise RuntimeError("音轨没有下载到内容")
            audio_part.replace(audio_path)
            muxed = Path(f"{video_path}.muxed.mp4")
            ok = await asyncio.to_thread(_mux_video_audio, video_path, audio_path, muxed)
            if not ok:
                with contextlib.suppress(OSError):
                    muxed.unlink()
                raise RuntimeError("音轨合流失败")
            with contextlib.suppress(OSError):
                video_path.unlink()
            muxed.replace(video_path)
            utils.logger.info(f"[LinkDownload] 已补齐音轨: {video_path.name}")
        except (DownloadCanceled, DownloadPaused):
            raise
        except Exception as exc:  # noqa: BLE001 - 音轨失败保留无声成片
            utils.logger.warning(f"[LinkDownload] 补齐音轨失败（保留无声成片）: {exc}")
        finally:
            for temp in (audio_part, audio_path):
                with contextlib.suppress(OSError):
                    temp.unlink()
        return video_path

    def _discard_segment_state(self, part_path: Path) -> None:
        _delete_segment_record(part_path)
        with contextlib.suppress(OSError):
            part_path.unlink()

    async def _range_probe(
        self, client: httpx.AsyncClient, media_url: str, headers: Dict[str, str]
    ) -> Optional[Tuple[int, str, str]]:
        """用一个字节的区间探明总长/ETag/类型；不读正文，探不出就交给单流路径。"""
        probe_headers = {
            **headers,
            "Range": "bytes=0-0",
            "Accept-Encoding": "identity",
        }
        try:
            async with client.stream(
                "GET", media_url, headers=probe_headers
            ) as response:
                if response.status_code != 206:
                    return None
                span = _range_span(response.headers.get("content-range"))
                if span is None:
                    return None
                etag = str(
                    response.headers.get("etag")
                    or response.headers.get("last-modified")
                    or ""
                )
                content_type = str(response.headers.get("content-type") or "")
                return span[2], etag, content_type
        except httpx.HTTPError:
            return None

    async def _try_segmented_direct(
        self,
        job: Dict[str, Any],
        request: Dict[str, Any],
        part_path: Path,
        base: str,
        media_url: str,
        headers: Dict[str, str],
        client_kwargs: Dict[str, Any],
        meter: "_ProgressMeter",
        connections: int,
    ) -> Optional[Path]:
        """多连接分段直链；任一前提不满足返回 None，让调用方走单连接。

        前提：服务器按区间回 206 且给出总长；续传时位点表必须与远端总长、
        ETag 对得上。返回 None 之前会把本路径创建的分片文件清干净，
        否则留下一个预分配到总长的 .part 会被单流续传误当成「已下完」。
        """
        record = _load_segment_record(part_path)
        resuming = record is not None
        if resuming and not part_path.is_file():
            _delete_segment_record(part_path)
            record, resuming = None, False
        if not resuming and part_path.is_file():
            # 老式半成品没有位点表，只能按单连接续传
            return None
        if not resuming:
            known = _int_size(job.get("size"))
            if known and known < _SEGMENT_MIN_BYTES:
                return None

        try:
            async with make_async_client(**client_kwargs) as client:
                probe = await self._range_probe(client, media_url, headers)
                if probe is None:
                    if resuming:
                        self._discard_segment_state(part_path)
                    return None
                total, etag, content_type = probe
                if resuming and not _record_matches(record or {}, total, etag):
                    utils.logger.info(
                        "[LinkDownload] 分片位点与远端不一致，重新下载"
                    )
                    self._discard_segment_state(part_path)
                    return None
                if not resuming:
                    if total < _SEGMENT_MIN_BYTES:
                        return None
                    spans = _segment_plan(total, connections)
                    if len(spans) < 2:
                        return None
                    record = _new_segment_record(total, spans, etag)

                ext_override = request.get("expected_ext")
                suffix = (
                    str(ext_override)
                    if ext_override is not None
                    else _extension_from(media_url, content_type)
                )
                final_path = Path(base + suffix)
                job["filename"] = final_path.name
                job["size"] = total
                if not request.get("etag"):
                    request["etag"] = etag

                def on_progress(received: int) -> None:
                    job["downloaded"] = received
                    job["progress"] = max(
                        int(job.get("progress") or 0),
                        min(99, int(received * 100 / total)),
                    )
                    speed, eta = meter.update("direct", received, total)
                    job["speed_bps"] = speed
                    job["eta_seconds"] = eta

                def check_stop() -> None:
                    if job.get("_cancel"):
                        raise DownloadCanceled()
                    if job.get("_pause"):
                        raise DownloadPaused()

                try:
                    received = await _segmented_download(
                        client,
                        media_url,
                        headers,
                        part_path,
                        record or {},
                        connections,
                        on_progress,
                        check_stop,
                    )
                except _RangeUnsupported:
                    utils.logger.info(
                        "[LinkDownload] 服务器未按分片响应区间，降级为单连接下载"
                    )
                    self._discard_segment_state(part_path)
                    return None

                check_stop()
                _delete_segment_record(part_path)
                part_path.replace(final_path)
                job["_output"] = str(final_path)
                job["downloaded"] = received
                job["progress"] = 100
                job["phase"] = "verifying"
                job["speed_bps"] = 0
                job["eta_seconds"] = None
                final_path = await self._merge_track_audio(job, request, final_path)
                job["_output"] = str(final_path)
                job["filename"] = final_path.name
                return final_path
        except (DownloadCanceled, DownloadPaused):
            raise

    async def _stream_direct(self, job: Dict[str, Any], request: Dict[str, Any]) -> None:
        media_url = str(request.get("media_url") or "")
        headers = dict(request.get("headers") or {})
        base = str(job["_base"])
        part_path = Path(base + ".part")
        proxy = _media_proxy()
        client_kwargs: Dict[str, Any] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(20.0, read=45.0),
        }
        if proxy:
            client_kwargs["proxy"] = proxy
        attempts = [headers]
        fallback_ua = str(request.get("fallback_user_agent") or "")
        if fallback_ua:
            attempts.append({**headers, "User-Agent": fallback_ua})
        last_status = 0
        refreshed = False
        job["phase"] = "downloading"
        job["track_label"] = "直链"
        job["track_index"] = 1
        job["track_total"] = 1
        meter = _ProgressMeter()
        connections = _direct_connections()
        if connections > 1:
            finished = await self._try_segmented_direct(
                job,
                request,
                part_path,
                base,
                media_url,
                headers,
                client_kwargs,
                meter,
                connections,
            )
            if finished is not None:
                return
        async with make_async_client(**client_kwargs) as client:
            index = 0
            while index < len(attempts):
                attempt_headers = attempts[index]
                index += 1
                # 断点续传：盘上已有半成品就接着下，服务器不认 Range 再从头来
                resume_from = part_path.stat().st_size if part_path.is_file() else 0
                send_headers = dict(attempt_headers)
                send_headers.setdefault("Accept-Encoding", "identity")
                if resume_from > 0:
                    send_headers["Range"] = f"bytes={resume_from}-"
                async with client.stream("GET", media_url, headers=send_headers) as response:
                    if response.status_code == 416:
                        # 请求的区间越界：多半是已经下完了，直接转正
                        if resume_from and job.get("size") and resume_from >= int(job["size"]):
                            ext = request.get("expected_ext")
                            if ext is None:
                                ext = _extension_from(media_url, "")
                            part_path.replace(Path(base + str(ext)))
                            job["_output"] = str(part_path)
                            job["downloaded"] = resume_from
                            job["progress"] = 100
                            job["phase"] = "verifying"
                            job["speed_bps"] = 0
                            job["eta_seconds"] = None
                            return
                        raise RuntimeError("媒体地址返回 HTTP 416")
                    if response.status_code >= 400:
                        last_status = response.status_code
                        if response.status_code == 403 and not refreshed:
                            # 签名直链过期了：重新嗅探一次拿新地址再试
                            if await self._refresh_request(job):
                                refreshed = True
                                media_url = str(request.get("media_url") or media_url)
                                headers = dict(request.get("headers") or {})
                                attempts = [headers]
                                if fallback_ua:
                                    attempts.append(
                                        {**headers, "User-Agent": fallback_ua}
                                    )
                                index = 0
                                continue
                        if response.status_code == 403 and index < len(attempts):
                            utils.logger.info(
                                "[LinkDownload] 媒体地址返回 403，换备用 UA 重试"
                            )
                            continue
                        raise RuntimeError(f"媒体地址返回 HTTP {response.status_code}")
                    content_type = (response.headers.get("content-type") or "").lower()
                    # 网盘分享里可能是任意文件（压缩包 / 文档），后缀以分享里的原名为准，
                    # 不再按媒体 content-type 拦截
                    ext_override = request.get("expected_ext")
                    if ext_override is None:
                        if content_type and not (
                            content_type.startswith(
                                ("video/", "audio/", "image/", "application/octet-stream")
                            )
                            or "application/vnd.apple.mpegurl" in content_type
                        ):
                            raise RuntimeError(
                                f"媒体地址返回的不是媒体文件（{content_type.split(';')[0]}）"
                            )
                        suffix = _extension_from(media_url, content_type)
                    else:
                        suffix = str(ext_override)
                    final_path = Path(base + suffix)
                    job["filename"] = final_path.name
                    etag = str(
                        response.headers.get("etag")
                        or response.headers.get("last-modified")
                        or ""
                    )
                    stored_etag = str(request.get("etag") or "")
                    append_mode = False
                    if resume_from > 0:
                        if response.status_code != 206:
                            # 服务器不认 Range（或换了新文件），只能从头下
                            resume_from = 0
                        elif stored_etag and etag and stored_etag != etag:
                            resume_from = 0
                        else:
                            append_mode = True
                    else:
                        request["etag"] = etag
                    total = _int_size(response.headers.get("content-length"))
                    range_total = _range_total(response.headers.get("content-range"))
                    if range_total:
                        total = range_total
                    elif append_mode and total:
                        total = total + resume_from
                    if total:
                        job["size"] = total
                    written = resume_from
                    with open(part_path, "ab" if append_mode else "wb") as handle:
                        async for chunk in response.aiter_bytes(64 * 1024):
                            if job.get("_cancel"):
                                raise DownloadCanceled()
                            if job.get("_pause"):
                                raise DownloadPaused()
                            if not chunk:
                                continue
                            handle.write(chunk)
                            written += len(chunk)
                            job["downloaded"] = written
                            if total:
                                job["progress"] = max(
                                    int(job.get("progress") or 0),
                                    min(99, int(written * 100 / total)),
                                )
                            speed, eta = meter.update("direct", written, total or None)
                            job["speed_bps"] = speed
                            job["eta_seconds"] = eta
                    if job.get("_cancel"):
                        raise DownloadCanceled()
                    if job.get("_pause"):
                        raise DownloadPaused()
                    if total and written < total:
                        # 远端 CDN 中途断流（例如 140MB 直链下到 40MB 提前 EOF）：
                        # 只要本次有新字节落盘，自动走 Range 续传补齐剩余字节，绝不把残片转正
                        if written > resume_from and int(job.get("_range_cont", 0)) < 12:
                            job["_range_cont"] = int(job.get("_range_cont", 0)) + 1
                            utils.logger.warning(
                                f"[LinkDownload] 直链流提前断开 ({written}/{total} bytes)，"
                                f"正在发起第 {job['_range_cont']} 次 Range 断点续传..."
                            )
                            index -= 1
                            continue
                        raise RuntimeError(
                            f"直链流被远端提前截断（仅收到 {written}/{total} 字节）"
                        )
                    _delete_segment_record(part_path)
                    part_path.replace(final_path)
                    job["_output"] = str(final_path)
                    job["phase"] = "verifying"
                    job["speed_bps"] = 0
                    job["eta_seconds"] = None
                    final_path = await self._merge_track_audio(job, request, final_path)
                    job["_output"] = str(final_path)
                    job["filename"] = final_path.name
                    return
        raise RuntimeError(f"媒体地址返回 HTTP {last_status}")

    async def _download_ytdlp(self, job: Dict[str, Any], request: Dict[str, Any]) -> None:
        base = str(job["_base"])
        is_stream = request.get("mode") == "stream"
        url = request.get("media_url") if is_stream else request.get("page_url")
        if not url:
            raise RuntimeError("缺少下载地址")
        job["phase"] = "parsing"

        # 优先使用 N_m3u8DL-RE 下载 HLS/DASH 分片流，失败时平滑回退到 yt-dlp
        if (
            is_stream
            and m3u8dl.is_stream_manifest_url(url)
            and m3u8dl.is_m3u8dl_enabled()
            and m3u8dl.m3u8dl_path()
        ):
            base_path = Path(base)
            proxy_url = _media_proxy()
            merged_headers = dict(request.get("headers") or {})
            try:
                job["phase"] = "downloading"
                job["status"] = "downloading"

                def _on_m3u8_progress(percent: float, speed_bps: float) -> None:
                    job["progress"] = max(int(job.get("progress") or 0), min(99, int(percent)))
                    job["speed_bps"] = int(speed_bps)
                    self._persist_throttled(job)

                output_path = await m3u8dl.download_stream(
                    url,
                    save_dir=base_path.parent,
                    save_name=base_path.name,
                    headers=merged_headers,
                    proxy=proxy_url,
                    ffmpeg_bin=ffmpeg_path(),
                    on_progress=_on_m3u8_progress,
                    should_cancel=lambda: bool(job.get("_cancel")),
                    should_pause=lambda: bool(job.get("_pause")),
                    cancel_exc=DownloadCanceled,
                    pause_exc=DownloadPaused,
                )
                job["_output"] = str(output_path)
                job["filename"] = output_path.name
                job["progress"] = 100
                return
            except (DownloadCanceled, DownloadPaused):
                raise
            except Exception as exc:  # noqa: BLE001 - N_m3u8DL-RE 失败平滑回退 yt-dlp
                utils.logger.warning(
                    "[LinkDownload] N_m3u8DL-RE 下载失败，回退 yt-dlp: %s", exc
                )

        # yt-dlp 对 HLS 只能给出总大小估算（total_bytes_estimate），早期会偏大很多，
        # 拿它当"文件大小"展示会出现「下载中 228MB、下完 88MB」的错觉。估算值只用来算进度，
        # size 只在拿到精确 total_bytes 时更新，最终由合并后的真实文件大小覆盖。
        stream_bytes: Dict[str, int] = {}
        meter = _ProgressMeter()

        def progress_hook(status: Dict[str, Any]) -> None:
            if job.get("_cancel"):
                raise DownloadCanceled()
            if job.get("_pause"):
                raise DownloadPaused()
            kind = status.get("status")
            if kind not in ("downloading", "finished"):
                return
            info = status.get("info_dict") or {}
            stream_key = str(info.get("format_id") or info.get("format") or "default")
            exact = _int_size(status.get("total_bytes"))
            if kind == "finished":
                done = exact or _int_size(status.get("downloaded_bytes")) or 0
                stream_bytes[stream_key] = max(stream_bytes.get(stream_key, 0), done)
                job["downloaded"] = sum(stream_bytes.values())
                job["progress"] = max(int(job.get("progress") or 0), 99)
                job["speed_bps"] = 0
                job["eta_seconds"] = None
                return
            job["phase"] = "downloading"
            downloaded = _int_size(status.get("downloaded_bytes")) or 0
            # 音视频分轨下载时分两段，进度按「已完成的分轨 + 当前分轨」累计，避免数字回落
            job["downloaded"] = sum(stream_bytes.values()) + downloaded
            if exact:
                job["size"] = sum(stream_bytes.values()) + exact
            else:
                # 当前分轨没有精确总大小，别把上一轨的数值当总数展示
                job["size"] = 0
            total = exact or _int_size(status.get("total_bytes_estimate")) or 0
            if total:
                percent = min(99, int(downloaded * 100 / total))
                job["progress"] = max(int(job.get("progress") or 0), percent)
            label, index, count = _track_meta(info)
            job["track_label"] = label
            job["track_index"] = index
            job["track_total"] = count
            speed, eta = meter.update(stream_key, downloaded, total or None)
            job["speed_bps"] = speed
            job["eta_seconds"] = eta

        def postprocessor_hook(status: Dict[str, Any]) -> None:
            if job.get("_cancel"):
                raise DownloadCanceled()
            if job.get("_pause"):
                raise DownloadPaused()
            if status.get("status") in ("started", "processing"):
                job["status"] = "merging"
                job["phase"] = "merging"
                job["speed_bps"] = 0
                job["eta_seconds"] = None

        opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": False,
            "socket_timeout": 30,
            "retries": 5,
            "fragment_retries": 10,
            "skip_unavailable_fragments": False,
            "noplaylist": True,
            "cachedir": False,
            "noprogress": True,
            "outtmpl": {"default": base + ".%(ext)s"},
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "concurrent_fragment_downloads": _fragment_concurrency(_job_site(job)),
        }
        ffmpeg = ffmpeg_path()
        if is_stream:
            opts["format"] = "bv*+ba/b/best"
            opts["merge_output_format"] = "mp4"
            if ffmpeg:
                opts["postprocessors"] = [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]
            opts["http_headers"] = dict(request.get("headers") or {})
        elif request.get("audio"):
            opts["format"] = "ba[ext=m4a]/ba/b"
        else:
            height = request.get("height")
            if isinstance(height, int) and height > 0:
                opts["format"] = (
                    f"bv*[vcodec^=avc1][height<={height}]+ba[acodec^=mp4a]/bv*[height<={height}]+ba/b[height<={height}]/b"
                )
            else:
                opts["format"] = "bv*[vcodec^=avc1]+ba[acodec^=mp4a]/bv*+ba/b"
            opts["format_sort"] = ["vcodec:h264", "acodec:m4a"]
            opts["merge_output_format"] = "mp4"
            opts["playlist_items"] = "1"
        headers = request.get("headers") or {}
        if headers:
            opts["http_headers"] = dict(headers)
        proxy = _media_proxy()
        if proxy:
            opts["proxy"] = proxy
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg

        cookie_path = await asyncio.to_thread(_prepare_cookie_file)
        if cookie_path is not None:
            opts["cookiefile"] = str(cookie_path)

        holder: Dict[str, Any] = {}

        async def run_once() -> None:
            def work() -> None:
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        holder["info"] = ydl.download([url])
                finally:
                    if cookie_path is not None:
                        with contextlib.suppress(OSError):
                            cookie_path.unlink()

            runner = asyncio.create_task(asyncio.to_thread(work))
            try:
                while not runner.done():
                    await asyncio.sleep(0.5)
                    if job.get("status") != "merging":
                        job["status"] = "downloading"
                    self._persist_throttled(job)
                await runner
            except BaseException:
                if not runner.done():
                    runner.cancel()
                raise

        try:
            await run_once()
        except DownloadError as exc:
            # 清单/直链的签名过期了会报 403：换一份新签名再试
            if "403" not in str(exc) or not await self._refresh_request(job):
                raise
            utils.logger.info("[LinkDownload] 地址已过期，刷新签名后重试")
            url = request.get("media_url") if is_stream else request.get("page_url")
            if is_stream:
                opts["http_headers"] = dict(request.get("headers") or {})
            await run_once()
        if request.get("label_quality") and not job.get("quality"):
            height = _info_height(holder.get("info"))
            if height:
                job["quality"] = _quality_label(height)
        if job.get("_cancel"):
            raise DownloadCanceled()

    async def _download_iqiyi(self, job: Dict[str, Any], request: Dict[str, Any]) -> None:
        """播放清单已经换好了，按分片流的方式交给 yt-dlp 下载并合并。"""
        await self._download_ytdlp(job, {**request, "mode": "stream"})

    async def _download_sohu(self, job: Dict[str, Any], request: Dict[str, Any]) -> None:
        """搜狐把一集切成几段 mp4，yt-dlp 把它们当成 playlist 的多个条目：
        逐段下完再按序号拼成一整集（-c copy，不重编码）。"""
        base = str(job["_base"])
        page_url = str(request.get("page_url") or "")
        if not page_url:
            raise RuntimeError("缺少播放页地址")
        headers = dict(request.get("headers") or {})
        headers.setdefault("Referer", "https://tv.sohu.com/")
        state: Dict[str, int] = {"bytes": 0}
        holder: Dict[str, Any] = {}
        job["phase"] = "parsing"
        meter = _ProgressMeter()

        def progress_hook(status: Dict[str, Any]) -> None:
            if job.get("_cancel"):
                raise DownloadCanceled()
            if job.get("_pause"):
                raise DownloadPaused()
            kind = status.get("status")
            if kind not in ("downloading", "finished"):
                return
            try:
                index = int(status.get("playlist_index") or 1)
                count = int(status.get("n_entries") or 0) or index
            except (TypeError, ValueError):
                index, count = 1, 1
            downloaded = _int_size(status.get("downloaded_bytes")) or 0
            # 分段的 total_bytes 在 HLS 上常常只有估算值，段数一多就会把总大小估大；
            # 大小统一等合并完成后按成品文件重算，下载中只展示真实已下载字节。
            total = _int_size(status.get("total_bytes")) or _int_size(
                status.get("total_bytes_estimate")
            )
            if kind == "finished":
                state["bytes"] += total or downloaded
                job["downloaded"] = state["bytes"]
                job["progress"] = max(
                    int(job.get("progress") or 0), min(99, int(index * 100 / count))
                )
                job["speed_bps"] = 0
                job["eta_seconds"] = None
                return
            job["phase"] = "downloading"
            job["downloaded"] = state["bytes"] + downloaded
            if total:
                fraction = (index - 1 + downloaded / total) / count
                job["progress"] = max(
                    int(job.get("progress") or 0), min(99, int(fraction * 100))
                )
            job["track_label"] = "分段"
            job["track_index"] = index
            job["track_total"] = count
            speed, eta = meter.update(f"part-{index}", downloaded, total or None)
            job["speed_bps"] = speed
            job["eta_seconds"] = eta

        def postprocessor_hook(status: Dict[str, Any]) -> None:
            if job.get("_cancel"):
                raise DownloadCanceled()
            if job.get("_pause"):
                raise DownloadPaused()
            if status.get("status") in ("started", "processing"):
                job["phase"] = "merging"
                job["speed_bps"] = 0
                job["eta_seconds"] = None

        height = request.get("height")
        if isinstance(height, int) and height > 0:
            format_spec = f"bv*[height<={height}]+ba/b[height<={height}]/b"
        else:
            format_spec = "bv*+ba/b/best"
        opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": False,
            "socket_timeout": 30,
            "retries": 2,
            "cachedir": False,
            "noprogress": True,
            "format": format_spec,
            "merge_output_format": "mp4",
            "outtmpl": {"default": base + ".part%(playlist_index)02d.%(ext)s"},
            "outtmpl_na_placeholder": "01",
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "concurrent_fragment_downloads": _fragment_concurrency(_job_site(job)),
            "http_headers": headers,
        }
        ffmpeg = ffmpeg_path()
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg
        proxy = _media_proxy()
        if proxy:
            opts["proxy"] = proxy
        # 会员集要带登录态才拿得到完整分片，只给试看片段时拼不成一整集
        cookie_path = await asyncio.to_thread(_prepare_cookie_file)
        if cookie_path is not None:
            opts["cookiefile"] = str(cookie_path)

        def work() -> None:
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    holder["info"] = ydl.download([page_url])
            finally:
                if cookie_path is not None:
                    with contextlib.suppress(OSError):
                        cookie_path.unlink()

        runner = asyncio.create_task(asyncio.to_thread(work))
        try:
            while not runner.done():
                await asyncio.sleep(0.5)
                self._persist_throttled(job)
            await runner
        except BaseException:
            if not runner.done():
                runner.cancel()
            raise
        if job.get("_cancel"):
            raise DownloadCanceled()
        if job.get("_pause"):
            raise DownloadPaused()
        height = _info_height(holder.get("info"))
        if height:
            job["quality"] = _quality_label(height)

        job["status"] = "merging"
        job["progress"] = max(int(job.get("progress") or 0), 99)
        job["_last_persist"] = 0
        self._persist()
        produced = await asyncio.to_thread(_concat_sohu_parts, base)
        expected = int(request.get("duration") or 0)
        if expected and ffmpeg:
            actual = _qq_probe_duration(ffmpeg, produced)
            if actual and actual < expected * 0.85:
                # 会员集没登录时只给试看片段，半截文件留着会被当成整集
                with contextlib.suppress(OSError):
                    produced.unlink()
                raise RuntimeError(
                    f"当前账号只能试看 {_mmss(int(actual))}（全片 {_mmss(expected)}），"
                    "请先在链接下载页登录搜狐会员账号再下载"
                )
        job["_output"] = str(produced)

    # ------------------------------------------------------------------ 红果短剧

    @staticmethod
    def _pick_hongguo_stream(
        streams: List[Dict[str, Any]], wanted_height: Any
    ) -> Dict[str, Any]:
        usable = [
            s
            for s in streams
            if s.get("url") and not s.get("hls") and not s.get("dash")
        ]
        if not usable:
            raise RuntimeError("播放模型里没有可直接下载的 mp4 流")
        want = wanted_height if isinstance(wanted_height, int) and wanted_height > 0 else 0
        if want:
            nearest = min(abs(int(s.get("height") or 0) - want) for s in usable)
            usable = [
                s for s in usable if abs(int(s.get("height") or 0) - want) == nearest
            ]
        return max(
            usable, key=lambda s: (int(s.get("bitrate") or 0), int(s.get("size") or 0))
        )

    async def _download_hongguo(self, job: Dict[str, Any], request: Dict[str, Any]) -> None:
        """红果一集 = 整集加密 mp4 直链下完，再用 ffmpeg -decryption_key
        流复制解出成片。playback 同设备短时间内第二次请求会被服务端限流，
        所以只在执行时请求一次；不做断点续传，暂停后重跑整集。"""
        vid = str(request.get("vid") or "")
        if not vid.isdigit():
            raise RuntimeError("红果剧集 id 不合法")
        try:
            model = await hongguo_client.playback(vid)
        except HongguoError as exc:
            text = str(exc)
            if "缺失" in text:
                text = "红果播放模型为空，设备请求可能被限流，请稍后再试"
            raise RuntimeError(text) from exc
        if not model.get("key_material"):
            raise RuntimeError("播放模型没有密钥材料，无法解密红果视频")
        stream = self._pick_hongguo_stream(
            model.get("streams") or [], request.get("height")
        )
        base = str(job["_base"])
        enc_path = Path(base + ".enc.part")
        dec_path = Path(base + ".dec.part")
        out_path = Path(base + ".mp4")
        proxy = _media_proxy()
        client_kwargs: Dict[str, Any] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(20.0, read=60.0),
        }
        if proxy:
            client_kwargs["proxy"] = proxy
        async with make_async_client(**client_kwargs) as client:
            async with client.stream("GET", str(stream["url"])) as response:
                if response.status_code >= 400:
                    raise RuntimeError(
                        f"红果媒体地址返回 HTTP {response.status_code}"
                    )
                total = _int_size(response.headers.get("content-length")) or int(
                    stream.get("size") or 0
                )
                if total:
                    job["size"] = total
                downloaded = 0
                # "wb" 从头写：暂停留下的 .part 不续传，重跑整集
                with enc_path.open("wb") as fh:
                    async for chunk in response.aiter_bytes(262144):
                        if job.get("_cancel"):
                            raise DownloadCanceled()
                        if job.get("_pause"):
                            raise DownloadPaused()
                        fh.write(chunk)
                        downloaded += len(chunk)
                        job["downloaded"] = downloaded
                        if total:
                            job["progress"] = min(90, int(downloaded / total * 90))
                        self._persist_throttled(job)
        if not enc_path.is_file() or enc_path.stat().st_size == 0:
            raise RuntimeError("加密视频下载为空")
        if job.get("_cancel"):
            raise DownloadCanceled()
        if job.get("_pause"):
            raise DownloadPaused()
        job["status"] = "merging"
        self._persist_throttled(job)
        key = derive_content_key(str(model["key_material"]))["hex"]
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            raise RuntimeError("本机缺少音视频处理组件，无法解密该视频")
        command = [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-decryption_key",
            key,
            "-i",
            str(enc_path),
            "-c",
            "copy",
            # 输出文件名带 .part，ffmpeg 推不出容器格式，得显式指定
            "-f",
            "mp4",
            str(dec_path),
        ]
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=flags,
        )
        _, stderr = await process.communicate()
        if process.returncode != 0 or not dec_path.is_file() or dec_path.stat().st_size == 0:
            lines = [
                line
                for line in stderr.decode(errors="ignore").strip().splitlines()
                if line.strip()
            ]
            raise RuntimeError(
                "红果视频解密失败："
                + (lines[-1] if lines else f"音视频处理组件异常（退出码 {process.returncode}）")
            )
        with contextlib.suppress(OSError):
            enc_path.unlink()
        # 转正前再查一次，避免取消/暂停后成片留在盘上
        if job.get("_cancel"):
            raise DownloadCanceled()
        if job.get("_pause"):
            raise DownloadPaused()
        dec_path.replace(out_path)
        job["_output"] = str(out_path)
        job["progress"] = 99
        self._persist_throttled(job)

    # ------------------------------------------------------------------ 腾讯播放器

    async def _qq_playlist(self, page_url: str) -> Dict[str, Any]:
        """加载播放页，让播放器自己解密 vinfo，取它那份全速的 svp 清单。"""
        context = await self.sniffer_context()
        page = await context.new_page()
        state: Dict[str, Any] = {"defn": QQ_PLAYER_DEFNS[0]}

        async def handle(route) -> None:
            try:
                body = json.loads(route.request.post_data or "")
            except ValueError:
                await route.continue_()
                return
            params = body.get("vinfoParams")
            if isinstance(params, dict):
                params["defn"] = state["defn"]
                body["vinfoParams"] = params
            await route.continue_(post_data=json.dumps(body, ensure_ascii=False))

        try:
            await page.add_init_script(QQ_VINFO_HOOK)
            await page.route("**/vinfo_proxy", handle)
            best: Optional[Dict[str, Any]] = None
            for defn in QQ_PLAYER_DEFNS:
                state["defn"] = defn
                try:
                    await page.goto(
                        page_url, wait_until="domcontentloaded", timeout=45000
                    )
                except Exception as exc:  # noqa: BLE001 - 打不开就换下一档再试
                    utils.logger.info(f"[LinkDownload] 腾讯播放页打开失败({defn}): {exc}")
                    continue
                info = await self._wait_qq_vinfo(page, page_url)
                if info is None:
                    continue
                if best is None or info["height"] > best["height"]:
                    best = info
                if best["height"] >= 700:
                    break
            if best is None:
                raise RuntimeError("播放器没有返回播放地址，请重新登录腾讯视频后再试")
            return best
        finally:
            with contextlib.suppress(Exception):
                await page.close()

    @staticmethod
    async def _wait_qq_vinfo(page, page_url: str) -> Optional[Dict[str, Any]]:
        deadline = time.monotonic() + QQ_PLAYER_WAIT
        while time.monotonic() < deadline:
            await asyncio.sleep(0.4)
            try:
                items = await page.evaluate("() => window.__mwVin || []")
            except Exception:  # noqa: BLE001 - 页面跳转时会短暂失效，继续等
                continue
            if not items:
                continue
            entries = ((items[-1] or {}).get("vl") or {}).get("vi") or []
            if not entries:
                continue
            entry = entries[0]
            ul = entry.get("ul") or {}
            mirrors = [u.get("url") for u in (ul.get("ui") or []) if u.get("url")]
            if not ul.get("m3u8") and not mirrors:
                continue
            try:
                duration = int(float(entry.get("td") or 0))
            except (TypeError, ValueError):
                duration = 0
            return {
                "page_url": page_url,
                "height": _int_size(entry.get("vh")) or 0,
                "width": _int_size(entry.get("vw")) or 0,
                "duration": duration,
                "size": _int_size(entry.get("fs")) or 0,
                "quality": _qq_format_label(items[-1], str(entry.get("keyid") or "")),
                "playlist": str(ul.get("m3u8") or ""),
                "base_url": str(mirrors[0]).rsplit("/", 1)[0] if mirrors else "",
                "mirrors": mirrors,
            }
        return None

    async def _download_qqplayer(self, job: Dict[str, Any], request: Dict[str, Any]) -> None:
        page_url = str(request.get("page_url") or "")
        if not page_url:
            raise RuntimeError("缺少播放页地址")
        runner = asyncio.create_task(self._qq_playlist(page_url))
        try:
            while not runner.done():
                await asyncio.sleep(0.4)
                if job.get("_cancel"):
                    runner.cancel()
                    with contextlib.suppress(BaseException):
                        await runner
                    raise DownloadCanceled()
            info = await runner
        finally:
            if not runner.done():
                runner.cancel()
                with contextlib.suppress(BaseException):
                    await runner
        playlist = info["playlist"]
        if not playlist:
            playlist = await self._fetch_qq_playlist(info)
        segments = [
            line.strip()
            for line in playlist.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if not segments or not info["base_url"]:
            raise RuntimeError("没有解析到分片列表")
        expected = int(request.get("duration") or 0)
        if expected and info["duration"] and info["duration"] < expected * 0.85:
            raise RuntimeError(
                f"当前账号只能试看 {_mmss(info['duration'])}（全片 {_mmss(expected)}），"
                "请确认腾讯视频登录状态与会员有效期"
            )
        job["quality"] = info["quality"] or _quality_label(info["height"])
        job["size"] = info["size"] or 0
        workdir = Path(str(job["_base"]) + ".segments")
        # 断点续传：分片清单没变就沿用盘上已下好的分片，清单变了才从头来过
        signature = hashlib.sha1("\n".join(segments).encode("utf-8")).hexdigest()
        reusable = request.get("qq_signature") == signature and workdir.is_dir()
        if not reusable:
            with contextlib.suppress(OSError):
                shutil.rmtree(workdir)
            job["downloaded"] = 0
            job["progress"] = 1
        request["qq_signature"] = signature
        self._persist_throttled(job)
        workdir.mkdir(parents=True, exist_ok=True)
        try:
            await self._fetch_qq_segments(job, workdir, segments, info)
            if job.get("_cancel"):
                raise DownloadCanceled()
            if job.get("_pause"):
                raise DownloadPaused()
            job["status"] = "merging"
            job["progress"] = max(int(job.get("progress") or 0), 99)
            job["_last_persist"] = 0
            self._persist()
            concat = await asyncio.to_thread(_qq_concat, workdir, len(segments))
            await self._write_qq_media(job, concat)
        finally:
            if not job.get("_pause"):
                with contextlib.suppress(OSError):
                    shutil.rmtree(workdir)

    async def _fetch_qq_playlist(self, info: Dict[str, Any]) -> str:
        url = ""
        for mirror in info.get("mirrors") or []:
            url = str(mirror)
            break
        if not url:
            raise RuntimeError("没有解析到分片列表")
        proxy = _media_proxy()
        kwargs: Dict[str, Any] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(20.0, read=30.0),
            "headers": {"User-Agent": _DEFAULT_UA, "Referer": "https://v.qq.com/"},
        }
        if proxy:
            kwargs["proxy"] = proxy
        async with make_async_client(**kwargs) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.text

    async def _fetch_qq_segments(
        self,
        job: Dict[str, Any],
        workdir: Path,
        segments: List[str],
        info: Dict[str, Any],
    ) -> None:
        base_dir = str(info["base_url"])
        headers = {"User-Agent": _DEFAULT_UA, "Referer": str(info["page_url"])}
        proxy = _media_proxy()
        kwargs: Dict[str, Any] = {
            "follow_redirects": True,
            "timeout": httpx.Timeout(30.0, read=90.0),
            "headers": headers,
        }
        if proxy:
            kwargs["proxy"] = proxy
        total = int(job.get("size") or 0)
        sem = asyncio.Semaphore(QQ_SEGMENT_WORKERS)
        state = {"bytes": 0}

        async with make_async_client(**kwargs) as client:

            async def fetch(index: int, name: str) -> None:
                dst = workdir / f"{index:05d}.ts"
                async with sem:
                    if job.get("_cancel"):
                        raise DownloadCanceled()
                    if job.get("_pause"):
                        raise DownloadPaused()
                    if dst.is_file() and _qq_segment_file_ok(dst):
                        # 断点续传：这个分片盘上已经有了，直接计入进度
                        state["bytes"] += dst.stat().st_size
                        job["downloaded"] = state["bytes"]
                        if total:
                            job["progress"] = min(99, int(state["bytes"] * 100 / total))
                        self._persist_throttled(job)
                        return
                    last: Optional[Exception] = None
                    for attempt in range(3):
                        try:
                            response = await client.get(f"{base_dir}/{name}")
                            response.raise_for_status()
                            data = response.content
                            if not _qq_segment_ok(data):
                                # CDN 限流时也会回 200 + 一页错误信息，写进 concat 就是坏流
                                raise RuntimeError("分片内容不是视频流")
                            await asyncio.to_thread(dst.write_bytes, data)
                            last = None
                            break
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:  # noqa: BLE001 - 单分片失败重试
                            last = exc
                            await asyncio.sleep(1 + attempt)
                    if last is not None:
                        raise RuntimeError(f"第 {index + 1} 个分片下载失败: {last}")
                    state["bytes"] += dst.stat().st_size
                    job["downloaded"] = state["bytes"]
                    if total:
                        job["progress"] = min(99, int(state["bytes"] * 100 / total))
                    self._persist_throttled(job)

            tasks = [asyncio.ensure_future(fetch(i, name)) for i, name in enumerate(segments)]
            try:
                await asyncio.gather(*tasks)
            except BaseException:
                # 一个分片失败/暂停要立刻收掉其余分片，否则暂停后还在后台偷跑
                for task in tasks:
                    task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.gather(*tasks, return_exceptions=True)
                raise

    async def _write_qq_media(self, job: Dict[str, Any], source: Path) -> None:
        """把分片流封装成 mp4；VVC/HEVC 转成 H.264，否则播放器放不出来。"""
        base = Path(str(job["_base"]))
        part = Path(str(base) + ".part.mp4")
        target = Path(str(base) + ".mp4")
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            if is_mpeg_ts_file(source):
                ok = await asyncio.to_thread(remux_ts_to_mp4, source, target)
                if ok and target.exists() and target.stat().st_size > 0:
                    job["_output"] = str(target)
                    return
            raise RuntimeError("本机缺少音视频处理组件，无法封装分片")
        codec = await asyncio.to_thread(_qq_probe_codec, ffmpeg, source)
        if codec in ("h264", "av1", "vp9"):
            # 已是浏览器能直接播的编码，只换容器
            attempts = [("copy", ["-c", "copy"])]
        else:
            chosen = await asyncio.to_thread(video_encoder)
            encoders = [chosen] if chosen == SOFTWARE_ENCODER else [chosen, SOFTWARE_ENCODER]
            attempts = [
                (name, encoder_args(name) + ["-pix_fmt", "yuv420p", "-c:a", "copy"])
                for name in encoders
            ]
        # stderr 必须落文件不能接 PIPE：坏分片会让解码器每帧报错，
        # 攒满管道缓冲后 ffmpeg 阻塞在写 stderr、我们又只在退出后才读 ⇒ 双方死等
        log_path = Path(str(base) + ".ffmpeg.log")
        try:
            for index, (label, args) in enumerate(attempts):
                utils.logger.info(
                    f"[LinkDownload] 腾讯封装({codec or '未知'}, {label}): {target.name}"
                )
                cmd = [
                    ffmpeg, "-y", "-loglevel", "error", "-i", str(source),
                    *args, "-movflags", "+faststart", str(part),
                ]
                # 硬件编码器探针通过也可能在实际输入上失败（比如不支持的分辨率），
                # 这里再兜一层：失败就换下一个编码器，最后一定是 libx264
                returncode = await self._run_qq_ffmpeg(job, cmd, log_path)
                if returncode == 0:
                    break
                detail = ""
                with contextlib.suppress(OSError):
                    detail = log_path.read_text(encoding="utf-8", errors="replace").strip()
                with contextlib.suppress(OSError):
                    part.unlink()
                if index + 1 >= len(attempts):
                    raise RuntimeError(f"封装失败: {detail[:200] or returncode}")
                utils.logger.warning(
                    f"[LinkDownload] {label} 编码失败，回退 {attempts[index + 1][0]}: {detail[:200]}"
                )
            part.replace(target)
            job["_output"] = str(target)
        finally:
            with contextlib.suppress(OSError):
                part.unlink()
            with contextlib.suppress(OSError):
                log_path.unlink()

    async def _run_qq_ffmpeg(
        self, job: Dict[str, Any], cmd: List[str], log_path: Path
    ) -> int:
        """跑一次 ffmpeg 直到退出，返回退出码；任务取消时杀进程并抛 DownloadCanceled"""
        canceled = False
        paused = False
        with open(log_path, "wb") as log:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=log)
            try:
                while proc.poll() is None:
                    if job.get("_cancel"):
                        canceled = True
                        with contextlib.suppress(Exception):
                            proc.kill()
                        break
                    if job.get("_pause"):
                        paused = True
                        with contextlib.suppress(Exception):
                            proc.kill()
                        break
                    await asyncio.sleep(0.5)
            finally:
                with contextlib.suppress(Exception):
                    proc.wait(timeout=10)
        if canceled:
            raise DownloadCanceled()
        if paused:
            raise DownloadPaused()
        return proc.returncode

    def _locate_output(self, job: Dict[str, Any]) -> Optional[Path]:
        direct = job.get("_output")
        if direct:
            path = Path(direct)
            if path.exists() and path.stat().st_size > 0:
                return path
        base = Path(str(job.get("_base") or ""))
        if not base.name:
            return None
        candidates = [
            item
            for item in _prefix_files(base, ".")
            if ".part" not in item.name
            and item.suffix != ".ytdl"
            and item.stat().st_size > 0
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.stat().st_mtime)

    def _remove_partials(self, job: Dict[str, Any]) -> None:
        base = str(job.get("_base") or "")
        if not base:
            return
        path = Path(base)
        for item in _prefix_files(path):
            if ".part" in item.name or item.suffix == ".ytdl" or item.stat().st_size == 0:
                with contextlib.suppress(OSError):
                    item.unlink()

    # ------------------------------------------------------------------ 操作

    async def cancel(self, job_id: str) -> LinkDownloadJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") == "queued":
            self._queue.pop(job_id, None)
            job["status"] = "canceled"
            job["error"] = None
            job["queued_at"] = None
            job["finished_at"] = _now()
            self._persist()
            return self._public(job)
        if job.get("status") == "paused":
            # 暂停中的任务没有工人在跑，直接置为已取消并清掉半成品
            job["status"] = "canceled"
            job["error"] = None
            job["finished_at"] = _now()
            job.pop("_pause", None)
            self._remove_partials(job)
            self._persist()
            return self._public(job)
        if job.get("status") == "rejected":
            raise LinkDownloadError("该任务已被拒绝，可重新排队", status_code=409)
        if job.get("status") not in ("downloading", "merging"):
            raise LinkDownloadError("该下载已经结束", status_code=409)
        job["_cancel"] = True
        job["_last_persist"] = 0
        self._persist()
        return self._public(job)

    async def pause(self, job_id: str) -> LinkDownloadJob:
        """暂停：半成品留在盘上，继续时接着下。"""
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") == "queued":
            self._queue.pop(job_id, None)
            job["status"] = "paused"
            job["queued_at"] = None
            self._persist()
            return self._public(job)
        if job.get("status") not in ("downloading", "merging"):
            raise LinkDownloadError("该下载当前不可暂停", status_code=409)
        job["_pause"] = True
        job["_last_persist"] = 0
        self._persist()
        # 等下载循环真的停下来再回话，接口返回的状态才准
        for _ in range(60):
            if job.get("status") == "paused":
                break
            await asyncio.sleep(0.1)
        return self._public(job)

    async def resume(self, job_id: str) -> LinkDownloadJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") != "paused":
            raise LinkDownloadError("该下载没有处于暂停状态", status_code=409)
        if not job.get("request"):
            raise LinkDownloadError("该记录缺少下载信息，无法继续", status_code=400)
        request = job.get("request") or {}
        if str(request.get("mode") or "") == "iqiyi":
            # 爱奇艺的清单签名几分钟就过期，继续前必须换一份
            await self._refresh_request(job)
        job.update(
            {
                "status": "downloading",
                "error": None,
                "finished_at": None,
            }
        )
        job.pop("_pause", None)
        job.pop("_cancel", None)
        job.pop("_output", None)
        job["_last_persist"] = 0
        self._persist()
        self._enqueue(job)
        return self._public(job)
    async def _refresh_request(self, job: Dict[str, Any]) -> bool:
        """刷新会过期的签名地址，返回是否换到了新地址。

        直链与清单都带时效：重新嗅探一次才能拿到新的签名，
        但那要开浏览器，所以只在真拿到 403 时才做。
        """
        request = job.get("request") or {}
        mode = str(request.get("mode") or "")
        if mode == "pan":
            return await self._refresh_pan_request(request)
        if mode == "iqiyi":
            tvid = str(request.get("tvid") or "")
            vid = str(request.get("vid") or "")
            if not tvid or not vid:
                return False
            try:
                stream = await iqiyi_stream.resolve(tvid, vid)
            except Exception as exc:  # noqa: BLE001 - 刷新失败就沿用旧地址
                utils.logger.info(f"[LinkDownload] 爱奇艺清单刷新失败: {exc}")
                return False
            request["media_url"] = str(stream.get("m3u") or "")
            request["quality"] = str(stream.get("label") or request.get("quality") or "")
            return True
        if mode not in ("direct", "stream"):
            return False
        page_url = str(request.get("page_url") or "")
        if not page_url:
            return False
        if str(request.get("source") or "") == "gallery":
            # 图床直链不带时效，刷新没有意义
            return False
        items: List[SniffedMedia] = []
        cookies: List[Dict[str, Any]] = []
        user_agent = ""
        try:
            drama_parsed = await self._try_flutter_drama_api(page_url)
            if drama_parsed is not None:
                items = drama_parsed[0]
                user_agent = _DEFAULT_UA
            elif _youku_vid(page_url):
                items, _meta, cookies, _note = await self._sniffer.youku_streams(page_url)
            else:
                items, cookies, user_agent, _meta = await self._sniffer.capture(page_url)
        except Exception as exc:  # noqa: BLE001 - 嗅探失败就沿用旧地址
            utils.logger.info(f"[LinkDownload] 重新嗅探失败: {exc}")
            return False
        if not items:
            return False
        label = str(request.get("quality") or "")
        picked = next((item for item in items if item.label == label), None) or items[0]
        request["media_url"] = str(picked.url)
        request["quality"] = picked.label
        headers = _download_headers(
            str(picked.url),
            list(cookies) + await asyncio.to_thread(_login_cookie_dicts),
            user_agent,
        )
        headers["Referer"] = page_url
        request["headers"] = headers
        return True

    async def _refresh_pan_request(self, request: Dict[str, Any]) -> bool:
        """网盘文件现签直链；分享凭证过期时顺带换一份新的 stoken。"""
        from media_pan import registry as pan_registry
        from media_pan.base import PanError

        from . import platform_auth

        request.pop("_sign_error", None)
        provider_key = str(request.get("provider") or "")
        platform = ""
        try:
            provider = pan_registry.get_provider(provider_key)
            platform = provider.auth_platform
        except PanError as exc:
            request["_sign_error"] = exc.message
            return False
        cookies = platform_auth.get_cookies(platform)
        try:
            url, stoken = await pan_registry.sign_file(
                provider_key,
                pwd_id=str(request.get("pwd_id") or ""),
                stoken=str(request.get("stoken") or ""),
                fid=str(request.get("fid") or ""),
                share_token=str(request.get("share_token") or ""),
                passcode=str(request.get("passcode") or ""),
                cookies=cookies,
            )
        except PanError as exc:
            request["_sign_error"] = exc.message
            utils.logger.info(f"[LinkDownload] 网盘直链签发失败: {exc.message}")
            return False
        except Exception as exc:  # noqa: BLE001 - 网络异常也不能把任务带崩
            request["_sign_error"] = f"网盘直链签发失败：{exc}"
            utils.logger.info(f"[LinkDownload] 网盘直链签发异常: {exc}")
            return False
        headers = {
            "User-Agent": _DEFAULT_UA,
            "Referer": str(request.get("page_url") or provider.page_url(str(request.get("pwd_id") or ""))),
        }
        if cookies:
            headers["Cookie"] = cookies
        request["stoken"] = stoken
        request["media_url"] = url
        request["headers"] = headers
        return True

    async def retry(self, job_id: str) -> LinkDownloadJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") in ("downloading", "merging"):
            raise LinkDownloadError("下载正在进行中", status_code=409)
        if not job.get("request"):
            raise LinkDownloadError("该记录缺少下载信息，无法重试", status_code=400)
        self._ensure_base(job)
        if job.get("status") == "failed" and self._adopt_output(job):
            # 文件其实已经下完，只是失败前没被认出来（如标题带 [2]），直接转正
            self._persist()
            return self._public(job)
        self._remove_partials(job)
        base = Path(str(job.get("_base") or ""))
        if base.name:
            self._remove_outputs(base)
        job.update(
            {
                "status": "downloading",
                "progress": 0,
                "size": 0,
                "downloaded": 0,
                "error": None,
                "finished_at": None,
                "path": "",
                "attempts": 0,
                "queued_at": None,
            }
        )
        job.pop("_output", None)
        job.pop("_cancel", None)
        job["created_at"] = _now()
        self._persist()
        self._enqueue(job)
        return self._public(job)

    def _remove_outputs(self, base: Path) -> None:
        for item in _prefix_files(base, "."):
            if item.suffix not in (".part", ".ytdl"):
                with contextlib.suppress(OSError):
                    item.unlink()

    def _resolve_existing_media(self, job: Dict[str, Any]) -> Optional[Path]:
        """解析已完成任务的本地媒体文件路径：
        1. 优先按当前 DATA_HOME / job['path'] 查找；
        2. 若用户切换了 MW_DATA_HOME 或文件被按 <日期>/<平台> 归档整理，自动在当前及默认 downloads 目录下按文件名寻址并自愈更新路径。
        """
        raw_path = str(job.get("path") or "").strip()
        if not raw_path:
            return None
        import paths as _paths

        allowed_roots = [DOWNLOAD_DIR.resolve()]
        default_dl_dir = (_paths.REPO_ROOT / "data" / "downloads").resolve()
        if default_dl_dir not in allowed_roots:
            allowed_roots.append(default_dl_dir)

        def _within_allowed(candidate: Path) -> bool:
            for root in allowed_roots:
                try:
                    candidate.relative_to(root)
                    return True
                except ValueError:
                    continue
            return False

        for base_home in (DATA_HOME, _paths.REPO_ROOT):
            target = (base_home / raw_path).resolve()
            if not _within_allowed(target):
                continue
            if target.is_file():
                return target

        # 若原路径已不存在，尝试按 filename 在 DOWNLOAD_DIR 递归寻址并自愈
        filename = str(job.get("filename") or Path(raw_path).name).strip()
        if filename:
            for search_root in (DOWNLOAD_DIR, _paths.REPO_ROOT / "data" / "downloads"):
                if not search_root.is_dir():
                    continue
                for match in search_root.rglob(glob.escape(filename)):
                    if match.is_file() and match.stat().st_size > 0:
                        resolved_match = match.resolve()
                        if _within_allowed(resolved_match):
                            job["path"] = _relative_path(resolved_match)
                            job["_base"] = str(resolved_match.with_suffix(""))
                            self._persist()
                            return resolved_match
        return None

    def job_dict(self, job_id: str) -> Optional[Dict[str, Any]]:
        """任务原始记录（只读用），给同一文件的加工流程取标题、分组与来源。"""
        return self._jobs.get(job_id)

    def raw_jobs(self) -> List[Dict[str, Any]]:
        """任务原始记录列表（只读用）。"""
        return list(self._jobs.values())

    def link_creator(
        self,
        job_id: str,
        creator: Dict[str, Any],
        note_id: str = "",
    ) -> bool:
        """把下载成品挂到创作者名下，已采集才能统计到它。"""
        job = self._jobs.get(str(job_id or "").strip())
        creator_id = str((creator or {}).get("creator_id") or "").strip()
        if job is None or not creator_id:
            return False
        job["creator_id"] = creator_id
        job["creator_hash"] = str(creator.get("creator_hash") or "").strip().lower()
        job["creator_nickname"] = str(creator.get("nickname") or "").strip()
        job["creator_unique_id"] = str(creator.get("unique_id") or "").strip()
        job["creator_avatar"] = str(creator.get("avatar") or "").strip()
        resolved_note = str(note_id or creator.get("note_id") or "").strip()
        if resolved_note:
            job["note_id"] = resolved_note
        job["creator_linked_at"] = _now()
        self._persist()
        return True

    def register_watermark_output(
        self,
        source_id: str,
        output: Path,
        entry_hint: str = "",
        *,
        title: str = "",
        url: str = "",
        thumbnail: str = "",
        cover_path: Optional[Path] = None,
        listable: bool = True,
    ) -> Optional[LinkDownloadJob]:
        """去水印成品单独成一条记录，和原片并列出现在已下载库里。

        素材源没有对应的下载任务，标题/来源页/封面由调用方直接传入。
        """
        try:
            rel = output.resolve().relative_to(DOWNLOAD_DIR.resolve())
        except (OSError, ValueError):
            return None
        source = self._jobs.get(source_id) or {}
        local_cover = Path(cover_path).resolve() if cover_path else None
        if local_cover is not None and (
            local_cover.suffix.lower() not in _IMAGE_SUFFIXES
            or not _cover_ready(local_cover)
        ):
            local_cover = None
        job_id = "dl_" + hashlib.md5(
            f"watermark:{rel.as_posix()}".encode("utf-8")
        ).hexdigest()[:10]
        previous = self._jobs.get(job_id) or {}
        size = output.stat().st_size
        job: Dict[str, Any] = {
            "id": job_id,
            "title": str(source.get("title") or title or output.stem),
            "filename": output.name,
            "path": _relative_path(output),
            "quality": str(source.get("quality") or ""),
            "source": "watermark",
            "status": "completed",
            "progress": 100,
            "error": None,
            "url": str(source.get("url") or url),
            # 继承原片封面：空 thumbnail 会让封面接口退到 ffmpeg 抽第一帧，
            # 去水印条目的封面就和原片的平台海报长得不一样了
            "thumbnail": str(source.get("thumbnail") or thumbnail),
            "cover_path": str(local_cover) if local_cover is not None else "",
            "group_id": source.get("group_id"),
            "entry": _job_entry(source) if source else (entry_hint or "web"),
            "created_at": str(previous.get("created_at") or _now()),
            "finished_at": str(previous.get("finished_at") or _now()),
            "size": size,
            "downloaded": size,
            "base": rel.with_suffix("").as_posix(),
        }
        if not listable:
            # 素材源成品没有可继承的原片归属，猜一个 entry 只会把它塞进
            # 视频站/网页库的「未分组」。记录留着（文件、封面、后续重跑都能复用），
            # 但不在任何内容结果列表里占位。
            job["hidden"] = True
            job["material_source"] = True
        elif previous.get("catalog"):
            job["catalog"] = previous["catalog"]
        self._ensure_base(job)
        # 清掉之前抽错帧的旧封面：有了海报地址，cover_path 会重新拉一张对的
        stale_cover = self._cover_file(job)
        if (
            stale_cover is not None
            and stale_cover.exists()
            and (job["thumbnail"] or job["cover_path"])
        ):
            try:
                stale_cover.unlink()
            except OSError:
                pass
        self._jobs[job_id] = job
        self._persist()
        return self._public(job)

    def media_path(self, job_id: str) -> Path:
        """已完成任务的本地成品路径；只允许 data/downloads 内的文件"""
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") != "completed" or not job.get("path"):
            raise LinkDownloadError("文件尚未下载完成", status_code=409)
        raw_target = (DATA_HOME / str(job["path"])).resolve()
        import paths as _paths
        allowed_roots = [DOWNLOAD_DIR.resolve(), (_paths.REPO_ROOT / "data" / "downloads").resolve()]
        if not any(self._is_relative_to(raw_target, r) for r in allowed_roots):
            raise LinkDownloadError("文件路径不合法", status_code=403) from None
        target = self._resolve_existing_media(job)
        if target is None or not target.is_file():
            raise LinkDownloadError("文件已被移动或删除", status_code=404)
        if target.suffix.lower() in (".mp4", ".m4v", ".mov") and is_mpeg_ts_file(target):
            with contextlib.suppress(Exception):
                if remux_ts_to_mp4(target, target):
                    job["size"] = target.stat().st_size
                    self._persist()
        return target

    @staticmethod
    def _is_relative_to(target: Path, root: Path) -> bool:
        try:
            target.relative_to(root)
            return True
        except ValueError:
            return False

    # ------------------------------------------------------------------ 封面

    async def cover_path(self, job_id: str) -> Optional[Path]:
        """任务封面的本地路径；取不到封面返回 None，由前端回退成文件图标。"""
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        source_cover = Path(str(job.get("cover_path") or ""))
        if source_cover.suffix.lower() in _IMAGE_SUFFIXES and _cover_ready(source_cover):
            return source_cover
        media = self._output_file(job)
        if media is not None and media.suffix.lower() in _IMAGE_SUFFIXES:
            return media  # 图集条目下载的就是图，不必再生成一份
        cover = self._cover_file(job)
        if cover is None:
            return None
        if _cover_ready(cover):
            return cover
        if job.get("status") != "completed":
            return None
        lock = self._cover_locks.setdefault(job_id, asyncio.Lock())
        async with lock:
            if _cover_ready(cover):
                return cover
            if await self._fetch_cover(job, cover):
                return cover
            if media is not None and await self._extract_cover(media, cover):
                return cover
        return None

    def schedule_cover_warmup(self, job_id: str) -> None:
        """下载完成后台把封面与列表缩略图备好，素材库首屏不再等远端抓图。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._warm_cover(job_id))
        self._warm_tasks.add(task)
        task.add_done_callback(self._warm_tasks.discard)

    async def _warm_cover(self, job_id: str) -> None:
        try:
            cover = await self.cover_path(job_id)
            if cover is None:
                return
            from . import thumbnails

            await asyncio.to_thread(thumbnails.get_thumbnail, cover)
        except Exception as exc:  # noqa: BLE001 - 预热失败不影响下载结果
            utils.logger.debug(f"[LinkDownload] 封面预热失败 {job_id}: {exc}")

    def _cover_file(self, job: Dict[str, Any]) -> Optional[Path]:
        media = self._output_file(job)
        if media is not None:
            cand = media.with_suffix(COVER_SUFFIX)
            if cand.exists() or cand.parent.exists():
                return cand
        base = str(job.get("_base") or "")
        return Path(base + COVER_SUFFIX) if base else None

    def _output_file(self, job: Dict[str, Any]) -> Optional[Path]:
        return self._resolve_existing_media(job)

    async def _fetch_cover(self, job: Dict[str, Any], cover: Path) -> bool:
        url = str(job.get("thumbnail") or "")
        if not url.startswith(("http://", "https://")):
            return False
        headers = {"User-Agent": _DEFAULT_UA}
        source = str(job.get("url") or "")
        if source.startswith("http"):
            parts = urlsplit(source)
            headers["Referer"] = f"{parts.scheme}://{parts.netloc}/"
        try:
            async with httpx.AsyncClient(
                proxy=_media_proxy(),
                timeout=COVER_FETCH_TIMEOUT,
                follow_redirects=True,
                headers=headers,
            ) as client:
                response = await client.get(url)
                response.raise_for_status()
                content = response.content
                ctype = response.headers.get("content-type", "")
        except Exception:  # noqa: BLE001 - 抓不到就交给抽帧，不当作任务失败
            return False
        if not ctype.startswith("image/") or not content:
            return False
        return _write_cover(cover, content)

    async def _extract_cover(self, media: Path, cover: Path) -> bool:
        """用本机 ffmpeg 从成品抽一帧：远端图床被墙或已失效时的兜底。"""
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            return False
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        for offset in await self._cover_offsets(media, flags):
            command = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                offset,
                "-i",
                str(media),
                "-frames:v",
                "1",
                "-vf",
                f"scale={COVER_WIDTH}:-2",
                "-q:v",
                "3",
                str(cover),
            ]
            try:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    creationflags=flags,
                )
                await asyncio.wait_for(
                    process.communicate(), timeout=COVER_EXTRACT_TIMEOUT
                )
            except asyncio.TimeoutError:
                process.kill()
                return False
            except (OSError, ValueError):
                return False
            if _cover_ready(cover):
                return True
        return False

    async def _cover_offsets(self, media: Path, flags: int) -> List[str]:
        """按全片时长挑抽帧点：片头多是广告卡或黑帧，往后取才像封面。"""
        ffprobe = shutil.which("ffprobe")
        duration: Optional[float] = None
        if ffprobe:
            try:
                process = await asyncio.create_subprocess_exec(
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=nw=1:nk=1",
                    str(media),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                )
                stdout, _ = await asyncio.wait_for(process.communicate(), timeout=10)
                duration = float(stdout.decode(errors="ignore").strip())
            except Exception:  # noqa: BLE001 - 探不到时长就退回固定秒数
                duration = None
        if not duration or duration <= 0:
            return list(COVER_FALLBACK_OFFSETS)
        points: List[float] = []
        for ratio in COVER_SAMPLE_RATIOS:
            value = round(duration * ratio, 2)
            if value not in points:
                points.append(value)
        return [f"{value:.2f}" for value in points]

    async def delete(self, job_id: str, delete_file: bool = True) -> Dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise LinkDownloadError("下载不存在或已被删除", status_code=404)
        if job.get("status") in ("downloading", "merging"):
            job["_cancel"] = True
            job["_last_persist"] = 0
            task = self._tasks.get(job_id)
            if task is not None and not task.done():
                for _ in range(15):
                    if task.done():
                        break
                    await asyncio.sleep(0.05)
            self._remove_partials(job)
        removed_file = ""
        removed_size = 0
        if not delete_file and job.get("status") == "completed":
            # 仅从整理任务/最近下载列表中移除任务记录，不删除本地视频文件，且保留素材库中的成品索引
            job["task_dismissed"] = True
            # 用户明确表示这条记录不要了：素材库列表也别再展示它，
            # 否则文件还在磁盘上，重新扫描/刷新后看起来就是「删了又出现」。
            job["hidden"] = True
            self._queue.pop(job_id, None)
            self._persist()
            self._dispatch()
            return {"status": "ok", "removed_file": "", "removed_size": 0}
        if delete_file:
            target = self._resolve_existing_media(job)
            if target is None and job.get("path"):
                cand = (DATA_HOME / str(job["path"])).resolve()
                try:
                    cand.relative_to(DOWNLOAD_DIR.resolve())
                    target = cand
                except ValueError:
                    target = None
            if target is not None and target.exists():
                removed_file = target.name
                with contextlib.suppress(OSError):
                    removed_size = target.stat().st_size
                    target.unlink()
            cover = self._cover_file(job)
            if cover is not None and cover.is_file():
                with contextlib.suppress(OSError):
                    cover.unlink()
            self._remove_partials(job)
        elif job.get("status") in ("paused", "queued", "downloading", "merging"):
            # 记录没了，半成品也留不得
            self._remove_partials(job)
        self._queue.pop(job_id, None)
        self._jobs.pop(job_id, None)
        self._cover_locks.pop(job_id, None)
        self._sync_work_group_labels()
        self._prune_empty_series_groups()
        self._persist()
        self._dispatch()
        if delete_file:
            with contextlib.suppress(Exception):
                from ..routers.companion import notify_vault_changed

                notify_vault_changed([job_id, f"dl_{job_id}"])
        return {"status": "ok", "removed_file": removed_file, "removed_size": removed_size}

    async def batch_delete(
        self, job_ids: List[str], delete_file: bool = False
    ) -> Dict[str, Any]:
        removed = 0
        removed_size = 0
        active_tasks: List[asyncio.Task] = []
        target_jobs: List[Tuple[str, Dict[str, Any]]] = []
        for jid in job_ids:
            job = self._jobs.get(jid)
            if job is None:
                continue
            target_jobs.append((jid, job))
            if job.get("status") in ("downloading", "merging"):
                job["_cancel"] = True
                job["_last_persist"] = 0
                task = self._tasks.get(jid)
                if task is not None and not task.done():
                    active_tasks.append(task)
        if active_tasks:
            for _ in range(15):
                if all(t.done() for t in active_tasks):
                    break
                await asyncio.sleep(0.05)
        for jid, job in target_jobs:
            if not delete_file and job.get("status") == "completed":
                # 仅移除任务记录，不删除本地视频文件，且保留素材库中的成品索引
                job["task_dismissed"] = True
                job["hidden"] = True
                self._queue.pop(jid, None)
                removed += 1
                continue
            if delete_file:
                target = self._resolve_existing_media(job)
                if target is None and job.get("path"):
                    cand = (DATA_HOME / str(job["path"])).resolve()
                    try:
                        cand.relative_to(DOWNLOAD_DIR.resolve())
                        target = cand
                    except ValueError:
                        target = None
                if target is not None and target.exists():
                    with contextlib.suppress(OSError):
                        removed_size += target.stat().st_size
                        target.unlink()
                cover = self._cover_file(job)
                if cover is not None and cover.is_file():
                    with contextlib.suppress(OSError):
                        cover.unlink()
                self._remove_partials(job)
            else:
                self._remove_partials(job)
            self._queue.pop(jid, None)
            self._jobs.pop(jid, None)
            self._cover_locks.pop(jid, None)
            removed += 1
        if removed > 0:
            self._sync_work_group_labels()
            self._prune_empty_series_groups()
            self._persist()
            self._dispatch()
            if delete_file and job_ids:
                with contextlib.suppress(Exception):
                    from ..routers.companion import notify_vault_changed

                    notify_vault_changed([*job_ids, *[f"dl_{jid}" for jid in job_ids]])
        return {"status": "ok", "removed": removed, "removed_size": removed_size}


    def reveal(self, job_id: Optional[str] = None) -> None:
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        target: Path = DOWNLOAD_DIR
        if job_id:
            job = self._jobs.get(job_id)
            if job is None:
                raise LinkDownloadError("下载不存在或已被删除", status_code=404)
            if job.get("path"):
                candidate = DATA_HOME / str(job["path"])
                if candidate.exists():
                    target = candidate
        try:
            if sys.platform == "win32":
                if target.is_file():
                    subprocess.Popen(["explorer", "/select,", str(target)])
                else:
                    os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                if target.is_file():
                    subprocess.Popen(["open", "-R", str(target)])
                else:
                    subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
        except OSError as exc:
            raise LinkDownloadError("无法打开下载目录", detail=str(exc), status_code=500) from exc

    async def open_browser(self, url: str = "") -> Dict[str, Any]:
        return await self._sniffer.open_login_page(url)

    async def sniff_media(self, url: str):
        """给汽水音乐等无稳定接口的站点复用同一套浏览器嗅探。"""
        return await self._sniffer.capture(url)

    async def capture_audio(self, url: str, cancelled=None):
        """给音乐下载兜底：打开官方播放页，抓播放器实际使用的音频流。"""
        return await self._sniffer.capture_audio(url, cancelled)

    async def export_cookies(self) -> List[Dict[str, Any]]:
        """运行中浏览器上下文里的 cookie；磁盘库被锁时靠它读登录态。"""
        return await self._sniffer.export_cookies()

    async def shutdown(self) -> None:
        if self._watchdog is not None and not self._watchdog.done():
            self._watchdog.cancel()
        self._queue.clear()
        for job in self._jobs.values():
            if job.get("status") in ("downloading", "merging"):
                job["_cancel"] = True
        if self._tasks:
            await asyncio.wait(list(self._tasks.values()), timeout=6)
        await self._sniffer.close()


class LinkSniffer:
    """用真实浏览器加载页面，捕获响应里的视频/音频地址。

    整理任务开着浏览器时优先附着到那个实例（默认 9222 端口），直接复用它的登录态；
    没有运行中的整理浏览器时，用独立用户目录启动，窗口保留到空闲 5 分钟，
    登录一次后之后的解析都会复用。
    """

    def __init__(self) -> None:
        self._playwright = None
        self._browser = None
        self._context = None
        self._owns_context = True
        self._lock = asyncio.Lock()
        self._idle_task: Optional[asyncio.Task] = None
        self._login_watch: Optional[asyncio.Task] = None

    async def ensure_context(self, prefer_dedicated: bool = False):
        if self._context is not None:
            try:
                await asyncio.wait_for(self._context.cookies(), timeout=3)
                return self._context
            except Exception:  # noqa: BLE001
                utils.logger.info("[LinkSniffer] 现有浏览器上下文已失效，重新创建")
                await self.close()
        from tools.stealth_playwright import async_playwright

        if self._playwright is None:
            try:
                self._playwright = await asyncio.wait_for(
                    async_playwright().start(), timeout=BROWSER_LAUNCH_TIMEOUT
                )
            except Exception as exc:  # noqa: BLE001
                self._playwright = None
                raise LinkSniffError(f"无法启动浏览器驱动：{exc}") from exc
        if not prefer_dedicated and await self._attach_running():
            return self._context
        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        from .cdp_browser_detector import get_preferred_cdp_browser

        preferred_browser = get_preferred_cdp_browser()
        launch_kwargs: Dict[str, Any] = {
            "headless": bool(getattr(config, "CDP_HEADLESS", False)),
            "no_viewport": True,
            "args": [
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--mute-audio",
            ],
        }
        if preferred_browser and preferred_browser.get("executable_path"):
            launch_kwargs["executable_path"] = preferred_browser["executable_path"]
        else:
            launch_kwargs["channel"] = "chrome"

        try:
            context = await asyncio.wait_for(
                self._playwright.chromium.launch_persistent_context(
                    str(BROWSER_PROFILE_DIR),
                    **launch_kwargs,
                ),
                timeout=BROWSER_LAUNCH_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001
            # 驱动已经死掉时这里要么立刻报错、要么一直不返回。把坏句柄整个丢掉，
            # 让下一次解析重新起驱动，别让一次失败永久拖死后续所有解析。
            with contextlib.suppress(Exception):
                await self.close()
            raise LinkSniffError(f"无法启动浏览器：{exc}") from exc
        context.on("close", self._on_context_close)
        self._browser = None
        self._context = context
        self._owns_context = True
        utils.logger.info(f"[LinkSniffer] 嗅探浏览器已启动: {BROWSER_PROFILE_DIR}")
        return context

    async def _attach_running(self) -> bool:
        """附着到正在运行的整理浏览器；它带着 CDP 调试端口和已登录的 profile"""
        port = int(getattr(config, "CDP_DEBUG_PORT", 0) or 0)
        if not port or not _port_open(port):
            return False
        try:
            browser = await self._playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{port}", timeout=5000
            )
        except Exception as exc:  # noqa: BLE001
            utils.logger.info(f"[LinkSniffer] 附着整理浏览器失败，改用独立浏览器: {exc}")
            return False
        contexts = browser.contexts
        if not contexts:
            with contextlib.suppress(Exception):
                await browser.close()
            return False
        self._browser = browser
        self._context = contexts[0]
        self._owns_context = False
        utils.logger.info(f"[LinkSniffer] 已附着整理浏览器(端口 {port})，复用其登录态")
        return True

    def _on_context_close(self, *_args) -> None:
        self._context = None
        self._stop_login_watch()

    async def _context_has_youku_login(self, context) -> bool:
        try:
            cookies = await asyncio.wait_for(context.cookies(), timeout=5)
        except Exception:  # noqa: BLE001
            return False
        names = {
            str(cookie.get("name") or "")
            for cookie in cookies
            if "youku" in str(cookie.get("domain") or "")
        }
        # P_gck / disrd / __puus / login_index 游客会话也会下发，不能当登录判据。
        return bool(names & set(YOUKU_LOGIN_COOKIES))

    async def ensure_youku_context(self):
        """优酷要登录态：附着的整理浏览器里没有优酷登录 cookie 时，
        切回用户扫码用的专用登录 profile，否则登录态会被 attach 整个绕过"""
        context = await self.ensure_context()
        if self._owns_context or await self._context_has_youku_login(context):
            return context
        utils.logger.info("[LinkSniffer] 整理浏览器没有优酷登录态，切换到专用登录 profile")
        await self.close()
        return await self.ensure_context(prefer_dedicated=True)

    async def _context_has_qq_login(self, context) -> bool:
        try:
            cookies = await asyncio.wait_for(context.cookies(), timeout=5)
        except Exception:  # noqa: BLE001
            return False
        values: Dict[str, str] = {}
        for cookie in cookies:
            if "qq.com" not in str(cookie.get("domain") or "").lower():
                continue
            values[str(cookie.get("name") or "")] = str(cookie.get("value") or "")
        key = values.get("qqmusic_key") or values.get("qm_keyst") or ""
        uin = (values.get("uin") or values.get("wxuin") or "").strip("0")
        return bool(key and uin)

    async def ensure_qq_context(self):
        """QQ 音乐取会员曲目要登录态：附着的整理浏览器没有登录时，
        切回扫码用的专用登录 profile，和优酷同一套处理"""
        context = await self.ensure_context()
        if self._owns_context or await self._context_has_qq_login(context):
            return context
        utils.logger.info("[LinkSniffer] 整理浏览器没有 QQ 音乐登录态，切换到专用登录 profile")
        await self.close()
        return await self.ensure_context(prefer_dedicated=True)

    async def export_cookies(self) -> List[Dict[str, Any]]:
        """直接从运行中的上下文取 cookie。

        Chromium 运行时会独占锁住磁盘上的 Cookies 数据库，yt-dlp 复制失败就
        读不到登录态；内存里的 context.cookies() 不受影响。
        """
        context = self._context
        if context is None:
            return []
        try:
            cookies = await asyncio.wait_for(context.cookies(), timeout=5)
        except Exception:  # noqa: BLE001
            return []
        return [dict(item) for item in cookies if isinstance(item, dict)]

    async def open_login_page(self, url: str = "") -> Dict[str, Any]:
        """在真正承载登录态的那个浏览器里把页面打开，用户就地扫码即可。

        附着到整理浏览器时开在那边，独立启动时开在嗅探自己的窗口里；
        两种情况落盘的 cookie 之后每次解析都会自动带上。
        """
        context = await self.ensure_context()
        target = (url or "").strip()
        if target.startswith("www."):
            target = f"https://{target}"
        if target and not target.lower().startswith(("http://", "https://")):
            target = ""
        blank = next(
            (item for item in context.pages if item.url in ("about:blank", "")), None
        )
        page = blank if blank is not None else await context.new_page()
        if target:
            try:
                await page.goto(target, wait_until="domcontentloaded", timeout=30000)
            except Exception as exc:  # noqa: BLE001
                # 导航失败不能静默当成功：否则接口回 ok，用户却对着一个
                # about:blank 窗口扫码，还会以为是「关不掉的弹窗」。
                if (getattr(page, "url", "") or "") in ("", "about:blank"):
                    with contextlib.suppress(Exception):
                        await page.close()
                    # 自己起的浏览器连窗口一起收：留下一张空白页，用户看到的
                    # 就是「关不掉的弹窗」。附着来的整理浏览器不能碰。
                    if self._owns_context:
                        with contextlib.suppress(Exception):
                            await self.close()
                    raise LinkSniffError(
                        "登录页打不开，请检查网络或代理后重试"
                    ) from exc
        # 窗口可能开在应用后面，用户会以为没反应
        with contextlib.suppress(Exception):
            await page.bring_to_front()
        # 扫码要时间，别按空闲计时把窗口收掉；下一次解析会重新排程
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None
        landed = ""
        with contextlib.suppress(Exception):
            landed = page.url
        self._start_login_watch(context, landed or target)
        utils.logger.info(f"[LinkSniffer] 登录窗口已打开: {landed or target}")
        return {
            "status": "ok",
            "url": landed,
            "reused_crawler_browser": not self._owns_context,
        }

    @staticmethod
    def _login_marker(cookies: List[Dict[str, Any]], platform: str) -> str:
        """浏览器内存里的 Cookie 是否已经带上了该站的登录标记。"""
        meta = video_site_login.VIDEO_SITES.get(platform) or {}
        domain = str(meta.get("cookie_domain") or "")
        markers = set(meta.get("markers") or ())
        if not domain or not markers:
            return ""
        names = {
            str(cookie.get("name") or "")
            for cookie in cookies
            if domain in str(cookie.get("domain") or "")
        }
        hit = sorted(names & markers)
        return hit[0] if hit else ""

    async def _watch_login(self, context, platform: str) -> None:
        """登录窗口开着时轮询浏览器内存 Cookie。

        桌面浏览器运行期间独占 Cookies 库，磁盘校验读不到；不轮询的话用户
        扫完码界面还停在「已失效」，只能关掉窗口再点重新校验。
        """
        deadline = time.monotonic() + LOGIN_WATCH_SECONDS
        while time.monotonic() < deadline:
            try:
                cookies = await context.cookies()
            except Exception:  # noqa: BLE001 - 窗口被关掉就结束
                return
            marker = self._login_marker(cookies, platform)
            if marker:
                video_site_login.record_live_login(platform, marker)
                utils.logger.info(
                    f"[LinkSniffer] {platform} 登录态已在浏览器内确认（{marker}）"
                )
                return
            await asyncio.sleep(LOGIN_WATCH_INTERVAL)

    def _start_login_watch(self, context, url: str) -> None:
        platform = video_site_login.platform_for_url(url)
        if not platform:
            return
        self._stop_login_watch()
        self._login_watch = asyncio.create_task(self._watch_login(context, platform))

    def _stop_login_watch(self) -> None:
        watch = self._login_watch
        self._login_watch = None
        if watch is not None and not watch.done() and watch is not asyncio.current_task():
            watch.cancel()

    async def capture(
        self, url: str
    ) -> Tuple[List[SniffedMedia], List[Dict[str, Any]], str, Dict[str, str]]:
        async with self._lock:
            # 优酷的页面要登录才播正片，抓不到登录上下文就只会嗅到广告
            context = (
                await self.ensure_youku_context()
                if _youku_vid(url)
                else await self.ensure_context()
            )
            page = await context.new_page()
            found: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
            master_holder = [""]
            page_host = urlsplit(url).netloc.lower()
            page_id = _page_id_hint(url)
            json_tasks: List[asyncio.Task] = []
            # 每个接口单独收一桶：页面常会预取推荐内容的详情，混在一起会把别人的视频
            # 也算成这个页面的下载项。优先用 URL 里带本页 ID 的那一桶。
            json_buckets: List[
                Tuple[int, List[Tuple[str, Dict[str, Any]]], Dict[str, str], str]
            ] = []
            # 播放器真正拉过的分片所属剧集 ID：页面内嵌清单按它过滤，别收推荐位
            played_refs: List[str] = []

            def on_json_response(response) -> None:
                # Flutter / SPA 播放器把 m3u8 放在接口 JSON 里，页面本身从不请求媒体地址，
                # 只靠 response 嗅探会一无所获。
                try:
                    if response.request.resource_type not in ("xhr", "fetch"):
                        return
                    if "json" not in str(response.headers.get("content-type") or "").lower():
                        return
                    host = urlsplit(response.url).netloc.lower()
                    if not _same_site(host, page_host):
                        return
                    bucket: List[Tuple[str, Dict[str, Any]]] = []
                    hint: Dict[str, str] = {}
                    priority = 1 if page_id and page_id in re.findall(r"\d+", response.url) else 0
                    json_buckets.append((priority, bucket, hint, response.url))
                    json_tasks.append(
                        asyncio.create_task(_collect_json_media(response, bucket, hint))
                    )
                except Exception:  # noqa: BLE001 - 事件回调不能抛
                    pass

            def on_response(response) -> None:
                try:
                    if not master_holder[0]:
                        master_holder[0] = _decode_master_from_url(response.url)
                    content_type = str(response.headers.get("content-type") or "").lower()
                    path = response.url.split("?", 1)[0].lower()
                    if content_type.startswith("video/mp2t") or path.endswith((".ts", ".m4s")):
                        for ref in _episode_refs(response.url):
                            if ref not in played_refs:
                                played_refs.append(ref)
                    if _should_skip_page_like(response.url, url, response.headers):
                        return
                    media = _classify_response(
                        response.url, response.headers, response.request.resource_type
                    )
                    if media and response.url not in found:
                        media["url"] = response.url
                        found[response.url] = media
                except Exception:  # noqa: BLE001 - 事件回调不能抛
                    pass

            page.on("response", on_response)
            page.on("response", on_json_response)
            user_agent = ""
            page_meta = {"title": "", "image": ""}
            player_empty = False
            keep_page = False
            goto_error: Optional[Exception] = None
            try:
                try:
                    await page.goto(
                        url, wait_until="domcontentloaded", timeout=PAGE_GOTO_TIMEOUT
                    )
                except Exception as exc:  # noqa: BLE001
                    # 纯前端站点永远不触发 domcontentloaded，goto 必然超时，但页面内容早就在
                    # 加载、响应也已经抓到了（实测这个站超时时已收到 20 多条详情/播放接口）。
                    # 所以这里不判死，记下来继续嗅探；真抓不到东西时下面再按失败上报。
                    goto_error = exc
                    utils.logger.info(
                        f"[LinkSniffer] 未等到 domcontentloaded（{type(exc).__name__}），"
                        "继续按已抓到的响应嗅探"
                    )
                await page.wait_for_timeout(4500)
                if "_____tmd_____/punish" in page.url:
                    keep_page = True
                    if self._idle_task is not None and not self._idle_task.done():
                        self._idle_task.cancel()
                    self._idle_task = None
                    raise LinkVerifyRequired(
                        "页面被站点的人机验证拦截，请在弹出的浏览器窗口完成验证后重试。"
                    )
                for _ in range(2):
                    with contextlib.suppress(Exception):
                        await page.mouse.wheel(0, 1800)
                    await page.wait_for_timeout(1600)
                with contextlib.suppress(Exception):
                    # 只读元素真正声明过的 src：src 缺失 / 为空 / 为 "." 时，
                    # el.src 会被浏览器解析成文档 URL 或父目录，那是页面不是视频。
                    player_state = await page.evaluate(
                        """() => {
                            const els = Array.from(document.querySelectorAll('video, audio'));
                            return {
                                count: els.length,
                                sources: els.map((el) => {
                                    const declared = el.getAttribute('src') || '';
                                    if (!declared.trim() || declared.trim() === '.') return '';
                                    return el.currentSrc || el.src || '';
                                }).filter((src) => src.startsWith('http'))
                            };
                        }"""
                    )
                    if isinstance(player_state, dict):
                        sources = player_state.get("sources") or []
                        usable = [
                            str(src)
                            for src in sources
                            if not _is_page_like_media_url(str(src), url)
                        ]
                        if player_state.get("count") and not sources:
                            player_empty = True
                        elif sources and not usable:
                            player_empty = True
                        for source in usable:
                            media = _classify_response(source, {}, "media")
                            if media and source not in found:
                                media["url"] = source
                                found[source] = media
                with contextlib.suppress(Exception):
                    user_agent = str(await page.evaluate("navigator.userAgent") or "")
                with contextlib.suppress(Exception):
                    meta = await page.evaluate(
                        """() => {
                            const og = document.querySelector('meta[property="og:image"]');
                            return {
                                title: document.title || '',
                                image: og ? (og.content || '') : '',
                            };
                        }"""
                    )
                    if isinstance(meta, dict):
                        # 用 update 而不是整体替换：page_meta 里还带着播放器现场标志
                        page_meta["title"] = str(meta.get("title") or "")
                        page_meta["image"] = str(meta.get("image") or "")
                # MSE 播放器只拉分片、从不请求清单，主清单地址只内嵌在页面 HTML / RSC
                # 载荷里。扫源码补一遍，校验返回 #EXTM3U 才收；页面里还内嵌着推荐位的
                # 清单，按「播放器实际拉过的剧集 ID」过滤，只留当前这集。
                with contextlib.suppress(Exception):
                    html_text = str(
                        await page.evaluate("() => document.documentElement.innerHTML")
                        or ""
                    )
                    anchors = list(played_refs)
                    if not anchors:
                        # 播放器没起播（自动播放被拦）时，用页面里最先出现的剧集 ID
                        anchors = _episode_refs(html_text)[:3]
                    for candidate in _m3u8_urls_in_text(html_text):
                        if candidate in found:
                            continue
                        playlist = ""
                        with contextlib.suppress(Exception):
                            probe = await context.request.get(candidate, timeout=6000)
                            if probe.ok:
                                playlist = await probe.text()
                        if "#EXTM3U" not in playlist:
                            continue
                        if anchors and not await self._playlist_matches(
                            context, playlist, candidate, set(anchors)
                        ):
                            continue
                        found[candidate] = {"kind": "hls"}
                # JSON 响应体是异步读取的，必须在关页前收齐，否则会读到已释放的响应
                if json_tasks:
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(
                            asyncio.gather(*json_tasks, return_exceptions=True),
                            timeout=JSON_GATHER_TIMEOUT,
                        )
                # 页面自己跳转会让个别响应体读不到，本页详情接口空手而归时补一次请求；
                # 否则会退到推荐位的详情，把别的剧当成这个页面的内容。
                for priority, entries, hint, resp_url in json_buckets:
                    if not priority or entries:
                        continue
                    text = ""
                    with contextlib.suppress(Exception):
                        retry = await context.request.get(resp_url, timeout=8000)
                        if retry.ok:
                            text = await retry.text()
                    if text:
                        with contextlib.suppress(Exception):
                            _parse_json_media_text(text, entries, hint)
                usable = [bucket for bucket in json_buckets if bucket[1]]
                matched = [bucket for bucket in usable if bucket[0]]
                # 有本页 ID 的接口却拿不到地址时，宁可报解析失败，也不能拿推荐位的别家短剧充数
                preferred = matched or (
                    [] if any(bucket[0] for bucket in json_buckets) else usable
                )
                if preferred:
                    _priority, entries, hint, _resp_url = max(
                        preferred, key=lambda bucket: len(bucket[1])
                    )
                    for media_url, episode in entries:
                        if media_url in found:
                            continue
                        media = _classify_response(media_url, {}, "media")
                        if media:
                            media["url"] = media_url
                            if episode:
                                media["episode"] = episode
                            found[media_url] = media
                    # 分集标题只有详情接口里有，页面标题常常只是站点名
                    if hint.get("title"):
                        page_meta["title"] = hint["title"]
            finally:
                if not keep_page:
                    with contextlib.suppress(Exception):
                        await page.close()

            cookies: List[Dict[str, Any]] = []
            with contextlib.suppress(Exception):
                cookies = await context.cookies()

            # 页面压根没打开（域名解析失败、连接被重置等）且一条媒体都没抓到，才按失败算；
            # 打开慢但抓到了东西的，照常往下走。
            if goto_error is not None and not found:
                raise LinkSniffError(f"页面打不开：{goto_error}") from goto_error

            utils.logger.info(
                f"[LinkSniffer] 捕获 {len(found)} 个媒体地址，主清单 {len(master_holder[0])} 字符"
            )
            items = await self._build_items(context, found, master_holder[0])
            utils.logger.info(f"[LinkSniffer] 生成 {len(items)} 个下载选项")
            if player_empty:
                page_meta["empty_player"] = "1"
            self._schedule_idle_close()
            return items, cookies, user_agent, page_meta

    def _capture_page(self, context):
        """取流用哪个页面。

        自己启动的专用浏览器自带一个 about:blank 页；复用它，窗口里就不会多
        出一个空白标签。附着到用户的整理浏览器时不抢人家的空白标签。
        """
        if not self._owns_context:
            return None
        for item in context.pages:
            if (getattr(item, "url", "") or "") in ("about:blank", ""):
                return item
        return None

    async def _release_capture_context(self) -> None:
        """取流结束后怎么收尾。

        临时启动的浏览器直接关掉：留着要空闲 5 分钟，用户会看到一个
        about:blank 窗口；手动关掉反而让下一次取流重新起一个，像「关不掉」。
        附着来的整理浏览器不能关，只按空闲计时收。
        """
        if self._owns_context:
            await self.close()
        else:
            self._schedule_idle_close()

    async def capture_audio(
        self,
        page_url: str,
        cancelled: Optional[Callable[[], bool]] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], str, Dict[str, Any]]:
        """打开官方播放页并触发播放，抓播放器自己请求的音频地址。

        歌曲详情页点「播放」会另开官方播放器窗口，音频请求在那边；窗口里的
        vkey 只对当前登录账号有效，账号没有播放权限时播放器根本不发音频请求，
        返回空列表。全程走真实浏览器与真实点击，不伪造签名。
        """
        async with self._lock:
            context = await self.ensure_qq_context()
            # 自己启动的专用浏览器自带一个 about:blank 页：复用它，别在窗口里
            # 再留一个空白标签（那正是用户看到的「关不掉的框」）。
            page = self._capture_page(context)
            if page is None:
                page = await context.new_page()
            found: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
            purl_tasks: List[asyncio.Task] = []
            popups: List[Any] = []
            trial_seen = [False]
            match = re.search(r"/songDetail/([0-9A-Za-z]+)", page_url or "")
            song_mid = match.group(1) if match else ""

            def remember(url: str, headers: Dict[str, str], size: int = 0) -> None:
                target = _normalize_audio_url(url)
                if not target or target in found:
                    return
                if _is_trial_stream(target):
                    trial_seen[0] = True
                    return
                if not _looks_like_audio(target, ""):
                    return
                found[target] = {
                    "url": target,
                    "headers": {
                        key: value
                        for key, value in (headers or {}).items()
                        if key.lower()
                        in ("user-agent", "referer", "origin", "accept", "accept-language")
                    },
                    "size": max(0, int(size or 0)),
                }

            def on_response(response) -> None:
                try:
                    content_type = str(response.headers.get("content-type") or "")
                    if not _looks_like_audio(response.url, content_type):
                        return
                    try:
                        size = int(response.headers.get("content-length") or 0)
                    except (TypeError, ValueError):
                        size = 0
                    remember(response.url, dict(response.request.headers), size)
                except Exception:  # noqa: BLE001 - 事件回调不能抛
                    pass

            def on_musicu(response) -> None:
                try:
                    if response.request.resource_type not in ("xhr", "fetch"):
                        return
                    lowered = response.url.lower()
                    if "musicu.fcg" not in lowered and "getvkey" not in lowered:
                        return
                    purl_tasks.append(
                        asyncio.create_task(_collect_qqm_audio(response, song_mid, remember))
                    )
                except Exception:  # noqa: BLE001 - 事件回调不能抛
                    pass

            def watch(target) -> None:
                target.on("response", on_response)
                target.on("response", on_musicu)

            async def on_new_page(new_page) -> None:
                # 整理浏览器里用户自己开的新标签不能算进来，只认本页弹出的播放器
                try:
                    opener = await new_page.opener()
                except Exception:  # noqa: BLE001
                    opener = None
                if opener is not None and opener is not page:
                    return
                if opener is None:
                    return
                popups.append(new_page)
                watch(new_page)

            watch(page)
            context.on("page", on_new_page)
            user_agent = ""
            page_meta = {"title": "", "image": ""}
            try:
                with contextlib.suppress(Exception):
                    await page.goto(
                        page_url, wait_until="domcontentloaded", timeout=PAGE_GOTO_TIMEOUT
                    )
                await page.wait_for_timeout(2500)
                clicked = await _click_first(page, _QQMUSIC_SONG_PLAY_SELECTORS)
                if not clicked:
                    with contextlib.suppress(Exception):
                        await page.evaluate(_QQMUSIC_PLAY_SCRIPT)
                deadline = time.monotonic() + 18.0
                retried_player = False
                while time.monotonic() < deadline and not found and not trial_seen[0]:
                    if cancelled is not None and cancelled():
                        break
                    # 播放器窗口被无头/自动播放策略挡住时，补一次真实点击
                    if not retried_player and time.monotonic() > deadline - 9.0:
                        retried_player = True
                        for popup in list(popups):
                            if await _qqmusic_playing(popup) is False:
                                await _click_first(popup, _QQMUSIC_PLAYER_PLAY_SELECTORS)
                    await page.wait_for_timeout(500)
                if purl_tasks:
                    await asyncio.gather(*purl_tasks, return_exceptions=True)
                # 账号没权限时播放器只给 30 秒试听，时长比整曲短，交给调用方据此判权限
                duration = 0.0
                duration_deadline = time.monotonic() + (3.0 if found else 0.0)
                while True:
                    for target in [*popups, page]:
                        try:
                            state = await target.evaluate(
                                """() => {
                                    const audio = document.querySelector('audio');
                                    const value = audio ? audio.duration : 0;
                                    return {
                                        duration: Number.isFinite(value) ? value : 0,
                                        text: document.body ? document.body.innerText.slice(0, 4000) : '',
                                    };
                                }"""
                            )
                        except Exception:  # noqa: BLE001
                            state = {}
                        value = (state or {}).get("duration") or 0
                        # 新播放器把音频放在 WebAudio 里，audio.duration 常为 NaN，
                        # 退回读进度条上的「当前 / 总时长」
                        for clock in re.finditer(
                            r"\d{1,2}:\d{2}\s*/\s*(\d{1,2}):(\d{2})",
                            str((state or {}).get("text") or ""),
                        ):
                            seconds = int(clock.group(1)) * 60 + int(clock.group(2))
                            value = max(value, seconds)
                        if isinstance(value, (int, float)) and value > duration:
                            duration = float(value)
                    if duration or time.monotonic() >= duration_deadline:
                        break
                    if cancelled is not None and cancelled():
                        break
                    await page.wait_for_timeout(400)
                if duration:
                    page_meta["duration"] = round(duration, 2)
                with contextlib.suppress(Exception):
                    user_agent = str(await page.evaluate("navigator.userAgent") or "")
                with contextlib.suppress(Exception):
                    meta = await page.evaluate(
                        """() => {
                            const og = document.querySelector('meta[property="og:image"]');
                            return {
                                title: document.title || '',
                                image: og ? (og.content || '') : '',
                            };
                        }"""
                    )
                    if isinstance(meta, dict):
                        # 保留上面探测到的 duration，只补标题与封面
                        page_meta["title"] = str(meta.get("title") or "")
                        page_meta["image"] = str(meta.get("image") or "")
            finally:
                with contextlib.suppress(Exception):
                    context.remove_listener("page", on_new_page)
                for target in [*popups, page]:
                    with contextlib.suppress(Exception):
                        await target.close()
            cookies: List[Dict[str, Any]] = []
            with contextlib.suppress(Exception):
                cookies = await context.cookies()
            await self._release_capture_context()
            items = sorted(found.values(), key=lambda item: -(item.get("size") or 0))
            utils.logger.info(f"[LinkSniffer] 官方播放器捕获 {len(items)} 个音频地址")
            return items, cookies, user_agent, page_meta

    async def _build_items(
        self,
        context,
        found: "OrderedDict[str, Dict[str, Any]]",
        master_text: str = "",
    ) -> List[SniffedMedia]:
        if master_text:
            embedded = _parse_hls_variants(master_text, "https://v.youku.com/")
            if embedded:
                return _master_items(embedded)
        hls_entries = [
            url for url, media in found.items() if (media.get("kind") or "") == "hls"
        ]
        texts = await asyncio.gather(
            *(self._read_playlist(context, url) for url in hls_entries)
        ) if hls_entries else []

        masters: List[List[Dict[str, Any]]] = []
        media_heights: Dict[str, Optional[int]] = {}
        for url, text in zip(hls_entries, texts):
            variants = _parse_hls_variants(text, url)
            if variants:
                masters.append(variants)
            else:
                media_heights[url] = _max_hls_height(text)

        items: List[SniffedMedia] = []
        if masters:
            merged = [variant for variants in masters for variant in variants]
            merged = await self._finalize_hls_variants(context, merged)
            return _master_items(merged)

        for index, (media_url, media) in enumerate(found.items()):
            if len(items) >= 12:
                break
            kind = media.get("kind") or "direct"
            height = media.get("height")
            episode = media.get("episode") if isinstance(media.get("episode"), dict) else {}
            episode_index = episode.get("index") if isinstance(episode.get("index"), int) else None
            episode_title = str(episode.get("title") or "").strip()
            if kind == "hls":
                height = media_heights.get(media_url) or episode.get("height")
            name = _display_name(media_url, kind)
            if kind == "direct":
                label = f"{height}p · 直接文件" if height else "直接文件"
                media_kind = "direct"
                fmt = _MEDIA_SUFFIXES.get(Path(urlsplit(media_url).path).suffix.lower(), "MP4")
                merge = False
            else:
                head = f"第{episode_index}集" if episode_index else episode_title
                label = f"{head} · {height}p · 分片流" if head and height else (
                    f"{head} · 分片流" if head else f"{height}p · 分片流" if height else "分片流"
                )
                media_kind = "stream"
                fmt = "HLS" if kind == "hls" else "DASH"
                merge = True
                if head:
                    name = _safe_name(episode_title or head, "episode") + (
                        ".m3u8" if kind == "hls" else ".mpd"
                    )
            items.append(
                SniffedMedia(
                    id=f"s{index}",
                    url=media_url,
                    name=name,
                    kind=media_kind,
                    label=label,
                    size=media.get("size"),
                    format=fmt,
                    merge=merge,
                )
            )
        items = _pair_split_audio_tracks(items, found)
        items.sort(key=lambda item: (item.kind != "stream", -(item.size or 0)))
        return items

    async def _read_playlist(self, context, media_url: str) -> str:
        try:
            response = await context.request.get(media_url, timeout=8000)
            if response.ok:
                return await response.text()
        except Exception:  # noqa: BLE001
            pass
        return ""

    async def _playlist_matches(
        self, context, text: str, base_url: str, anchors: set
    ) -> bool:
        """页面内嵌清单是不是当前这一集的。

        主清单本身不带剧集对象 ID，要看它第一个变体的分片地址；两边都读不到
        剧集 ID 时无法判断，按「照收」处理（不能因为缺线索把正常站点打死）。
        """
        refs = set(_episode_refs(text))
        if refs:
            return bool(refs & anchors)
        first_variant = _first_media_segment(text)
        if not first_variant:
            return True
        variant_url = urljoin(base_url, first_variant)
        variant_text = await self._read_playlist(context, variant_url)
        variant_refs = set(_episode_refs(variant_text))
        if not variant_refs:
            return True
        return bool(variant_refs & anchors)

    async def _finalize_hls_variants(
        self, context, variants: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """按分片路径校正清晰度标签，并把「不同名字、同一路码流」的变体并掉。

        有的站主清单声明 ``RESOLUTION=1280x720``、文件名写 ``1080p.m3u8``，
        实际四个变体全部指向同一条 ``480p_low``。标签只有跟分片路径一致才可信，
        合并后也不会出现两个下载项其实同一份内容。
        """
        if len(variants) < 2:
            return variants
        head, tail = variants[:6], variants[6:]
        texts = await asyncio.gather(
            *(self._read_playlist(context, variant["url"]) for variant in head)
        )
        kept: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        for variant, text in zip(head, texts):
            path, height = _rendition_of_segment(_first_media_segment(text))
            probe = dict(variant)
            if height:
                probe["height"] = height
                # 展示名跟分片实际编码对齐：文件名写 1080p、内容却是 480p 时，
                # 标题栏再写 1080p 会让人以为下到了假画质
                probe["name"] = f"{height}p.m3u8"
            key = path or variant["url"]
            current = kept.get(key)
            if current is None or int(probe.get("bandwidth") or 0) >= int(
                current.get("bandwidth") or 0
            ):
                kept[key] = probe
        return list(kept.values()) + tail

    async def youku_streams(
        self, page_url: str
    ) -> Tuple[List[SniffedMedia], Dict[str, str], List[Dict[str, Any]], str]:
        """优酷的 ups 接口直接给出全部清晰度，不用打开播放页(避免被验证码拦)"""
        vid = _youku_vid(page_url)
        if not vid:
            return [], {}, [], ""
        async with self._lock:
            context = await self.ensure_youku_context()
            payload: Any = None
            cookies: List[Dict[str, Any]] = []
            with contextlib.suppress(Exception):
                cookies = await context.cookies()
            profile_cna = next(
                (
                    str(cookie.get("value") or "")
                    for cookie in cookies
                    if cookie.get("name") == "cna"
                    and "youku" in str(cookie.get("domain") or "")
                ),
                "",
            )
            try:
                cna = ""
                with contextlib.suppress(Exception):
                    probe = await context.request.get(
                        "https://log.mmstat.com/eg.js",
                        headers={"Referer": page_url},
                        timeout=8000,
                    )
                    cna = str(probe.headers.get("etag") or "").strip('"')
                response = await context.request.get(
                    "https://ups.youku.com/ups/get.json",
                    params={
                        "vid": vid,
                        "ccode": "0564",
                        "client_ip": "192.168.1.1",
                        "utid": cna or profile_cna,
                        "client_ts": str(time.time() / 1000),
                    },
                    headers={"Referer": page_url},
                    timeout=12000,
                )
                if response.ok:
                    payload = await response.json()
            except Exception as exc:  # noqa: BLE001
                utils.logger.info(f"[LinkSniffer] 优酷清晰度接口失败: {exc}")
            if not _youku_has_streams(payload):
                # 直连 ups/get.json 会被优酷风控判成自动化（-6004「限制播放」），
                # 同一账号在播放页里却正常播放：改截播放器自己的签名取流结果。
                utils.logger.info(
                    "[LinkSniffer] 优酷直连接口不可用，改用播放页签名取流"
                )
                fallback = None
                with contextlib.suppress(Exception):
                    # 整段再兜一层时限：页面卡死时宁可放弃这次回退，也不能占着
                    # 取流锁让整个下载 / 页面一直「加载中」
                    fallback = await asyncio.wait_for(
                        self._youku_page_payload(context, page_url), timeout=40
                    )
                if fallback is not None:
                    payload = {"data": fallback}
            self._schedule_idle_close()

        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return [], {}, cookies, ""
        error = data.get("error")
        if isinstance(error, dict) and error.get("code"):
            note = str(error.get("note") or "")
            utils.logger.info(f"[LinkSniffer] 优酷清晰度接口返回错误: {note or error}")
            return [], {}, cookies, note

        video = data.get("video")
        meta = {
            "title": str(video.get("title") or "") if isinstance(video, dict) else "",
            "image": str(video.get("logo") or "") if isinstance(video, dict) else "",
        }

        by_height: Dict[int, Dict[str, Any]] = {}
        for stream in data.get("stream") or []:
            if not isinstance(stream, dict) or stream.get("channel_type") == "tail":
                continue
            media_url = str(stream.get("m3u8_url") or "")
            # 清单里还有把主清单正文直接塞进 m3u8_url 的条目，不是可下载地址
            if not media_url.startswith("http"):
                continue
            raw_height = stream.get("height")
            height = int(raw_height) if isinstance(raw_height, (int, float)) and raw_height else 0
            size = _int_size(stream.get("size")) or 0
            current = by_height.get(height)
            if current is None or size > current["size"]:
                by_height[height] = {"url": media_url, "size": size}

        ranked = sorted(by_height.items(), key=lambda item: -item[0])
        if not ranked:
            utils.logger.info("[LinkSniffer] 优酷接口没有返回清晰度")
            return [], meta, cookies, ""

        # 地址里的 duration 是整集时长，播放列表实际时长却可能只有试看那几分钟。
        # 两者对不上说明这次请求没有会员登录态，不能把试看当正片交给下载器。
        declared = [
            _int_size((parse_qs(urlsplit(entry["url"]).query).get("duration") or [""])[0]) or 0
            for _, entry in ranked
        ]
        seconds = await asyncio.gather(
            *[
                self._playlist_seconds(context, entry["url"], page_url)
                for _, entry in ranked
            ]
        )
        full: List[Tuple[int, Dict[str, Any]]] = []
        previews: List[Tuple[int, float, int]] = []
        for (height, entry), total, actual in zip(ranked, declared, seconds):
            if (
                total
                and actual
                and total - actual > YOUKU_PREVIEW_MIN_GAP
                and actual < total * YOUKU_PREVIEW_RATIO
            ):
                previews.append((height, actual, total))
            else:
                full.append((height, entry))

        if previews and not full:
            _, actual, total = previews[0]
            note = (
                f"{YOUKU_PREVIEW_NOTE}（{_mmss(actual)} / 共 {_mmss(total)}），"
                "浏览器里的优酷账号没有会员权限（未登录或不是会员）。"
                "请到「平台配置 → 优酷」重新登录会员账号后再试。"
            )
            utils.logger.info(f"[LinkSniffer] {note}")
            return [], meta, cookies, note
        if previews:
            utils.logger.info(f"[LinkSniffer] 优酷跳过 {len(previews)} 条试看清晰度")

        items = [
            SniffedMedia(
                id=f"s{index}",
                url=entry["url"],
                name=_display_name(entry["url"], "hls"),
                kind="stream",
                label=f"{height}p · HLS" if height else "HLS 流",
                format="HLS",
                merge=True,
                size=entry["size"] or None,
            )
            for index, (height, entry) in enumerate(full)
        ]
        utils.logger.info(f"[LinkSniffer] 优酷接口返回 {len(items)} 个清晰度")
        return items[:12], meta, cookies, ""

    async def _youku_page_payload(
        self, context, page_url: str
    ) -> Optional[Dict[str, Any]]:
        """截获优酷播放页里播放器自己的签名取流结果。

        播放器走带签名的 ``mtop.youku.play.ups.appinfo.get``；签名参数（ckey 等）
        由页内安全 SDK 生成，没法在页面外重放，所以只等它这次响应。

        这一步会真的开一个标签页，页面自己还可能弹登录 / 广告窗，所以打开前
        记下已有页面、结束时把这次新出现的页面全部关掉；导航与关闭都有时限，
        页面卡在加载也不能把取流锁一直占着（否则界面一直「加载中」）。
        """
        holder: Dict[str, Any] = {}
        before = {id(item) for item in context.pages}
        opened: List[Any] = []

        def track_page(item) -> None:
            if id(item) not in before:
                opened.append(item)

        def on_response(response) -> None:
            try:
                if "ups.appinfo.get" in response.url and "task" not in holder:
                    holder["task"] = asyncio.create_task(_read_mtop_data(response))
            except Exception:  # noqa: BLE001 - 事件回调不能抛
                pass

        context.on("page", track_page)
        page = await context.new_page()
        track_page(page)
        page.on("response", on_response)
        try:
            with contextlib.suppress(Exception):
                # 背景标签页不要出声：会员账号在附着的整理浏览器里打开也会自动播
                await page.add_init_script(
                    "document.addEventListener('play', (event) => {"
                    " try { event.target.muted = true; } catch (_) {} }, true);"
                )
            with contextlib.suppress(Exception):
                # 只等到导航提交，DOM 与播放器初始化交给下面的响应等待
                await asyncio.wait_for(
                    page.goto(
                        page_url, wait_until="commit", timeout=YOUKU_NAV_TIMEOUT_MS
                    ),
                    timeout=YOUKU_NAV_TIMEOUT_MS / 1000 + 2,
                )
            deadline = time.monotonic() + YOUKU_PLAYER_WAIT_SEC
            while "task" not in holder and time.monotonic() < deadline:
                await page.wait_for_timeout(300)
            task = holder.get("task")
            if task is None:
                utils.logger.info("[LinkSniffer] 播放页没有发出签名取流请求")
                return None
            data = await task
            if isinstance(data, dict) and data.get("stream"):
                return data
            utils.logger.info("[LinkSniffer] 播放页签名取流没有返回清晰度")
            return None
        except Exception as exc:  # noqa: BLE001
            utils.logger.info(f"[LinkSniffer] 播放页签名取流失效: {exc}")
            return None
        finally:
            with contextlib.suppress(Exception):
                context.remove_listener("page", track_page)
            for target in dict.fromkeys(opened):
                await self._close_page_quietly(context, target)

    @staticmethod
    async def _close_page_quietly(context, page) -> None:
        """先停掉还在加载的请求，再限时关页：优酷页卡住时 close() 会一直不返回。"""
        with contextlib.suppress(Exception):
            session = await asyncio.wait_for(context.new_cdp_session(page), timeout=3)
            await asyncio.wait_for(session.send("Page.stopLoading"), timeout=3)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(page.close(run_before_unload=False), timeout=5)

    @staticmethod
    async def _playlist_seconds(context, media_url: str, referer: str) -> float:
        try:
            response = await context.request.get(
                media_url, headers={"Referer": referer}, timeout=8000
            )
            if not response.ok:
                return 0.0
            return _hls_seconds(await response.text())
        except Exception:  # noqa: BLE001 - 读不到清单就按「不知道」处理，不据此拦
            return 0.0

    def _schedule_idle_close(self) -> None:
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = asyncio.create_task(self._idle_close())

    async def _idle_close(self) -> None:
        try:
            await asyncio.sleep(SNIFF_IDLE_SECONDS)
        except asyncio.CancelledError:
            return
        await self.close()

    async def close(self) -> None:
        # 空闲关闭就是从 _idle_close 里调进来的，此时 _idle_task 就是当前任务。
        # 取消它等于把 close() 自己打断：CancelledError 是 BaseException，
        # 下面的 suppress(Exception) 接不住，清理会半途而废，_playwright 留在坏状态，
        # 之后每次解析都卡在启动浏览器上（界面表现为「页面加载超时」）。
        idle = self._idle_task
        self._idle_task = None
        if idle is not None and not idle.done() and idle is not asyncio.current_task():
            idle.cancel()
        self._stop_login_watch()
        context = self._context
        browser = self._browser
        owns_context = self._owns_context
        self._context = None
        self._browser = None
        self._owns_context = True
        try:
            if owns_context and context is not None:
                # 外部被杀掉的浏览器，context.close() 可能永远不返回，必须有限时
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(context.close(), timeout=10)
            elif browser is not None:
                # 只断开 CDP 连接，不能把整理任务正在用的浏览器关掉
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(browser.close(), timeout=10)
        finally:
            # 先摘引用再停驱动：即使外层正在取消，也不会留下「句柄还在、浏览器已死」，
            # shield 保证 stop() 在取消后仍能跑完，不留下孤儿 node 进程。
            playwright, self._playwright = self._playwright, None
            if playwright is not None:
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(playwright.stop()), timeout=10)


def _port_open(port: int) -> bool:
    with contextlib.suppress(OSError):
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    return False


def _looks_like_audio(url: str, content_type: str = "") -> bool:
    try:
        parsed = urlsplit(url or "")
    except ValueError:
        return False
    if "qqmusic" in (parsed.hostname or "").lower():
        return Path(parsed.path.lower()).suffix in _MUSIC_SUFFIXES
    if Path(parsed.path.lower()).suffix in _MUSIC_SUFFIXES:
        return True
    return (content_type or "").lower().startswith("audio/")


def _is_trial_stream(url: str) -> bool:
    """QQ 音乐没给播放权限时，播放器只请求 RS0x 开头的试听片段"""
    try:
        name = Path(urlsplit(url or "").path).name.upper()
    except ValueError:
        return False
    return name.startswith(("RS01", "RS02", "RS03"))


def _normalize_audio_url(url: str) -> str:
    """播放器返回的 purl 有时只有文件名，补齐成可直接下载的地址"""
    value = (url or "").strip()
    if not value:
        return ""
    if value.startswith("//"):
        return f"https:{value}"
    if value.startswith("http://"):
        return f"https://{value[7:]}"
    if value.startswith("https://"):
        return value
    if value.startswith("/"):
        return f"https://isure.stream.qqmusic.qq.com{value}"
    head = value.split("/", 1)[0]
    if "." in head:
        return f"https://{value}"
    return f"https://isure.stream.qqmusic.qq.com/{value}"


def _qqm_purls(node: Any, song_mid: str) -> List[str]:
    matched: List[str] = []
    other: List[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            purl = item.get("purl")
            if isinstance(purl, str) and purl:
                mid = str(item.get("songmid") or item.get("mid") or "")
                if song_mid and mid == song_mid:
                    matched.append(purl)
                elif not song_mid or not mid:
                    other.append(purl)
            for value in item.values():
                walk(value)
        elif isinstance(item, list):
            for value in item:
                walk(value)

    walk(node)
    return matched or other


async def _collect_qqm_audio(
    response, song_mid: str, remember: Callable[[str, Dict[str, str], int], None]
) -> None:
    try:
        data = await response.json()
    except Exception:  # noqa: BLE001 - 响应体读不到就交给媒体请求嗅探
        return
    headers: Dict[str, str] = {}
    with contextlib.suppress(Exception):
        headers = dict(response.request.headers)
    for purl in _qqm_purls(data, song_mid):
        remember(purl, headers, 0)


_QQMUSIC_SONG_PLAY_SELECTORS = (
    ".song_detail a.mod_btn_green",
    "a.mod_btn_green",
    ".song_detail .btn__play",
    "[class*='btn__play']",
    "[class*='play_btn']",
    "a[title='播放']",
    "button[title='播放']",
)
_QQMUSIC_PLAYER_PLAY_SELECTORS = (
    "a.btn_big_play",
    "[class*='btn_big_play']",
    "a.list_menu__play",
)


async def _click_first(page, selectors: Tuple[str, ...], timeout: float = 2500) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if await locator.count() == 0:
                continue
            await locator.click(timeout=timeout)
            return True
        except Exception:  # noqa: BLE001 - 换下一个选择器
            continue
    return False


async def _qqmusic_playing(page) -> Optional[bool]:
    with contextlib.suppress(Exception):
        return bool(
            await page.evaluate(
                "() => { const audio = document.querySelector('audio');"
                " return !!audio && !audio.paused; }"
            )
        )
    return None


def _parse_hls_variants(text: str, base_url: str) -> List[Dict[str, Any]]:
    """主清单里每个 EXT-X-STREAM-INF 是一个清晰度；同一高度只留码率最高的一条"""
    if not text or "#EXT-X-STREAM-INF" not in text:
        return []
    lines = [line.strip() for line in text.splitlines()]
    by_height: Dict[int, Dict[str, Any]] = {}
    for index, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF:"):
            continue
        attrs = line[len("#EXT-X-STREAM-INF:") :]
        resolution = re.search(r"RESOLUTION=\d+x(\d+)", attrs)
        if resolution is None:
            resolution = re.search(r"(?:RESOLU|HEIGHT)=(\d+)", attrs)
        bandwidth = re.search(r"BANDWIDTH=(\d+)", attrs)
        uri = ""
        for candidate in lines[index + 1 :]:
            if candidate and not candidate.startswith("#"):
                uri = candidate
                break
        if not uri:
            continue
        height = int(resolution.group(1)) if resolution else 0
        bitrate = int(bandwidth.group(1)) if bandwidth else 0
        current = by_height.get(height)
        if current is None or bitrate > current["bandwidth"]:
            by_height[height] = {
                "height": height or None,
                "bandwidth": bitrate,
                "url": urljoin(base_url, uri),
            }
    return sorted(by_height.values(), key=lambda item: -(item.get("height") or 0))


def _max_hls_height(text: str) -> Optional[int]:
    sample = (text or "")[:200000]
    heights = [int(value) for value in re.findall(r"RESOLUTION=\d+x(\d+)", sample)]
    if not heights:
        heights = [int(value) for value in re.findall(r"(?:RESOLU|HEIGHT)=(\d+)", sample)]
    return max(heights) if heights else None


def _master_items(variants: List[Dict[str, Any]]) -> List[SniffedMedia]:
    items: List[SniffedMedia] = []
    seen = set()
    for variant in variants:
        height = variant.get("height")
        key = height or variant["url"]
        if key in seen:
            continue
        seen.add(key)
        if len(items) >= 12:
            break
        label = f"{height}p · HLS" if height else "HLS 流"
        items.append(
            SniffedMedia(
                id=f"s{len(items)}",
                url=variant["url"],
                name=str(variant.get("name") or "")
                or _display_name(variant["url"], "hls"),
                kind="stream",
                label=label,
                format="HLS",
                merge=True,
            )
        )
    return items


def _youku_vid(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if "youku.com" not in host:
        return ""
    path = urlsplit(url).path
    match = re.search(r"/id_([A-Za-z0-9=]+?)\.html", path)
    if match:
        return match.group(1)
    match = re.search(r"/(?:embed|video)/([A-Za-z0-9=]+)", path)
    return match.group(1) if match else ""


def _youku_has_streams(payload: Any) -> bool:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return False
    error = data.get("error")
    if isinstance(error, dict) and error.get("code"):
        return False
    return any(isinstance(item, dict) for item in data.get("stream") or [])


async def _read_mtop_data(response) -> Optional[Dict[str, Any]]:
    """mtop 的 JSONP 响应体里取出内层 data（清晰度列表就在这层）。"""
    try:
        text = await response.text()
    except Exception:  # noqa: BLE001
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except (TypeError, ValueError):
        return None
    outer = parsed.get("data") if isinstance(parsed, dict) else None
    inner = outer.get("data") if isinstance(outer, dict) else None
    return inner if isinstance(inner, dict) else None


def _decode_master_from_url(url: str) -> str:
    """优酷把主清单塞进 gm.mmstat.com 的 gokey 里，解码后能拿到全部清晰度"""
    if not url or "m3u8URL" not in url:
        return ""
    try:
        query = parse_qs(urlsplit(url).query)
    except Exception:  # noqa: BLE001
        return ""
    gokey = (query.get("gokey") or [""])[0]
    if "m3u8URL=" not in gokey:
        return ""
    raw = gokey.split("m3u8URL=", 1)[1].split("&", 1)[0]
    text = unquote(raw)
    return text if "#EXTM3U" in text else ""


def _unique_base(
    base: str, directory: Optional[Path] = None, reserved: Optional[set[str]] = None
) -> str:
    root = Path(directory) if directory is not None else DOWNLOAD_DIR
    taken = reserved or set()
    candidate = base
    index = 2
    while (candidate in taken or any(_prefix_files(root / candidate, "."))) and index < 100:
        candidate = f"{base} ({index})"
        index += 1
    return candidate


def _quality_label(height: int) -> str:
    if height >= 2000:
        return "4K"
    if height >= 1000:
        return "1080P"
    if height >= 700:
        return "720P"
    if height >= 500:
        return "540P"
    if height >= 400:
        return "480P"
    return f"{height}P" if height else ""


def _media_height(path: Path) -> int:
    """成片的高度。咪咕的 m3u8、搜狐的分段，yt-dlp 的 info 里都没带高度，
    只能从成片量出来。"""
    probe = ffprobe_path()
    if not probe:
        return 0
    try:
        result = subprocess.run(
            [
                probe, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=height", "-of", "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return 0
    try:
        return int(float(decode_console(result.stdout).strip().splitlines()[0]))
    except (IndexError, ValueError):
        return 0


def _qq_format_label(vinfo: Dict[str, Any], keyid: str) -> str:
    """播放器实际给的那一档：keyid 里带 format id（如 .f323023001）。"""
    match = re.search(r"\.f(\d{6})", keyid)
    if not match:
        return ""
    fmt_id = int(match.group(1))
    for item in (vinfo.get("fl") or {}).get("fi") or []:
        if item.get("id") == fmt_id:
            return str(item.get("resolution") or item.get("name") or "")
    return ""


def _mmss(seconds: float) -> str:
    total = int(max(0.0, seconds))
    return f"{total // 60}:{total % 60:02d}"


def _qq_concat(workdir: Path, count: int) -> Path:
    target = workdir / "concat.ts"
    with open(target, "wb") as out:
        for index in range(count):
            out.write((workdir / f"{index:05d}.ts").read_bytes())
    return target


def _qq_segment_ok(data: bytes) -> bool:
    """SVP 分片是 MPEG-TS（每个包 0x47 起头）或 fMP4；太小的、错误页都不算。"""
    if len(data) < 1024:
        return False
    if data[0] == 0x47:
        return True
    return data[4:8] in (b"ftyp", b"styp", b"moof", b"moov")


def _qq_segment_file_ok(path: Path) -> bool:
    """盘上已存的分片能不能直接复用（续传时跳过它）。"""
    try:
        if path.stat().st_size < 1024:
            return False
        with path.open("rb") as handle:
            head = handle.read(8)
    except OSError:
        return False
    if len(head) < 8:
        return False
    if head[0] == 0x47:
        return True
    return head[4:8] in (b"ftyp", b"styp", b"moof", b"moov")


def _qq_probe_codec(ffmpeg: str, path: Path) -> str:
    probe = Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if not probe.is_file():
        return ""
    try:
        result = subprocess.run(
            [
                str(probe), "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    codec = decode_console(result.stdout).strip()
    return codec.splitlines()[0].strip() if codec else ""


def _qq_probe_duration(ffmpeg: str, path: Path) -> float:
    """能读出成片时长才算封装完整（encoding 中的 mp4 还没有 moov，读不出）。"""
    probe = Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    if not probe.is_file():
        return 0.0
    try:
        result = subprocess.run(
            [
                str(probe), "-v", "error",
                "-show_entries", "format=duration", "-of", "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return 0.0
    try:
        return float(decode_console(result.stdout).strip())
    except ValueError:
        return 0.0


def _cover_ready(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False

def _write_cover(cover: Path, content: bytes) -> bool:
    """原子写封面；失败只当没封面，不影响任务状态。"""
    temp_path = cover.with_name(cover.name + ".tmp")
    try:
        cover.parent.mkdir(parents=True, exist_ok=True)
        temp_path.write_bytes(content)
        os.replace(temp_path, cover)
    except OSError:
        with contextlib.suppress(OSError):
            temp_path.unlink()
        return False
    return True


def _relative_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(DATA_HOME).as_posix()
    except ValueError:
        return str(path)


def _display_name(media_url: str, kind: str) -> str:
    name = unquote(Path(urlsplit(media_url).path).name)
    if not name:
        return "video.mp4" if kind == "direct" else "playlist.m3u8"
    return name[:120]


def _hash_like_stem(stem: str) -> bool:
    """CDN 清单名常是十六进制哈希/UUID（优酷 m3u8 即如此），不能当作品名用。"""
    compact = re.sub(r"[-_.\s]", "", stem)
    return len(compact) >= 20 and re.fullmatch(r"[0-9a-fA-F]+", compact) is not None


_QUALITY_STEM_RE = re.compile(r"\d{3,4}p(?:_[a-z0-9]+)?", re.IGNORECASE)


def _is_generic_stem(stem: str) -> bool:
    """``master`` / ``index`` 与 ``1080p`` / ``480p_low`` 这类清晰度名都不是作品名"""
    lowered = (stem or "").strip().lower()
    if not lowered:
        return True
    return lowered in _GENERIC_STEMS or bool(_QUALITY_STEM_RE.fullmatch(lowered))


def _extension_from(url: str, content_type: str) -> str:
    suffix = Path(urlsplit(url).path).suffix.lower()
    if suffix in _MEDIA_SUFFIXES:
        return suffix
    mapping = {
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "video/quicktime": ".mov",
        "video/x-flv": ".flv",
        "audio/mp4": ".m4a",
        "audio/x-m4a": ".m4a",
        "audio/mpeg": ".mp3",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/gif": ".gif",
        "image/webp": ".webp",
        "image/avif": ".avif",
        "image/bmp": ".bmp",
    }
    for key, ext in mapping.items():
        if content_type.startswith(key):
            return ext
    return ".mp4"


_MEDIA_URL_IN_JSON = re.compile(
    r"https?:(?:\\/\\/|//)[^\"'\s<>]+?\.(?:m3u8|mp4|mpd)(?:\?[^\"'\s<>]*)?",
    re.IGNORECASE,
)


def _m3u8_urls_in_text(text: str, limit: int = 3) -> List[str]:
    """页面源码 / RSC 载荷里内嵌的 m3u8 地址（兼容斜杠转义与 HTML 实体转义）"""
    if not text or ".m3u8" not in text:
        return []
    taken: List[str] = []
    for match in _MEDIA_URL_IN_JSON.finditer(text):
        url = (
            match.group(0)
            .replace("\\/", "/")
            .replace("\\u0026", "&")
            .replace("&amp;", "&")
        )
        if ".m3u8" not in url.lower() or url in taken:
            continue
        taken.append(url)
        if len(taken) >= limit:
            break
    return taken


# 分片 / 密钥地址里的剧集对象 ID（``/free/e/<uuid>/``、``/objects/e/<uuid>/``、
# 播放接口的 ``episodes/<uuid>/``）。同一个剧集的所有清晰度共用这个 ID，用它把
# 页面内嵌清单限定在「当前这一集」，别把推荐位的清单当成本页内容。
_EPISODE_REF_RE = re.compile(
    r"/(?:e|episodes)/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/",
)
# 分片路径里的实际 rendition 目录（如 ``.../hls_aes128_ts_v1/n/480p_low/...``）。
# 清单声明的高度和文件名都可能与真实编码不符，只有分片路径是播放器在用的那一路。
_RENDITION_DIR_RE = re.compile(r"/(\d{3,4})p(?:_[a-z0-9]+)?/", re.IGNORECASE)


def _episode_refs(text: str) -> List[str]:
    """按出现顺序返回去重后的剧集对象 ID"""
    refs: List[str] = []
    for match in _EPISODE_REF_RE.finditer(text or ""):
        ref = match.group(1).lower()
        if ref not in refs:
            refs.append(ref)
    return refs


def _first_media_segment(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return ""


def _rendition_of_segment(segment: str) -> Tuple[str, Optional[int]]:
    """分片地址 → (去查询串的路径, 实际 rendition 高度)"""
    if not segment:
        return "", None
    path = urlsplit(segment).path if segment.startswith(("http://", "https://")) else segment
    path = path.split("?", 1)[0]
    match = _RENDITION_DIR_RE.search(path)
    return path, (int(match.group(1)) if match else None)


def _is_page_like_media_url(media_url: str, page_url: str) -> bool:
    """判断一个「媒体地址」是不是页面自身或它所在的目录。

    SPA 的 ``<video src="">`` / ``src="."`` 会让 ``el.src`` 回落到文档 URL 或
    父目录（实测短剧播放页回落成 ``/pc/pages/player/``），这类地址绝不能进
    下载列表。目录型 URL 一律拒绝——媒体文件不会是目录；同域时再挡掉页面
    自身与它的父路径；跨站 CDN 的无扩展名直链不受影响。
    """
    try:
        media = urlsplit(media_url)
        page = urlsplit(page_url)
    except ValueError:
        return False
    if media.scheme not in ("http", "https") or not media.netloc:
        return False
    media_path = media.path or "/"
    if media_path.endswith("/"):
        return True
    if (media.scheme, media.netloc.lower()) != (page.scheme, page.netloc.lower()):
        return False
    page_path = page.path or "/"
    if media_path == page_path:
        return True
    return page_path.startswith(media_path.rstrip("/") + "/")


def _should_skip_page_like(
    media_url: str, page_url: str, headers: Dict[str, str]
) -> bool:
    """响应嗅探要不要丢弃这个「页面型」地址。

    目录型 URL 通常就是 SPA 回落出来的页面；但 CDN 也会用目录式路径发流，
    只要响应头明确写了音视频 / 播放清单，就仍然按媒体收下。
    """
    if not _is_page_like_media_url(media_url, page_url):
        return False
    try:
        ctype = str((headers or {}).get("content-type") or "").lower()
    except AttributeError:
        return True
    return not (
        ctype.startswith(("video/", "audio/"))
        or "mpegurl" in ctype
        or "dash+xml" in ctype
    )


def _empty_sniff_message(page_meta: Dict[str, str], youku_note: str = "") -> str:
    """嗅探一条媒体都没抓到时的话：有播放器没地址就照实说现场，不猜原因。"""
    if page_meta.get("empty_player"):
        message = (
            "页面里的播放器没有拿到播放地址（src 为空或指向页面自身），"
            "浏览器也没有捕获到任何媒体请求。请确认该集在浏览器里能正常播放后重试。"
        )
    else:
        message = (
            "页面需要登录，或站点暂不支持；浏览器嗅探也没有捕获到可下载的视频。"
            "确认链接可公开访问后重试。"
        )
    if youku_note:
        message += f"（优酷提示：{youku_note}）"
    return message


def _same_site(host: str, page_host: str) -> bool:
    if not host or not page_host:
        return False
    if host == page_host:
        return True
    return host.endswith("." + page_host) or page_host.endswith("." + host)


def _page_id_hint(url: str) -> str:
    """取页面地址里的内容 ID，用来挑出「本页自己的」详情接口。"""
    parts = [part for part in urlsplit(url).path.split("/") if part]
    if parts and parts[-1].isdigit():
        return parts[-1]
    query = parse_qs(urlsplit(url).query)
    for key in ("id", "vid", "episode", "playlet_id"):
        value = str((query.get(key) or [""])[0])
        if value.isdigit():
            return value
    return ""


async def _collect_json_media(
    response, out: List[Tuple[str, Dict[str, Any]]], hint: Dict[str, str]
) -> None:
    """从同源 JSON 响应里捡出播放地址，顺带带上分集信息（兼容斜杠被转义的写法）。"""
    try:
        content_type = str(response.headers.get("content-type") or "").lower()
        if "event-stream" in content_type:
            return
        size = _int_size(response.headers.get("content-length"))
        if size is not None and size > 4 * 1024 * 1024:
            return
        text = await asyncio.wait_for(response.text(), timeout=JSON_BODY_TIMEOUT)
    except Exception:  # noqa: BLE001 - 单个接口读不到不影响其它探测
        return
    _parse_json_media_text(text, out, hint)


def _parse_json_media_text(
    text: str, out: List[Tuple[str, Dict[str, Any]]], hint: Dict[str, str]
) -> None:
    payload: Any = None
    with contextlib.suppress(Exception):
        payload = json.loads(text)
    if isinstance(payload, (dict, list)):
        _json_media_entries(payload, out)
        _json_title_hint(payload, hint)
        return
    seen = {url for url, _meta in out}
    for match in _MEDIA_URL_IN_JSON.finditer(text):
        url = match.group(0).replace("\\/", "/").replace("\\u0026", "&")
        if url not in seen:
            out.append((url, {}))
            seen.add(url)


def _json_media_entries(
    node: Any, out: List[Tuple[str, Dict[str, Any]]], depth: int = 0
) -> None:
    if depth > 8:
        return
    if isinstance(node, list):
        for child in node:
            _json_media_entries(child, out, depth + 1)
        return
    if not isinstance(node, dict):
        return
    for value in node.values():
        if isinstance(value, (dict, list)):
            _json_media_entries(value, out, depth + 1)
        elif isinstance(value, str):
            url = value.strip()
            if _MEDIA_URL_IN_JSON.fullmatch(url):
                _append_json_media(out, url, _episode_meta(node))


def _append_json_media(
    out: List[Tuple[str, Dict[str, Any]]], url: str, meta: Dict[str, Any]
) -> None:
    for existing_url, existing_meta in out:
        if existing_url != url:
            continue
        # 同一地址常在根节点和分集列表里各出现一次，只有分集列表带 index
        if "index" in meta and "index" not in existing_meta:
            existing_meta.update(meta)
        elif "index" not in existing_meta:
            for key, value in meta.items():
                existing_meta.setdefault(key, value)
        return
    out.append((url, dict(meta)))


def _episode_meta(node: Dict[str, Any]) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    title = node.get("episode_title") or node.get("title") or node.get("name")
    if isinstance(title, str) and title.strip():
        meta["title"] = title.strip()[:80]
    for key in ("index", "episode", "sort", "episode_index"):
        value = node.get(key)
        if isinstance(value, int) and value > 0:
            meta["index"] = value
            break
    height = node.get("video_height") or node.get("height")
    if isinstance(height, int) and height > 0:
        meta["height"] = height
    return meta


def _json_title_hint(payload: Any, hint: Dict[str, str]) -> None:
    if hint.get("title"):
        return
    node = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(node, dict):
        node = payload if isinstance(payload, dict) else {}
    for key in ("drama_name", "video_title", "title", "name"):
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            hint["title"] = value.strip()[:80]
            return


def _full_size_from_content_range(value: Any) -> Optional[int]:
    """206 分段响应里 content-range 的「总长度」（bytes 0-1281/912409）。"""
    text = str(value or "")
    if "/" not in text:
        return None
    total = _int_size(text.rsplit("/", 1)[-1].strip())
    return total


def _classify_response(url: str, headers: Dict[str, str], resource_type: str) -> Optional[Dict[str, Any]]:
    if not url.startswith(("http://", "https://")):
        return None
    # 抖音前端自己的 ui 视频（如首屏 uuu_265.mp4）不是作品，收进来只会多一个错选项
    if _is_douyin_static_asset(url):
        return None
    path = urlsplit(url).path.lower()
    content_type = ""
    size = None
    try:
        lowered = {str(key).lower(): value for key, value in (headers or {}).items()}
        content_type = str(lowered.get("content-type") or "").lower()
        size = _int_size(lowered.get("content-length"))
        # 206 分段的 content-length 只是一小段的字节数：抖音音轨按 1~40KB 切着拉，
        # 拿分段大小去套「小于 64KB 当图标丢弃」会把整条音轨判没。总长度才代表文件。
        full_size = _full_size_from_content_range(lowered.get("content-range"))
        if full_size:
            size = full_size
    except Exception:  # noqa: BLE001
        pass

    if path.endswith(".m3u8") or "mpegurl" in content_type:
        return {"kind": "hls"}
    if path.endswith(".mpd") or "dash+xml" in content_type:
        return {"kind": "dash"}
    # HLS 分片（.ts / .m4s，video/mp2t）是清单的零件，单条下载拿不到正片
    if path.endswith((".ts", ".m4s")) or content_type.startswith(
        ("video/mp2t", "video/iso.segment")
    ):
        return None
    if path.endswith(".mp4") or content_type.startswith("video/"):
        if size is not None and size < 64 * 1024:
            return None
        return {"kind": "direct", "size": size}
    if path.endswith((".m4a", ".mp3")) or content_type.startswith("audio/"):
        if size is not None and size < 32 * 1024:
            return None
        # 标记成音轨：抖音的播放器把声音单独下发，后面要把它合回视频项
        return {"kind": "direct", "size": size, "audio": True}
    if resource_type == "media" and content_type in ("", "application/octet-stream"):
        # <video src> 指向无扩展名的地址时，宁可列出来让用户判断
        if path.endswith((".m4s", ".ts")):
            return None
        # 但目录型 URL 不是媒体：SPA 的 <video> 没拿到地址时 el.src 会回落到
        # 文档所在目录，过去会被标成一个「MP4」下载项，点下去只拿回 HTML。
        if path.endswith("/"):
            return None
        return {"kind": "direct", "size": size}
    return None


_DOUYIN_AUDIO_TRACK = "media-audio"
_DOUYIN_VIDEO_TRACK = "media-video"


def _is_douyin_cdn(url: str) -> bool:
    return "douyin" in (urlsplit(url or "").hostname or "").lower()


def _is_douyin_static_asset(url: str) -> bool:
    """douyinstatic 是前端静态资源域名（js/css/ui 视频），上面没有作品正文。"""
    hostname = (urlsplit(url or "").hostname or "").lower()
    return hostname == "douyinstatic.com" or hostname.endswith(".douyinstatic.com")


def _is_douyin_audio_track(url: str) -> bool:
    return _is_douyin_cdn(url) and _DOUYIN_AUDIO_TRACK in (urlsplit(url or "").path or "").lower()


def _pair_split_audio_tracks(
    items: List[SniffedMedia], found: Dict[str, Dict[str, Any]]
) -> List[SniffedMedia]:
    """抖音页面的播放器把画面和声音拆成两条轨下发（media-video / media-audio）。

    只把视频那条存下来，成品就是一整段静音。这里把同一次嗅探拿到的音轨挂到
    唯一的视频项上，下载完成后由 ffmpeg 合流补回声音；音轨项不再单独列出，
    免得列表里出现两个同名「直接文件」、点错就下成无声版。
    """
    audio_urls = [
        media_url
        for media_url, media in (found or {}).items()
        if _is_douyin_audio_track(media_url)
        and (media.get("kind") or "direct") == "direct"
    ]
    if not audio_urls:
        return items
    videos = [
        item
        for item in items
        if item.kind == "direct"
        and _is_douyin_cdn(item.url)
        and not _is_douyin_audio_track(item.url)
        and not _is_douyin_static_asset(item.url)
    ]
    # 多分集页面里音轨和视频没法一一对上，宁可不合并，也不能把别的集的声音接上去
    if len(videos) != 1:
        return items
    audio_set = set(audio_urls)
    if not any(item.url in audio_set for item in items):
        return items
    videos[0].audio_url = max(
        audio_urls,
        key=lambda media_url: int(found[media_url].get("size") or 0),
    )
    return [item for item in items if item.url not in audio_set]


def _has_audio_stream(path: Path) -> Optional[bool]:
    """成片里有没有音轨；探测失败返回 None，让调用方别擅自改文件。"""
    probe = ffprobe_path()
    if not probe or not path.is_file():
        return None
    try:
        result = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return bool(decode_console(result.stdout).strip())


def _mux_video_audio(video: Path, audio: Path, out: Path) -> bool:
    """把单独的音轨无损合回视频（-c copy，不重编码）。"""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return False
    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(video),
                "-i",
                str(audio),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0?",
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(out),
            ],
            capture_output=True,
            timeout=900,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and out.is_file() and out.stat().st_size > 0


def _download_headers(url: str, cookies: List[Dict[str, Any]], user_agent: str) -> Dict[str, str]:
    headers = {
        "User-Agent": user_agent or _DEFAULT_UA,
        "Accept": "*/*",
    }
    host = (urlsplit(url).hostname or "").lower()
    picked: List[str] = []
    for cookie in cookies or []:
        name = str(cookie.get("name") or "")
        if not name:
            continue
        domain = str(cookie.get("domain") or "").lstrip(".").lower()
        if not domain:
            continue
        if host == domain or host.endswith("." + domain):
            picked.append(f"{name}={cookie.get('value') or ''}")
    if picked:
        headers["Cookie"] = "; ".join(picked)
    return headers


_TOOL_NAME_RE = re.compile(r"yt[-_]?dlp|gallery[-_]?dl|ffmpeg|ffprobe", re.IGNORECASE)


def _clean_error(exc: BaseException) -> str:
    if isinstance(exc, DownloadError):
        text = str(exc)
    else:
        text = str(exc) or type(exc).__name__
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if "ffmpeg" in text.lower() and "not found" in text.lower():
        return "本机缺少音视频合并组件，无法合并分片流"
    # 搜狐的会员集未登录时只给一段试看，yt-dlp 会说「取不到第 N 段」
    if "unable to extract url for clip" in text.lower():
        return "这一集是搜狐会员内容，未登录搜狐会员账号时只放出一段试看片段，请先登录再下载"
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return "无法连接媒体服务器（TLS 连接被重置或超时），该媒体域名在本机不可达"
    friendly = text[:300] or "下载失败"
    if _TOOL_NAME_RE.search(friendly):
        utils.logger.info(f"[LinkDownload] 原始错误（仅记日志）: {friendly}")
        return "下载失败，请稍后重试；反复失败时可以重新解析链接后再试"
    return friendly


async def _resolve_playlist_pointer(url: str, referer: str = "") -> str:
    """有些站点先给一条跳转地址，响应体里才是真正的清单地址；
    跳完拿到的地址本身必须能返回 ``#EXTM3U``，yt-dlp 才认。"""
    current = url
    proxy = _media_proxy()
    headers = {"User-Agent": _DEFAULT_UA}
    if referer:
        headers["Referer"] = referer
    kwargs: Dict[str, Any] = {
        "follow_redirects": True,
        "timeout": httpx.Timeout(20.0, read=40.0),
        "headers": headers,
    }
    if proxy:
        kwargs["proxy"] = proxy
    async with make_async_client(**kwargs) as client:
        for _ in range(3):
            response = await client.get(current)
            response.raise_for_status()
            text = response.text.strip()
            if text.startswith("#EXTM3U"):
                return current
            candidate = text.splitlines()[0].strip() if text else ""
            if not candidate.startswith(("http://", "https://")):
                break
            current = candidate
    raise LinkDownloadError(
        "没有返回可用的播放清单。",
        detail="这一集可能已下架，或需要先在链接下载页登录对应站点。",
        status_code=422,
    )


async def _resolve_migu_playlist(url: str) -> str:
    try:
        return await _resolve_playlist_pointer(url, "https://www.miguvideo.com/")
    except LinkDownloadError as exc:
        raise LinkDownloadError(
            "咪咕没有返回可用的播放清单。",
            detail="这一集可能已下架，或需要先在链接下载页登录咪咕视频。",
            status_code=422,
        ) from exc


def _migu_stream_slug(media_url: str) -> str:
    """清单地址里的签名参数每次都不一样，用媒体 id 当后缀才能对上同一集。"""
    query = parse_qs(urlsplit(media_url).query)
    for key in ("mvid", "ProgramID"):
        values = query.get(key) or []
        if values and str(values[0]).strip():
            return str(values[0]).strip()
    return _safe_name(Path(urlsplit(media_url).path).name)[:40] or "stream"


def _sohu_page_id(page_url: str) -> str:
    """``tv.sohu.com/v/<base64>.html`` 里的那段就是视频 id。"""
    path = urlsplit(page_url).path
    match = re.search(r"/v/([^/]+)", path)
    if match:
        raw = match.group(1)
        if raw.endswith(".html"):
            raw = raw[: -len(".html")]
        if raw:
            return raw
    return _safe_name(Path(path).stem or "video")[:40]


def _concat_sohu_parts(base: str) -> Path:
    """把搜狐下好的 .partNN 分段按序号拼成一整集。"""
    root = Path(base)
    parts = sorted(
        item for item in _prefix_files(root, ".part") if item.stat().st_size > 0
    )
    if not parts:
        raise RuntimeError("没有下载到搜狐的媒体分段")
    target = Path(base + ".mp4")
    if len(parts) == 1:
        with contextlib.suppress(OSError):
            target.unlink()
        os.replace(parts[0], target)
        return target
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise RuntimeError("本机缺少音视频合并组件，无法拼接分段视频")
    listing = root.parent / (root.name + ".concat.txt")
    listing.write_text(
        "".join(f"file '{item.as_posix()}'\n" for item in parts), encoding="utf-8"
    )
    try:
        result = subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(listing),
                "-c", "copy", str(target),
            ],
            capture_output=True,
            timeout=1800,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    finally:
        with contextlib.suppress(OSError):
            listing.unlink()
    if result.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        stderr_text = decode_console(result.stderr)
        lines = [line for line in stderr_text.strip().splitlines() if line.strip()]
        detail = lines[-1] if lines else "音视频处理组件返回异常"
        with contextlib.suppress(OSError):
            target.unlink()
        raise RuntimeError(f"拼接搜狐分段失败：{detail}"[:300])
    for item in parts:
        with contextlib.suppress(OSError):
            item.unlink()
    return target


link_download_manager = LinkDownloadManager()
