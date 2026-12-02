# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Collect one post online (like detail mode) so it can be favorited.

Only Douyin is supported: the logged-in persistent browser profile is reused,
share links are resolved, the detail API is called, media and comments are
downloaded with the same local layout a detail crawl uses, and the same store
persists the record.
"""

import asyncio
from typing import Any, Mapping, Optional

import config
from media_downloader import MediaDownloader
from media_platform.douyin.exception import DataFetchError, DouYinAwemeUnavailable
from media_platform.douyin.help import parse_video_info_from_url
from media_platform.douyin.media import build_media_items
from paths import DATA_DIR
from store.douyin import batch_update_dy_aweme_comments, update_douyin_aweme
from tools import utils
from var import crawler_type_var

from paths import DATA_DIR
from .douyin_resolver import open_douyin_client

# One post's comments should not hold the request open indefinitely when the
# platform keeps returning an empty page; stored pages stay on disk.
COMMENT_TIMEOUT_SEC = 120


class OnlineCollectError(RuntimeError):
    """Online collection failed for a reason the caller should surface verbatim."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


async def collect_douyin_note(
    target: str,
    *,
    enable_comments: bool = True,
    enable_sub_comments: bool = False,
    max_comments: Optional[int] = None,
) -> str:
    """Fetch one Douyin post and persist it; return its aweme id."""
    target = (target or "").strip()
    if not target:
        raise OnlineCollectError("请输入作品链接或 ID", 400)
    try:
        info = parse_video_info_from_url(target)
    except ValueError as exc:
        raise OnlineCollectError(
            "无法识别作品链接或 ID，请粘贴作品分享链接", 400
        ) from exc

    async with open_douyin_client() as client:
        if info.url_type == "short":
            resolved = await client.resolve_short_url(info.url or target)
            try:
                info = parse_video_info_from_url(resolved) if resolved else None
            except ValueError as exc:
                raise OnlineCollectError(
                    "短链接解析失败，请改用完整作品链接", 502
                ) from exc
            if info is None:
                raise OnlineCollectError("短链接解析失败，请改用完整作品链接", 502)

        aweme_id = info.aweme_id
        if not aweme_id:
            raise OnlineCollectError("无法识别作品链接或 ID", 400)
        detail: Any
        try:
            detail = await client.get_video_by_id(aweme_id)
        except DouYinAwemeUnavailable as exc:
            raise OnlineCollectError(exc.detail_msg or "作品已删除或无权限观看", 422) from exc
        except DataFetchError as exc:
            raise OnlineCollectError(f"读取作品详情失败：{exc}", 502) from exc
        except Exception as exc:
            raise OnlineCollectError(f"读取作品详情失败：{exc}", 502) from exc

        # Capture download credentials before the browser context closes. Cookies
        # stay out of media requests, same as the crawl path.
        proxy = getattr(client, "proxy", None)
        media_headers = {"Referer": "https://www.douyin.com/"}
        user_agent = (getattr(client, "headers", {}) or {}).get("User-Agent")
        if user_agent:
            media_headers["User-Agent"] = user_agent

        # Same writer identity as a detail crawl, for the content record and comments.
        crawler_type_var.set("detail")
        await update_douyin_aweme(detail)
        if enable_comments:
            await _fetch_comments(
                client,
                aweme_id,
                max_comments=max_comments or config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES,
                enable_sub_comments=enable_sub_comments,
            )

    await _download_media(detail, proxy, media_headers)
    return aweme_id


async def _fetch_comments(
    client: Any,
    aweme_id: str,
    *,
    max_comments: int,
    enable_sub_comments: bool,
) -> None:
    """Best-effort comments; the record and favorite do not depend on them."""
    try:
        await asyncio.wait_for(
            client.get_aweme_all_comments(
                aweme_id=aweme_id,
                crawl_interval=config.CRAWLER_MAX_SLEEP_SEC,
                is_fetch_sub_comments=enable_sub_comments,
                callback=batch_update_dy_aweme_comments,
                max_count=max_comments,
            ),
            timeout=COMMENT_TIMEOUT_SEC,
        )
    except asyncio.TimeoutError:
        utils.logger.error(
            f"[ContentOnline] 评论下载超时（>{COMMENT_TIMEOUT_SEC}s），保留已获取的部分"
        )
    except Exception as exc:
        utils.logger.error(f"[ContentOnline] 评论下载异常: {exc}")


async def _download_media(
    detail: Any,
    proxy: Optional[str],
    headers: Mapping[str, str],
) -> None:
    """Best-effort media download: the record is already saved, so failures log only."""
    items = build_media_items(detail)
    if not items:
        return
    downloader = MediaDownloader(
        platform="dy",
        proxy=proxy,
        extra_headers=headers,
        base_dir=DATA_DIR,
    )
    try:
        await downloader.download_all(items)
    except Exception as exc:
        utils.logger.error(f"[ContentOnline] 媒体下载异常: {exc}")
