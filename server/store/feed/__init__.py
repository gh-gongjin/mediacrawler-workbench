# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""RSS 存储入口：订阅源条目 -> 统一的内容记录。"""

from typing import Dict

import config
from base.base_crawler import AbstractStore
from store.progress import with_progress_counting
from tools import utils
from tools.user_hash import anonymize_user_id, mask_nickname
from var import source_keyword_var

from ._store_impl import (
    FeedCsvStoreImplement,
    FeedDbStoreImplement,
    FeedExcelStoreImplement,
    FeedJsonStoreImplement,
    FeedJsonlStoreImplement,
    FeedMongoStoreImplement,
    FeedSqliteStoreImplement,
)


class FeedStoreFactory:
    STORES = {
        "csv": FeedCsvStoreImplement,
        "db": FeedDbStoreImplement,
        "postgres": FeedDbStoreImplement,
        "json": FeedJsonStoreImplement,
        "jsonl": FeedJsonlStoreImplement,
        "sqlite": FeedSqliteStoreImplement,
        "mongodb": FeedMongoStoreImplement,
        "excel": FeedExcelStoreImplement,
    }

    @staticmethod
    def create_store() -> AbstractStore:
        store_class = FeedStoreFactory.STORES.get(config.SAVE_DATA_OPTION)
        if not store_class:
            raise ValueError(
                "[FeedStoreFactory.create_store] Invalid save option, "
                "supported: csv/json/jsonl/db/sqlite/postgres/mongodb/excel"
            )
        return with_progress_counting(store_class(), config.SAVE_DATA_OPTION)


def _to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def update_feed_post(info: Dict):
    post_id = str(info.get("post_id") or "").strip()
    if not post_id:
        utils.logger.warning("[store.feed.update_feed_post] 缺少条目 ID，跳过")
        return

    author = str(info.get("author") or "")
    # 作者没有名字时用订阅源地址兜底，保证同一订阅源的条目归到同一个人名下
    creator_key = str(info.get("author_id") or info.get("feed_url") or author)
    save_content_item = {
        "post_id": post_id,
        "post_url": str(info.get("post_url") or ""),
        "post_type": str(info.get("post_type") or ""),
        "title": str(info.get("title") or "")[:500],
        "desc": str(info.get("desc") or "")[:500],
        "body_text": str(info.get("body_text") or ""),
        "create_time": _to_int(info.get("created_at")),
        "creator_hash": anonymize_user_id(creator_key),
        "nickname": mask_nickname(author),
        "liked_count": _to_int(info.get("liked_count")),
        "comment_count": str(_to_int(info.get("comment_count"))),
        "tags": str(info.get("tags") or ""),
        "cover_url": str(info.get("cover_url") or ""),
        "source_keyword": source_keyword_var.get(),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    utils.logger.info(
        f"[store.feed.update_feed_post] feed entry id:{post_id}, "
        f"title:{save_content_item.get('title')}"
    )
    await FeedStoreFactory.create_store().store_content(content_item=save_content_item)
