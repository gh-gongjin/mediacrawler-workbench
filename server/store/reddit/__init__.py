# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Reddit 存储入口：接口原始数据 -> 统一的帖子/评论记录。"""

from typing import Dict

import config
from base.base_crawler import AbstractStore
from store.progress import with_progress_counting
from tools import utils
from tools.user_hash import anonymize_user_id, mask_nickname
from var import source_keyword_var

from ._store_impl import (
    RedditCsvStoreImplement,
    RedditDbStoreImplement,
    RedditExcelStoreImplement,
    RedditJsonStoreImplement,
    RedditJsonlStoreImplement,
    RedditMongoStoreImplement,
    RedditSqliteStoreImplement,
)


class RedditStoreFactory:
    STORES = {
        "csv": RedditCsvStoreImplement,
        "db": RedditDbStoreImplement,
        "postgres": RedditDbStoreImplement,
        "json": RedditJsonStoreImplement,
        "jsonl": RedditJsonlStoreImplement,
        "sqlite": RedditSqliteStoreImplement,
        "mongodb": RedditMongoStoreImplement,
        "excel": RedditExcelStoreImplement,
    }

    @staticmethod
    def create_store() -> AbstractStore:
        store_class = RedditStoreFactory.STORES.get(config.SAVE_DATA_OPTION)
        if not store_class:
            raise ValueError(
                "[RedditStoreFactory.create_store] Invalid save option, "
                "supported: csv/json/jsonl/db/sqlite/postgres/mongodb/excel"
            )
        return with_progress_counting(store_class(), config.SAVE_DATA_OPTION)


def _to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def update_reddit_post(info: Dict):
    post_id = str(info.get("post_id") or "").strip()
    if not post_id:
        utils.logger.warning("[store.reddit.update_reddit_post] 缺少帖子 ID，跳过")
        return

    author = str(info.get("author") or "")
    save_content_item = {
        "post_id": post_id,
        "post_url": str(info.get("post_url") or ""),
        "post_type": str(info.get("post_type") or ""),
        "title": str(info.get("title") or "")[:500],
        "desc": str(info.get("desc") or "")[:500],
        "create_time": _to_int(info.get("created_utc")),
        "creator_hash": anonymize_user_id(author),
        "nickname": mask_nickname(author),
        "liked_count": _to_int(info.get("score")),
        "comment_count": str(_to_int(info.get("num_comments"))),
        "upvote_ratio": str(info.get("upvote_ratio") or ""),
        "subreddit": str(info.get("subreddit") or ""),
        "domain": str(info.get("domain") or ""),
        "cover_url": str(info.get("cover_url") or ""),
        "video_url": str(info.get("video_url") or ""),
        "source_keyword": source_keyword_var.get(),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    utils.logger.info(
        f"[store.reddit.update_reddit_post] reddit post id:{post_id}, "
        f"title:{save_content_item.get('title')}"
    )
    await RedditStoreFactory.create_store().store_content(content_item=save_content_item)


async def update_reddit_comment(post_id: str, comment_item: Dict):
    comment_id = str(comment_item.get("id") or "").strip()
    if not comment_id:
        return
    author = str(comment_item.get("author") or "")
    save_comment_item = {
        "comment_id": comment_id,
        "parent_comment_id": str(comment_item.get("parent_id") or "0"),
        "post_id": str(post_id),
        "content": comment_item.get("body") or "",
        "creator_hash": anonymize_user_id(author),
        "nickname": mask_nickname(author),
        "like_count": str(_to_int(comment_item.get("score"))),
        "sub_comment_count": str(_to_int(comment_item.get("reply_count"))),
        "create_time": _to_int(comment_item.get("created_utc")),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    await RedditStoreFactory.create_store().store_comment(comment_item=save_comment_item)
