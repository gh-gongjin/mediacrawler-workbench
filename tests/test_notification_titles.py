# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""采集/下载通知标题必须带平台和可辨识的任务名。"""

from __future__ import annotations

from api.services import creator_favorites, link_download, notifications
from api.services.crawler_manager import CrawlerManager, _notification_target


def test_notification_target_maps_creator_id_to_nickname(monkeypatch):
    monkeypatch.setattr(
        creator_favorites,
        "load_favorites",
        lambda platform: [
            {"creator_id": "MS4wLjABAAAALzSZ", "nickname": "二根儿导演"}
        ],
    )

    target, extra = _notification_target(
        {
            "platform": "dy",
            "crawler_type": "creator",
            "queries": ["MS4wLjABAAAALzSZ"],
        }
    )

    assert (target, extra) == ("二根儿导演", 0)


def test_notification_target_prefers_detail_title():
    target, extra = _notification_target(
        {
            "queries": ["https://www.douyin.com/video/733"],
            "titles": {"https://www.douyin.com/video/733": "一条示例视频"},
        }
    )

    assert (target, extra) == ("一条示例视频", 0)


def test_notification_target_uses_first_keyword_and_rest_count():
    target, extra = _notification_target({"queries": ["张三", "李四", "王五"]})

    assert (target, extra) == ("张三", 2)


def test_notification_target_falls_back_to_clean_url():
    target, extra = _notification_target(
        {"queries": ["https://www.douyin.com/video/733?previous_page=app_code_link"]}
    )

    assert (target, extra) == ("douyin.com/video/733", 0)


def test_crawl_result_title_carries_platform_and_target(monkeypatch):
    progress = {
        "run_id": "run-1",
        "platform": "dy",
        "queries": ["张三", "李四"],
        "counts": {"contents": 1, "comments": 2},
        "started_at": "2026-11-25T10:00:00",
        "finished_at": "2026-11-25T10:00:06",
    }
    manager = CrawlerManager()
    monkeypatch.setattr(manager, "_read_progress", lambda: dict(progress))
    emitted = []
    monkeypatch.setattr(notifications, "emit", lambda *args, **kwargs: emitted.append(kwargs))

    manager._notify_crawl_result()

    assert len(emitted) == 1
    assert emitted[0]["title_params"] == {
        "platform": "dy",
        "target": "张三",
        "target_more": 1,
    }


def test_download_notification_platform_follows_source_url():
    assert (
        link_download._notification_platform({"url": "https://www.douyin.com/video/1"})
        == "dy"
    )
    assert (
        link_download._notification_platform({"url": "https://www.bilibili.com/video/BV1"})
        == "bili"
    )
    assert (
        link_download._notification_platform({"url": "https://v.qq.com/x/cover/a.html"})
        == "腾讯视频"
    )
    assert (
        link_download._notification_platform({"url": "https://media.example.com/a.mp4"})
        == "media.example.com"
    )


def test_notify_job_carries_platform_and_title(monkeypatch):
    emitted = []
    monkeypatch.setattr(link_download.notifications, "emit", lambda *a, **k: emitted.append(k))

    link_download._notify_job(
        {
            "id": "job-1",
            "title": "示例视频",
            "url": "https://www.douyin.com/video/1",
            "quality": "1080p",
            "size": 2048,
        },
        "completed",
    )

    assert emitted[0]["title_params"] == {"title": "示例视频", "platform": "dy"}
