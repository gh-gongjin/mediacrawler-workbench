# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import crawler as crawler_router
from api.schemas import (
    CrawlerProgress,
    CrawlerProgressTargets,
    CrawlerStartRequest,
    CrawlerTypeEnum,
    PlatformEnum,
)
from api.services.crawler_manager import CrawlerManager


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"platform": PlatformEnum.XHS, "crawler_type": CrawlerTypeEnum.SEARCH, "keywords": "a,b"},
        {"platform": PlatformEnum.XHS, "crawler_type": CrawlerTypeEnum.DETAIL, "specified_ids": "x1,x2"},
        {
            "platform": PlatformEnum.DOUYIN,
            "crawler_type": CrawlerTypeEnum.CREATOR,
            "creator_ids": "sec",
            "creator_scope": "since",
            "creator_since_date": "2026-10-01",
        },
        {
            "platform": PlatformEnum.DOUYIN,
            "crawler_type": CrawlerTypeEnum.HOME_FEED,
            "max_notes_count": 30,
        },
    ],
)
def test_build_progress_covers_every_status_field(request_kwargs):
    built = CrawlerManager()._build_progress(CrawlerStartRequest(**request_kwargs))

    assert set(built) == set(CrawlerProgress.model_fields) | {"settings"}
    assert set(built["targets"]) == set(CrawlerProgressTargets.model_fields)
    CrawlerProgress.model_validate(built)


def test_build_progress_home_feed_uses_requested_count():
    built = CrawlerManager()._build_progress(
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.HOME_FEED,
            max_notes_count=30,
            enable_comments=True,
            max_comments_count=5,
        )
    )

    assert built["targets"]["unit"] == "content"
    assert built["targets"]["units"] == 0
    assert built["targets"]["max_contents"] == 30
    assert built["targets"]["max_comments"] == 150


def test_build_command_home_feed_passes_type_and_limit():
    cmd = CrawlerManager()._build_command(
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.HOME_FEED,
            max_notes_count=30,
        ),
        headless=True,
    )

    assert cmd[cmd.index("--type") + 1] == "homefeed"
    assert cmd[cmd.index("--crawler_max_notes_count") + 1] == "30"
    assert "--keywords" not in cmd
    assert "--specified_id" not in cmd
    assert "--creator_id" not in cmd


def test_build_progress_keeps_retry_settings():
    built = CrawlerManager()._build_progress(
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.SEARCH,
            keywords="a",
            headless="headless",
            enable_sub_comments=True,
            enable_media=False,
            start_page=2,
        )
    )

    assert built["settings"] == {
        "login_type": "qrcode",
        "headless": "headless",
        "enable_sub_comments": True,
        "enable_media": False,
        "start_page": 2,
        "account_id": "",
        "resume_page": 0,
        "resume_keyword_index": 0,
        "preview": False,
        "subtitle_langs": "",
    }


def test_build_progress_seeds_known_creator_totals():
    built = CrawlerManager()._build_progress(
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.CREATOR,
            creator_ids="sec-a,sec-b",
            creator_scope="all",
            creator_totals={"sec-a": 18, "sec-b": 7},
        )
    )

    assert built["targets"]["max_contents"] == 0
    assert built["targets"]["discovered_contents"] == 25
    assert built["targets"]["discovered_by_creator"] == {"sec-a": 18, "sec-b": 7}


def test_build_progress_ignores_totals_outside_all_scope():
    built = CrawlerManager()._build_progress(
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.CREATOR,
            creator_ids="sec-a",
            creator_scope="latest",
            creator_totals={"sec-a": 18},
        )
    )

    assert built["targets"]["discovered_contents"] is None
    assert built["targets"]["discovered_by_creator"] is None


def test_status_progress_keeps_queries_targets_and_stopped(tmp_path: Path, monkeypatch):
    # 池化后按平台取 worker：注册 dy 槽并直接在它身上注入运行进度
    manager = crawler_router.crawler_manager.get("dy")
    monkeypatch.setattr(CrawlerManager, "progress_path", property(lambda self: tmp_path / "progress.json"))
    progress = {
        "run_id": "abc123",
        "started_at": "2026-10-23T23:40:00",
        "finished_at": "2026-10-23T23:41:00",
        "platform": "dy",
        "crawler_type": "creator",
        "save_option": "jsonl",
        "queries": ["https://www.douyin.com/user/MS4wLjABAAAA"],
        "tracking": True,
        "stopped": True,
        "counts": {"contents": 3, "comments": 1},
        "failures": [
            {
                "target": "https://www.iesdouyin.com/share/note/7700606890900242011/",
                "reason": "unavailable",
                "detail": "因作品权限或已被删除，无法观看",
            }
        ],
        "targets": {
            "unit": "creator",
            "units": 1,
            "max_contents": 0,
            "discovered_contents": 199,
            "max_comments": 0,
            "max_contents_per_unit": 0,
            "max_comments_per_content": 10,
            "comments_enabled": True,
            "creator_scope": "since",
            "creator_since_date": "2026-10-01",
        },
    }
    (tmp_path / "progress.json").write_text(json.dumps(progress), encoding="utf-8")
    monkeypatch.setattr(manager, "_progress", progress)
    monkeypatch.setattr(manager, "status", "idle")

    payload = TestClient(app).get("/api/crawler/status").json()["progress"]

    assert set(payload) == set(CrawlerProgress.model_fields)
    assert set(payload["targets"]) == set(CrawlerProgressTargets.model_fields)
    assert payload["queries"] == progress["queries"]
    assert payload["stopped"] is True
    assert payload["targets"]["discovered_contents"] == 199
    assert payload["targets"]["creator_since_date"] == "2026-10-01"
    assert payload["targets"]["creator_scope"] == "since"
    assert payload["failures"] == progress["failures"]
