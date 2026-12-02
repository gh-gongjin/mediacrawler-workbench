# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""快手 / 贴吧 / 知乎搜索循环接入 keyword_index×page 断点的回归测试。

与 B站 / 抖音 / 小红书 / 微博同一口径：
1. 已完成关键词整体跳过，中断关键词从已完成页的下一页继续；
2. 每页评论落库后才记 ``mode=search`` 断点；
3. 没有断点时从 START_PAGE 正常起跑。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import config
import tools.crawl_progress as crawl_progress
from media_platform.kuaishou import core as kuaishou_core
from media_platform.tieba import core as tieba_core
from media_platform.zhihu import core as zhihu_core


def _progress_file(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    path.write_text(
        json.dumps({"run_id": "run-search", "counts": {"contents": 0, "comments": 0}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    return path


def _checkpoint(path):
    return json.loads(path.read_text(encoding="utf-8")).get("checkpoint")


def _common(monkeypatch, tmp_path, keywords):
    path = _progress_file(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "KEYWORDS", keywords, raising=False)
    monkeypatch.setattr(config, "START_PAGE", 1, raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0, raising=False)
    monkeypatch.setattr("random.uniform", lambda _a, _b: 0)
    return path


@pytest.mark.asyncio
async def test_kuaishou_search_records_checkpoint_and_resumes(tmp_path, monkeypatch):
    _common(monkeypatch, tmp_path, "咖啡,露营")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 40, raising=False)
    monkeypatch.setattr(config, "RESUME_PAGE", 0, raising=False)
    monkeypatch.setattr(config, "RESUME_KEYWORD_INDEX", 0, raising=False)

    calls: list[tuple[str, int]] = []

    async def fake_search(keyword, pcursor, search_session_id):  # noqa: ANN001
        page = int(pcursor)
        calls.append((keyword, page))
        feeds = [{"photo": {"id": f"v{page}-{i}"}} for i in range(20)]
        return {"result": 1, "searchSessionId": "s", "feeds": feeds}

    async def fake_store(**_kwargs):  # noqa: ANN003
        return None

    async def fake_download(**_kwargs):  # noqa: ANN003
        return None

    async def fake_comments(_ids, **_kwargs):  # noqa: ANN001, ANN003
        return None

    crawler = kuaishou_core.KuaishouCrawler()
    crawler.ks_client = SimpleNamespace(search_info_by_keyword_v2=fake_search)
    monkeypatch.setattr(kuaishou_core.kuaishou_store, "update_kuaishou_video", fake_store)
    monkeypatch.setattr(crawler, "download_media", fake_download)
    monkeypatch.setattr(crawler, "batch_get_video_comments", fake_comments)

    await crawler.search()
    assert calls == [("咖啡", 1), ("咖啡", 2), ("露营", 1), ("露营", 2)]
    assert _checkpoint(tmp_path / "progress.json") == {
        "mode": "search", "page": 2, "keyword_index": 1, "keyword": "露营",
    }

    # 中断恢复：第 1 个关键词已完成第 1 页，从第 2 页继续
    calls.clear()
    monkeypatch.setattr(config, "RESUME_PAGE", 1, raising=False)
    monkeypatch.setattr(config, "RESUME_KEYWORD_INDEX", 0, raising=False)
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    await crawler.search()
    assert calls == [("咖啡", 2), ("咖啡", 3), ("露营", 1), ("露营", 2)]


@pytest.mark.asyncio
async def test_tieba_search_skips_finished_keywords_and_records_checkpoint(
    tmp_path, monkeypatch
):
    _common(monkeypatch, tmp_path, "数码,历史")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 20, raising=False)
    monkeypatch.setattr(config, "RESUME_PAGE", 0, raising=False)
    monkeypatch.setattr(config, "RESUME_KEYWORD_INDEX", 1, raising=False)

    calls: list[tuple[str, int]] = []

    async def fake_search(keyword, **kwargs):  # noqa: ANN001, ANN003
        page = kwargs.get("page")
        calls.append((keyword, page))
        return [SimpleNamespace(note_id=f"n{page}-{i}") for i in range(10)]

    async def fake_specified(note_id_list):  # noqa: ANN001
        return None

    crawler = tieba_core.TieBaCrawler()
    crawler.tieba_client = SimpleNamespace(get_notes_by_keyword=fake_search)
    monkeypatch.setattr(crawler, "get_specified_notes", fake_specified)

    await crawler.search()
    assert calls == [("历史", 1), ("历史", 2)]
    assert _checkpoint(tmp_path / "progress.json") == {
        "mode": "search", "page": 2, "keyword_index": 1, "keyword": "历史",
    }


@pytest.mark.asyncio
async def test_zhihu_search_records_checkpoint_per_page(tmp_path, monkeypatch):
    _common(monkeypatch, tmp_path, "旅行")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 40, raising=False)
    monkeypatch.setattr(config, "RESUME_PAGE", 0, raising=False)
    monkeypatch.setattr(config, "RESUME_KEYWORD_INDEX", 0, raising=False)

    calls: list[int] = []

    async def fake_search(keyword, page):  # noqa: ANN001
        calls.append(page)
        return [SimpleNamespace(content_id=f"c{page}-{i}") for i in range(20)]

    async def fake_store(_content):  # noqa: ANN001
        return None

    async def fake_comments(_content_list):  # noqa: ANN001
        return None

    crawler = zhihu_core.ZhihuCrawler()
    crawler.zhihu_client = SimpleNamespace(get_note_by_keyword=fake_search)
    monkeypatch.setattr(zhihu_core.zhihu_store, "update_zhihu_content", fake_store)
    monkeypatch.setattr(crawler, "batch_get_content_comments", fake_comments)

    await crawler.search()
    assert calls == [1, 2]
    assert _checkpoint(tmp_path / "progress.json") == {
        "mode": "search", "page": 2, "keyword_index": 0, "keyword": "旅行",
    }
