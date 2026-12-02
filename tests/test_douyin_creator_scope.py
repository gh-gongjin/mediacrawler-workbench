# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音创作者内容范围与昵称解析的回归测试。

覆盖五件事：
1. ``latest`` / ``since`` / ``all`` 三档分别在什么条件下停止翻页、选中哪些作品；
2. 从本地采集点向前 / 向后续采时的边界与分页行为；
3. 昵称 / 抖音号只能走用户搜索解析，不能被当成 sec_uid；
4. WebUI 传给子进程的进度目标与命令行参数与各档语义一致；
5. 只有「全部」档把平台报的作品数写进进度当分母，其余档不写。
"""

from __future__ import annotations

import importlib
import json
from datetime import datetime

import pytest
from pydantic import ValidationError

import config
import tools.crawl_progress as crawl_progress
from api.routers import data as data_router
from api.schemas import CrawlerStartRequest, CrawlerTypeEnum, PlatformEnum
from api.services import creator_favorites
from api.services.crawler_manager import CrawlerManager

# The package exports the manager singleton under the module's name, so fetch
# the module itself to monkeypatch its module-level paths.
crawler_manager_module = importlib.import_module("api.services.crawler_manager")
from media_platform.douyin import core as douyin_core
from media_platform.douyin.client import (
    DouYinClient,
    douyin_search_block_reason,
    extract_aweme_count,
    extract_douyin_user_candidates,
)
from media_platform.douyin.core import _creator_resume_settings, _creator_scope_settings
from media_platform.douyin.exception import DouYinSearchBlocked
from media_platform.douyin.field import SearchChannelType
from media_platform.douyin.help import parse_creator_info_from_url


class _StubPage:
    """占位 page，仅用于构造 client；这些测试不会走到 playwright 调用"""

    async def evaluate(self, expression):  # noqa: ANN001
        return {}


def _make_client() -> DouYinClient:
    return DouYinClient(
        headers={"User-Agent": "test-user-agent", "Cookie": "a=1"},
        playwright_page=_StubPage(),
        cookie_dict={},
    )


def _items(start_time: int, count: int) -> list[dict]:
    return [
        {"aweme_id": f"aweme-{start_time - index}", "create_time": start_time - index}
        for index in range(count)
    ]


def _paged_client(monkeypatch, pages: dict[str, dict]) -> tuple[DouYinClient, list[str]]:
    calls: list[str] = []

    async def fake_posts(sec_user_id: str, max_cursor: str = ""):  # noqa: ANN001
        calls.append(max_cursor)
        return pages[max_cursor]

    client = _make_client()
    monkeypatch.setattr(client, "get_user_aweme_posts", fake_posts)
    return client, calls


@pytest.mark.asyncio
async def test_latest_scope_collects_only_newest_n(monkeypatch):
    pages = {
        "": {"aweme_list": _items(3000, 18), "has_more": 1, "max_cursor": "c1"},
        "c1": {"aweme_list": _items(2982, 18), "has_more": 0, "max_cursor": "c2"},
    }
    client, calls = _paged_client(monkeypatch, pages)
    batches: list[list[dict]] = []

    async def callback(items):  # noqa: ANN001
        batches.append(items)

    result = await client.get_all_user_aweme_posts("sec", callback=callback, max_count=20)

    assert len(result) == 20
    assert [item["create_time"] for item in result] == list(range(3000, 2980, -1))
    assert len(batches) == 1
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_latest_scope_stops_within_first_page(monkeypatch):
    pages = {"": {"aweme_list": _items(3000, 18), "has_more": 1, "max_cursor": "c1"}}
    client, calls = _paged_client(monkeypatch, pages)

    result = await client.get_all_user_aweme_posts("sec", max_count=5)

    assert [item["create_time"] for item in result] == [3000, 2999, 2998, 2997, 2996]
    assert calls == [""]


@pytest.mark.asyncio
async def test_latest_scope_ignores_pinned_old_item_when_stopping(monkeypatch):
    page = _items(3000, 17)
    page.insert(0, {"aweme_id": "pinned", "create_time": 1, "is_top": 1})
    pages = {"": {"aweme_list": page, "has_more": 1, "max_cursor": "c1"}}
    client, calls = _paged_client(monkeypatch, pages)

    result = await client.get_all_user_aweme_posts("sec", max_count=5)

    assert [item["aweme_id"] for item in result] == [f"aweme-{value}" for value in range(3000, 2995, -1)]
    assert "pinned" not in [item["aweme_id"] for item in result]
    assert calls == [""]


@pytest.mark.asyncio
async def test_since_scope_keeps_posts_on_or_after_cutoff(monkeypatch):
    page = _items(3000, 18)
    page.insert(0, {"aweme_id": "pinned", "create_time": 1, "is_top": 1})
    pages = {"": {"aweme_list": page, "has_more": 1, "max_cursor": "c1"}}
    client, calls = _paged_client(monkeypatch, pages)

    result = await client.get_all_user_aweme_posts("sec", published_after=2990)

    assert [item["create_time"] for item in result] == list(range(3000, 2989, -1))
    assert "pinned" not in [item["aweme_id"] for item in result]
    assert calls == [""]


@pytest.mark.asyncio
async def test_all_scope_streams_every_page(monkeypatch):
    pages = {
        "": {"aweme_list": _items(3000, 18), "has_more": 1, "max_cursor": "c1"},
        "c1": {"aweme_list": _items(2982, 18), "has_more": 0, "max_cursor": "c2"},
    }
    client, calls = _paged_client(monkeypatch, pages)
    batches: list[list[dict]] = []

    async def callback(items):  # noqa: ANN001
        batches.append(items)

    result = await client.get_all_user_aweme_posts("sec", callback=callback)

    assert len(result) == 36
    assert len(batches) == 2
    assert calls == ["", "c1"]


@pytest.mark.asyncio
async def test_resume_newer_keeps_posts_after_boundary_and_stops_early(monkeypatch):
    pages = {
        "": {"aweme_list": _items(3010, 18), "has_more": 1, "max_cursor": "c1"},
        "c1": {"aweme_list": _items(2992, 18), "has_more": 0, "max_cursor": "c2"},
    }
    client, calls = _paged_client(monkeypatch, pages)
    batches: list[list[dict]] = []

    async def callback(items):  # noqa: ANN001
        batches.append(items)

    result = await client.get_all_user_aweme_posts(
        "sec",
        callback=callback,
        max_count=5,
        resume="newer",
        boundary=3000,
        boundary_id="aweme-3000",
    )

    assert [item["create_time"] for item in result] == [3010, 3009, 3008, 3007, 3006]
    assert len(batches) == 1
    assert calls == [""]


@pytest.mark.asyncio
async def test_resume_newer_collects_same_second_sibling_but_not_boundary():
    items = [
        {"aweme_id": "new", "create_time": 3001},
        {"aweme_id": "boundary", "create_time": 3000},
        {"aweme_id": "sibling", "create_time": 3000},
        {"aweme_id": "old", "create_time": 2999},
    ]
    client = _make_client()
    calls: list[str] = []

    async def fake_posts(sec_user_id: str, max_cursor: str = ""):  # noqa: ANN001
        calls.append(max_cursor)
        return {"aweme_list": items, "has_more": 1, "max_cursor": "c1"}

    client.get_user_aweme_posts = fake_posts  # type: ignore[assignment]

    result = await client.get_all_user_aweme_posts(
        "sec", max_count=10, resume="newer", boundary=3000, boundary_id="boundary"
    )

    assert [item["aweme_id"] for item in result] == ["new", "sibling"]
    assert calls == [""]


@pytest.mark.asyncio
async def test_resume_older_pages_until_limit_and_skips_pinned(monkeypatch):
    first = _items(3010, 18)
    first.insert(0, {"aweme_id": "pinned", "create_time": 1, "is_top": 1})
    pages = {
        "": {"aweme_list": first, "has_more": 1, "max_cursor": "c1"},
        "c1": {"aweme_list": _items(2992, 18), "has_more": 0, "max_cursor": "c2"},
    }
    client, calls = _paged_client(monkeypatch, pages)

    result = await client.get_all_user_aweme_posts(
        "sec", max_count=10, resume="older", boundary=3000, boundary_id="aweme-3000"
    )

    assert [item["create_time"] for item in result] == list(range(2999, 2989, -1))
    assert "pinned" not in [item["aweme_id"] for item in result]
    assert calls == ["", "c1"]


@pytest.mark.asyncio
async def test_resume_older_stops_at_published_after_bound(monkeypatch):
    pages = {
        "": {"aweme_list": _items(3000, 18), "has_more": 1, "max_cursor": "c1"},
        "c1": {"aweme_list": _items(2982, 18), "has_more": 0, "max_cursor": "c2"},
    }
    client, calls = _paged_client(monkeypatch, pages)

    result = await client.get_all_user_aweme_posts(
        "sec",
        resume="older",
        boundary=3001,
        published_after=2985,
    )

    assert [item["create_time"] for item in result] == list(range(3000, 2984, -1))
    # 第一页尾部已经越过日期下界，不再继续翻页
    assert calls == [""]


@pytest.mark.asyncio
async def test_resume_rejects_invalid_arguments():
    client = _make_client()

    with pytest.raises(ValueError):
        await client.get_all_user_aweme_posts("sec", resume="sideways", boundary=3000)
    with pytest.raises(ValueError):
        await client.get_all_user_aweme_posts("sec", resume="older", boundary=0)


def test_extract_user_candidates_normalizes_and_dedupes():
    payload = {
        "data": [
            {
                "user_list": [
                    {
                        "user_info": {
                            "sec_uid": "sec-1",
                            "nickname": "38岁小妈",
                            "unique_id": "xiaoma38",
                            "short_id": "12345",
                            "follower_count": 12000,
                            "aweme_count": 88,
                            "avatar_thumb": {"url_list": ["https://img/1.jpg"]},
                        }
                    },
                    {"user_info": {"sec_uid": "sec-1", "nickname": "重复"}},
                ]
            }
        ],
        "user_list": [
            {
                "sec_uid": "sec-2",
                "nickname": "另一个",
                "mplatform_followers_count": 7,
                "avatar_larger": {"url_list": ["https://img/2.jpg"]},
            }
        ],
    }

    candidates = extract_douyin_user_candidates(payload)

    assert [item["sec_uid"] for item in candidates] == ["sec-1", "sec-2"]
    assert candidates[0]["nickname"] == "38岁小妈"
    assert candidates[0]["unique_id"] == "xiaoma38"
    assert candidates[0]["follower_count"] == 12000
    assert candidates[0]["aweme_count"] == 88
    assert candidates[0]["avatar"] == "https://img/1.jpg"
    assert candidates[1]["follower_count"] == 7
    assert candidates[1]["avatar"] == "https://img/2.jpg"


@pytest.mark.asyncio
async def test_search_users_uses_user_channel(monkeypatch):
    captured: dict = {}

    async def fake_search(keyword, **kwargs):  # noqa: ANN001
        captured["keyword"] = keyword
        captured["channel"] = kwargs.get("search_channel")
        return {"data": [{"user_list": [{"user_info": {"sec_uid": "sec-1", "nickname": "38岁小妈"}}]}]}

    client = _make_client()
    monkeypatch.setattr(client, "search_info_by_keyword", fake_search)

    candidates = await client.search_users("38岁小妈", limit=3)

    assert captured == {"keyword": "38岁小妈", "channel": SearchChannelType.USER}
    assert candidates[0]["sec_uid"] == "sec-1"


@pytest.mark.asyncio
async def test_search_users_reports_verify_check(monkeypatch):
    async def fake_search(keyword, **kwargs):  # noqa: ANN001
        return {
            "status_code": 0,
            "data": [],
            "search_nil_info": {"search_nil_type": "verify_check"},
        }

    client = _make_client()
    monkeypatch.setattr(client, "search_info_by_keyword", fake_search)

    with pytest.raises(DouYinSearchBlocked) as exc_info:
        await client.search_users("38岁小妈")

    assert "verify_check" in str(exc_info.value)


@pytest.mark.asyncio
async def test_search_users_reports_blocked_payload(monkeypatch):
    async def fake_search(keyword, **kwargs):  # noqa: ANN001
        return {"status_code": 0, "status_msg": "blocked"}

    client = _make_client()
    monkeypatch.setattr(client, "search_info_by_keyword", fake_search)

    with pytest.raises(DouYinSearchBlocked):
        await client.search_users("38岁小妈")


def test_search_block_reason_ignores_normal_payload():
    payload = {"status_code": 0, "data": [], "search_nil_info": {"search_nil_type": ""}}
    assert douyin_search_block_reason(payload) == ""
    assert douyin_search_block_reason({"data": []}) == ""


def test_creator_scope_settings_latest(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "latest")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 15)

    assert _creator_scope_settings() == ("latest", 15, 0)


def test_creator_scope_settings_all(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 15)

    assert _creator_scope_settings() == ("all", 0, 0)


def test_creator_scope_settings_since_uses_local_midnight(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "since")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SINCE_DATE", "2026-10-01")

    scope, max_count, published_after = _creator_scope_settings()

    assert (scope, max_count) == ("since", 0)
    assert published_after == int(datetime(2026, 10, 1).timestamp())


def test_creator_scope_settings_rejects_invalid_since_date(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "since")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SINCE_DATE", "2026/10/01")

    with pytest.raises(ValueError):
        _creator_scope_settings()


def test_creator_scope_settings_falls_back_on_unknown_value(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "recent")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 15)

    assert _creator_scope_settings() == ("latest", 15, 0)


def test_creator_resume_settings_disabled_by_default(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "")

    assert _creator_resume_settings() == ("", 0, "", 0, 0)


def test_creator_resume_settings_uses_boundary_and_limit(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "newer")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 1_700_000_000)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY_ID", "aweme-1")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 8)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "latest")

    assert _creator_resume_settings() == ("newer", 1_700_000_000, "aweme-1", 8, 0)


def test_creator_resume_settings_uncaps_all_scope(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "older")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 1_700_000_000)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY_ID", "")
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 15)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all")

    # all 模式重试没有条数上限，不能拿默认值 15 当上限把长账号截断
    assert _creator_resume_settings() == ("older", 1_700_000_000, "", 0, 0)


def test_creator_resume_settings_keeps_since_lower_bound(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "older")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 1_730_000_000)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY_ID", "")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "since")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SINCE_DATE", "2026-10-01")

    resume, boundary, boundary_id, max_count, published_after = _creator_resume_settings()

    assert resume == "older"
    assert boundary == 1_730_000_000
    assert boundary_id == ""
    assert max_count == 0
    assert published_after == int(datetime(2026, 10, 1).timestamp())


def test_creator_resume_settings_rejects_invalid_values(monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "sideways")
    with pytest.raises(ValueError):
        _creator_resume_settings()

    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "older")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 0)
    with pytest.raises(ValueError):
        _creator_resume_settings()


def test_api_schema_validates_creator_resume():
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="sec",
        creator_resume="newer",
        creator_boundary=1_700_000_000,
        creator_boundary_id="aweme-1",
    )
    assert request.creator_resume == "newer"
    assert request.creator_boundary == 1_700_000_000

    with pytest.raises(ValidationError):
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.CREATOR,
            creator_ids="sec",
            creator_resume="older",
        )
    # 断点参数对任何创作者模式平台都开放；各平台读不读、怎么读由爬虫侧决定
    xhs_request = CrawlerStartRequest(
        platform=PlatformEnum.XHS,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="sec",
        creator_resume="older",
        creator_boundary=1_700_000_000,
    )
    assert xhs_request.creator_resume == "older"
    with pytest.raises(ValidationError):
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.SEARCH,
            keywords="a",
            creator_resume="newer",
            creator_boundary=1_700_000_000,
        )


def test_progress_and_command_use_creator_resume():
    manager = CrawlerManager()
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="sec",
        creator_resume="older",
        creator_boundary=1_700_000_000,
        creator_boundary_id="aweme-1",
        enable_comments=True,
        max_notes_count=9,
        max_comments_count=3,
    )

    progress = manager._build_progress(request)
    assert progress["targets"]["creator_scope"] is None
    assert progress["targets"]["creator_resume"] == "older"
    assert progress["targets"]["creator_boundary"] == 1_700_000_000
    assert progress["targets"]["max_contents"] == 9
    assert progress["targets"]["max_comments"] == 27
    assert progress["targets"]["max_contents_per_unit"] == 9

    command = manager._build_command(request, False)
    assert command[command.index("--creator_resume") + 1] == "older"
    assert command[command.index("--creator_boundary") + 1] == "1700000000"
    assert command[command.index("--creator_boundary_id") + 1] == "aweme-1"


def test_creator_parser_rejects_nickname_and_accepts_sec_uid():
    assert (
        parse_creator_info_from_url("https://www.douyin.com/user/MS4wLjABAAAAxyz?from_tab_name=main")
        .sec_user_id
        == "MS4wLjABAAAAxyz"
    )
    assert parse_creator_info_from_url("MS4wLjABAAAAxyz").sec_user_id == "MS4wLjABAAAAxyz"

    with pytest.raises(ValueError):
        parse_creator_info_from_url("38岁小妈")


def test_api_schema_validates_creator_scope_date():
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="38岁小妈",
        creator_scope="since",
        creator_since_date="2026-10-01",
    )
    assert request.creator_scope == "since"

    with pytest.raises(ValidationError):
        CrawlerStartRequest(
            platform=PlatformEnum.DOUYIN,
            crawler_type=CrawlerTypeEnum.CREATOR,
            creator_ids="38岁小妈",
            creator_scope="since",
            creator_since_date="",
        )


def test_progress_and_command_use_creator_scope():
    manager = CrawlerManager()
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="38岁小妈",
        creator_scope="all",
        enable_comments=True,
        max_notes_count=15,
        max_comments_count=10,
    )

    progress = manager._build_progress(request)
    assert progress["targets"]["creator_scope"] == "all"
    assert progress["targets"]["max_contents"] == 0
    assert progress["targets"]["max_comments"] == 0
    assert progress["targets"]["max_contents_per_unit"] == 0

    command = manager._build_command(request, False)
    assert command[command.index("--creator_scope") + 1] == "all"
    assert "--creator_since_date" not in command


def test_progress_and_command_use_latest_scope():
    manager = CrawlerManager()
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="38岁小妈",
        creator_scope="latest",
        enable_comments=True,
        max_notes_count=15,
        max_comments_count=10,
    )

    progress = manager._build_progress(request)
    assert progress["targets"]["creator_scope"] == "latest"
    assert progress["targets"]["max_contents"] == 15
    assert progress["targets"]["max_comments"] == 150

    command = manager._build_command(request, False)
    assert command[command.index("--creator_scope") + 1] == "latest"
    assert "--creator_since_date" not in command


def test_extract_aweme_count_reads_only_an_accepted_profile():
    assert extract_aweme_count({"status_code": 0, "user": {"aweme_count": 199}}) == 199
    assert extract_aweme_count({"status_code": 0, "user": {"aweme_count": "199"}}) == 199
    assert extract_aweme_count({"status_code": 2, "user": {"aweme_count": 199}}) == 0
    assert extract_aweme_count({"status_code": 0, "user": {}}) == 0
    assert extract_aweme_count({"status_code": 0}) == 0
    assert extract_aweme_count(None) == 0


class _FakeCreatorClient:
    """只实现创作者采集会用到的两个接口"""

    def __init__(self, profile: dict):
        self.profile = profile
        self.info_calls: list[str] = []
        self.post_calls = 0

    async def get_user_info(self, sec_user_id: str):  # noqa: ANN001
        self.info_calls.append(sec_user_id)
        return self.profile

    async def get_all_user_aweme_posts(self, **kwargs):
        self.post_calls += 1
        return []


async def _run_creator_crawl(
    monkeypatch, tmp_path, profile: dict, creators: tuple[str, ...] = ("MS4wLjABAAAAxyz",)
) -> tuple[dict, _FakeCreatorClient]:
    """Run one creator crawl over a seeded progress file; return (targets, client)."""
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "counts": {"contents": 0, "comments": 0},
                "targets": {
                    "unit": "creator",
                    "units": len(creators),
                    "max_contents": 0,
                    "max_comments": 0,
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    monkeypatch.setattr(config, "DY_CREATOR_ID_LIST", list(creators), raising=False)

    crawler = douyin_core.DouYinCrawler()
    client = _FakeCreatorClient(profile)
    crawler.dy_client = client
    remembered: list[str] = []

    async def fake_resolve(value: str) -> str:
        # Distinct inputs resolve to distinct sec_uids, like real creators do.
        return f"resolved-{value}"

    async def fake_comments(*_args, **_kwargs) -> None:
        return None

    def fake_remember(user_id: str, *_args, **_kwargs) -> None:
        remembered.append(user_id)

    monkeypatch.setattr(crawler, "resolve_creator_id", fake_resolve)
    monkeypatch.setattr(crawler, "_remember_creator_hash", fake_remember)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)

    await crawler.get_creators_and_videos()

    # The crawl really walked the creator path, so a missing denominator below is
    # the gate deciding, not the run silently doing nothing.
    resolved = [f"resolved-{value}" for value in creators]
    assert client.info_calls == resolved
    assert client.post_calls == len(creators)
    assert remembered == resolved

    targets = json.loads(progress_path.read_text(encoding="utf-8"))["targets"]
    return targets, client


@pytest.mark.asyncio
async def test_all_scope_reports_the_platform_work_count(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "", raising=False)

    targets, _client = await _run_creator_crawl(
        monkeypatch, tmp_path, {"status_code": 0, "user": {"aweme_count": 199}}
    )

    assert targets["discovered_contents"] == 199


@pytest.mark.asyncio
async def test_discovered_totals_accumulate_across_creators(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "", raising=False)

    targets, _client = await _run_creator_crawl(
        monkeypatch,
        tmp_path,
        {"status_code": 0, "user": {"aweme_count": 199}},
        creators=("sec-a", "sec-b"),
    )

    assert targets["discovered_contents"] == 398


@pytest.mark.asyncio
async def test_a_refused_profile_leaves_the_denominator_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "", raising=False)

    targets, _client = await _run_creator_crawl(
        monkeypatch, tmp_path, {"status_code": 2, "status_msg": "UserId不合法", "user": {}}
    )

    assert "discovered_contents" not in targets


@pytest.mark.parametrize(
    "scope,since_date,resume",
    [
        ("latest", "", ""),
        ("since", "2026-10-01", ""),
        ("all", "", "older"),
    ],
)
@pytest.mark.asyncio
async def test_scoped_runs_do_not_report_a_denominator(
    tmp_path, monkeypatch, scope, since_date, resume
):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", scope, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SINCE_DATE", since_date, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", resume, raising=False)
    monkeypatch.setattr(config, "CRAWLER_MAX_NOTES_COUNT", 15, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 1_700_000_000, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY_ID", "aweme-1", raising=False)

    targets, _client = await _run_creator_crawl(
        monkeypatch, tmp_path, {"status_code": 0, "user": {"aweme_count": 199}}
    )

    assert "discovered_contents" not in targets


def test_command_includes_since_date_only_for_douyin_creator():
    manager = CrawlerManager()
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="38岁小妈",
        creator_scope="since",
        creator_since_date="2026-10-01",
    )

    progress = manager._build_progress(request)
    assert progress["targets"]["creator_scope"] == "since"
    assert progress["targets"]["creator_since_date"] == "2026-10-01"

    command = manager._build_command(request, False)
    assert command[command.index("--creator_scope") + 1] == "since"
    assert command[command.index("--creator_since_date") + 1] == "2026-10-01"

    xhs_request = CrawlerStartRequest(
        platform=PlatformEnum.XHS,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="abc",
    )
    xhs_command = manager._build_command(xhs_request, False)
    # 创作者续采扩展到全平台后，scope 参数对所有平台都要透传；
    # since 日期仍然只在显式选择 since 档时才传
    assert xhs_command[xhs_command.index("--creator_scope") + 1] == "latest"
    assert "--creator_since_date" not in xhs_command


def _skip_request() -> CrawlerStartRequest:
    return CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="MS4wLjABAAAAxyz",
        creator_scope="all",
        creator_skip_collected=True,
    )


def test_creator_skip_ids_reads_and_normalizes_file(tmp_path, monkeypatch):
    path = tmp_path / "skip.json"
    path.write_text(
        json.dumps({"ids": [" a ", "b", "", 3]}), encoding="utf-8"
    )
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SKIP_IDS_PATH", str(path), raising=False)

    assert douyin_core._creator_skip_ids() == frozenset({"a", "b", "3"})


def test_creator_skip_ids_ignores_missing_or_invalid_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SKIP_IDS_PATH", "", raising=False)
    assert douyin_core._creator_skip_ids() == frozenset()

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SKIP_IDS_PATH", str(bad), raising=False)
    assert douyin_core._creator_skip_ids() == frozenset()

    monkeypatch.setattr(
        config, "CRAWLER_CREATOR_SKIP_IDS_PATH", str(tmp_path / "missing.json"), raising=False
    )
    assert douyin_core._creator_skip_ids() == frozenset()


class _SkipAwareCreatorClient:
    """Streams two pages through the callback, like the all-scope client does."""

    def __init__(self, pages: list[list[dict]]):
        self.pages = pages
        self.info_calls: list[str] = []

    async def get_user_info(self, sec_user_id: str):  # noqa: ANN001
        self.info_calls.append(sec_user_id)
        return {"status_code": 0, "user": {"aweme_count": 4, "uid": "uid-1"}}

    async def get_all_user_aweme_posts(self, *, callback=None, **_kwargs):  # noqa: ANN001
        result: list[dict] = []
        for page in self.pages:
            if callback:
                await callback(page)
            result.extend(page)
        return result


@pytest.mark.asyncio
async def test_all_scope_skips_already_collected_works(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "", raising=False)
    monkeypatch.setattr(config, "DY_CREATOR_ID_LIST", ["MS4wLjABAAAAxyz"], raising=False)

    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps(
            {
                "run_id": "run-skip",
                "counts": {"contents": 0, "comments": 0},
                "targets": {"unit": "creator", "units": 1, "max_contents": 0, "max_comments": 0},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)

    skip_path = tmp_path / "skip.json"
    skip_path.write_text(json.dumps({"ids": ["old-1", "old-2"]}), encoding="utf-8")
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SKIP_IDS_PATH", str(skip_path), raising=False)

    crawler = douyin_core.DouYinCrawler()
    crawler.dy_client = _SkipAwareCreatorClient(
        [
            [{"aweme_id": "old-1", "create_time": 4}, {"aweme_id": "new-1", "create_time": 3}],
            [{"aweme_id": "old-2", "create_time": 2}, {"aweme_id": "new-2", "create_time": 1}],
        ]
    )
    fetched: list[list[str]] = []
    commented: list[list[str]] = []

    async def fake_resolve(_value: str) -> str:
        return "sec-1"

    async def fake_fetch(videos, on_item=None):  # noqa: ANN001
        fetched.append([item["aweme_id"] for item in videos])

    async def fake_comments(ids):  # noqa: ANN001
        commented.append(list(ids))

    monkeypatch.setattr(crawler, "resolve_creator_id", fake_resolve)
    monkeypatch.setattr(crawler, "fetch_creator_video_detail", fake_fetch)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)
    monkeypatch.setattr(crawler, "_remember_creator_hash", lambda *_a, **_k: None)

    await crawler.get_creators_and_videos()

    assert fetched == [["new-1"], ["new-2"]]
    assert commented == [["new-1", "new-2"]]
    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert state["skipped"] == 2


def _creator_run_setup(tmp_path, monkeypatch, creator_ids):
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SCOPE", "all", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 0, raising=False)
    monkeypatch.setattr(config, "DY_CREATOR_ID_LIST", creator_ids, raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_SKIP_IDS_PATH", "", raising=False)
    progress_path = tmp_path / "progress.json"
    progress_path.write_text(
        json.dumps({"run_id": "run-cp", "counts": {"contents": 0, "comments": 0}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(crawl_progress.PROGRESS_ENV, str(progress_path))
    monkeypatch.setattr(crawl_progress, "_tracker", None)
    return progress_path


@pytest.mark.asyncio
async def test_creator_run_records_checkpoint_after_each_work(tmp_path, monkeypatch):
    progress_path = _creator_run_setup(tmp_path, monkeypatch, ["MS4wLjABAAAAxyz"])
    crawler = douyin_core.DouYinCrawler()
    crawler.dy_client = _SkipAwareCreatorClient(
        [
            [{"aweme_id": "a1", "create_time": 300}, {"aweme_id": "a2", "create_time": 200}],
            [{"aweme_id": "a3", "create_time": 100}],
        ]
    )

    async def fake_resolve(_value: str) -> str:
        return "sec-1"

    async def fake_fetch(videos, on_item=None):  # noqa: ANN001
        for item in videos:
            if on_item:
                await on_item(item)

    async def fake_comments(_ids):  # noqa: ANN001
        return None

    monkeypatch.setattr(crawler, "resolve_creator_id", fake_resolve)
    monkeypatch.setattr(crawler, "fetch_creator_video_detail", fake_fetch)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)
    monkeypatch.setattr(crawler, "_remember_creator_hash", lambda *_a, **_k: None)

    await crawler.get_creators_and_videos()

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert state["checkpoint"] == {
        "mode": "creator",
        "creator_id": "sec-1",
        "boundary_ts": 100,
        "boundary_id": "a3",
        "cursor": "",
        "processed": 3,
    }


@pytest.mark.asyncio
async def test_creator_run_skips_checkpoint_for_multiple_creators(tmp_path, monkeypatch):
    progress_path = _creator_run_setup(tmp_path, monkeypatch, ["A", "B"])
    crawler = douyin_core.DouYinCrawler()
    crawler.dy_client = _SkipAwareCreatorClient([[{"aweme_id": "a1", "create_time": 100}]])

    async def fake_resolve(value: str) -> str:
        return f"sec-{value}"

    async def fake_fetch(videos, on_item=None):  # noqa: ANN001
        for item in videos:
            if on_item:
                await on_item(item)

    async def fake_comments(_ids):  # noqa: ANN001
        return None

    monkeypatch.setattr(crawler, "resolve_creator_id", fake_resolve)
    monkeypatch.setattr(crawler, "fetch_creator_video_detail", fake_fetch)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)
    monkeypatch.setattr(crawler, "_remember_creator_hash", lambda *_a, **_k: None)

    await crawler.get_creators_and_videos()

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert "checkpoint" not in state


@pytest.mark.asyncio
async def test_creator_run_skips_checkpoint_for_newer_scan(tmp_path, monkeypatch):
    progress_path = _creator_run_setup(tmp_path, monkeypatch, ["MS4wLjABAAAAxyz"])
    monkeypatch.setattr(config, "CRAWLER_CREATOR_RESUME", "newer", raising=False)
    monkeypatch.setattr(config, "CRAWLER_CREATOR_BOUNDARY", 1000, raising=False)
    crawler = douyin_core.DouYinCrawler()
    crawler.dy_client = _SkipAwareCreatorClient([[{"aweme_id": "a1", "create_time": 1001}]])

    async def fake_resolve(_value: str) -> str:
        return "sec-1"

    async def fake_fetch(videos, on_item=None):  # noqa: ANN001
        for item in videos:
            if on_item:
                await on_item(item)

    async def fake_comments(_ids):  # noqa: ANN001
        return None

    monkeypatch.setattr(crawler, "resolve_creator_id", fake_resolve)
    monkeypatch.setattr(crawler, "fetch_creator_video_detail", fake_fetch)
    monkeypatch.setattr(crawler, "batch_get_note_comments", fake_comments)
    monkeypatch.setattr(crawler, "_remember_creator_hash", lambda *_a, **_k: None)

    await crawler.get_creators_and_videos()

    state = json.loads(progress_path.read_text(encoding="utf-8"))
    assert "checkpoint" not in state


def test_command_passes_creator_skip_ids(tmp_path):
    manager = CrawlerManager("dy")
    path = tmp_path / "skip.json"

    command = manager._build_command(_skip_request(), False, path)

    assert command[command.index("--creator_skip_ids") + 1] == str(path)


def test_command_omits_creator_skip_ids_without_file():
    manager = CrawlerManager("dy")

    assert "--creator_skip_ids" not in manager._build_command(_skip_request(), False)


def test_prepare_creator_skip_writes_file_and_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(crawler_manager_module, "RUNTIME_DIR", tmp_path)
    manager = CrawlerManager("dy")
    monkeypatch.setattr(manager, "_collected_aweme_ids", lambda _config: {"b", "a"})

    path, count = manager._prepare_creator_skip(_skip_request(), "run-42")

    assert count == 2
    assert path == tmp_path / "creator_skip_run-42.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"ids": ["a", "b"]}

    manager._cleanup_skip_file()
    assert not path.exists()


def test_collected_aweme_ids_matches_local_creator_hash(monkeypatch):
    manager = CrawlerManager("dy")
    monkeypatch.setattr(
        creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: "abcdef0123456789",
    )
    records = {
        "note": {
            "dy:1": {"id": "1", "platform": "dy", "raw": {"creator_hash": "abcdef0123456789"}},
            "dy:2": {"id": "2", "platform": "dy", "raw": {"creator_hash": "ffffffffffffffff"}},
            "dy:3": {"id": "3", "platform": "dy", "raw": {}},
            "xhs:4": {
                "id": "4",
                "platform": "xhs",
                "raw": {"creator_hash": "abcdef0123456789"},
            },
        }
    }
    monkeypatch.setattr(data_router, "_collect_records", lambda: records)

    assert manager._collected_aweme_ids(_skip_request()) == {"1"}


def test_collected_aweme_ids_ignores_runs_without_the_flag(monkeypatch):
    manager = CrawlerManager("dy")
    request = CrawlerStartRequest(
        platform=PlatformEnum.DOUYIN,
        crawler_type=CrawlerTypeEnum.CREATOR,
        creator_ids="sec",
    )
    monkeypatch.setattr(
        data_router, "_collect_records", lambda: pytest.fail("should not scan local data")
    )

    assert manager._collected_aweme_ids(request) == set()
