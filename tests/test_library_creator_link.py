# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""按作品反查作者时，把作者写回下载记录：已采集要统计下载成品。"""

from __future__ import annotations

import asyncio

from api.routers import library as library_router
from api.services.link_download import LinkDownloadManager

HASH = "d501bd13e40326a1"


class _FakeManager:
    def __init__(self, jobs: list[dict] | None = None) -> None:
        self.jobs = jobs or []
        self.links: list[tuple[str, str, str]] = []

    def raw_jobs(self) -> list[dict]:
        return self.jobs

    def link_creator(self, job_id: str, creator: dict, note_id: str = "") -> bool:
        self.links.append((job_id, creator.get("creator_id") or "", note_id))
        return True


def _resolved() -> dict:
    return {
        "platform": "dy",
        "note_id": "7707157324145708298",
        "creator_id": "sec_a",
        "nickname": "不吃榨菜AIGC",
        "creator_hash": HASH,
    }


def _run(monkeypatch, manager: _FakeManager, **kwargs):
    monkeypatch.setattr(library_router, "link_download_manager", manager)
    monkeypatch.setattr(library_router, "_creator_index", lambda: {})
    monkeypatch.setattr(library_router.crawler_manager, "is_running", lambda _p: False)
    monkeypatch.setattr(
        library_router.creator_favorites, "load_favorites", lambda *a, **k: []
    )

    async def fake_resolve(_note: str) -> dict:
        return _resolved()

    monkeypatch.setattr(
        library_router.douyin_resolver,
        "resolve_douyin_creator_from_note",
        fake_resolve,
    )
    return asyncio.run(
        library_router.resolve_material_creator(
            platform="dy",
            note="https://v.douyin.com/z56fhTD_D60/",
            creator_hash="",
            job_id=kwargs.get("job_id", ""),
        )
    )


def test_resolve_links_download_job_explicitly(monkeypatch):
    manager = _FakeManager()

    result = _run(monkeypatch, manager, job_id="dl_604e85315f")

    assert result.creator_id == "sec_a"
    assert result.note_id == "7707157324145708298"
    assert manager.links == [
        ("dl_604e85315f", "sec_a", "7707157324145708298"),
    ]


def test_resolve_links_download_job_by_source_url(monkeypatch):
    """没传 job_id 时按来源链接找回任务，收藏按钮不必知道任务 id。"""
    manager = _FakeManager(
        [{"id": "dl_x", "url": "https://v.douyin.com/z56fhTD_D60"}]
    )

    _run(monkeypatch, manager)

    assert manager.links == [("dl_x", "sec_a", "7707157324145708298")]


def test_resolve_hash_hit_links_without_opening_browser(monkeypatch):
    manager = _FakeManager()
    monkeypatch.setattr(library_router, "link_download_manager", manager)
    monkeypatch.setattr(
        library_router,
        "_creator_index",
        lambda: {HASH: {"creator_id": "sec_h", "nickname": "已收藏作者"}},
    )

    async def boom(_note: str) -> dict:
        raise AssertionError("命中已收藏创作者时不该再开浏览器")

    monkeypatch.setattr(
        library_router.douyin_resolver,
        "resolve_douyin_creator_from_note",
        boom,
    )

    result = asyncio.run(
        library_router.resolve_material_creator(
            platform="dy",
            note="https://v.douyin.com/z56fhTD_D60/",
            creator_hash=HASH,
            job_id="dl_hash",
        )
    )

    assert result.favorited is True
    assert manager.links == [("dl_hash", "sec_h", "")]


def test_link_creator_marks_job_fields():
    manager = object.__new__(LinkDownloadManager)
    manager._jobs = {"dl_1": {"id": "dl_1"}}
    manager._persist = lambda: None  # type: ignore[method-assign]

    assert manager.link_creator("dl_1", _resolved()) is True

    job = manager._jobs["dl_1"]
    assert job["creator_id"] == "sec_a"
    assert job["creator_hash"] == HASH
    assert job["creator_nickname"] == "不吃榨菜AIGC"
    assert job["note_id"] == "7707157324145708298"
    assert job["creator_linked_at"]


def test_link_creator_requires_known_job_and_creator():
    manager = object.__new__(LinkDownloadManager)
    manager._jobs = {"dl_1": {"id": "dl_1"}}
    manager._persist = lambda: None  # type: ignore[method-assign]

    assert manager.link_creator("missing", _resolved()) is False
    assert manager.link_creator("dl_1", {"creator_id": ""}) is False
    assert manager._jobs["dl_1"] == {"id": "dl_1"}
