# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""创作者断点续采在共享层与小红书 / B站 / 微博的回归测试。

覆盖四件事：
1. 共享 ``within_resume`` 的边界语义（边界本身排除、同秒兄弟归 newer、日期下界）；
2. 小红书 client 按 cursor 翻页时的过滤、上限裁剪与提前停止；
3. 小红书 / B站 / 微博 core 单创作者跑批时逐条落 ``mode=creator`` 断点、记录游标；
4. 多创作者不落断点，口径与抖音一致。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import config
import tools.crawl_progress as crawl_progress
from media_platform.bilibili import core as bilibili_core
from media_platform.creator_resume import (
    checkpoint_allowed,
    creator_resume_settings,
    within_resume,
)
from media_platform.weibo import core as weibo_core
from media_platform.xhs import core as xhs_core
from media_platform.xhs.client import XiaoHongShuClient


class _StubPage:
    """占位 page，仅用于构造 client；这些测试不会走到 playwright 调用"""

    async def evaluate(self, expression):  # noqa: ANN001
        return {}


def _progress_file(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    path.write_text(
        json.dumps({"run_id": "run-creator", "counts": {"contents": 0, "comments": 0}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    return path


def _checkpoint(path):
    return json.loads(path.read_text(encoding="utf-8")).get("checkpoint")


# ---------------------------------------------------------------------------
# 共享层


def test_within_resume_boundary_semantics():
    assert within_resume(300, "a", "newer", 200) is True
    assert within_resume(200, "other", "newer", 200) is True
    assert within_resume(200, "pinned", "newer", 200, "pinned") is False
    assert within_resume(100, "a", "newer", 200) is False

    assert within_resume(100, "a", "older", 200) is True
    assert within_resume(200, "a", "older", 200) is False
    assert within_resume(300, "a", "older", 200) is False

    assert within_resume(50, "a", "older", 200, published_after=80) is False
    assert within_resume(90, "a", "older", 200, published_after=80) is True

    assert within_resume(0, "a", "older", 200) is False


def test_checkpoint_allowed_only_for_single_creator_not_newer():
    assert checkpoint_allowed(1, "") is True
    assert checkpoint_allowed(1, "older") is True
    assert checkpoint_allowed(2, "older") is False
    assert checkpoint_allowed(1, "newer") is False


def test_creator_resume_settings_reads_remaining_cap(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "older", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 1000, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY_ID", "abc", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "latest", raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 5, raising=False)

    assert creator_resume_settings("X") == ("older", 1000, "abc", 5, 0)


# ---------------------------------------------------------------------------
# 小红书 client


def _make_xhs_client() -> XiaoHongShuClient:
    return XiaoHongShuClient(
        headers={"User-Agent": "test-user-agent", "Cookie": "a=1"},
        playwright_page=_StubPage(),
        cookie_dict={},
    )


@pytest.mark.asyncio
async def test_xhs_creator_resume_filters_pages_and_stops_at_lower_bound(monkeypatch):
    client = _make_xhs_client()
    pages = {
        "": {
            "has_more": True,
            "cursor": "c1",
            "notes": [
                {"note_id": "n3", "time": 5000},
                {"note_id": "n2", "time": 4000},
                {"note_id": "n1", "time": 3000},
            ],
        },
        "c1": {
            "has_more": False,
            "cursor": "",
            "notes": [{"note_id": "n0", "time": 2000}],
        },
    }
    cursors: list[str] = []

    async def fake_get_notes_by_creator(user_id, cursor, **_kwargs):  # noqa: ANN001, ANN003
        cursors.append(cursor)
        return pages[cursor]

    monkeypatch.setattr(client, "get_notes_by_creator", fake_get_notes_by_creator)

    seen_pages: list[list[str]] = []

    async def on_page(notes, cursor):  # noqa: ANN001
        seen_pages.append([note["note_id"] for note in notes])

    selected = await client.get_all_notes_by_creator(
        "user-1",
        crawl_interval=0,
        resume="older",
        boundary=5,
        published_after=3,
        max_count=0,
        on_page=on_page,
    )

    assert [note["note_id"] for note in selected] == ["n2", "n1"]
    assert cursors == ["", "c1"]
    assert seen_pages == [["n3", "n2", "n1"], ["n0"]]


@pytest.mark.asyncio
async def test_xhs_creator_resume_trims_to_remaining_cap(monkeypatch):
    client = _make_xhs_client()
    monkeypatch.setattr(
        client,
        "get_notes_by_creator",
        _xhs_single_page(
            [
                {"note_id": "n4", "time": 5000},
                {"note_id": "n3", "time": 4000},
                {"note_id": "n2", "time": 3000},
            ]
        ),
    )

    selected = await client.get_all_notes_by_creator(
        "user-1",
        crawl_interval=0,
        resume="older",
        boundary=6,
        max_count=2,
    )

    assert [note["note_id"] for note in selected] == ["n4", "n3"]


def _xhs_single_page(notes):
    async def fake(user_id, cursor, **_kwargs):  # noqa: ANN001, ANN003
        return {"has_more": False, "cursor": "", "notes": notes}

    return fake


@pytest.mark.asyncio
async def test_xhs_creator_legacy_cap_keeps_crawler_max_notes_count(monkeypatch):
    client = _make_xhs_client()
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 2, raising=False)
    monkeypatch.setattr(
        client,
        "get_notes_by_creator",
        _xhs_single_page(
            [
                {"note_id": f"n{index}", "time": 5000 - index}
                for index in range(4)
            ]
        ),
    )

    selected = await client.get_all_notes_by_creator("user-1", crawl_interval=0)

    assert [note["note_id"] for note in selected] == ["n0", "n1"]


# ---------------------------------------------------------------------------
# 小红书 core


@pytest.mark.asyncio
async def test_xhs_creator_run_records_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "creator", raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_COMMENTS", False, raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_MEDIA", False, raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)
    monkeypatch.setattr(config, "MAX_CONCURRENCY_NUM", 2, raising=False)
    monkeypatch.setattr(
        config,
        "XHS_CREATOR_ID_LIST",
        ["https://www.xiaohongshu.com/user/profile/creator1?xsec_token=t&xsec_source=pc_feed"],
        raising=False,
    )

    crawler = xhs_core.XiaoHongShuCrawler()

    async def fake_creator_info(**_kwargs):  # noqa: ANN003
        return {"nickname": "小张"}

    async def fake_listing(**kwargs):  # noqa: ANN003
        assert kwargs["resume"] == ""
        assert kwargs["max_count"] == 15
        pages = [
            (
                [
                    {"note_id": "n3", "time": 5000, "xsec_token": "t3", "xsec_source": "pc_feed"},
                    {"note_id": "n2", "time": 4000, "xsec_token": "t2", "xsec_source": "pc_feed"},
                ],
                "c1",
            ),
            ([{"note_id": "n1", "time": 3000, "xsec_token": "t1", "xsec_source": "pc_feed"}], "c2"),
        ]
        for notes, cursor in pages:
            await kwargs["on_page"](notes, cursor)
            await kwargs["callback"](notes)
        return [note for notes, _cursor in pages for note in notes]

    async def fake_detail_task(note_id, xsec_source, xsec_token, semaphore):  # noqa: ANN001
        return {"note_id": note_id, "time": 5000 if note_id == "n3" else 4000 if note_id == "n2" else 3000}

    async def fake_update(_user_id=None, **_kwargs):  # noqa: ANN001, ANN003
        return None

    async def fake_comments(_ids, _tokens):  # noqa: ANN001
        return None

    crawler.xhs_client = SimpleNamespace(
        get_creator_info=fake_creator_info,
        get_all_notes_by_creator=fake_listing,
    )
    monkeypatch.setattr(crawler, "get_note_detail_async_task", fake_detail_task)
    monkeypatch.setattr(xhs_core.xhs_store, "save_creator", fake_update)
    monkeypatch.setattr(xhs_core.xhs_store, "update_xhs_note", fake_update)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)

    await crawler.get_creators_and_notes()

    assert _checkpoint(progress_path) == {
        "mode": "creator",
        "creator_id": "creator1",
        "boundary_ts": 3,
        "boundary_id": "n1",
        "cursor": "c2",
        "processed": 3,
    }


# ---------------------------------------------------------------------------
# B站 core


@pytest.mark.asyncio
async def test_bilibili_creator_resume_older_records_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "creator", raising=False)
    monkeypatch.setattr(config, "BILI_CREATOR_ID_LIST", ["42"], raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)

    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "older", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 300, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY_ID", "", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all", raising=False)

    crawler = bilibili_core.BilibiliCrawler()
    pages = {
        1: {
            "list": {"vlist": [{"bvid": "v3", "created": 500}, {"bvid": "v2", "created": 250}]},
            "page": {"count": 40},
        },
        2: {"list": {"vlist": [{"bvid": "v1", "created": 100}]}, "page": {"count": 40}},
    }
    page_calls: list[int] = []

    async def fake_videos(creator_id, pn, ps):  # noqa: ANN001
        page_calls.append(pn)
        return pages[pn]

    processed: list[str] = []

    async def fake_specified(bvids, on_done=None):  # noqa: ANN001, ANN002
        for bvid in bvids:
            if on_done:
                await on_done(bvid)
            processed.append(bvid)

    crawler.bili_client = SimpleNamespace(get_creator_videos=fake_videos)
    monkeypatch.setattr(crawler, "get_specified_videos", fake_specified)

    await crawler.get_creator_videos(42)

    assert page_calls == [1, 2]
    assert processed == ["v2", "v1"]
    assert _checkpoint(progress_path) == {
        "mode": "creator",
        "creator_id": "42",
        "boundary_ts": 100,
        "boundary_id": "v1",
        "cursor": "2",
        "processed": 2,
    }


@pytest.mark.asyncio
async def test_bilibili_creator_newer_scan_writes_no_checkpoint(tmp_path, monkeypatch):
    _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "creator", raising=False)
    monkeypatch.setattr(config, "BILI_CREATOR_ID_LIST", ["42"], raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "newer", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 100, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all", raising=False)

    crawler = bilibili_core.BilibiliCrawler()

    async def fake_videos(creator_id, pn, ps):  # noqa: ANN001
        return {"list": {"vlist": [{"bvid": "v2", "created": 300}]}, "page": {"count": 1}}

    async def fake_specified(bvids, on_done=None):  # noqa: ANN001, ANN002
        for bvid in bvids:
            if on_done:
                await on_done(bvid)

    crawler.bili_client = SimpleNamespace(get_creator_videos=fake_videos)
    monkeypatch.setattr(crawler, "get_specified_videos", fake_specified)

    await crawler.get_creator_videos(42)

    assert _checkpoint(_last_progress_path(tmp_path)) is None


def _last_progress_path(tmp_path):
    return tmp_path / "progress.json"


# ---------------------------------------------------------------------------
# 微博 core


def _weibo_time(hours: int) -> str:
    moment = datetime(2024, 3, 13, 12, 0, 0, tzinfo=timezone(timedelta(hours=8))) - timedelta(
        hours=hours
    )
    return moment.strftime("%a %b %d %H:%M:%S %z %Y")


@pytest.mark.asyncio
async def test_weibo_creator_run_records_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "creator", raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_MEDIA", False, raising=False)
    monkeypatch.setattr(config, "WEIBO_CREATOR_ID_LIST", ["u1"], raising=False)

    crawler = weibo_core.WeiboCrawler()

    def card(note_id: str, hours: int) -> dict:
        return {"card_type": 9, "mblog": {"id": note_id, "created_at": _weibo_time(hours)}}

    async def fake_creator_info(creator_id):  # noqa: ANN001
        return {"userInfo": {"id": creator_id, "screen_name": "博主"}}

    async def fake_listing(**kwargs):  # noqa: ANN003
        assert kwargs["resume"] == ""
        cards = [card("w3", 30), card("w2", 31), card("w1", 32)]
        await kwargs["on_page"](cards, "since-1")
        await kwargs["callback"](cards)
        return cards

    async def fake_full_text(note_list):  # noqa: ANN001
        return note_list

    async def fake_save(_user_id=None, **_kwargs):  # noqa: ANN001, ANN003
        return None

    async def fake_batch_update(_notes):  # noqa: ANN001
        return None

    async def fake_download(_mblog):  # noqa: ANN001
        return None

    async def fake_comments(_ids):  # noqa: ANN001
        return None

    crawler.wb_client = SimpleNamespace(
        get_creator_info_by_id=fake_creator_info,
        get_all_notes_by_creator_id=fake_listing,
    )
    monkeypatch.setattr(crawler, "batch_get_notes_full_text", fake_full_text)
    monkeypatch.setattr(weibo_core.weibo_store, "save_creator", fake_save)
    monkeypatch.setattr(weibo_core.weibo_store, "batch_update_weibo_notes", fake_batch_update)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_notes_comments", fake_comments)

    await crawler.get_creators_and_notes()

    expected_ts = int(
        datetime(2024, 3, 13, 12, 0, 0, tzinfo=timezone(timedelta(hours=8))).timestamp()
    )
    assert _checkpoint(progress_path) == {
        "mode": "creator",
        "creator_id": "u1",
        "boundary_ts": expected_ts - 32 * 3600,
        "boundary_id": "w1",
        "cursor": "since-1",
        "processed": 3,
    }


@pytest.mark.asyncio
async def test_weibo_multi_creator_run_skips_checkpoint(tmp_path, monkeypatch):
    _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "creator", raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_MEDIA", False, raising=False)
    monkeypatch.setattr(config, "WEIBO_CREATOR_ID_LIST", ["u1", "u2"], raising=False)

    crawler = weibo_core.WeiboCrawler()

    async def fake_creator_info(creator_id):  # noqa: ANN001
        return {"userInfo": {"id": creator_id, "screen_name": "博主"}}

    async def fake_listing(**kwargs):  # noqa: ANN003
        cards = [{"card_type": 9, "mblog": {"id": "w9", "created_at": _weibo_time(30)}}]
        await kwargs["on_page"](cards, "since-x")
        await kwargs["callback"](cards)
        return cards

    async def fake_full_text(note_list):  # noqa: ANN001
        return note_list

    async def fake_save(_user_id=None, **_kwargs):  # noqa: ANN001, ANN003
        return None

    async def fake_batch_update(_notes):  # noqa: ANN001
        return None

    async def fake_download(_mblog):  # noqa: ANN001
        return None

    async def fake_comments(_ids):  # noqa: ANN001
        return None

    crawler.wb_client = SimpleNamespace(
        get_creator_info_by_id=fake_creator_info,
        get_all_notes_by_creator_id=fake_listing,
    )
    monkeypatch.setattr(crawler, "batch_get_notes_full_text", fake_full_text)
    monkeypatch.setattr(weibo_core.weibo_store, "save_creator", fake_save)
    monkeypatch.setattr(weibo_core.weibo_store, "batch_update_weibo_notes", fake_batch_update)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_notes_comments", fake_comments)

    await crawler.get_creators_and_notes()

    assert _checkpoint(_last_progress_path(tmp_path)) is None


# ---------------------------------------------------------------------------
# 服务端命令行：非抖音平台的创作者续采参数也要传进子进程


def test_creator_resume_command_reaches_subprocess_for_non_dy():
    from api.schemas import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
    from api.services.crawler_manager import CrawlerManager

    manager = CrawlerManager()
    for platform in (PlatformEnum.XHS, PlatformEnum.WEIBO, PlatformEnum.BILIBILI):
        request = CrawlerStartRequest(
            platform=platform,
            crawler_type=CrawlerTypeEnum.CREATOR,
            creator_ids="user1",
            creator_resume="older",
            creator_boundary=1_700_000_000,
            creator_boundary_id="item-1",
            enable_comments=False,
        )
        command = manager._build_command(request, False)
        assert command[command.index("--creator_scope") + 1] == "latest"
        assert command[command.index("--creator_resume") + 1] == "older"
        assert command[command.index("--creator_boundary") + 1] == "1700000000"
        assert command[command.index("--creator_boundary_id") + 1] == "item-1"
        assert "--creator_skip_ids" not in command


# ---------------------------------------------------------------------------
# B站 get_specified_videos 被 detail/creator 两条模式共用：断点必须按模式分流


def _fake_parse(bvid):
    return SimpleNamespace(video_id=bvid)


@pytest.mark.asyncio
async def test_bilibili_creator_run_through_real_detail_fetcher_keeps_creator_checkpoint(
    tmp_path, monkeypatch
):
    """回归：创作者模式复用 get_specified_videos，不得把断点写成 detail 模式。"""
    progress_path = _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "creator", raising=False)
    monkeypatch.setattr(config, "BILI_CREATOR_ID_LIST", ["42"], raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "latest", raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_COMMENTS", False, raising=False)

    crawler = bilibili_core.BilibiliCrawler()

    async def fake_videos(creator_id, pn, ps):  # noqa: ANN001
        return {"list": {"vlist": [{"bvid": "v2", "created": 200}, {"bvid": "v1", "created": 100}]}, "page": {"count": 2}}

    async def fake_detail(aid=0, bvid="", semaphore=None):  # noqa: ANN001, ANN003
        return {"View": {"aid": f"aid-{bvid}", "bvid": bvid}}

    async def fake_update(_video):  # noqa: ANN001
        return None

    async def fake_update_up(_detail):  # noqa: ANN001
        return None

    async def fake_download(_detail, _semaphore=None):  # noqa: ANN001, ANN002
        return None

    async def fake_comments(_aids, **_kwargs):  # noqa: ANN001, ANN003
        return None

    crawler.bili_client = SimpleNamespace(get_creator_videos=fake_videos, get_video_info=fake_detail)
    monkeypatch.setattr(bilibili_core, "parse_video_info_from_url", _fake_parse)
    monkeypatch.setattr(bilibili_core.bilibili_store, "update_bilibili_video", fake_update)
    monkeypatch.setattr(bilibili_core.bilibili_store, "update_up_info", fake_update_up)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_video_comments", fake_comments)

    await crawler.get_creator_videos(42)

    assert _checkpoint(progress_path) == {
        "mode": "creator",
        "creator_id": "42",
        "boundary_ts": 100,
        "boundary_id": "v1",
        "cursor": "1",
        "processed": 2,
    }


@pytest.mark.asyncio
async def test_bilibili_detail_run_through_real_fetcher_records_detail_checkpoint(
    tmp_path, monkeypatch
):
    progress_path = _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "detail", raising=False)
    monkeypatch.setattr(config, "BILI_SPECIFIED_ID_LIST", ["v2", "v1"], raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_COMMENTS", False, raising=False)

    crawler = bilibili_core.BilibiliCrawler()

    async def fake_detail(aid=0, bvid="", semaphore=None):  # noqa: ANN001, ANN003
        return {"View": {"aid": f"aid-{bvid}", "bvid": bvid}}

    async def fake_update(_video):  # noqa: ANN001
        return None

    async def fake_update_up(_detail):  # noqa: ANN001
        return None

    async def fake_download(_detail, _semaphore=None):  # noqa: ANN001, ANN002
        return None

    async def fake_comments(_aids, **_kwargs):  # noqa: ANN001, ANN003
        return None

    crawler.bili_client = SimpleNamespace(get_video_info=fake_detail)
    monkeypatch.setattr(bilibili_core, "parse_video_info_from_url", _fake_parse)
    monkeypatch.setattr(bilibili_core.bilibili_store, "update_bilibili_video", fake_update)
    monkeypatch.setattr(bilibili_core.bilibili_store, "update_up_info", fake_update_up)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_video_comments", fake_comments)

    await crawler.get_specified_videos(["v2", "v1"])

    assert _checkpoint(progress_path) == {"mode": "detail", "processed_ids": ["v2", "v1"], "total": 2}
