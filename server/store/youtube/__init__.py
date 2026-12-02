# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube 存储入口：yt-dlp 原始数据 -> 统一的视频/评论记录。"""

from datetime import datetime, timezone
from typing import Dict

import config
from base.base_crawler import AbstractStore
from store.progress import with_progress_counting
from tools import utils
from tools.user_hash import anonymize_user_id, mask_nickname
from var import source_keyword_var

from ._store_impl import (
    YoutubeCsvStoreImplement,
    YoutubeDbStoreImplement,
    YoutubeExcelStoreImplement,
    YoutubeJsonStoreImplement,
    YoutubeJsonlStoreImplement,
    YoutubeMongoStoreImplement,
    YoutubeSqliteStoreImplement,
)


class YoutubeStoreFactory:
    STORES = {
        "csv": YoutubeCsvStoreImplement,
        "db": YoutubeDbStoreImplement,
        "postgres": YoutubeDbStoreImplement,
        "json": YoutubeJsonStoreImplement,
        "jsonl": YoutubeJsonlStoreImplement,
        "sqlite": YoutubeSqliteStoreImplement,
        "mongodb": YoutubeMongoStoreImplement,
        "excel": YoutubeExcelStoreImplement,
    }

    @staticmethod
    def create_store() -> AbstractStore:
        store_class = YoutubeStoreFactory.STORES.get(config.SAVE_DATA_OPTION)
        if not store_class:
            raise ValueError(
                "[YoutubeStoreFactory.create_store] Invalid save option, "
                "supported: csv/json/jsonl/db/sqlite/postgres/mongodb/excel"
            )
        return with_progress_counting(store_class(), config.SAVE_DATA_OPTION)


def _to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _publish_ts(info: Dict) -> int:
    for key in ("timestamp", "release_timestamp"):
        if info.get(key):
            return _to_int(info[key])
    upload_date = str(info.get("upload_date") or "")
    if len(upload_date) == 8 and upload_date.isdigit():
        parsed = datetime.strptime(upload_date, "%Y%m%d").replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    return 0


async def update_youtube_video(info: Dict):
    video_id = str(info.get("id") or "").strip()
    if not video_id:
        utils.logger.warning("[store.youtube.update_youtube_video] 缺少视频 ID，跳过")
        return

    channel_id = info.get("channel_id") or info.get("uploader_id") or ""
    save_content_item = {
        "video_id": video_id,
        "video_type": "video",
        "title": str(info.get("title") or "")[:500],
        "desc": str(info.get("description") or "")[:500],
        "create_time": _publish_ts(info),
        "creator_hash": anonymize_user_id(channel_id),
        "nickname": mask_nickname(info.get("uploader") or info.get("channel") or ""),
        "liked_count": _to_int(info.get("like_count")),
        "video_play_count": str(info.get("view_count") or ""),
        "video_comment": str(info.get("comment_count") or ""),
        "video_duration": str(_to_int(info.get("duration"))),
        "video_url": f"https://www.youtube.com/watch?v={video_id}",
        "video_cover_url": info.get("thumbnail") or "",
        "source_keyword": source_keyword_var.get(),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    utils.logger.info(
        f"[store.youtube.update_youtube_video] youtube video id:{video_id}, "
        f"title:{save_content_item.get('title')}"
    )
    await YoutubeStoreFactory.create_store().store_content(content_item=save_content_item)


async def update_youtube_comment(video_id: str, comment_item: Dict):
    comment_id = str(comment_item.get("id") or "").strip()
    if not comment_id:
        return
    parent = str(comment_item.get("parent") or "root")
    save_comment_item = {
        "comment_id": comment_id,
        "parent_comment_id": "0" if parent == "root" else parent,
        "video_id": str(video_id),
        "content": comment_item.get("text") or "",
        "creator_hash": anonymize_user_id(comment_item.get("author_id") or ""),
        "nickname": mask_nickname(comment_item.get("author") or ""),
        "like_count": str(_to_int(comment_item.get("like_count"))),
        "sub_comment_count": str(_to_int(comment_item.get("reply_count"))),
        "create_time": _to_int(comment_item.get("timestamp")),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    await YoutubeStoreFactory.create_store().store_comment(comment_item=save_comment_item)
