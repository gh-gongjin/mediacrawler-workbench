# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条存储入口：采集层统一字段 -> 作品/评论记录。"""

from typing import Dict

import config
from base.base_crawler import AbstractStore
from store.progress import with_progress_counting
from tools import utils
from tools.user_hash import anonymize_user_id, mask_nickname
from var import source_keyword_var

from ._store_impl import (
    ToutiaoCsvStoreImplement,
    ToutiaoDbStoreImplement,
    ToutiaoExcelStoreImplement,
    ToutiaoJsonStoreImplement,
    ToutiaoJsonlStoreImplement,
    ToutiaoMongoStoreImplement,
    ToutiaoSqliteStoreImplement,
)


class ToutiaoStoreFactory:
    STORES = {
        "csv": ToutiaoCsvStoreImplement,
        "db": ToutiaoDbStoreImplement,
        "postgres": ToutiaoDbStoreImplement,
        "json": ToutiaoJsonStoreImplement,
        "jsonl": ToutiaoJsonlStoreImplement,
        "sqlite": ToutiaoSqliteStoreImplement,
        "mongodb": ToutiaoMongoStoreImplement,
        "excel": ToutiaoExcelStoreImplement,
    }

    @staticmethod
    def create_store() -> AbstractStore:
        store_class = ToutiaoStoreFactory.STORES.get(config.SAVE_DATA_OPTION)
        if not store_class:
            raise ValueError(
                "[ToutiaoStoreFactory.create_store] Invalid save option, "
                "supported: csv/json/jsonl/db/sqlite/postgres/mongodb/excel"
            )
        return with_progress_counting(store_class(), config.SAVE_DATA_OPTION)


def _to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def update_toutiao_post(info: Dict):
    post_id = str(info.get("post_id") or "").strip()
    if not post_id:
        utils.logger.warning("[store.toutiao.update_toutiao_post] 缺少作品 ID，跳过")
        return

    author = str(info.get("author") or "")
    author_id = str(info.get("author_id") or "") or author
    save_content_item = {
        "post_id": post_id,
        "post_url": str(info.get("post_url") or ""),
        "post_type": str(info.get("post_type") or ""),
        "title": str(info.get("title") or "")[:500],
        "desc": str(info.get("desc") or "")[:500],
        "body_text": str(info.get("body_text") or ""),
        # 图文混排的顺序块（text / image），详情页靠它把配图放回原来的段落位置
        "body_blocks": [
            block for block in (info.get("body_blocks") or []) if isinstance(block, dict)
        ],
        "create_time": _to_int(info.get("created_at")),
        "creator_hash": anonymize_user_id(author_id),
        "nickname": mask_nickname(author),
        "liked_count": _to_int(info.get("liked_count")),
        "comment_count": str(_to_int(info.get("comment_count"))),
        "tags": str(info.get("tags") or ""),
        "cover_url": str(info.get("cover_url") or ""),
        "video_url": str(info.get("video_url") or ""),
        "source_keyword": source_keyword_var.get(),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    utils.logger.info(
        f"[store.toutiao.update_toutiao_post] toutiao post id:{post_id}, "
        f"type:{save_content_item.get('post_type')}, title:{save_content_item.get('title')}"
    )
    await ToutiaoStoreFactory.create_store().store_content(content_item=save_content_item)


async def update_toutiao_comment(post_id: str, comment_item: Dict):
    comment_id = str(comment_item.get("id") or "").strip()
    if not comment_id:
        return
    author = str(comment_item.get("author") or "")
    author_id = str(comment_item.get("author_id") or "") or author
    save_comment_item = {
        "comment_id": comment_id,
        "parent_comment_id": str(comment_item.get("parent_comment_id") or "0"),
        "post_id": str(post_id),
        "content": comment_item.get("content") or "",
        "creator_hash": anonymize_user_id(author_id),
        "nickname": mask_nickname(author),
        "like_count": str(_to_int(comment_item.get("like_count"))),
        "sub_comment_count": str(_to_int(comment_item.get("sub_comment_count"))),
        "create_time": _to_int(comment_item.get("create_time")),
        "last_modify_ts": utils.get_current_timestamp(),
    }
    await ToutiaoStoreFactory.create_store().store_comment(comment_item=save_comment_item)
