# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Online collection in the content favorites dialog."""

import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config
from api.main import app
from api.routers import content_favorites as contents_router
from api.routers import data as data_router
from api.services import content_favorites, content_online, crawler_manager
from media_platform.douyin.exception import DouYinAwemeUnavailable
from store.douyin import batch_update_dy_aweme_comments
from var import crawler_type_var

DETAIL = {
    "aweme_id": "7111111111111111111",
    "desc": "在线采集的作品",
    "create_time": 1730000000,
    "author": {"uid": "u1", "nickname": "作者"},
    "statistics": {"digg_count": 21, "collect_count": 3, "comment_count": 4, "share_count": 5},
}

VIDEO_DETAIL = {
    **DETAIL,
    "video": {
        "play_addr": {"url_list": ["https://v.douyin.com/cdn/video.mp4"]},
        "cover": {"url_list": ["https://v.douyin.com/cdn/cover.jpg"]},
    },
}


class _FakeClient:
    def __init__(self, detail=DETAIL, resolved="", error=None, comment_error=None):
        self.detail = detail
        self.resolved = resolved
        self.error = error
        self.comment_error = comment_error
        self.resolve_calls: list[str] = []
        self.detail_calls: list[str] = []
        self.comment_calls: list[dict] = []
        self.proxy = None
        self.headers = {"User-Agent": "UA-test", "Cookie": "sessionid=secret"}

    async def resolve_short_url(self, url: str) -> str:
        self.resolve_calls.append(url)
        return self.resolved

    async def get_video_by_id(self, aweme_id: str):
        self.detail_calls.append(aweme_id)
        if self.error is not None:
            raise self.error
        return self.detail

    async def get_aweme_all_comments(self, **kwargs):
        self.comment_calls.append(kwargs)
        if self.comment_error is not None:
            raise self.comment_error
        return []


class _RunningProcess:
    def poll(self):
        return None


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


@pytest.fixture
def online_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    favorites_path = tmp_path / "content_favorites.json"
    # 真实读写走 _contents_path()（跟随 paths.RUNTIME_DIR），补丁常量不会生效。
    monkeypatch.setattr(content_favorites, "_contents_path", lambda: favorites_path)
    monkeypatch.setattr(data_router, "DATA_DIR", data_dir)
    monkeypatch.setattr(data_router, "_RECORD_CACHE", {})
    monkeypatch.setattr(contents_router, "_collect_records", data_router._collect_records)
    monkeypatch.setattr(contents_router, "_local_media_index", data_router._local_media_index)
    monkeypatch.setattr(crawler_manager, "process", None)
    return data_dir


@pytest.fixture
def install_client(monkeypatch):
    def install(fake: _FakeClient) -> _FakeClient:
        @asynccontextmanager
        async def fake_open():
            yield fake

        monkeypatch.setattr(content_online, "open_douyin_client", fake_open)
        return fake

    return install


@pytest.fixture
def install_store(monkeypatch, online_env):
    """Stand-in for the detail store: writes the same record shape to data/."""
    calls: list[dict] = []

    async def fake_update(detail):
        assert crawler_type_var.get() == "detail"
        calls.append(detail)
        record = {
            "aweme_id": detail["aweme_id"],
            "aweme_type": "0",
            "title": detail["desc"],
            "desc": detail["desc"],
            "create_time": detail["create_time"],
            "creator_hash": "aaaaaaaaaaaaaaaa",
            "nickname": detail["author"]["nickname"],
            "liked_count": str(detail["statistics"]["digg_count"]),
            "collected_count": str(detail["statistics"]["collect_count"]),
            "comment_count": str(detail["statistics"]["comment_count"]),
            "share_count": str(detail["statistics"]["share_count"]),
            "last_modify_ts": 1792682059798,
            "aweme_url": f"https://www.douyin.com/video/{detail['aweme_id']}",
            "cover_url": "https://img/cover.jpg",
            "source_keyword": "",
        }
        _write_jsonl(
            online_env / "douyin" / "jsonl" / "detail_contents_2026-10-26.jsonl",
            [record],
        )

    monkeypatch.setattr(content_online, "update_douyin_aweme", fake_update)
    return calls


@pytest.fixture
def install_downloader(monkeypatch):
    """Stand-in for MediaDownloader: records what the service asked to download."""
    created: list["_FakeDownloader"] = []
    errors: list[Exception] = []

    class _FakeDownloader:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.items = []
            created.append(self)

        async def download_all(self, items):
            self.items = list(items)
            if errors:
                raise errors[0]
            return []

    monkeypatch.setattr(content_online, "MediaDownloader", _FakeDownloader)
    return created, errors


def _post(payload: dict):
    return TestClient(app).post("/api/contents/favorites/online", json=payload)


def test_online_collect_persists_and_favorites(online_env, install_client, install_store):
    fake = install_client(_FakeClient())

    response = _post({"platform": "dy", "target": "https://www.douyin.com/video/7111111111111111111"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["note_id"] == DETAIL["aweme_id"]
    assert body["title"] == "在线采集的作品"
    assert body["author"] == "作者"
    assert body["likes"] == 21
    assert body["available"] is True
    assert body["cover"] == "https://img/cover.jpg"
    assert fake.detail_calls == [DETAIL["aweme_id"]]
    assert fake.resolve_calls == []
    assert [item["aweme_id"] for item in install_store] == [DETAIL["aweme_id"]]
    assert content_favorites.load_contents()[0]["note_id"] == DETAIL["aweme_id"]


def test_online_collect_downloads_video_and_cover(
    online_env, install_client, install_store, install_downloader
):
    install_client(_FakeClient(detail=VIDEO_DETAIL))
    created, _errors = install_downloader

    response = _post({"platform": "dy", "target": "https://www.douyin.com/video/7111111111111111111"})

    assert response.status_code == 200, response.text
    assert len(created) == 1
    downloader = created[0]
    assert downloader.kwargs["platform"] == "dy"
    assert downloader.kwargs["base_dir"] == content_online.DATA_DIR
    assert downloader.kwargs["extra_headers"] == {
        "Referer": "https://www.douyin.com/",
        "User-Agent": "UA-test",
    }
    assert {(item.media_type.value, item.stem) for item in downloader.items} == {
        ("image", "cover"),
        ("video", "video"),
    }
    assert [item["aweme_id"] for item in install_store] == [DETAIL["aweme_id"]]


def test_media_failure_keeps_record_and_favorite(
    online_env, install_client, install_store, install_downloader
):
    install_client(_FakeClient(detail=VIDEO_DETAIL))
    _created, errors = install_downloader
    errors.append(RuntimeError("cdn down"))

    response = _post({"platform": "dy", "target": "https://www.douyin.com/video/7111111111111111111"})

    assert response.status_code == 200, response.text
    assert response.json()["note_id"] == DETAIL["aweme_id"]
    assert [item["aweme_id"] for item in install_store] == [DETAIL["aweme_id"]]
    assert content_favorites.load_contents()[0]["note_id"] == DETAIL["aweme_id"]


def test_online_collect_fetches_comments_with_crawl_defaults(
    online_env, install_client, install_store
):
    fake = install_client(_FakeClient())

    response = _post({"platform": "dy", "target": "https://www.douyin.com/video/7111111111111111111"})

    assert response.status_code == 200, response.text
    assert len(fake.comment_calls) == 1
    call = fake.comment_calls[0]
    assert call["aweme_id"] == DETAIL["aweme_id"]
    assert call["max_count"] == config.CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES
    assert call["is_fetch_sub_comments"] is False
    assert call["crawl_interval"] == config.CRAWLER_MAX_SLEEP_SEC
    assert call["callback"] is batch_update_dy_aweme_comments


def test_online_collect_uses_requested_comment_settings(
    online_env, install_client, install_store
):
    fake = install_client(_FakeClient())

    response = _post(
        {
            "platform": "dy",
            "target": "https://www.douyin.com/video/7111111111111111111",
            "enable_comments": True,
            "enable_sub_comments": True,
            "max_comments": 3,
        }
    )

    assert response.status_code == 200, response.text
    call = fake.comment_calls[0]
    assert call["max_count"] == 3
    assert call["is_fetch_sub_comments"] is True


def test_online_collect_skips_comments_when_disabled(
    online_env, install_client, install_store
):
    fake = install_client(_FakeClient())

    response = _post(
        {
            "platform": "dy",
            "target": "https://www.douyin.com/video/7111111111111111111",
            "enable_comments": False,
        }
    )

    assert response.status_code == 200, response.text
    assert fake.comment_calls == []


def test_comment_failure_keeps_record_and_favorite(
    online_env, install_client, install_store
):
    install_client(_FakeClient(comment_error=RuntimeError("risk control")))

    response = _post({"platform": "dy", "target": "https://www.douyin.com/video/7111111111111111111"})

    assert response.status_code == 200, response.text
    assert [item["aweme_id"] for item in install_store] == [DETAIL["aweme_id"]]
    assert content_favorites.load_contents()[0]["note_id"] == DETAIL["aweme_id"]


def test_share_note_link_is_collected(online_env, install_client, install_store):
    fake = install_client(_FakeClient(detail={**DETAIL, "aweme_id": "7222222222222222222"}))

    response = _post(
        {
            "platform": "dy",
            "target": "https://www.iesdouyin.com/share/note/7222222222222222222/",
        }
    )

    assert response.status_code == 200, response.text
    assert fake.detail_calls == ["7222222222222222222"]


def test_short_link_is_resolved_before_detail(online_env, install_client, install_store):
    fake = install_client(
        _FakeClient(
            detail={**DETAIL, "aweme_id": "7333333333333333333"},
            resolved="https://www.iesdouyin.com/share/note/7333333333333333333/",
        )
    )

    response = _post({"platform": "dy", "target": "https://v.douyin.com/abc123/"})

    assert response.status_code == 200, response.text
    assert fake.resolve_calls == ["https://v.douyin.com/abc123/"]
    assert fake.detail_calls == ["7333333333333333333"]


def test_unresolved_short_link_reports_error(online_env, install_client, install_store):
    fake = install_client(_FakeClient(resolved=""))

    response = _post({"platform": "dy", "target": "https://v.douyin.com/abc123/"})

    assert response.status_code == 502
    assert "短链接解析失败" in response.json()["detail"]
    assert fake.detail_calls == []
    assert install_store == []
    assert content_favorites.load_contents() == []


def test_unavailable_post_reports_platform_message(online_env, install_client, install_store):
    message = "因作品权限或已被删除，无法观看，去看看其他作品吧"
    install_client(_FakeClient(error=DouYinAwemeUnavailable("1", message, "status_self_see")))

    response = _post({"platform": "dy", "target": "https://www.douyin.com/video/7444444444444444444"})

    assert response.status_code == 422
    assert response.json()["detail"] == message
    assert install_store == []
    assert content_favorites.load_contents() == []


def test_unsupported_platform_is_rejected(online_env, install_client, install_store):
    fake = install_client(_FakeClient())

    response = _post({"platform": "xhs", "target": "https://www.xiaohongshu.com/explore/abc"})

    assert response.status_code == 400
    assert "仅支持抖音" in response.json()["detail"]
    assert fake.detail_calls == []


def test_running_crawl_blocks_online_collect(
    online_env, install_client, install_store, monkeypatch
):
    fake = install_client(_FakeClient())
    monkeypatch.setattr(crawler_manager, "process", _RunningProcess())

    response = _post({"platform": "dy", "target": "https://www.douyin.com/video/7555555555555555555"})

    assert response.status_code == 409
    # 文案在 fe63941「整理文案全局统一」里从「采集正在运行」改成「抖音整理正在运行」，
    # 断言只钉住稳定的语义（说明谁在跑 + 要先停），别钉整句。
    detail = response.json()["detail"]
    assert "整理正在运行" in detail
    assert "停止" in detail
    assert fake.detail_calls == []
    assert install_store == []


def test_invalid_target_is_rejected(online_env, install_client, install_store):
    fake = install_client(_FakeClient())

    response = _post({"platform": "dy", "target": "这不是作品链接"})

    assert response.status_code == 400
    assert "无法识别作品链接" in response.json()["detail"]
    assert fake.detail_calls == []
