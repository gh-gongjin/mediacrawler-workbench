# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""评论分页游标断点的回归测试。

覆盖四件事：
1. tracker 层游标读写、作品完成后清游标、search 模式守卫；
2. 四家 client 从存档游标续跑并回报下一页位置（微博 max_id 编码、
   B站 续跑跳过首页置顶合并）；
3. detail 模式 core 把存档游标穿线给 client、回报写回进度文件；
4. manager 重试时把源 detail 断点并入新进度文件。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

import config
import tools.crawl_progress as crawl_progress
from api.schemas import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
from api.services.crawler_manager import CrawlerManager
from media_platform.bilibili.client import BilibiliClient
from media_platform.douyin import core as douyin_core
from media_platform.douyin.client import DouYinClient
from media_platform.weibo.client import WeiboClient
from media_platform.xhs.client import XiaoHongShuClient


def _progress_file(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    path.write_text(
        json.dumps({"run_id": "run-cursor", "counts": {"contents": 0, "comments": 0}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    return path


def _checkpoint(path):
    return json.loads(path.read_text(encoding="utf-8")).get("checkpoint")


def _detail_config(monkeypatch, *, crawler_type: str = "detail"):
    monkeypatch.setattr(config, "CRAWLER_TYPE", crawler_type, raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_COMMENTS", True, raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_MEDIA", False, raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)
    monkeypatch.setattr(config, "MAX_CONCURRENCY_NUM", 2, raising=False)


# ---------------------------------------------------------------------------
# tracker 层


@pytest.mark.asyncio
async def test_comment_cursor_roundtrip_and_pop_on_completion(tmp_path, monkeypatch):
    path = _progress_file(tmp_path, monkeypatch)

    # 无断点时先写游标：应创建 mode=detail 的断点记录
    await crawl_progress.record_comment_cursor("note-1", "cursor-a")
    assert _checkpoint(path) == {
        "mode": "detail",
        "processed_ids": [],
        "total": None,
        "comment_cursors": {"note-1": "cursor-a"},
    }
    assert await crawl_progress.get_comment_cursor("note-1") == "cursor-a"

    # 完成作品：自己的游标被清掉、作品进 processed_ids、其他游标保留
    await crawl_progress.record_comment_cursor("note-2", "cursor-b")
    await crawl_progress.record_detail_checkpoint("note-1", 3)
    assert _checkpoint(path) == {
        "mode": "detail",
        "processed_ids": ["note-1"],
        "total": 3,
        "comment_cursors": {"note-2": "cursor-b"},
    }
    assert await crawl_progress.get_comment_cursor("note-1") == ""
    assert await crawl_progress.get_comment_cursor("note-2") == "cursor-b"


@pytest.mark.asyncio
async def test_comment_cursor_ignored_when_mode_is_search(tmp_path, monkeypatch):
    path = _progress_file(tmp_path, monkeypatch)
    path.write_text(
        json.dumps(
            {
                "run_id": "run-cursor",
                "counts": {"contents": 0, "comments": 0},
                "checkpoint": {
                    "mode": "search",
                    "keyword_index": 0,
                    "page": 2,
                    "keyword": "kw",
                },
            }
        ),
        encoding="utf-8",
    )

    await crawl_progress.record_comment_cursor("note-1", "cursor-a")

    checkpoint = _checkpoint(path)
    assert checkpoint["mode"] == "search"
    assert "comment_cursors" not in checkpoint
    assert await crawl_progress.get_comment_cursor("note-1") == ""


# ---------------------------------------------------------------------------
# client 层


@pytest.mark.asyncio
async def test_xhs_client_resumes_from_saved_cursor_and_reports_next():
    client = object.__new__(XiaoHongShuClient)
    fetches = []
    responses = [
        {"has_more": True, "cursor": "c3", "comments": [{"id": 2}]},
        {"has_more": False, "cursor": "", "comments": [{"id": 3}]},
    ]

    async def fake_get_note_comments(**kwargs):  # noqa: ANN003
        fetches.append(kwargs["cursor"])
        return responses[len(fetches) - 1]

    async def callback(_note_id, _comments):
        return None

    reported = []

    async def on_cursor(cursor):
        reported.append(cursor)

    client.get_note_comments = fake_get_note_comments

    result = await client.get_note_all_comments(
        note_id="n1",
        xsec_token="t",
        crawl_interval=0,
        callback=callback,
        max_count=10,
        start_cursor="c2",
        on_cursor=on_cursor,
    )

    # 从存档游标起跑；has_more=False 的页 fetch 完即退出，不会空跑第三页
    assert fetches == ["c2", "c3"]
    # 最后一页 has_more=False，不回报游标
    assert reported == ["c3"]
    assert [item["id"] for item in result] == [2, 3]


@pytest.mark.asyncio
async def test_weibo_client_decodes_and_encodes_max_id_cursor():
    client = object.__new__(WeiboClient)
    fetches = []
    responses = [
        {"max_id": 456, "max_id_type": 1, "data": [{"id": 2}]},
        {"max_id": 0, "max_id_type": 1, "data": [{"id": 3}]},
    ]

    async def fake_get_note_comments(mid_id, max_id, max_id_type=0):  # noqa: ANN001
        fetches.append((max_id, max_id_type))
        return responses[len(fetches) - 1]

    async def callback(_note_id, _comments):
        return None

    reported = []

    async def on_cursor(cursor):
        reported.append(cursor)

    client.get_note_comments = fake_get_note_comments

    await client.get_note_all_comments(
        note_id="n1",
        crawl_interval=0,
        callback=callback,
        max_count=10,
        start_cursor="123:2",
        on_cursor=on_cursor,
    )

    # "max_id:max_id_type" 编码被还原成两个参数
    assert fetches == [(123, 2), (456, 1)]
    assert reported == ["456:1"]


@pytest.mark.asyncio
async def test_bilibili_client_resume_skips_pinned_merge_and_reports_next():
    client = object.__new__(BilibiliClient)
    fetches = []
    responses = [
        {
            "cursor": {"is_end": False, "next": 3},
            "replies": [{"rpid": 31, "rcount": 0}],
            "top": {"upper": {"rpid": 999, "rcount": 0}},
        },
        {"cursor": {"is_end": True, "next": 4}, "replies": [{"rpid": 32, "rcount": 0}]},
    ]

    async def fake_get_video_comments(video_id, order_mode, next_page):  # noqa: ANN001
        fetches.append(next_page)
        return responses[len(fetches) - 1]

    collected = []

    async def callback(_video_id, comments):
        collected.extend(comment["rpid"] for comment in comments)

    reported = []

    async def on_cursor(cursor):
        reported.append(cursor)

    client.get_video_comments = fake_get_video_comments

    await client.get_video_all_comments(
        video_id="323173868",
        crawl_interval=0,
        callback=callback,
        max_count=10,
        start_next="2",
        on_cursor=on_cursor,
    )

    assert fetches == [2, 3]
    # 续跑的第一页不是真首页，置顶评论（rpid=999）不能被注入
    assert collected == [31, 32]
    assert reported == ["3"]


@pytest.mark.asyncio
async def test_douyin_client_resumes_from_int_cursor_and_reports_next():
    client = object.__new__(DouYinClient)
    fetches = []
    responses = [
        {"has_more": 1, "cursor": 600, "comments": [{"cid": "c2"}]},
        {"has_more": 0, "cursor": 700, "comments": [{"cid": "c3"}]},
    ]

    async def fake_get_aweme_comments(aweme_id, cursor):  # noqa: ANN001
        fetches.append(cursor)
        return responses[len(fetches) - 1]

    async def callback(_aweme_id, _comments):
        return None

    reported = []

    async def on_cursor(cursor):
        reported.append(cursor)

    client.get_aweme_comments = fake_get_aweme_comments

    await client.get_aweme_all_comments(
        aweme_id="a1",
        crawl_interval=0,
        callback=callback,
        max_count=10,
        start_cursor="500",
        on_cursor=on_cursor,
    )

    assert fetches == [500, 600]
    assert reported == ["600"]


# ---------------------------------------------------------------------------
# core 穿线


@pytest.mark.asyncio
async def test_douyin_core_threads_saved_cursor_and_reports_next_page(tmp_path, monkeypatch):
    path = _progress_file(tmp_path, monkeypatch)
    path.write_text(
        json.dumps(
            {
                "run_id": "run-cursor",
                "counts": {"contents": 0, "comments": 0},
                "checkpoint": {
                    "mode": "detail",
                    "processed_ids": ["aweme-done"],
                    "total": 2,
                    "comment_cursors": {"aweme-pending": "500"},
                },
            }
        ),
        encoding="utf-8",
    )
    _detail_config(monkeypatch)

    crawler = douyin_core.DouYinCrawler()
    seen = {}

    async def fake_comments(**kwargs):  # noqa: ANN003
        seen.update(kwargs)
        on_cursor = kwargs["on_cursor"]
        if on_cursor:
            await on_cursor("900")

    crawler.dy_client = SimpleNamespace(get_aweme_all_comments=fake_comments)

    await crawler.get_comments("aweme-pending", asyncio.Semaphore(2), checkpoint_total=2)

    # 存档游标穿到 client，回报的新游标写回进度文件
    assert seen["start_cursor"] == "500"
    assert callable(seen["on_cursor"])
    checkpoint = _checkpoint(path)
    # 作品完成后落 processed_ids，自己的游标同时被清掉
    assert checkpoint["processed_ids"] == ["aweme-done", "aweme-pending"]
    assert "comment_cursors" not in checkpoint
    assert checkpoint["total"] == 2


@pytest.mark.asyncio
async def test_douyin_core_search_mode_passes_no_cursor(tmp_path, monkeypatch):
    path = _progress_file(tmp_path, monkeypatch)
    _detail_config(monkeypatch, crawler_type="search")

    crawler = douyin_core.DouYinCrawler()
    seen = {}

    async def fake_comments(**kwargs):  # noqa: ANN003
        seen.update(kwargs)

    crawler.dy_client = SimpleNamespace(get_aweme_all_comments=fake_comments)

    await crawler.get_comments("aweme-1", asyncio.Semaphore(2), checkpoint_total=1)

    assert seen["start_cursor"] == ""
    assert seen["on_cursor"] is None
    assert _checkpoint(path) is None


# ---------------------------------------------------------------------------
# manager 合并


def _detail_request() -> CrawlerStartRequest:
    return CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.DETAIL,
        specified_ids="aweme-pending\naweme-done",
        enable_comments=True,
    )


def test_manager_merges_source_detail_checkpoint_into_new_progress():
    manager = CrawlerManager()
    request = _detail_request()
    progress = manager._build_progress(request)
    source_checkpoint = {
        "mode": "detail",
        "processed_ids": ["aweme-done"],
        "total": 2,
        "comment_cursors": {"aweme-pending": "500"},
    }

    manager._merge_resume_checkpoint(progress, source_checkpoint, request)

    # 已处理清单与评论游标都进入新进度文件，链式重试不丢前代断点
    assert progress["checkpoint"] == {
        "mode": "detail",
        "processed_ids": ["aweme-done"],
        "total": 2,
        "comment_cursors": {"aweme-pending": "500"},
    }


def test_manager_skips_merge_for_non_detail_mode_or_mode_mismatch():
    manager = CrawlerManager()
    source_checkpoint = {
        "mode": "detail",
        "processed_ids": ["aweme-done"],
        "total": 2,
        "comment_cursors": {"aweme-pending": "500"},
    }

    # 本次是 search 运行：不合并
    search_request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.SEARCH,
        keywords="kw",
    )
    search_progress = manager._build_progress(search_request)
    manager._merge_resume_checkpoint(search_progress, source_checkpoint, search_request)
    assert "checkpoint" not in search_progress

    # 源断点是 creator 模式：不合并
    creator_progress = manager._build_progress(_detail_request())
    manager._merge_resume_checkpoint(
        creator_progress,
        {"mode": "creator", "creator_id": "sec", "boundary_ts": 1, "processed": 3},
        _detail_request(),
    )
    assert "checkpoint" not in creator_progress

    # 源断点为空：不合并
    empty_progress = manager._build_progress(_detail_request())
    manager._merge_resume_checkpoint(empty_progress, None, _detail_request())
    assert "checkpoint" not in empty_progress
