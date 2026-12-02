# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""应用内通知存储：落盘、去重、环形保留、已读与分页。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta

import pytest

from api.services import link_download
from api.services.notifications import NotificationStore


def _store(tmp_path, **kwargs) -> NotificationStore:
    return NotificationStore(path=tmp_path / "notifications.json", **kwargs)


def _publish(store: NotificationStore, **overrides):
    payload = {
        "type": "crawl.finished",
        "category": "crawl",
        "level": "good",
        "title_key": "notification.crawlFinished.title",
        "title_params": {"platform": "dy"},
        "body_key": "notification.crawlFinished.body",
        "body_params": {"contents": 3, "comments": 5, "elapsed": 42},
        "dedupe_key": "",
    }
    payload.update(overrides)
    return store.publish(**payload)


def test_publish_persists_and_lists_newest_first(tmp_path):
    store = _store(tmp_path)
    first = _publish(store, title_params={"platform": "dy"})
    second = _publish(
        store,
        type="download.completed",
        category="download",
        level="good",
        title_key="notification.downloadCompleted.title",
    )

    snapshot = store.list(limit=10)
    assert [item["id"] for item in snapshot["items"]] == [second["id"], first["id"]]
    assert snapshot["unread_count"] == 2
    assert snapshot["unread_counts"]["crawl"] == 1
    assert snapshot["unread_counts"]["download"] == 1
    assert snapshot["has_more"] is False

    on_disk = json.loads((tmp_path / "notifications.json").read_text(encoding="utf-8"))
    assert [item["id"] for item in on_disk] == [second["id"], first["id"]]


def test_publish_same_dedupe_key_updates_in_place(tmp_path):
    store = _store(tmp_path)
    first = _publish(store, dedupe_key="crawl:dy:run-1:result", body_params={"contents": 3})
    store.mark_read([first["id"]])

    updated = _publish(
        store,
        dedupe_key="crawl:dy:run-1:result",
        body_params={"contents": 9},
        level="bad",
    )

    snapshot = store.list(limit=10)
    assert len(snapshot["items"]) == 1
    assert updated["id"] == first["id"]
    assert updated["created_at"] == first["created_at"]
    assert updated["read"] is True
    assert updated["level"] == "bad"
    assert snapshot["items"][0]["body_params"]["contents"] == 9


def test_store_trims_by_count_and_age(tmp_path):
    store = _store(tmp_path, max_items=3, max_age_days=7)
    old = _publish(store, dedupe_key="old")
    raw = json.loads((tmp_path / "notifications.json").read_text(encoding="utf-8"))
    for item in raw:
        if item["id"] == old["id"]:
            item["created_at"] = (datetime.now().astimezone() - timedelta(days=30)).isoformat(
                timespec="seconds"
            )
    (tmp_path / "notifications.json").write_text(json.dumps(raw), encoding="utf-8")

    reloaded = _store(tmp_path, max_items=3, max_age_days=7)
    assert reloaded.list(limit=10)["items"] == []

    for index in range(5):
        _publish(reloaded, dedupe_key=f"k-{index}")
    snapshot = reloaded.list(limit=10)
    assert len(snapshot["items"]) == 3
    assert snapshot["has_more"] is False
    assert [item["dedupe_key"] for item in snapshot["items"]] == ["k-4", "k-3", "k-2"]


def test_mark_read_and_mark_all_read(tmp_path):
    store = _store(tmp_path)
    first = _publish(store)
    second = _publish(store, category="download", dedupe_key="b")

    assert store.mark_read([first["id"]]) == 1
    assert store.unread_counts()["crawl"] == 0
    assert store.unread_counts()["download"] == 1

    assert store.mark_all_read() == 0
    assert store.unread_count() == 0

    reloaded = _store(tmp_path)
    assert reloaded.unread_count() == 0
    assert {item["id"] for item in reloaded.list(limit=10)["items"]} == {
        first["id"],
        second["id"],
    }


def test_list_since_before_and_unread_filters(tmp_path):
    store = _store(tmp_path)
    oldest, third, second, newest = [_publish(store, dedupe_key=f"k-{index}") for index in range(4)]

    after = store.list(limit=10, since_id=third["id"])
    assert [item["id"] for item in after["items"]] == [newest["id"], second["id"]]

    before = store.list(limit=10, before_id=second["id"])
    assert [item["id"] for item in before["items"]] == [third["id"], oldest["id"]]

    store.mark_read([newest["id"], second["id"]])
    unread = store.list(limit=10, unread_only=True)
    assert [item["id"] for item in unread["items"]] == [third["id"], oldest["id"]]

    page = store.list(limit=1, before_id=None)
    assert page["has_more"] is True
    assert len(page["items"]) == 1


def test_summary_reports_unread_per_category(tmp_path):
    store = _store(tmp_path)
    _publish(store, category="crawl")
    _publish(store, category="crawl", dedupe_key="c2")
    _publish(store, category="account", dedupe_key="a1")

    summary = store.summary()
    assert summary["unread_count"] == 3
    # publish 是 2026-11 新增的分类（发布成功/失败进通知中心）
    assert summary["unread_counts"] == {
        "crawl": 2,
        "download": 0,
        "account": 1,
        "system": 0,
        "publish": 0,
    }
    assert summary["last_id"]


@pytest.mark.asyncio
async def test_publish_broadcasts_to_subscribers(tmp_path):
    store = _store(tmp_path)
    store.bind_loop(asyncio.get_running_loop())
    queue = store.subscribe()
    try:
        record = _publish(store)
        await asyncio.sleep(0)
        frame = queue.get_nowait()
        assert frame["type"] == "notification"
        assert frame["data"]["id"] == record["id"]
    finally:
        store.unsubscribe(queue)


def test_notify_job_skips_batch_jobs(monkeypatch):
    emitted = []
    monkeypatch.setattr(link_download.notifications, "emit", lambda *a, **k: emitted.append(k))

    link_download._notify_job({"id": "job-1", "title": "video", "batch": True}, "completed")
    assert emitted == []


def test_notify_job_maps_terminal_states(monkeypatch):
    emitted = []
    monkeypatch.setattr(link_download.notifications, "emit", lambda *a, **k: emitted.append(k))
    job = {"id": "job-1", "title": "示例视频", "quality": "1080p", "size": 2048}

    link_download._notify_job(job, "completed")
    link_download._notify_job(job, "failed", "网络中断")
    link_download._notify_job(job, "rejected", "队列已满（10/10）")

    assert [item["type"] for item in emitted] == [
        "download.completed",
        "download.failed",
        "download.rejected",
    ]
    assert emitted[0]["body_params"] == {
        "title": "示例视频",
        "quality": "1080p",
        "size": 2048,
    }
    assert emitted[1]["body_params"]["title"] == "示例视频"
    assert emitted[1]["detail"] == "网络中断"
    assert emitted[2]["body_params"]["reason"] == "queue_full"
