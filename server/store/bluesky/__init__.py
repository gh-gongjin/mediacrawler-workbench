# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Bluesky 存储入口：接口原始数据 -> 统一的帖子/评论记录。"""

from typing import Dict

import config
from base.base_crawler import AbstractStore
from store.progress import with_progress_counting
from tools import utils
from tools.user_hash import anonymize_user_id, mask_nickname
from var import source_keyword_var

from ._store_impl import (
    BlueskyCsvStoreImplement,
    BlueskyDbStoreImplement,
    BlueskyExcelStoreImplement,
    BlueskyJsonStoreImplement,
    BlueskyJsonlStoreImplement,
    BlueskyMongoStoreImplement,
    BlueskySqliteStoreImplement,
)


class BlueskyStoreFactory:
    STORES = {
        "csv": BlueskyCsvStoreImplement,
        "db": BlueskyDbStoreImplement,
        "postgres": BlueskyDbStoreImplement,
        "json": BlueskyJsonStoreImplement,
        "jsonl": BlueskyJsonlStoreImplement,
        "sqlite": BlueskySqliteStoreImplement,
        "mongodb": BlueskyMongoStoreImplement,
        "excel": BlueskyExcelStoreImplement,
    }

    @staticmethod
    def create_store() -> AbstractStore:
        store_class = BlueskyStoreFactory.STORES.get(config.SAVE_DATA_OPTION)
        if not store_class:
            raise ValueError(
                "[BlueskyStoreFactory.create_store] Invalid save option, "
                "supported: csv/json/jsonl/db/sqlite/postgres/mongodb/excel"
            )
        return with_progress_counting(store_class(), config.SAVE_DATA_OPTION)


def _to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def update_bluesky_post(info: Dict):
    post_id = str(info.get("post_id") or "").strip()
    if not post_id:
        utils.logger.warning("[store.bluesky.update_bluesky_post] 缺少帖子 ID，跳过")
        return

    handle = str(info.get("author") or "")
    # 用 DID 做匿名哈希：handle 是可改的，DID 才是稳定标识
    creator_key = str(info.get("author_did") or handle)
    save_content_item = {
        "post_id": post_id,
        "post_url": str(info.get("post_url") or ""),
        "post_type": str(info.get("post_type") or ""),
        "title": str(info.get("title") or "")[:500],
        "desc": str(info.get("desc") or "")[:500],
        "create_time": _to_int(info.get("created_at")),
        "creator_hash": anonymize_user_id(creator_key),
        "nickname": mask_nickname(handle),
        "liked_count": _to_int(info.get("like_count")),
        "comment_count": str(_to_int(info.get("reply_count"))),
        "repost_count": str(_to_int(info.get("repost_count"))),
        "cover_url": str(info.get("cover_url") or ""),
        "video_url": str(info.get("video_url") or ""),
        "source_keyword": source_keyword_var.get(),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    utils.logger.info(
        f"[store.bluesky.update_bluesky_post] bluesky post id:{post_id}, "
        f"title:{save_content_item.get('title')}"
    )
    await BlueskyStoreFactory.create_store().store_content(content_item=save_content_item)


async def update_bluesky_comment(post_id: str, comment_item: Dict):
    comment_id = str(comment_item.get("id") or "").strip()
    if not comment_id:
        return
    handle = str(comment_item.get("author") or "")
    creator_key = str(comment_item.get("author_did") or handle)
    save_comment_item = {
        "comment_id": comment_id,
        "parent_comment_id": str(comment_item.get("parent_id") or "0"),
        "post_id": str(post_id),
        "content": comment_item.get("text") or "",
        "creator_hash": anonymize_user_id(creator_key),
        "nickname": mask_nickname(handle),
        "like_count": str(_to_int(comment_item.get("like_count"))),
        "sub_comment_count": str(_to_int(comment_item.get("reply_count"))),
        "create_time": _to_int(comment_item.get("created_at")),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    await BlueskyStoreFactory.create_store().store_comment(comment_item=save_comment_item)
