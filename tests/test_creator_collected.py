# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Collected works of one creator, matched by platform + anonymous hash."""

from fastapi.testclient import TestClient

from api.main import app
from api.routers import creators as creators_router

HASH = "d501bd13e40326a1"


def _note(
    note_id: str,
    creator_hash: str = HASH,
    platform: str = "dy",
    published_at: int = 1_700_000_000_000,
    title: str = "",
    url: str = "",
    media: list[str] | None = None,
) -> dict:
    return {
        "id": note_id,
        "platform": platform,
        "title": title or f"作品 {note_id}",
        "desc": "",
        "author": "",
        "likes": 5,
        "collected": 0,
        "comments": 2,
        "shares": 0,
        "keyword": "",
        "url": url,
        "published_at": published_at,
        "media": media or [],
        "tags": [],
        "source_file": "douyin/jsonl/creator_contents_2026-10-24.jsonl",
        "raw": {"creator_hash": creator_hash},
    }


class _FakeDownloadManager:
    def __init__(self, jobs: list[dict] | None = None) -> None:
        self._jobs = jobs or []

    def raw_jobs(self) -> list[dict]:
        return self._jobs


def _patch(
    monkeypatch,
    notes: dict[str, dict],
    media_index: dict | None = None,
    jobs: list[dict] | None = None,
):
    monkeypatch.setattr(
        creators_router,
        "_collect_records",
        lambda: {"note": notes, "comment": {}},
    )
    monkeypatch.setattr(
        creators_router,
        "_local_media_index",
        lambda: media_index or {},
    )
    monkeypatch.setattr(
        creators_router,
        "link_download_manager",
        _FakeDownloadManager(jobs),
    )


def _get(platform: str, creator_hash: str):
    return TestClient(app).get(
        "/api/creators/collected",
        params={"platform": platform, "creator_hash": creator_hash},
    )


def _get_by_id(platform: str, creator_id: str):
    return TestClient(app).get(
        "/api/creators/collected",
        params={"platform": platform, "creator_id": creator_id},
    )


def test_collected_paginates_without_losing_ids_or_boundaries(monkeypatch):
    notes = {
        f"dy:{index}": _note(
            str(index),
            published_at=1_700_000_000_000 + index * 1_000,
        )
        for index in range(1, 26)
    }
    _patch(monkeypatch, notes)

    response = TestClient(app).get(
        "/api/creators/collected",
        params={
            "platform": "dy",
            "creator_hash": HASH,
            "page": 2,
            "page_size": 9,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 25
    assert len(body["ids"]) == 25
    assert [item["id"] for item in body["items"]] == [
        str(index) for index in range(16, 7, -1)
    ]
    # 当前页只有 9 条，但「采集更早 / 更新」需要全量边界，不能拿本页首尾冒充。
    assert body["newest_published_at"] == 1_700_000_025
    assert body["oldest_published_at"] == 1_700_000_001
    assert body["newest_published_id"] == "25"
    assert body["oldest_published_id"] == "1"


def test_collected_filters_by_hash_and_platform(monkeypatch):
    notes = {
        "dy:1": _note("1", published_at=1_700_000_000_000),
        "dy:2": _note("2", published_at=1_700_000_100_000),
        "dy:3": _note("3", creator_hash="ffffffffffffffff"),
        "xhs:4": _note("4", platform="xhs"),
    }
    media_index = {
        ("dy", "2"): {
            "cover": {"url": "/api/data/media/dy/media/2/cover.jpeg"},
            "video": {
                "url": "/api/data/media/dy/media/2/video.mp4",
                "download_url": "/api/data/media/dy/media/2/video.mp4?download=1",
                "size": 1234,
            },
        }
    }
    _patch(monkeypatch, notes, media_index)

    response = _get("dy", HASH)

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [item["id"] for item in body["items"]] == ["2", "1"]

    newest, oldest = body["items"]
    assert newest["cover"] == "/api/data/media/dy/media/2/cover.jpeg"
    assert newest["local_video"] == "/api/data/media/dy/media/2/video.mp4"
    assert newest["local_download"].endswith("download=1")
    assert newest["video_bytes"] == 1234
    assert newest["published_at"] == 1_700_000_100
    assert newest["url"] == "https://www.douyin.com/video/2"

    assert oldest["cover"] == ""
    assert oldest["local_video"] == ""
    assert oldest["video_bytes"] == 0


def test_collected_wraps_remote_cover_through_cache_endpoint(monkeypatch):
    _patch(
        monkeypatch,
        {"dy:9": _note("9", media=["https://img/9.jpg"], url="https://www.douyin.com/video/9")},
    )

    body = _get("dy", HASH).json()

    cover = body["items"][0]["cover"]
    assert cover.startswith("/api/data/cover-cache/dy/9?u=")
    assert "https%3A%2F%2Fimg%2F9.jpg" in cover
    assert body["items"][0]["url"] == "https://www.douyin.com/video/9"


def test_collected_returns_empty_for_unknown_hash(monkeypatch):
    _patch(monkeypatch, {"dy:1": _note("1")})

    response = _get("dy", "0" * 16)

    assert response.status_code == 200
    body = response.json()
    assert body["creator_hash"] == "0" * 16
    assert body["total"] == 0
    assert body["items"] == []
    assert body["ids"] == []
    assert body["newest_published_at"] == 0
    assert body["oldest_published_at"] == 0


def test_collected_treats_invalid_hash_as_absent(monkeypatch):
    """不合规的 hash 不再 400，按「没有这个过滤条件」处理（web 线 24e89cb 放宽了契约）。

    关键是别退化成「什么都匹配」：给一条真实记录，断言它一条都不返回。
    """
    _patch(monkeypatch, {"dy:1": _note("1")})

    response = _get("dy", "zzzzzzzzzzzzzzzz")

    assert response.status_code == 200
    assert response.json()["total"] == 0


def test_collected_resolves_stored_hash_from_favorite(monkeypatch):
    _patch(monkeypatch, {"dy:1": _note("1")})
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: HASH if creator_id == "sec_a" else "",
    )

    response = _get_by_id("dy", "sec_a")

    assert response.status_code == 200
    body = response.json()
    assert body["creator_hash"] == HASH
    assert [item["id"] for item in body["items"]] == ["1"]


def test_collected_returns_empty_for_unseen_favorite(monkeypatch):
    """收藏了但还没映射 hash 时返回空列表，不再 409（同 24e89cb：整页报错改成空态）。"""
    _patch(monkeypatch, {})
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: "",
    )

    response = _get_by_id("dy", "sec_new")

    assert response.status_code == 200
    assert response.json()["items"] == []


def test_collected_matches_by_author_nickname_without_hash(monkeypatch):
    """没 hash 也能按收藏夹里的昵称认人 —— 这是 web 线 24e89cb 给「未映射收藏」加的能力。"""
    note = _note("1", creator_hash="")
    note["author"] = "熊sir"
    _patch(monkeypatch, {"dy:1": note})
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "load_favorites",
        lambda platform: [{"creator_id": "sec_new", "nickname": "熊sir"}],
    )
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: "",
    )

    body = _get_by_id("dy", "sec_new").json()

    assert [item["id"] for item in body["items"]] == ["1"]


def test_collected_requires_creator_identifier(monkeypatch):
    _patch(monkeypatch, {})

    response = TestClient(app).get(
        "/api/creators/collected", params={"platform": "dy"}
    )

    assert response.status_code == 400


def test_collected_prefers_local_first_image_over_remote_cover(monkeypatch):
    """图集作品本地有首图时不要再用记录里的远端签名地址（过期后就是黑块）。"""
    _patch(
        monkeypatch,
        {"dy:9": _note("9", media=["https://p3-pc-sign.douyinpic.com/expired.jpg"])},
        media_index={
            ("dy", "9"): {
                "images": [
                    {"path": "dy/media/9/001.jpeg", "url": "/api/data/media/dy/media/9/001.jpeg"},
                ]
            }
        },
    )

    body = _get("dy", HASH).json()

    assert body["items"][0]["cover"] == "/api/data/media/dy/media/9/001.jpeg"


def test_collected_uses_video_frame_when_cover_is_blank(monkeypatch):
    """平台下发的封面是纯黑图时，改用本地视频抽帧当封面。"""
    _patch(
        monkeypatch,
        {"dy:8": _note("8")},
        media_index={
            ("dy", "8"): {
                "cover": {"path": "dy/media/8/cover.jpeg", "url": "/api/data/media/dy/media/8/cover.jpeg"},
                "video": {
                    "path": "dy/media/8/video.mp4",
                    "url": "/api/data/media/dy/media/8/video.mp4",
                    "download_url": "/api/data/media/dy/media/8/video.mp4?download=1",
                    "size": 10,
                },
            }
        },
    )
    monkeypatch.setattr(creators_router.video_cover, "is_blank_cover", lambda path: True)

    body = _get("dy", HASH).json()

    assert body["items"][0]["cover"] == "/api/data/video-cover/dy/8"
    assert body["items"][0]["local_video"] == "/api/data/media/dy/media/8/video.mp4"


def test_collected_keeps_blank_local_cover_without_video(monkeypatch):
    """封面是黑图又没有视频可抽帧时，本地这份不会过期，仍优先于远端地址。"""
    _patch(
        monkeypatch,
        {"dy:7": _note("7", media=["https://img/7.jpg"])},
        media_index={
            ("dy", "7"): {
                "cover": {"path": "dy/media/7/cover.jpeg", "url": "/api/data/media/dy/media/7/cover.jpeg"},
            }
        },
    )
    monkeypatch.setattr(creators_router.video_cover, "is_blank_cover", lambda path: True)

    body = _get("dy", HASH).json()

    assert body["items"][0]["cover"] == "/api/data/media/dy/media/7/cover.jpeg"


def _linked_job(
    job_id: str = "dl_1",
    creator_id: str = "sec_a",
    note_id: str = "",
    status: str = "completed",
    url: str = "https://v.douyin.com/abc/",
) -> dict:
    return {
        "id": job_id,
        "title": "下载的作品",
        "url": url,
        "path": "data/downloads/2026-11-15/v.douyin.com/作品-1080p.mp4",
        "status": status,
        "size": 4096,
        "finished_at": "2026-11-15T10:00:00",
        "creator_id": creator_id,
        "creator_hash": "",
        "creator_nickname": "不吃榨菜AIGC",
        "note_id": note_id,
    }


def test_collected_counts_download_linked_to_creator(monkeypatch):
    """下载成品反查出作者后要计入已采集，否则「下载了却显示 0」。"""
    _patch(monkeypatch, {}, jobs=[_linked_job(note_id="770")])
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: "",
    )

    body = _get_by_id("dy", "sec_a").json()

    assert body["total"] == 1
    item = body["items"][0]
    assert item["id"] == "770"
    assert item["source_file"] == "download:dl_1"
    assert item["local_video"] == "/api/download/media/dl_1"
    assert item["local_download"].endswith("download=1")
    assert item["local_path"] == "downloads/2026-11-15/v.douyin.com/作品-1080p.mp4"
    assert item["video_bytes"] == 4096
    assert item["published_at"] is None
    assert item["cover"].startswith("/api/download/cover/dl_1")


def test_collected_ignores_unlinked_download(monkeypatch):
    job = _linked_job()
    job["creator_id"] = ""
    _patch(monkeypatch, {}, jobs=[job])
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: "",
    )

    body = _get_by_id("dy", "sec_a").json()

    assert body["total"] == 0


def test_collected_ignores_unfinished_download(monkeypatch):
    _patch(monkeypatch, {}, jobs=[_linked_job(status="failed")])
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: "",
    )

    body = _get_by_id("dy", "sec_a").json()

    assert body["total"] == 0


def test_collected_matches_download_by_hash(monkeypatch):
    job = _linked_job(creator_id="", url="https://v.douyin.com/hash/")
    job["creator_hash"] = HASH
    _patch(monkeypatch, {}, jobs=[job])

    body = _get("dy", HASH).json()

    assert body["total"] == 1
    assert body["items"][0]["source_file"] == "download:dl_1"


def test_collected_does_not_duplicate_download_for_collected_note(monkeypatch):
    """同一个作品既有整理记录又有下载成品时，只出整理记录那一条。"""
    _patch(
        monkeypatch,
        {"dy:770": _note("770")},
        jobs=[_linked_job(note_id="770")],
    )
    monkeypatch.setattr(
        creators_router.creator_favorites,
        "get_creator_hash",
        lambda platform, creator_id: HASH,
    )

    body = _get_by_id("dy", "sec_a").json()

    assert body["total"] == 1
    assert body["items"][0]["source_file"].startswith("douyin/")


def test_rebind_favorite_preserves_history_merges_collected_and_migrates_tracking(
    tmp_path, monkeypatch
):
    from api.services import creator_favorites

    fav_file = tmp_path / "creator_favorites.json"
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", fav_file)

    migrated_calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        creator_favorites,
        "_migrate_tracking",
        lambda platform, old_id, new_id: migrated_calls.append((platform, old_id, new_id)),
    )

    old_hash = "aaaaaaaaaaaaaaaa"
    new_hash = "bbbbbbbbbbbbbbbb"
    old_id = "MS4wLjABAAAA_OLD_ACCOUNT"
    new_id = "MS4wLjABAAAA_NEW_ACCOUNT"

    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": old_id,
            "nickname": "抑郁鱼",
            "creator_hash": old_hash,
            "tags": ["重点关注"],
        }
    )
    # 模拟新号之前被单独收藏过，换绑后应自动合并去重并保留标签
    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": new_id,
            "nickname": "抑郁鱼小号",
            "creator_hash": new_hash,
            "tags": ["新号"],
        }
    )

    resp = TestClient(app).post(
        "/api/creators/favorites/rebind",
        json={
            "platform": "dy",
            "old_creator_id": old_id,
            "new_creator_id": f"https://www.douyin.com/user/{new_id}",
            "nickname": "抑郁鱼新号",
            "creator_hash": new_hash,
        },
    )
    assert resp.status_code == 200
    rebound = resp.json()
    assert rebound["creator_id"] == new_id
    assert old_id in rebound["legacy_creator_ids"]
    assert old_hash in rebound["legacy_creator_hashes"]
    assert set(rebound["tags"]) == {"重点关注", "新号"}
    assert len(creator_favorites.load_favorites("dy")) == 1
    assert migrated_calls == [("dy", old_id, new_id)]

    # 查新号已采集时，应自动合并旧号 + 新号的作品
    _patch(
        monkeypatch,
        {
            "dy:1": _note("1", creator_hash=old_hash, published_at=1_700_000_000_000),
            "dy:2": _note("2", creator_hash=new_hash, published_at=1_700_000_500_000),
        },
    )
    collected_resp = _get_by_id("dy", new_id)
    assert collected_resp.status_code == 200
    items = collected_resp.json()["items"]
    assert [it["id"] for it in items] == ["2", "1"]
    assert rebound["account_status"] == "active"


def test_set_account_status_persists_and_rebind_resets(tmp_path, monkeypatch):
    from api.services import creator_favorites

    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", tmp_path / "favs.json")
    monkeypatch.setattr(creator_favorites, "_migrate_tracking", lambda *a: None)
    creator_favorites.save_favorite({"platform": "dy", "creator_id": "MS4wLjABAAAA_OLD", "nickname": "抑郁鱼"})
    assert creator_favorites.set_account_status("dy", "MS4wLjABAAAA_OLD", "deactivated") is True
    loaded = creator_favorites.load_favorites("dy")
    assert loaded[0]["account_status"] == "deactivated"

    rebound = creator_favorites.rebind_favorite(
        "dy", "MS4wLjABAAAA_OLD", {"creator_id": "MS4wLjABAAAA_NEW", "nickname": "抑郁鱼新号"}
    )
    assert rebound["account_status"] == "active"
