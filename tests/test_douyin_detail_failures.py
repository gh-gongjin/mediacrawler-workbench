# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""A detail run must report every target it could not collect, and why."""

import json

import pytest

import config
import tools.crawl_progress as crawl_progress
from media_platform.douyin import core as douyin_core
from media_platform.douyin.core import DouYinCrawler
from media_platform.douyin.exception import DouYinAwemeUnavailable

GOOD = "https://v.douyin.com/good111/"
NOTE = "https://v.douyin.com/note222/"
GONE = "https://v.douyin.com/gone333/"
DEAD = "https://v.douyin.com/dead444/"
UNPARSED = "https://www.douyin.com/user/MS4wLjABAAAA_long_identifier_that_is_not_a_video"

RESOLUTIONS = {
    GOOD: "https://www.douyin.com/video/111",
    # 图文 share links are the ones users actually paste; they must parse too.
    NOTE: "https://www.iesdouyin.com/share/note/222/?region=CN",
    GONE: "https://www.douyin.com/video/333",
    DEAD: None,
}


class _FakeClient:
    def __init__(self):
        self.detail_calls = []

    async def resolve_short_url(self, url):
        return RESOLUTIONS.get(url)

    async def get_video_by_id(self, aweme_id):
        self.detail_calls.append(aweme_id)
        if aweme_id == "333":
            raise DouYinAwemeUnavailable(aweme_id, "因作品权限或已被删除，无法观看")
        return {"aweme_id": aweme_id, "desc": f"post {aweme_id}"}


@pytest.mark.asyncio
async def test_detail_run_records_each_uncollected_target(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps(
            {
                "run_id": "run-failures",
                "crawler_type": "detail",
                "counts": {"contents": 0, "comments": 0},
                "targets": {"unit": "content", "units": 5, "max_contents": 5, "max_comments": 0},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    monkeypatch.setattr(config, "DY_SPECIFIED_ID_LIST", [GOOD, NOTE, GONE, DEAD, UNPARSED])
    monkeypatch.setattr(config, "CRAWLER_MAX_SLEEP_SEC", 0)
    monkeypatch.setattr(config, "ENABLE_GET_COMMENTS", False)

    stored = []

    async def fake_update(aweme_item):
        stored.append(aweme_item["aweme_id"])

    monkeypatch.setattr(douyin_core.douyin_store, "update_douyin_aweme", fake_update)

    crawler = object.__new__(DouYinCrawler)
    crawler.dy_client = _FakeClient()

    async def fake_download(aweme_item):
        return None

    monkeypatch.setattr(crawler, "download_media", fake_download)

    await crawler.get_specified_awemes()

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert stored == ["111", "222"]
    assert crawler.dy_client.detail_calls == ["111", "222", "333"]
    assert [(item["target"], item["reason"]) for item in state["failures"]] == [
        (DEAD, "unresolved"),
        (UNPARSED, "unparsed"),
        (GONE, "unavailable"),
    ]
    assert "Unable to parse video ID" in state["failures"][1]["detail"]
    assert "无法观看" in state["failures"][2]["detail"]
