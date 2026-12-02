# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""今日头条采集主流程：作者作品分页、详情补全、评论与断点续采。

一期只做「按作者采集」：作者页作品流分 ``profile_all``（文章与视频）
和 ``pc_profile_ugc``（微头条）两路，抓到同一个作者时按作品 ID 去重。
二期补上「按关键词搜索」：搜索页是服务端渲染的，卡片数据内嵌在页面里，
按资讯、视频、微头条三个页签依次翻页。

断点记在 ``runtime/toutiao_cursors.json``：每翻一页、且这一页入库后
才把下一页游标写盘；正常抓到底或达到本轮上限时清掉断点。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Dict, List, Optional, Set

import config
import paths
from base.base_crawler import AbstractCrawler
from media_downloader import MediaDownloader
from store import toutiao as toutiao_store
from tools import utils
from tools.crawl_progress import record_target_title
from tools.proxy import describe_proxy, resolve_proxy
from var import crawler_type_var, source_keyword_var

from .client import (
    FEED_CATEGORY_ALL,
    FEED_CATEGORY_UGC,
    ToutiaoClient,
)
from .exception import ToutiaoError, ToutiaoFetchError
from .media import build_media_items
from .helpers import (
    ToutiaoInputError,
    build_post_url,
    is_short_post_link,
    parse_author_input,
    parse_post_input,
)
from .parser import (
    POST_TYPE_ARTICLE,
    POST_TYPE_MICRO,
    POST_TYPE_VIDEO,
    SEARCH_TAB_INFORMATION,
    SEARCH_TAB_VIDEO,
    SEARCH_TAB_WEITOUTIAO,
    has_more,
    next_cursor,
    parse_comment_page,
    parse_feed_item,
    parse_reply_page,
    parse_search_item,
)

# 断点文件：键为 "<author_token>:<category>"，值 {"cursor": int, "updated_at": int}
CURSOR_FILE = paths.RUNTIME_DIR / "toutiao_cursors.json"
# 单页评论请求条数（接口默认 10）
COMMENT_PAGE_SIZE = 20
# 搜索页签顺序：资讯 → 视频 → 微头条（见 docs/头条采集二期方案.md 4.6）
SEARCH_TABS = (SEARCH_TAB_INFORMATION, SEARCH_TAB_VIDEO, SEARCH_TAB_WEITOUTIAO)
# 单个页签最多翻多少页，防止全是重复结果时一直翻下去
SEARCH_MAX_PAGES_PER_TAB = 10


def _cursor_key(token: str, category: str) -> str:
    return f"{token}:{category}"


def _search_cursor_key(keyword: str, tab: str) -> str:
    return f"search:{keyword}:{tab}"


def _load_cursors() -> Dict[str, dict]:
    try:
        data = json.loads(CURSOR_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_cursors(items: Dict[str, dict]) -> None:
    try:
        CURSOR_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_path = CURSOR_FILE.with_name(CURSOR_FILE.name + ".tmp")
        temp_path.write_text(
            json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temp_path, CURSOR_FILE)
    except OSError as exc:
        utils.logger.warning(f"[ToutiaoCrawler] 保存断点失败: {exc}")


def resume_cursor(token: str, category: str) -> int:
    return _resume_key(_cursor_key(token, category))


def save_cursor(token: str, category: str, cursor: int) -> None:
    _save_key(_cursor_key(token, category), cursor)


def clear_cursor(token: str, category: str) -> None:
    _clear_key(_cursor_key(token, category))


def resume_search_cursor(keyword: str, tab: str) -> int:
    return _resume_key(_search_cursor_key(keyword, tab))


def save_search_cursor(keyword: str, tab: str, page_num: int) -> None:
    _save_key(_search_cursor_key(keyword, tab), page_num)


def clear_search_cursor(keyword: str, tab: str) -> None:
    _clear_key(_search_cursor_key(keyword, tab))


def _resume_key(key: str) -> int:
    record = _load_cursors().get(key) or {}
    try:
        return max(0, int(record.get("cursor") or 0))
    except (TypeError, ValueError):
        return 0


def _save_key(key: str, cursor: int) -> None:
    items = _load_cursors()
    items[key] = {
        "cursor": max(0, int(cursor or 0)),
        "updated_at": int(time.time()),
    }
    _write_cursors(items)


def _clear_key(key: str) -> None:
    items = _load_cursors()
    if items.pop(key, None) is not None:
        _write_cursors(items)


class ToutiaoCrawler(AbstractCrawler):

    def __init__(self):
        self.client: Optional[ToutiaoClient] = None
        self._media_downloader: Optional[MediaDownloader] = None

    async def start(self):
        proxy = resolve_proxy(getattr(config, "TOUTIAO_PROXY", ""))
        utils.logger.info(f"[ToutiaoCrawler.start] 代理: {describe_proxy(proxy)}")

        is_headless = bool(
            getattr(config, "CDP_HEADLESS", getattr(config, "HEADLESS", True))
        )
        self.client = ToutiaoClient(
            cookie=getattr(config, "COOKIES", "") or "",
            proxy=proxy,
            headless=is_headless,
            request_timeout=int(getattr(config, "TOUTIAO_TIMEOUT", 45)),
            min_interval=float(getattr(config, "TOUTIAO_REQUEST_INTERVAL", 1.2)),
            user_agent=getattr(config, "TOUTIAO_USER_AGENT", "") or "",
        )
        crawler_type_var.set(config.CRAWLER_TYPE)
        try:
            await self.client.start()
            if config.CRAWLER_TYPE == "detail":
                await self.get_specified_posts(config.TOUTIAO_SPECIFIED_ID_LIST)
            elif config.CRAWLER_TYPE == "creator":
                await self.get_creator_posts(config.TOUTIAO_CREATOR_ID_LIST)
            elif config.CRAWLER_TYPE == "search":
                await self.search()
            else:
                utils.logger.warning(
                    f"[ToutiaoCrawler.start] 未知采集模式: {config.CRAWLER_TYPE}"
                )
        finally:
            await self.client.close()
            self.client = None
        utils.logger.info("[ToutiaoCrawler.start] Toutiao Crawler finished ...")

    async def launch_browser(self, *args, **kwargs):
        """头条的浏览器由 ToutiaoClient 自己管理。"""
        raise NotImplementedError("ToutiaoCrawler 不单独启动浏览器")

    async def search(self):
        """按关键词搜索作品：资讯、视频、微头条三个页签轮转翻页。

        搜索页是服务端渲染的，卡片数据直接内嵌在页面里，不需要签名；
        取到卡片后复用一期的详情、评论、媒体链路落库。
        """
        if self.client is None:
            utils.logger.error("[ToutiaoCrawler.search] 采集器尚未启动")
            return
        keywords = [
            part.strip() for part in str(config.KEYWORDS or "").split(",") if part.strip()
        ]
        if not keywords:
            utils.logger.error("[ToutiaoCrawler.search] 没有配置关键词")
            return

        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for keyword in keywords:
            source_keyword_var.set(keyword)
            utils.logger.info(f"[ToutiaoCrawler.search] 当前搜索关键词: {keyword}")
            collected = await self._collect_search(keyword, limit)
            utils.logger.info(
                f"[ToutiaoCrawler.search] 关键词「{keyword}」共采集 {collected} 条"
            )

    async def _collect_search(self, keyword: str, limit: int) -> int:
        """三个页签轮流翻页。

        一个页签单独就能翻出几十页，顺序翻完一个再换下一个的话，
        额度会被资讯页签吃光、视频和微头条一条都轮不到，所以改成轮转。
        """
        known_ids: Set[str] = set()
        page_nums = {tab: resume_search_cursor(keyword, tab) for tab in SEARCH_TABS}
        active = list(SEARCH_TABS)
        collected = 0

        while active and collected < limit:
            for tab in list(active):
                if collected >= limit:
                    break
                page_num = page_nums[tab]
                try:
                    cards = await self.client.fetch_search_page(keyword, tab, page_num)
                except ToutiaoError as exc:
                    utils.logger.error(
                        f"[ToutiaoCrawler._collect_search] {keyword} / {tab} 搜索失败: {exc}"
                    )
                    if collected == 0 and (
                        "人机验证" in str(exc)
                        or "搜索页没有渲染出结果卡片" in str(exc)
                        or "登录" in str(exc)
                    ):
                        await utils.handle_expired_login(
                            "tt",
                            f"今日头条登录凭证已失效或触发验证拦截（{exc}），请重新扫码登录更新凭证",
                        )
                    if "人机验证" in str(exc):
                        # 被挡了就把断点留着，等用户手动过验证后接着跑
                        return collected
                    active.remove(tab)
                    continue

                items: List[Dict] = []
                for card in cards:
                    info = parse_search_item(card)
                    if not info or info["post_id"] in known_ids:
                        continue
                    known_ids.add(info["post_id"])
                    items.append(info)
                utils.logger.info(
                    f"[ToutiaoCrawler._collect_search] {keyword}/{tab} "
                    f"第 {page_num} 页 {len(items)} 条"
                )
                if not cards:
                    active.remove(tab)
                    utils.logger.info(
                        f"[ToutiaoCrawler._collect_search] {keyword}/{tab} 没有更多结果"
                    )
                    continue

                for info in items:
                    if collected >= limit:
                        break
                    await self._process_post(info)
                    collected += 1

                page_nums[tab] = page_num + 1
                if page_nums[tab] > SEARCH_MAX_PAGES_PER_TAB:
                    active.remove(tab)
                    utils.logger.warning(
                        f"[ToutiaoCrawler._collect_search] {keyword}/{tab} "
                        f"超过 {SEARCH_MAX_PAGES_PER_TAB} 页，停止翻页"
                    )
                    continue
                save_search_cursor(keyword, tab, page_nums[tab])
                await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

        # 跑完一轮或达到上限：上限到了不算"抓到底"，清掉断点让下次从头来
        for tab in SEARCH_TABS:
            clear_search_cursor(keyword, tab)
        return collected

    # ------------------------------------------------------------------ 作者模式

    async def get_creator_posts(self, creator_inputs: List[str]):
        if not creator_inputs:
            utils.logger.warning("[ToutiaoCrawler.get_creator_posts] 未提供作者")
            return
        limit = max(1, int(config.CRAWLER_MAX_NOTES_COUNT))
        for creator_input in creator_inputs:
            try:
                kind, value = parse_author_input(creator_input)
            except ToutiaoInputError as exc:
                utils.logger.error(f"[ToutiaoCrawler.get_creator_posts] {exc}")
                continue
            source_keyword_var.set(value)
            try:
                token = await self._open_author(kind, value)
            except ToutiaoError as exc:
                utils.logger.error(f"[ToutiaoCrawler.get_creator_posts] {exc}")
                continue

            utils.logger.info(
                f"[ToutiaoCrawler.get_creator_posts] 作者 token: {token}, 上限: {limit}"
            )
            known_ids: Set[str] = set()
            collected = 0
            for category in (FEED_CATEGORY_ALL, FEED_CATEGORY_UGC):
                if collected >= limit:
                    break
                try:
                    collected += await self._collect_feed(
                        token, category, known_ids, limit - collected
                    )
                except ToutiaoError as exc:
                    utils.logger.error(
                        f"[ToutiaoCrawler.get_creator_posts] {category} 采集失败: {exc}"
                    )

    async def _open_author(self, kind: str, value: str) -> str:
        if self.client is None:
            raise ToutiaoFetchError("采集器尚未启动")
        if kind == "token":
            await self.client.open_author(value)
            return value
        token = await self.client.open_author_by_id(value)
        if not token:
            raise ToutiaoFetchError(
                f"数字主页地址没有跳到作者 token 页，无法按作者采集: {value}"
            )
        return token

    async def _collect_feed(
        self,
        token: str,
        category: str,
        known_ids: Set[str],
        remaining: int,
    ) -> int:
        if self.client is None:
            return 0
        cursor = resume_cursor(token, category)
        if cursor:
            utils.logger.info(
                f"[ToutiaoCrawler._collect_feed] {category} 从断点继续: cursor={cursor}"
            )

        processed = 0
        while processed < remaining:
            body = await self.client.fetch_feed(token, category, cursor)
            items = self._page_items(body, known_ids)
            next_value = next_cursor(body)
            more = has_more(body)
            utils.logger.info(
                f"[ToutiaoCrawler._collect_feed] {category} 本页 {len(items)} 条, "
                f"has_more={more}, next={next_value}"
            )

            for info in items:
                if processed >= remaining:
                    break
                known_ids.add(info["post_id"])
                await self._process_post(info)
                processed += 1

            if processed >= remaining:
                # 本轮上限到了不算"抓到底"，清掉断点让下次从头来
                clear_cursor(token, category)
                break
            if not more or next_value <= 0:
                clear_cursor(token, category)
                utils.logger.info(f"[ToutiaoCrawler._collect_feed] {category} 已到最后一页")
                break
            if not items and next_value == cursor:
                clear_cursor(token, category)
                utils.logger.warning(
                    f"[ToutiaoCrawler._collect_feed] {category} 游标没有前进，停止翻页"
                )
                break
            cursor = next_value
            save_cursor(token, category, cursor)
        return processed

    @staticmethod
    def _page_items(body: Dict, known_ids: Set[str]) -> List[Dict]:
        items: List[Dict] = []
        for raw in body.get("data") or []:
            info = parse_feed_item(raw)
            if not info or info["post_id"] in known_ids:
                continue
            items.append(info)
        return items

    # ------------------------------------------------------------------ 详情模式

    async def get_specified_posts(self, post_inputs: List[str]):
        if not post_inputs:
            utils.logger.warning("[ToutiaoCrawler.get_specified_posts] 未提供作品")
            return
        for post_input in post_inputs:
            kind, post_id = "", ""
            try:
                kind, post_id = parse_post_input(post_input)
            except ToutiaoInputError as exc:
                # 分享按钮给的是 /is/<code>/ 短链，里面没有作品 ID，
                # 先跟随一次 302 换成真实作品页再重新解析
                resolved = ""
                if is_short_post_link(post_input) and self.client is not None:
                    resolved = await self.client.resolve_short_url(post_input)
                if not resolved:
                    utils.logger.error(f"[ToutiaoCrawler.get_specified_posts] {exc}")
                    continue
                try:
                    kind, post_id = parse_post_input(resolved)
                except ToutiaoInputError:
                    utils.logger.error(
                        "[ToutiaoCrawler.get_specified_posts] 短链跳转后仍不是作品页: "
                        f"{post_input} -> {resolved}"
                    )
                    continue

            url = build_post_url(kind, post_id)
            source_keyword_var.set(url)
            info = {
                "post_id": post_id,
                "post_url": url,
                "post_type": kind,
                "title": "",
                "desc": "",
                "body_text": "",
                "body_images": [],
                "cover_url": "",
                "video_url": "",
                "duration": 0,
                "created_at": 0,
                "liked_count": 0,
                "comment_count": 0,
                "tags": "",
                "author": "",
                "author_id": "",
            }
            await self._process_post(info, target=post_input)

    # ------------------------------------------------------------------ 单条作品

    async def _process_post(self, info: Dict, target: str = "") -> None:
        """``target`` 是详情模式下用户贴进来的原始输入，用来回填任务标题。"""
        post_id = str(info.get("post_id") or "").strip()
        if not post_id:
            return
        utils.logger.info(
            f"[ToutiaoCrawler._process_post] 抓取 {info.get('post_type')} {post_id}"
        )
        enriched = info
        try:
            enriched = await self._enrich(info)
        except ToutiaoError as exc:
            utils.logger.warning(
                f"[ToutiaoCrawler._process_post] {post_id} 详情获取失败，"
                f"用列表数据入库: {exc}"
            )
        if target:
            # 任务列表显示标题比显示链接可读；列表数据也带 title，取不到详情时同样可用
            await record_target_title(target, str(enriched.get("title") or ""))
        try:
            await toutiao_store.update_toutiao_post(enriched)
            if config.ENABLE_GET_COMMENTS:
                await self._store_comments(post_id)
            await self._download_media(enriched)
        except Exception as exc:  # noqa: BLE001 - 单条失败不中断整轮
            utils.logger.error(
                f"[ToutiaoCrawler._process_post] 保存作品 {post_id} 失败: {exc}"
            )
        await asyncio.sleep(config.CRAWLER_MAX_SLEEP_SEC)

    async def _enrich(self, info: Dict) -> Dict:
        if self.client is None:
            return info
        post_type = info.get("post_type")
        if post_type == POST_TYPE_ARTICLE:
            detail = await self.client.fetch_article_detail(info["post_url"])
            return self._merge_article(info, detail)
        if post_type == POST_TYPE_VIDEO:
            detail = await self.client.fetch_video_detail(info["post_url"])
            return self._merge_video(info, detail)
        if post_type == POST_TYPE_MICRO:
            detail = await self.client.fetch_micro_detail(info["post_url"])
            return self._merge_micro(info, detail)
        return info

    @staticmethod
    def _merge_article(info: Dict, detail: Dict) -> Dict:
        merged = dict(info)
        detail_id = str(detail.get("post_id") or "")
        if detail_id and detail_id != info.get("post_id"):
            utils.logger.warning(
                f"[ToutiaoCrawler._merge_article] 详情页作品 ID 不一致: "
                f"{detail_id} != {info.get('post_id')}"
            )
        # 图文里可能嵌着视频，详情页的 video_url 留给媒体下载用
        for key in ("title", "body_text", "video_url"):
            if detail.get(key):
                merged[key] = detail[key]
        if detail.get("body_images"):
            merged["body_images"] = detail["body_images"]
            merged["cover_url"] = detail["body_images"][0]
        # 图文混排顺序块：少了这一行，详情页永远只能把配图全堆到文末
        if detail.get("body_blocks"):
            merged["body_blocks"] = detail["body_blocks"]
        if detail.get("created_at"):
            merged["created_at"] = detail["created_at"]
        if detail.get("author") and not merged.get("author"):
            merged["author"] = detail["author"]
        return merged

    @staticmethod
    def _merge_video(info: Dict, detail: Dict) -> Dict:
        merged = dict(info)
        for key in (
            "title",
            "cover_url",
            "video_url",
            "duration",
            "created_at",
            "author",
            "author_id",
            "liked_count",
            "comment_count",
        ):
            value = detail.get(key)
            if value:
                merged[key] = value
        if detail.get("body_images"):
            merged["body_images"] = detail["body_images"]
        return merged

    @staticmethod
    def _merge_micro(info: Dict, detail: Dict) -> Dict:
        merged = dict(info)
        # 微头条没有标题，全文进 body_text，列表兜底时 desc 才有内容
        for key in ("desc", "body_text", "video_url", "duration", "created_at", "author", "author_id"):
            value = detail.get(key)
            if value:
                merged[key] = value
        if detail.get("body_images"):
            merged["body_images"] = detail["body_images"]
            merged["cover_url"] = detail["body_images"][0]
        return merged

    # ------------------------------------------------------------------ 媒体

    async def _download_media(self, info: Dict) -> None:
        """媒体下载是旁路能力：任何异常都不能中断采集主流程。"""
        if not config.ENABLE_GET_MEDIA:
            return
        items = build_media_items(info)
        if not items:
            return
        try:
            await self._get_media_downloader().download_all(items)
        except Exception as exc:  # noqa: BLE001
            utils.logger.error(
                f"[ToutiaoCrawler._download_media] {info.get('post_id')} 媒体下载异常: {exc}"
            )

    def _get_media_downloader(self) -> MediaDownloader:
        proxy = self.client.proxy if self.client else None
        if self._media_downloader is None:
            self._media_downloader = MediaDownloader(
                platform="tt",
                proxy=proxy,
                extra_headers=self._media_headers(),
            )
        else:
            self._media_downloader.update_credentials(
                proxy=proxy, extra_headers=self._media_headers()
            )
        return self._media_downloader

    @staticmethod
    def _media_headers() -> Dict:
        return {"Referer": "https://www.toutiao.com/"}

    # ------------------------------------------------------------------ 评论

    async def _store_comments(self, post_id: str) -> None:
        if self.client is None:
            return
        limit = max(1, int(config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES))
        include_replies = bool(config.ENABLE_GET_SUB_COMMENTS)
        stored = 0
        offset = 0
        while stored < limit:
            try:
                body = await self.client.fetch_comments(
                    post_id, offset=offset, count=min(COMMENT_PAGE_SIZE, limit - stored)
                )
            except ToutiaoError as exc:
                utils.logger.error(
                    f"[ToutiaoCrawler._store_comments] {post_id} 取评论失败: {exc}"
                )
                return
            comments, next_offset, more = parse_comment_page(body)
            if not comments:
                break
            for comment in comments:
                replies = comment.get("reply_list") or []
                await toutiao_store.update_toutiao_comment(post_id, comment)
                stored += 1
                if include_replies and stored < limit:
                    stored += await self._store_replies(
                        post_id, comment, replies, limit - stored
                    )
                if stored >= limit:
                    break
            if not more:
                break
            offset = next_offset

    async def _store_replies(
        self,
        post_id: str,
        comment: Dict,
        inline_replies: List[Dict],
        allowance: int,
    ) -> int:
        replies = await self._collect_replies(comment, inline_replies, allowance)
        stored = 0
        for reply in replies:
            await toutiao_store.update_toutiao_comment(post_id, reply)
            stored += 1
        return stored

    async def _collect_replies(
        self, comment: Dict, inline_replies: List[Dict], allowance: int
    ) -> List[Dict]:
        """一级评论内嵌的回复优先，不够再翻 reply_list；按回复 ID 去重。"""
        if self.client is None or allowance <= 0:
            return []
        collected: List[Dict] = []
        seen: Set[str] = set()
        for reply in inline_replies:
            reply_id = str(reply.get("id") or "")
            if not reply_id or reply_id in seen:
                continue
            seen.add(reply_id)
            collected.append(reply)
            if len(collected) >= allowance:
                return collected

        comment_id = str(comment.get("id") or "")
        total = int(comment.get("sub_comment_count") or 0)
        # 内嵌回复的条数拿不到准数，只有总数明显多于已采时才继续翻
        if not comment_id or total <= len(inline_replies):
            return collected

        # 内嵌回复未必就是回复列表的头几条，从 0 翻靠 ID 去重更稳
        offset = 0
        while len(collected) < allowance:
            count = min(COMMENT_PAGE_SIZE, allowance - len(collected))
            try:
                body = await self.client.fetch_replies(
                    comment_id, offset=offset, count=count
                )
            except ToutiaoError as exc:
                utils.logger.warning(
                    f"[ToutiaoCrawler._collect_replies] {comment_id} 取回复失败: {exc}"
                )
                return collected
            replies, next_offset, more = parse_reply_page(body, comment_id)
            for reply in replies:
                reply_id = str(reply.get("id") or "")
                if not reply_id or reply_id in seen:
                    continue
                seen.add(reply_id)
                collected.append(reply)
                if len(collected) >= allowance:
                    return collected
            if not more or not replies or next_offset <= offset:
                return collected
            offset = next_offset
        return collected
