# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""基于 yt-dlp 的 YouTube 客户端：搜索、详情、频道、评论、媒体下载。

yt-dlp 的调用全部放到线程里执行，避免阻塞事件循环；
每次调用都新建 YoutubeDL 实例（它本身不是线程安全的）。
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
import yt_dlp
from yt_dlp.utils import DownloadError

import config
from paths import RUNTIME_DIR
from media_downloader.ffmpeg import ffmpeg_path
from media_downloader.paths import build_media_dir, ensure_within
from tools import utils
from tools.console_decode import decode_console

from .helpers import parse_channel_url, parse_video_id, write_netscape_cookie_file
from .subtitles import (
    SUPPORTED_FAMILIES,
    convert_subtitle_files,
    parse_families,
    pick_subtitle_codes,
    subtitle_opts,
)

_TRANSCODE_LOCK = threading.Lock()
_CHECKED_MP4_CACHE: Dict[str, Tuple[int, int]] = {}
_VIDEO_SUFFIXES = (".mp4", ".mkv", ".webm", ".mov", ".flv", ".avi", ".m4v")


def _is_video_file(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0 and path.suffix.lower() in _VIDEO_SUFFIXES


def is_rate_limited(exc: Exception) -> bool:
    text = str(exc)
    return "429" in text or "Too Many Requests" in text


# 观看页正文显示的是创作者给该界面语言准备的翻译标题；yt-dlp 只能拿到
# videoDetails.title（原始标题），两者会不一致（例如英文原名 + 中文译名）。
_DISPLAY_TITLE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_DISPLAY_TITLE_RUNS_RE = re.compile(
    r'"videoPrimaryInfoRenderer":\{"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"'
)


def displayed_title_from_html(html_text: str) -> str:
    """从观看页 HTML 里取出页面正文显示的标题；没有则返回空串。"""
    match = _DISPLAY_TITLE_RUNS_RE.search(html_text or "")
    if not match:
        return ""
    try:
        return json.loads(f'"{match.group(1)}"').strip()
    except json.JSONDecodeError:
        return match.group(1).strip()


def fetch_displayed_title(video_id: str, proxy: str = "", timeout: float = 15.0) -> str:
    """按中文界面抓观看页，取页面上实际显示的（可能是译名）标题。"""
    response = requests.get(
        f"https://www.youtube.com/watch?v={video_id}",
        params={"hl": "zh-CN", "persist_hl": "1"},
        headers=_DISPLAY_TITLE_HEADERS,
        proxies={"http": proxy, "https": proxy} if proxy else None,
        timeout=timeout,
    )
    if response.status_code != 200:
        return ""
    return displayed_title_from_html(response.text)


class YoutubeFetchError(Exception):
    """yt-dlp 抓取失败"""


def _is_no_format_error(exc: Exception) -> bool:
    """登录态被 SABR 限制时 yt-dlp 报的错误：不是网络问题，换匿名会话才有救。"""
    text = str(exc)
    return (
        "Requested format is not available" in text
        or "Only images are available" in text
        or "No video formats found" in text
    )


def _first_comment_budget(max_comments: int, include_replies: bool) -> Dict[str, List[str]]:
    """yt-dlp 的 max_comments 形如 "max-comments,max-parents,max-replies,max-replies-per-thread"。"""
    replies = str(max_comments) if include_replies else "0"
    return {
        "youtube": {
            "comment_sort": ["top"],
            "max_comments": [str(max_comments), "all", replies, "all"],
        }
    }


class YoutubeClient:
    def __init__(self, proxy: str = "", cookie_str: str = "", socket_timeout: int = 30):
        self.proxy = proxy or ""
        self.socket_timeout = socket_timeout
        cookie_path = RUNTIME_DIR / "yt_cookies.txt"
        self.cookie_file: Optional[str] = None
        if cookie_str.strip():
            self.cookie_file = write_netscape_cookie_file(cookie_str, cookie_path)
            if self.cookie_file:
                utils.logger.info("[YoutubeClient] 已载入 Cookie")

    async def close(self) -> None:
        if self.cookie_file:
            Path(self.cookie_file).unlink(missing_ok=True)
            self.cookie_file = None

    # ------------------------------------------------------------------ 选项

    def _base_opts(self) -> Dict[str, Any]:
        opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "socket_timeout": self.socket_timeout,
            "retries": 3,
            "extractor_retries": 2,
            "noplaylist": True,
            "ignoreerrors": False,
            "cachedir": False,
        }
        if self.proxy:
            opts["proxy"] = self.proxy
        if self.cookie_file:
            opts["cookiefile"] = self.cookie_file
        ffmpeg = ffmpeg_path()
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg
        return opts

    @staticmethod
    def _run(func):
        return asyncio.to_thread(func)

    def _extract(self, url: str, extra: Dict[str, Any]) -> Dict[str, Any]:
        # 登录态下 YouTube 会把 web 客户端强制成 SABR-only，返回的 formats 只剩图片；
        # 详情 / 评论只要元数据，不能被「Requested format is not available」整条打断。
        opts = {**self._base_opts(), "ignore_no_formats_error": True, **extra}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except DownloadError as exc:
            raise YoutubeFetchError(str(exc)) from exc
        if not isinstance(info, dict):
            raise YoutubeFetchError("yt-dlp 未返回视频信息")
        return info

    # ------------------------------------------------------------------ 抓取

    async def search_video_ids(self, keyword: str, limit: int, page: int = 1) -> List[str]:
        """按关键词搜索，返回视频 ID 列表（每页 limit 条）。"""
        limit = max(1, int(limit))
        page = max(1, int(page))
        offset = (page - 1) * limit
        total = offset + limit
        # ytsearchN 只能取前 N 条，再用 playlist_items 切出当前页
        extra = {
            "extract_flat": "in_playlist",
            "playlist_items": f"{offset + 1}-{total}",
        }

        def work() -> List[str]:
            info = self._extract(f"ytsearch{total}:{keyword}", extra)
            entries = info.get("entries") or []
            return [entry.get("id") for entry in entries if entry.get("id")]

        return await self._run(work)

    async def channel_video_ids(self, channel_input: str, limit: int, page: int = 1) -> List[str]:
        """频道视频列表，返回视频 ID 列表（每页 limit 条）。"""
        channel_url = parse_channel_url(channel_input)
        limit = max(1, int(limit))
        page = max(1, int(page))
        offset = (page - 1) * limit
        extra = {
            "extract_flat": "in_playlist",
            "playlist_items": f"{offset + 1}-{offset + limit}",
        }

        def work() -> List[str]:
            info = self._extract(channel_url, extra)
            entries = info.get("entries") or []
            return [entry.get("id") for entry in entries if entry.get("id")]

        return await self._run(work)

    async def extract_video(
        self,
        video_input: str,
        max_comments: int = 0,
    ) -> Dict[str, Any]:
        """抓取单个视频的完整信息；max_comments > 0 时同时抓取评论。

        yt-dlp 抓评论后会把 ``comment_count`` 改写成"本次抓到的条数"，
        所以先取一次不含评论的元数据，再单独取评论，保留平台上的真实总数。
        """
        video_id = parse_video_id(video_input)
        url = f"https://www.youtube.com/watch?v={video_id}"
        info = await self._run(lambda: self._extract(url, {}))
        await self._apply_displayed_title(video_id, info)
        if max_comments <= 0:
            return info

        extra: Dict[str, Any] = {
            "getcomments": True,
            "extractor_args": _first_comment_budget(
                max_comments, config.ENABLE_GET_SUB_COMMENTS
            ),
        }
        try:
            with_comments = await self._run(lambda: self._extract(url, extra))
        except YoutubeFetchError as exc:
            utils.logger.warning(f"[YoutubeClient.extract_video] 评论抓取失败 {video_id}: {exc}")
            info["comments"] = []
            return info

        info["comments"] = with_comments.get("comments") or []
        return info

    async def _apply_displayed_title(self, video_id: str, info: Dict[str, Any]) -> None:
        """把标题换成观看页上显示的那一条（含创作者提供的译名）；失败保留原值。"""
        try:
            title = await self._run(lambda: fetch_displayed_title(video_id, self.proxy))
        except Exception as exc:  # noqa: BLE001 - 标题只是展示用，取不到不影响采集
            utils.logger.info(f"[YoutubeClient] 本地化标题获取失败 {video_id}: {exc}")
            return
        title = (title or "").strip()
        if title:
            info["title"] = title

    async def download_video(
        self,
        video_id: str,
        base_dir: Path,
        overwrite: bool = False,
        subtitle_langs: str = "",
        subtitle_info: Optional[Dict[str, Any]] = None,
    ) -> Optional[Path]:
        """把视频下载到 {base}/youtube/media/{id}/video.*，已存在则跳过。

        ``subtitle_langs`` 形如 ``zh,en``，会额外拉取平台自带字幕（含自动字幕），
        按语言族择优转成 ``video.zh.srt`` 等 SRT 旁车文件。``subtitle_info`` 是
        已抓到的视频详情，用来精确挑轨、避免把翻译轨一起请求。
        """
        target_dir = build_media_dir(base_dir, "youtube", video_id)
        existing = [item for item in target_dir.glob("video.*") if _is_video_file(item)]
        if existing and not overwrite:
            self._ensure_h264_mp4(existing[0])
            await self._ensure_subtitles(
                video_id, target_dir, existing[0], subtitle_langs, subtitle_info
            )
            utils.logger.info(f"[YoutubeClient.download_video] 已存在，跳过: {existing[0]}")
            return existing[0]

        target_dir.mkdir(parents=True, exist_ok=True)
        final_path = ensure_within(base_dir, target_dir / "video.mp4")

        def build_opts(use_cookie: bool) -> Dict[str, Any]:
            opts = {
                **self._base_opts(),
                "skip_download": False,
                "format": getattr(
                    config,
                    "YT_FORMAT",
                    "bv*[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]/bv*[vcodec^=avc1][height<=1080]+ba/b[vcodec^=avc1][height<=1080]/bv*[height<=1080]+ba/b[height<=1080]/b",
                ),
                "format_sort": ["vcodec:h264", "acodec:m4a"],
                "outtmpl": {"default": str(target_dir / "video.%(ext)s")},
                "merge_output_format": "mp4",
                "overwrites": overwrite,
                "noplaylist": True,
                "noprogress": True,
                "concurrent_fragment_downloads": 4,
                "progress_hooks": [self._progress_hook(video_id)],
            }
            if not use_cookie:
                opts.pop("cookiefile", None)
            return opts

        def work(use_cookie: bool) -> Optional[Path]:
            with yt_dlp.YoutubeDL(build_opts(use_cookie)) as ydl:
                ydl.download([f"https://www.youtube.com/watch?v={video_id}"])
            produced = sorted(item for item in target_dir.glob("video.*") if _is_video_file(item))
            if not produced:
                return None
            out_file = produced[0]
            self._ensure_h264_mp4(out_file)
            return out_file

        try:
            try:
                path = await self._run(lambda: work(True))
            except DownloadError as exc:
                # 登录 cookie 会让 YouTube 强制 SABR，formats 只剩图片；公开视频改用匿名会话还能下
                if not self.cookie_file or not _is_no_format_error(exc):
                    raise
                utils.logger.warning(
                    f"[YoutubeClient.download_video] 登录态拿不到可下载格式（YouTube 强制 SABR），改用匿名会话重试: {video_id}"
                )
                path = await self._run(lambda: work(False))
        except DownloadError as exc:
            raise YoutubeFetchError(str(exc)) from exc
        if path is None:
            utils.logger.error(f"[YoutubeClient.download_video] 未产出媒体文件: {video_id}")
            return None
        utils.logger.info(f"[YoutubeClient.download_video] 下载完成: {path} ({path.stat().st_size} bytes)")
        await self._ensure_subtitles(video_id, target_dir, path, subtitle_langs, subtitle_info)
        return path

    async def _download_subtitle_files(
        self,
        video_id: str,
        target_dir: Path,
        video_path: Path,
        families: List[str],
        subtitle_info: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Dict[str, Path], List[str], Optional[Exception]]:
        """下载给定语言族并转 SRT，返回（已写入、仍缺失、失败原因）。"""

        def has_srt(family: str) -> bool:
            path = target_dir / f"{video_path.stem}.{family}.srt"
            return path.is_file() and path.stat().st_size > 0

        missing = [family for family in families if not has_srt(family)]
        if not missing:
            return {}, [], None

        # 有详情就按语言码精确挑轨：zh.* 这类正则会连带匹配 zh-Hans-ar 等翻译轨，
        # 一次请求几十条字幕会被 YouTube 判成抓取过快（HTTP 429）。
        picked = pick_subtitle_codes(subtitle_info or {}, missing)
        if subtitle_info is not None and not picked:
            return {}, missing, None

        opts = {
            **self._base_opts(),
            **subtitle_opts(",".join(missing)),
            "skip_download": True,
            "outtmpl": {"default": str(target_dir / f"{video_path.stem}.%(ext)s")},
            "overwrites": True,
            "noprogress": True,
        }
        if picked:
            opts["subtitleslangs"] = list(picked.values())

        def work(use_cookie: bool) -> None:
            run_opts = dict(opts)
            if not use_cookie:
                run_opts.pop("cookiefile", None)
            with yt_dlp.YoutubeDL(run_opts) as ydl:
                ydl.download([f"https://www.youtube.com/watch?v={video_id}"])

        download_error: Optional[Exception] = None
        try:
            try:
                await self._run(lambda: work(True))
            except DownloadError as exc:
                if is_rate_limited(exc):
                    # 限流时再换匿名会话只会把 429 放大，直接保留已落地的字幕
                    download_error = exc
                elif self.cookie_file:
                    utils.logger.warning(
                        f"[YoutubeClient] 登录态拉字幕失败，改用匿名会话重试: {video_id}"
                    )
                    try:
                        await self._run(lambda: work(False))
                    except Exception as retry_exc:
                        download_error = retry_exc
                else:
                    download_error = exc
        except Exception as exc:
            download_error = exc

        # 即使中途报错，也把已经落盘的 VTT 转成 SRT，不浪费已拿到的轨道
        written = convert_subtitle_files(target_dir, video_path.stem, missing)
        return written, [family for family in missing if family not in written], download_error

    async def fetch_subtitles(
        self,
        video_id: str,
        video_path: Path,
        families: List[str],
        info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """给已落盘的视频单独补平台字幕，不重新下载视频。

        返回 ``saved``（写入的 SRT）、``missing``（平台没有的语言）、
        ``picked``（语言族→平台码）、``manual``（手动字幕码集合）、``error``。
        """
        wanted = [family for family in families if family in SUPPORTED_FAMILIES]
        if not wanted:
            return {"saved": {}, "missing": [], "picked": {}, "manual": set(), "error": None}
        if info is None:
            info = await self.extract_video(video_id)
        saved, missing, error = await self._download_subtitle_files(
            video_id, video_path.parent, video_path, wanted, info
        )
        manual = set((info.get("subtitles") or {}).keys())
        return {
            "saved": saved,
            "missing": missing,
            "picked": pick_subtitle_codes(info, wanted),
            "manual": manual,
            "error": error,
        }

    async def _ensure_subtitles(
        self,
        video_id: str,
        target_dir: Path,
        video_path: Path,
        subtitle_langs: str,
        subtitle_info: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Path]:
        """下载平台自带字幕并转成 SRT；任何失败都只记日志，不影响视频。"""
        families = parse_families(subtitle_langs)
        if not families:
            return {}

        written, absent, download_error = await self._download_subtitle_files(
            video_id, target_dir, video_path, families, subtitle_info
        )
        if written:
            utils.logger.info(
                f"[YoutubeClient._ensure_subtitles] 已保存字幕 {video_id}: {', '.join(sorted(written))}"
            )
            if absent:
                utils.logger.warning(
                    f"[YoutubeClient._ensure_subtitles] 平台没有这些语言的字幕（{','.join(absent)}）: {video_id}"
                )
        elif download_error is not None:
            reason = (
                "平台限流（HTTP 429）"
                if is_rate_limited(download_error)
                else " ".join(str(download_error).split())[:300]
            )
            utils.logger.warning(
                f"[YoutubeClient._ensure_subtitles] 字幕下载未完成 {video_id}（视频已保存）: {reason}"
            )
        elif absent:
            utils.logger.warning(
                f"[YoutubeClient._ensure_subtitles] 未拿到所选字幕（{','.join(absent)}）: {video_id}"
            )
        return written

    @staticmethod
    def _ensure_h264_mp4(file_path: Path) -> None:
        """若下载的 mp4 内部为 av1/vp9/hevc/opus（macOS WKWebView 兼容性受限），自动转码为 H.264 + AAC + faststart。"""
        ffmpeg = ffmpeg_path()
        if not ffmpeg or not file_path.exists():
            return
        try:
            resolved_key = str(file_path.resolve())
            st = file_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
            if _CHECKED_MP4_CACHE.get(resolved_key) == sig:
                return
        except Exception:
            resolved_key = str(file_path)

        with _TRANSCODE_LOCK:
            try:
                if not file_path.exists():
                    return
                st = file_path.stat()
                sig = (st.st_mtime_ns, st.st_size)
                if _CHECKED_MP4_CACHE.get(resolved_key) == sig:
                    return

                probe = subprocess.run(
                    [ffmpeg, "-i", str(file_path)],
                    capture_output=True,
                    timeout=15,
                )
                stderr = decode_console(probe.stderr)
                needs_video = (
                    ("Video: av1" in stderr)
                    or ("Video: vp9" in stderr)
                    or ("Video: hevc" in stderr)
                )
                has_audio_stream = "Audio:" in stderr
                is_aac_audio = ("Audio: aac" in stderr)
                needs_audio = has_audio_stream and (
                    not is_aac_audio
                    or ("Audio: opus" in stderr)
                    or ("Audio: vorbis" in stderr)
                    or ("Audio: mp3" in stderr)
                    or ("Audio: ac3" in stderr)
                    or ("Audio: eac3" in stderr)
                    or ("Audio: flac" in stderr)
                    or ("Audio: pcm" in stderr)
                )
                if not needs_video and not needs_audio:
                    _CHECKED_MP4_CACHE[resolved_key] = sig
                    return

                utils.logger.info(
                    f"[YoutubeClient._ensure_h264_mp4] 检测到非兼容编码 (needs_video={needs_video}, needs_audio={needs_audio})，正在转码为 H.264+AAC: {file_path}"
                )
                tmp_out = file_path.with_suffix(".h264.mp4")
                for v_args in (
                    [
                        "-c:v",
                        "h264_videotoolbox",
                        "-allow_sw",
                        "1",
                        "-b:v",
                        "2500k",
                        "-pix_fmt",
                        "yuv420p",
                        "-tag:v",
                        "avc1",
                    ],
                    [
                        "-c:v",
                        "libopenh264",
                        "-b:v",
                        "2500k",
                        "-pix_fmt",
                        "yuv420p",
                        "-tag:v",
                        "avc1",
                    ],
                ):
                    cmd = [
                        ffmpeg,
                        "-y",
                        "-i",
                        str(file_path),
                        "-map",
                        "0:v:0",
                        "-map",
                        "0:a:0?",
                        *(v_args if needs_video else ["-c:v", "copy"]),
                        *(
                            ["-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "44100"]
                            if needs_audio
                            else ["-c:a", "copy"]
                        ),
                        "-movflags",
                        "+faststart",
                        str(tmp_out),
                    ]
                    res = subprocess.run(cmd, capture_output=True, timeout=600)
                    if res.returncode == 0 and tmp_out.exists() and tmp_out.stat().st_size > 0:
                        tmp_out.replace(file_path)
                        new_st = file_path.stat()
                        _CHECKED_MP4_CACHE[resolved_key] = (new_st.st_mtime_ns, new_st.st_size)
                        utils.logger.info(
                            f"[YoutubeClient._ensure_h264_mp4] H.264+AAC 转码成功: {file_path}"
                        )
                        return
                    if tmp_out.exists():
                        tmp_out.unlink(missing_ok=True)
                    if not needs_video:
                        break
            except Exception as exc:
                utils.logger.warning(f"[YoutubeClient._ensure_h264_mp4] 转码检查失败: {exc}")

    @staticmethod
    def _progress_hook(video_id: str):
        last_logged = {"percent": -10}

        def hook(status: Dict[str, Any]) -> None:
            if status.get("status") != "downloading":
                return
            downloaded = status.get("downloaded_bytes") or 0
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            if not total:
                return
            percent = int(downloaded * 100 / total)
            # 每 25% 打一条，避免日志被进度刷屏
            if percent >= last_logged["percent"] + 25:
                last_logged["percent"] = percent
                utils.logger.info(f"[YoutubeClient.download_video] {video_id} 下载进度 {percent}%")

        return hook
