# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Database-backed stores must report progress just like file writers do."""

import importlib
import json

import pytest

import tools.crawl_progress as crawl_progress
from api.schemas import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
from api.services.crawler_manager import CrawlerManager
from store.progress import with_progress_counting


class _FakeStore:
    def __init__(self):
        self.calls = []

    async def store_content(self, item):
        self.calls.append(("content", item))

    async def store_comment(self, item):
        self.calls.append(("comment", item))

    def flush(self):
        return "flushed"


def _counts(progress_path):
    return json.loads(progress_path.read_text(encoding="utf-8"))["counts"]


@pytest.mark.asyncio
async def test_db_store_proxy_counts_saved_records(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    fake = _FakeStore()

    store = with_progress_counting(fake, "sqlite")
    await store.store_content({"id": 1})
    await store.store_content({"id": 2})
    await store.store_comment({"id": 3})

    assert fake.calls == [("content", {"id": 1}), ("content", {"id": 2}), ("comment", {"id": 3})]
    assert _counts(progress_path) == {"contents": 2, "comments": 1}
    assert store.flush() == "flushed"


@pytest.mark.parametrize("option", ["jsonl", "json", "csv", "excel"])
def test_file_writers_are_not_wrapped(option):
    fake = _FakeStore()
    assert with_progress_counting(fake, option) is fake


FACTORIES = {
    "store.xhs": "XhsStoreFactory",
    "store.douyin": "DouyinStoreFactory",
    "store.kuaishou": "KuaishouStoreFactory",
    "store.bilibili": "BiliStoreFactory",
    "store.weibo": "WeibostoreFactory",
    "store.tieba": "TieBaStoreFactory",
    "store.zhihu": "ZhihuStoreFactory",
    "store.youtube": "YoutubeStoreFactory",
}


@pytest.mark.parametrize("module_name,factory_name", FACTORIES.items())
@pytest.mark.asyncio
async def test_each_factory_wraps_database_stores(
    module_name, factory_name, tmp_path, monkeypatch
):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    factory = getattr(importlib.import_module(module_name), factory_name)
    monkeypatch.setitem(factory.STORES, "sqlite", _FakeStore)
    monkeypatch.setattr("config.SAVE_DATA_OPTION", "sqlite")

    store = factory.create_store()
    await store.store_content({"id": 1})
    await store.store_comment({"id": 2})

    assert _counts(progress_path) == {"contents": 1, "comments": 1}


@pytest.mark.parametrize(
    "option,tracking,counting",
    [
        ("jsonl", True, True),
        ("excel", True, True),
        ("sqlite", False, True),
        ("db", False, True),
        ("mongodb", False, True),
    ],
)
def test_progress_flags_separate_counting_from_browsable_batches(option, tracking, counting):
    progress = CrawlerManager()._build_progress(
        CrawlerStartRequest(
            platform=PlatformEnum.XHS,
            crawler_type=CrawlerTypeEnum.SEARCH,
            keywords="a",
            save_option=option,
        )
    )

    assert progress["tracking"] is tracking
    assert progress["counting"] is counting


@pytest.mark.asyncio
async def test_discovered_contents_accumulate_and_keep_counts(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "counts": {"contents": 4, "comments": 9},
                "targets": {
                    "unit": "creator",
                    "units": 1,
                    "max_contents": 0,
                    "max_comments": 0,
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_discovered_contents(199)
    await crawl_progress.record_discovered_contents(50)
    await crawl_progress.record_discovered_contents(0)

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert state["targets"]["discovered_contents"] == 249
    assert state["counts"] == {"contents": 4, "comments": 9}


@pytest.mark.asyncio
async def test_discovered_total_replaces_the_seeded_value_per_creator(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "counts": {"contents": 0, "comments": 0},
                "targets": {
                    "unit": "creator",
                    "units": 2,
                    "max_contents": 0,
                    "max_comments": 0,
                    "discovered_contents": 18,
                    "discovered_by_creator": {"sec-a": 18},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    # The same creator's own report must not be added on top of the seed.
    await crawl_progress.record_discovered_contents(20, "sec-a")
    # A creator without a seed adds to the run total.
    await crawl_progress.record_discovered_contents(5, "sec-b")

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert state["targets"]["discovered_by_creator"] == {"sec-a": 20, "sec-b": 5}
    assert state["targets"]["discovered_contents"] == 25
    assert state["counts"] == {"contents": 0, "comments": 0}


@pytest.mark.asyncio
async def test_failures_append_dedupe_and_keep_counts(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "counts": {"contents": 2, "comments": 1},
                "failures": {"bad": "shape"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_failure(" https://v.douyin.com/a/ ", "unavailable", " 因作品权限 ")
    await crawl_progress.record_failure("https://v.douyin.com/a/", "unavailable", "因作品权限")
    await crawl_progress.record_failure("   ", "error", "")
    await crawl_progress.record_failure("https://v.douyin.com/b/", "unparsed", "")

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert state["failures"] == [
        {"target": "https://v.douyin.com/a/", "reason": "unavailable", "detail": "因作品权限"},
        {"target": "https://v.douyin.com/b/", "reason": "unparsed", "detail": ""},
    ]
    assert state["counts"] == {"contents": 2, "comments": 1}


@pytest.mark.asyncio
async def test_discovered_contents_need_targets_to_attach_to(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps({"run_id": "run-1", "counts": {"contents": 0, "comments": 0}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_discovered_contents(199)

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert "targets" not in state


@pytest.mark.asyncio
async def test_search_checkpoint_advances_and_persists(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_search_checkpoint(0, 1, "咖啡")
    await crawl_progress.record_search_checkpoint(0, 2, "咖啡")
    await crawl_progress.record_search_checkpoint(1, 1, "露营")

    data = json.loads(progress_path.read_text(encoding="utf-8"))
    assert data["checkpoint"] == {
        "mode": "search",
        "keyword_index": 1,
        "page": 1,
        "keyword": "露营",
    }


@pytest.mark.asyncio
async def test_search_checkpoint_never_moves_backwards(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_search_checkpoint(1, 4, "露营")
    # 重放页与更早的关键词都不该把断点挪回去
    await crawl_progress.record_search_checkpoint(1, 3, "露营")
    await crawl_progress.record_search_checkpoint(0, 9, "咖啡")

    data = json.loads(progress_path.read_text(encoding="utf-8"))
    assert data["checkpoint"]["page"] == 4
    assert data["checkpoint"]["keyword"] == "露营"


@pytest.mark.asyncio
async def test_search_checkpoint_ignores_zero_pages(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_search_checkpoint(0, 0, "咖啡")

    # 没有任何完整页就中断的话，不产生断点，重试从头开始
    assert not progress_path.exists()


@pytest.mark.asyncio
async def test_creator_checkpoint_advances_and_persists(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_creator_checkpoint(
        "sec-user-1", 1730000000, "aweme-1", "cursor-a", 20
    )
    await crawl_progress.record_creator_checkpoint(
        "sec-user-1", 1729000000, "aweme-2", "cursor-b", 40
    )

    data = json.loads(progress_path.read_text(encoding="utf-8"))
    assert data["checkpoint"] == {
        "mode": "creator",
        "creator_id": "sec-user-1",
        "boundary_ts": 1729000000,
        "boundary_id": "aweme-2",
        "cursor": "cursor-b",
        "processed": 40,
    }


@pytest.mark.asyncio
async def test_creator_checkpoint_never_moves_backwards(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_creator_checkpoint(
        "sec-user-1", 1730000000, "aweme-1", "cursor-a", 40
    )
    # 重放上一批作品：processed 变小，断点不能倒退
    await crawl_progress.record_creator_checkpoint(
        "sec-user-1", 1731000000, "aweme-0", "cursor-0", 20
    )

    data = json.loads(progress_path.read_text(encoding="utf-8"))
    assert data["checkpoint"]["processed"] == 40
    assert data["checkpoint"]["boundary_id"] == "aweme-1"


@pytest.mark.asyncio
async def test_creator_checkpoint_requires_valid_boundary(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_creator_checkpoint("", 1730000000, "aweme-1", "cursor-a", 1)
    await crawl_progress.record_creator_checkpoint("sec-user-1", 0, "aweme-1", "cursor-a", 1)

    assert not progress_path.exists()


@pytest.mark.asyncio
async def test_detail_checkpoint_accumulates_processed_ids(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_detail_checkpoint("note-1", total=3)
    await crawl_progress.record_detail_checkpoint("note-2")
    # 重复上报同一条不重复入列
    await crawl_progress.record_detail_checkpoint("note-1")

    data = json.loads(progress_path.read_text(encoding="utf-8"))
    assert data["checkpoint"] == {
        "mode": "detail",
        "processed_ids": ["note-1", "note-2"],
        "total": 3,
    }


@pytest.mark.asyncio
async def test_detail_checkpoint_ignores_blank_ids(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_detail_checkpoint("  ")

    assert not progress_path.exists()


@pytest.mark.asyncio
async def test_checkpoint_modes_are_mutually_exclusive(tmp_path, monkeypatch):
    progress_path = tmp_path / "progress.json"
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    await crawl_progress.record_search_checkpoint(0, 2, "咖啡")
    await crawl_progress.record_creator_checkpoint(
        "sec-user-1", 1730000000, "aweme-1", "cursor-a", 1
    )
    await crawl_progress.record_detail_checkpoint("note-1")

    data = json.loads(progress_path.read_text(encoding="utf-8"))
    assert data["checkpoint"]["mode"] == "search"


def test_progress_write_retries_transient_permission_error(tmp_path, monkeypatch):
    """Windows 状态读取方占着目标文件时，replace 会短暂报拒绝访问，重试即可。"""

    progress_path = tmp_path / "progress.json"
    tracker = crawl_progress._ProgressTracker(progress_path)
    tracker.state = {"counts": {"contents": 0, "comments": 0}}

    real_replace = crawl_progress.os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError(13, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(crawl_progress.os, "replace", flaky_replace)

    tracker._write()

    assert calls["n"] == 2
    written = json.loads(progress_path.read_text(encoding="utf-8"))
    assert written["counts"] == {"contents": 0, "comments": 0}
