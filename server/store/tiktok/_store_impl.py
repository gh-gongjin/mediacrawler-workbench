# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TikTok 存储实现：文件（CSV/JSON/JSONL）、数据库、MongoDB 与 Excel。"""

from typing import Dict

from sqlalchemy import select

from base.base_crawler import AbstractStore
from database.db_session import get_session
from database.models import TikTokComment, TikTokPost
from database.mongodb_store_base import MongoDBStoreBase
from tools import utils
from tools.async_file_writer import AsyncFileWriter
from var import crawler_type_var


class TikTokCsvStoreImplement(AbstractStore):
    def __init__(self):
        self.file_writer = AsyncFileWriter(
            crawler_type=crawler_type_var.get(),
            platform="tk"
        )

    async def store_content(self, content_item: Dict):
        await self.file_writer.write_to_csv(item=content_item, item_type="posts")

    async def store_comment(self, comment_item: Dict):
        await self.file_writer.write_to_csv(item=comment_item, item_type="comments")

    async def store_creator(self, creator: Dict):
        await self.file_writer.write_to_csv(item=creator, item_type="creators")


class TikTokJsonStoreImplement(AbstractStore):
    def __init__(self):
        self.file_writer = AsyncFileWriter(
            crawler_type=crawler_type_var.get(),
            platform="tk"
        )

    async def store_content(self, content_item: Dict):
        await self.file_writer.write_single_item_to_json(item=content_item, item_type="posts")

    async def store_comment(self, comment_item: Dict):
        await self.file_writer.write_single_item_to_json(item=comment_item, item_type="comments")

    async def store_creator(self, creator: Dict):
        await self.file_writer.write_single_item_to_json(item=creator, item_type="creators")


class TikTokJsonlStoreImplement(AbstractStore):
    def __init__(self):
        self.file_writer = AsyncFileWriter(
            crawler_type=crawler_type_var.get(),
            platform="tk"
        )

    async def store_content(self, content_item: Dict):
        await self.file_writer.write_to_jsonl(item=content_item, item_type="posts")

    async def store_comment(self, comment_item: Dict):
        await self.file_writer.write_to_jsonl(item=comment_item, item_type="comments")

    async def store_creator(self, creator: Dict):
        await self.file_writer.write_to_jsonl(item=creator, item_type="creators")


class TikTokDbStoreImplement(AbstractStore):
    async def store_content(self, content_item: Dict):
        post_id = content_item.get("post_id")
        content_item["liked_count"] = int(content_item.get("liked_count", 0) or 0)
        content_item["create_time"] = int(content_item.get("create_time", 0) or 0)
        content_item["comment_count"] = str(content_item.get("comment_count", "") or "")
        content_item["share_count"] = str(content_item.get("share_count", "") or "")
        content_item["collect_count"] = str(content_item.get("collect_count", "") or "")
        content_item["view_count"] = str(content_item.get("view_count", "") or "")

        async with get_session() as session:
            result = await session.execute(
                select(TikTokPost).where(TikTokPost.post_id == post_id)
            )
            post_detail = result.scalar_one_or_none()

            if not post_detail:
                content_item["add_ts"] = utils.get_current_timestamp()
                content_item["last_modify_ts"] = utils.get_current_timestamp()
                session.add(TikTokPost(**content_item))
            else:
                content_item["last_modify_ts"] = utils.get_current_timestamp()
                for key, value in content_item.items():
                    setattr(post_detail, key, value)
            await session.commit()

    async def store_comment(self, comment_item: Dict):
        comment_id = comment_item.get("comment_id")
        comment_item["create_time"] = int(comment_item.get("create_time", 0) or 0)
        comment_item["like_count"] = str(comment_item.get("like_count", "0"))
        comment_item["sub_comment_count"] = str(comment_item.get("sub_comment_count", "0"))
        comment_item["parent_comment_id"] = str(comment_item.get("parent_comment_id", "0"))

        async with get_session() as session:
            result = await session.execute(
                select(TikTokComment).where(TikTokComment.comment_id == comment_id)
            )
            comment_detail = result.scalar_one_or_none()

            if not comment_detail:
                comment_item["add_ts"] = utils.get_current_timestamp()
                comment_item["last_modify_ts"] = utils.get_current_timestamp()
                session.add(TikTokComment(**comment_item))
            else:
                comment_item["last_modify_ts"] = utils.get_current_timestamp()
                for key, value in comment_item.items():
                    setattr(comment_detail, key, value)
            await session.commit()

    async def store_creator(self, creator: Dict):
        # 教学版：账号资料不落库
        pass


class TikTokSqliteStoreImplement(TikTokDbStoreImplement):
    pass


class TikTokMongoStoreImplement(AbstractStore):
    def __init__(self):
        self.mongo_store = MongoDBStoreBase(collection_prefix="tk")

    async def store_content(self, content_item: Dict):
        post_id = content_item.get("post_id")
        if not post_id:
            return
        await self.mongo_store.save_or_update(
            collection_suffix="posts",
            query={"post_id": post_id},
            data=content_item
        )
        utils.logger.info(f"[TikTokMongoStoreImplement.store_content] Saved post {post_id} to MongoDB")

    async def store_comment(self, comment_item: Dict):
        comment_id = comment_item.get("comment_id")
        if not comment_id:
            return
        await self.mongo_store.save_or_update(
            collection_suffix="comments",
            query={"comment_id": comment_id},
            data=comment_item
        )
        utils.logger.info(f"[TikTokMongoStoreImplement.store_comment] Saved comment {comment_id} to MongoDB")

    async def store_creator(self, creator: Dict):
        pass


class TikTokExcelStoreImplement:
    """TikTok Excel 存储 - 全局单例"""

    def __new__(cls, *args, **kwargs):
        from store.excel_store_base import ExcelStoreBase
        return ExcelStoreBase.get_instance(
            platform="tk",
            crawler_type=crawler_type_var.get()
        )
