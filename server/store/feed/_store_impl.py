# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""RSS 存储实现：文件（CSV/JSON/JSONL）、数据库、MongoDB 与 Excel。"""

from typing import Dict

from sqlalchemy import select

from base.base_crawler import AbstractStore
from database.db_session import get_session
from database.models import FeedPost
from database.mongodb_store_base import MongoDBStoreBase
from tools import utils
from tools.async_file_writer import AsyncFileWriter
from var import crawler_type_var


class FeedCsvStoreImplement(AbstractStore):
    def __init__(self):
        self.file_writer = AsyncFileWriter(
            crawler_type=crawler_type_var.get(),
            platform="feed"
        )

    async def store_content(self, content_item: Dict):
        await self.file_writer.write_to_csv(item=content_item, item_type="posts")

    async def store_comment(self, comment_item: Dict):
        # 订阅源条目没有评论结构
        pass

    async def store_creator(self, creator: Dict):
        await self.file_writer.write_to_csv(item=creator, item_type="creators")


class FeedJsonStoreImplement(AbstractStore):
    def __init__(self):
        self.file_writer = AsyncFileWriter(
            crawler_type=crawler_type_var.get(),
            platform="feed"
        )

    async def store_content(self, content_item: Dict):
        await self.file_writer.write_single_item_to_json(item=content_item, item_type="posts")

    async def store_comment(self, comment_item: Dict):
        pass

    async def store_creator(self, creator: Dict):
        await self.file_writer.write_single_item_to_json(item=creator, item_type="creators")


class FeedJsonlStoreImplement(AbstractStore):
    def __init__(self):
        self.file_writer = AsyncFileWriter(
            crawler_type=crawler_type_var.get(),
            platform="feed"
        )

    async def store_content(self, content_item: Dict):
        await self.file_writer.write_to_jsonl(item=content_item, item_type="posts")

    async def store_comment(self, comment_item: Dict):
        pass

    async def store_creator(self, creator: Dict):
        await self.file_writer.write_to_jsonl(item=creator, item_type="creators")


class FeedDbStoreImplement(AbstractStore):
    async def store_content(self, content_item: Dict):
        post_id = content_item.get("post_id")
        content_item["liked_count"] = int(content_item.get("liked_count", 0) or 0)
        content_item["create_time"] = int(content_item.get("create_time", 0) or 0)
        content_item["comment_count"] = str(content_item.get("comment_count", "") or "")

        async with get_session() as session:
            result = await session.execute(
                select(FeedPost).where(FeedPost.post_id == post_id)
            )
            post_detail = result.scalar_one_or_none()

            if not post_detail:
                content_item["add_ts"] = utils.get_current_timestamp()
                content_item["last_modify_ts"] = utils.get_current_timestamp()
                session.add(FeedPost(**content_item))
            else:
                content_item["last_modify_ts"] = utils.get_current_timestamp()
                for key, value in content_item.items():
                    setattr(post_detail, key, value)
            await session.commit()

    async def store_comment(self, comment_item: Dict):
        # 订阅源条目没有评论结构
        pass

    async def store_creator(self, creator: Dict):
        # 教学版：订阅源资料不落库
        pass


class FeedSqliteStoreImplement(FeedDbStoreImplement):
    pass


class FeedMongoStoreImplement(AbstractStore):
    def __init__(self):
        self.mongo_store = MongoDBStoreBase(collection_prefix="feed")

    async def store_content(self, content_item: Dict):
        post_id = content_item.get("post_id")
        if not post_id:
            return
        await self.mongo_store.save_or_update(
            collection_suffix="posts",
            query={"post_id": post_id},
            data=content_item
        )
        utils.logger.info(f"[FeedMongoStoreImplement.store_content] Saved post {post_id} to MongoDB")

    async def store_comment(self, comment_item: Dict):
        pass

    async def store_creator(self, creator: Dict):
        pass


class FeedExcelStoreImplement:
    """RSS Excel 存储 - 全局单例"""

    def __new__(cls, *args, **kwargs):
        from store.excel_store_base import ExcelStoreBase
        return ExcelStoreBase.get_instance(
            platform="feed",
            crawler_type=crawler_type_var.get()
        )
