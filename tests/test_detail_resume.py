# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""详情模式（detail）断点续采的回归测试。

覆盖三件事：
1. 重试时 ``RESUME_DETAIL_IDS`` 里的作品被跳过，只抓未完成的；
2. 作品在「详情 + 媒体 + 评论」全部完成后才落 ``mode=detail`` 断点，评论失败不算完成；
3. 断点的 ``total`` 始终是本次任务的原始总数，不会因为跳过而缩水。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import config
import tools.crawl_progress as crawl_progress
from media_platform.bilibili import core as bilibili_core
from media_platform.douyin import core as douyin_core
from media_platform.douyin.exception import DataFetchError
from media_platform.weibo import core as weibo_core
from media_platform.xhs import core as xhs_core


def _progress_file(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    path.write_text(
        json.dumps({"run_id": "run-detail", "counts": {"contents": 0, "comments": 0}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    return path


def _checkpoint(path):
    return json.loads(path.read_text(encoding="utf-8")).get("checkpoint")


def _base_config(monkeypatch, *, comments: bool):
    monkeypatch.setattr(config, "CRAWLER_TYPE", "detail", raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_COMMENTS", comments, raising=False)
    monkeypatch.setattr(config, "ENABLE_GET_MEDIA", False, raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)
    monkeypatch.setattr(config, "MAX_CONCURRENCY_NUM", 2, raising=False)


@pytest.mark.asyncio
async def test_douyin_detail_skips_finished_works_and_writes_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    _base_config(monkeypatch, comments=False)
    monkeypatch.setattr(
        config,
        "DY_SPECIFIED_ID_LIST",
        ["7300000000000000001", "7300000000000000002"],
        raising=False,
    )
    monkeypatch.setattr(config, "RESUME_DETAIL_IDS", ["7300000000000000001"], raising=False)

    crawler = douyin_core.DouYinCrawler()
    fetched: list[str] = []

    async def fake_detail(aweme_id, semaphore, target=None):  # noqa: ANN001
        fetched.append(aweme_id)
        return {"aweme_id": aweme_id}

    async def fake_update(**_kwargs):  # noqa: ANN003
        return None

    monkeypatch.setattr(crawler, "get_aweme_detail", fake_detail)
    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fake_update)

    await crawler.get_specified_awemes()

    assert fetched == ["7300000000000000002"]
    assert _checkpoint(progress_path) == {
        "mode": "detail",
        "processed_ids": ["7300000000000000002"],
        "total": 2,
    }


@pytest.mark.asyncio
async def test_douyin_detail_comment_failure_keeps_work_pending(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    _base_config(monkeypatch, comments=True)
    monkeypatch.setattr(config, "DY_SPECIFIED_ID_LIST", ["7300000000000000001"], raising=False)
    monkeypatch.setattr(config, "RESUME_DETAIL_IDS", [], raising=False)

    crawler = douyin_core.DouYinCrawler()
    await_calls: list[str] = []

    async def fake_detail(aweme_id, semaphore, target=None):  # noqa: ANN001
        return {"aweme_id": aweme_id}

    async def fake_update(**_kwargs):  # noqa: ANN003
        return None

    async def failing_comments(**kwargs):  # noqa: ANN003
        await_calls.append(kwargs["aweme_id"])
        raise DataFetchError("interrupted before comments finished")

    monkeypatch.setattr(crawler, "get_aweme_detail", fake_detail)
    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fake_update)
    crawler.dy_client = SimpleNamespace(get_aweme_all_comments=failing_comments)

    await crawler.get_specified_awemes()

    assert await_calls == ["7300000000000000001"]
    assert _checkpoint(progress_path) is None


@pytest.mark.asyncio
async def test_douyin_detail_comment_success_writes_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    _base_config(monkeypatch, comments=True)
    monkeypatch.setattr(config, "DY_SPECIFIED_ID_LIST", ["7300000000000000001"], raising=False)
    monkeypatch.setattr(config, "RESUME_DETAIL_IDS", [], raising=False)

    crawler = douyin_core.DouYinCrawler()
    await_calls: list[str] = []

    async def fake_detail(aweme_id, semaphore, target=None):  # noqa: ANN001
        return {"aweme_id": aweme_id}

    async def fake_update(**_kwargs):  # noqa: ANN003
        return None

    async def ok_comments(**kwargs):  # noqa: ANN003
        await_calls.append(kwargs["aweme_id"])

    monkeypatch.setattr(crawler, "get_aweme_detail", fake_detail)
    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fake_update)
    crawler.dy_client = SimpleNamespace(get_aweme_all_comments=ok_comments)

    await crawler.get_specified_awemes()

    assert await_calls == ["7300000000000000001"]
    assert _checkpoint(progress_path) == {
        "mode": "detail",
        "processed_ids": ["7300000000000000001"],
        "total": 1,
    }


@pytest.mark.asyncio
async def test_douyin_comments_outside_detail_mode_write_no_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    _base_config(monkeypatch, comments=True)
    monkeypatch.setattr(config, "CRAWLER_TYPE", "search", raising=False)

    crawler = douyin_core.DouYinCrawler()
    crawler.dy_client = SimpleNamespace(get_aweme_all_comments=_noop)

    await crawler.batch_get_note_comments(["7300000000000000001"], checkpoint_total=1)

    assert _checkpoint(progress_path) is None


async def _noop(**_kwargs):  # noqa: ANN003
    return None


@pytest.mark.asyncio
async def test_xhs_detail_skips_finished_notes_and_checkpoints_after_comments(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    _base_config(monkeypatch, comments=True)
    monkeypatch.setattr(
        config,
        "XHS_SPECIFIED_NOTE_URL_LIST",
        [
            "https://www.xiaohongshu.com/explore/aaa?xsec_token=t1&xsec_source=pc_search",
            "https://www.xiaohongshu.com/explore/bbb?xsec_token=t2&xsec_source=pc_search",
        ],
        raising=False,
    )
    monkeypatch.setattr(config, "RESUME_DETAIL_IDS", ["aaa"], raising=False)

    crawler = xhs_core.XiaoHongShuCrawler()
    fetched: list[str] = []
    comment_tokens: list[str] = []

    async def fake_detail_task(note_id, xsec_source, xsec_token, semaphore):  # noqa: ANN001
        fetched.append(note_id)
        return {"note_id": note_id, "xsec_token": xsec_token}

    async def fake_update(_note):  # noqa: ANN001
        return None

    async def fake_comments(**kwargs):  # noqa: ANN003
        comment_tokens.append(kwargs["xsec_token"])

    monkeypatch.setattr(crawler, "get_note_detail_async_task", fake_detail_task)
    monkeypatch.setattr(xhs_core.xhs_store, "update_xhs_note", fake_update)
    crawler.xhs_client = SimpleNamespace(get_note_all_comments=fake_comments)

    await crawler.get_specified_notes()

    assert fetched == ["bbb"]
    assert comment_tokens == ["t2"]
    assert _checkpoint(progress_path) == {
        "mode": "detail",
        "processed_ids": ["bbb"],
        "total": 2,
    }


@pytest.mark.asyncio
async def test_bilibili_detail_maps_aid_back_to_bvid_for_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    _base_config(monkeypatch, comments=True)
    monkeypatch.setattr(config, "RESUME_DETAIL_IDS", ["BV1finished"], raising=False)

    crawler = bilibili_core.BilibiliCrawler()
    fetched: list[str] = []
    comment_ids: list[str] = []

    async def fake_video_info_task(aid, bvid, semaphore):  # noqa: ANN001
        fetched.append(bvid)
        return {"View": {"aid": f"aid-{bvid}"}}

    async def fake_update(_video):  # noqa: ANN001
        return None

    async def fake_download(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return None

    async def fake_comments(**kwargs):  # noqa: ANN003
        comment_ids.append(kwargs["video_id"])

    monkeypatch.setattr(crawler, "get_video_info_task", fake_video_info_task)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(bilibili_core.bilibili_store, "update_bilibili_video", fake_update)
    monkeypatch.setattr(bilibili_core.bilibili_store, "update_up_info", fake_update)
    crawler.bili_client = SimpleNamespace(get_video_all_comments=fake_comments)

    await crawler.get_specified_videos(["BV1finished", "BV1pending"])

    assert fetched == ["BV1pending"]
    assert comment_ids == ["aid-BV1pending"]
    assert _checkpoint(progress_path) == {
        "mode": "detail",
        "processed_ids": ["BV1pending"],
        "total": 2,
    }


@pytest.mark.asyncio
async def test_weibo_detail_skips_finished_notes_and_writes_checkpoint(tmp_path, monkeypatch):
    progress_path = _progress_file(tmp_path, monkeypatch)
    _base_config(monkeypatch, comments=True)
    monkeypatch.setattr(
        config, "WEIBO_SPECIFIED_ID_LIST", ["note-done", "note-pending"], raising=False
    )
    monkeypatch.setattr(config, "RESUME_DETAIL_IDS", ["note-done"], raising=False)

    crawler = weibo_core.WeiboCrawler()
    fetched: list[str] = []
    comment_ids: list[str] = []

    async def fake_note_info_task(note_id, semaphore):  # noqa: ANN001
        fetched.append(note_id)
        return {"id": note_id, "mblog": {"id": note_id}}

    async def fake_update(_note):  # noqa: ANN001
        return None

    async def fake_download(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return None

    async def fake_comments(**kwargs):  # noqa: ANN003
        comment_ids.append(kwargs["note_id"])

    monkeypatch.setattr(crawler, "get_note_info_task", fake_note_info_task)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(weibo_core.weibo_store, "update_weibo_note", fake_update)
    crawler.wb_client = SimpleNamespace(get_note_all_comments=fake_comments)

    await crawler.get_specified_notes()

    assert fetched == ["note-pending"]
    assert comment_ids == ["note-pending"]
    assert _checkpoint(progress_path) == {
        "mode": "detail",
        "processed_ids": ["note-pending"],
        "total": 2,
    }
