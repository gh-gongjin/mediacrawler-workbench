# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Content favorites storage, endpoints and delete cascade."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import content_favorites as contents_router
from api.routers import data as data_router
from api.services import auto_tracking, content_favorites, creator_favorites

CREATOR_HASH = "d501bd13e40326a1"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _note(note_id: str, platform: str = "dy", title: str = "标题") -> dict:
    return {
        "id": note_id,
        "platform": platform,
        "title": title,
        "desc": "描述",
        "author": "作者",
        "likes": 12,
        "collected": 3,
        "comments": 4,
        "shares": 5,
        "keyword": "关键词",
        "url": f"https://example.com/{note_id}",
        "published_at": 1730000000000,
        "media": ["https://img/cover.jpg"],
        "tags": ["tag"],
        "source_file": "dy/search_2026-10-25.jsonl",
    }


@pytest.fixture
def favorites_path(tmp_path, monkeypatch):
    path = tmp_path / "content_favorites.json"
    # 真实读写走 _contents_path()（跟随 paths.RUNTIME_DIR），必须补丁它，
    # 否则测试会把假数据写进用户真实的 .runtime/content_favorites.json。
    monkeypatch.setattr(content_favorites, "_contents_path", lambda: path)
    return path


@pytest.fixture
def local_notes(monkeypatch):
    notes = {f"dy:{note_id}": _note(note_id) for note_id in ("n1", "n2")}
    monkeypatch.setattr(contents_router, "_collect_records", lambda: {"note": notes})
    monkeypatch.setattr(contents_router, "_local_media_index", lambda: {})
    return notes


@pytest.fixture
def creator_favorites_path(tmp_path, monkeypatch):
    path = tmp_path / "creator_favorites.json"
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", path)
    monkeypatch.setattr(contents_router.crawler_manager, "process", None)
    # Merging a row can move a tracked creator, so keep that state local too.
    monkeypatch.setattr(auto_tracking, "STATE_PATH", tmp_path / "auto_tracking.json")
    return path


def _client() -> TestClient:
    return TestClient(app)


def test_save_and_list_newest_first(favorites_path):
    content_favorites.save_content("dy", "n1", {"title": "A"})
    content_favorites.save_content("dy", "n2", {"title": "B"})

    favorites = content_favorites.load_contents("dy")

    assert [item["note_id"] for item in favorites] == ["n2", "n1"]
    assert favorites[1]["title"] == "A"


def test_saving_same_note_refreshes_snapshot(favorites_path):
    content_favorites.save_content("dy", "n1", {"title": "Old", "likes": 1})
    created_at = content_favorites.load_contents()[0]["created_at"]
    content_favorites.save_content("dy", "n1", {"title": "New"})

    favorites = content_favorites.load_contents()

    assert len(favorites) == 1
    assert favorites[0]["title"] == "New"
    assert "likes" not in favorites[0]
    assert favorites[0]["created_at"] == created_at


def test_contents_are_scoped_by_platform(favorites_path):
    content_favorites.save_content("dy", "same", {"title": "Douyin"})
    content_favorites.save_content("xhs", "same", {"title": "Xhs"})

    assert len(content_favorites.load_contents()) == 2
    assert [item["title"] for item in content_favorites.load_contents("xhs")] == ["Xhs"]


def test_delete_removes_only_matching_entry(favorites_path):
    content_favorites.save_content("dy", "n1", {"title": "A"})
    content_favorites.save_content("dy", "n2", {"title": "B"})

    assert content_favorites.delete_content("dy", "n1") is True
    assert content_favorites.delete_content("dy", "n1") is False
    assert [item["note_id"] for item in content_favorites.load_contents()] == ["n2"]


def test_remove_contents_drops_only_given_platform_and_ids(favorites_path):
    content_favorites.save_content("dy", "n1", {"title": "A"})
    content_favorites.save_content("dy", "n2", {"title": "B"})
    content_favorites.save_content("xhs", "n1", {"title": "C"})

    removed = content_favorites.remove_contents("dy", {"n1", "missing"})

    assert removed == 1
    assert {item["title"] for item in content_favorites.load_contents()} == {"B", "C"}


def test_corrupt_file_is_treated_as_empty(favorites_path):
    favorites_path.write_text("{not json", encoding="utf-8")

    assert content_favorites.load_contents() == []


def test_saved_file_is_utf8_json(favorites_path):
    content_favorites.save_content("dy", "n1", {"title": "中文标题"})

    data = json.loads(favorites_path.read_text(encoding="utf-8"))

    assert data[0]["title"] == "中文标题"


def test_favorites_endpoints_round_trip(favorites_path, local_notes):
    client = _client()

    saved = client.post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})
    assert saved.status_code == 200
    body = saved.json()
    assert body["title"] == "标题"
    assert body["available"] is True
    assert body["cover"].startswith("/api/data/cover-cache/dy/n1?u=")
    assert "https%3A%2F%2Fimg%2Fcover.jpg" in body["cover"]

    listed = client.get("/api/contents/favorites")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    deleted = client.delete("/api/contents/favorites", params={"platform": "dy", "note_id": "n1"})
    assert deleted.status_code == 200
    assert client.get("/api/contents/favorites").json()["favorites"] == []

    missing = client.delete(
        "/api/contents/favorites", params={"platform": "dy", "note_id": "n1"}
    )
    assert missing.status_code == 404


def test_local_cover_url_carries_file_version(favorites_path, local_notes, monkeypatch):
    """重采封面会原地覆盖同名文件，列表 URL 必须带版本号才会换掉浏览器缓存。"""
    monkeypatch.setattr(
        contents_router,
        "_local_media_index",
        lambda: {
            ("dy", "n1"): {
                "cover": {
                    "path": "dy/media/n1/cover.jpg",
                    "url": "/api/data/media/dy/media/n1/cover.jpg",
                    "version": 1730000000000000000,
                }
            }
        },
    )
    client = _client()
    client.post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})

    body = client.get("/api/contents/favorites?platform=dy").json()

    item = next(row for row in body["favorites"] if row["note_id"] == "n1")
    assert item["cover"] == (
        "/api/data/media/dy/media/n1/cover.jpg?v=1730000000000000000"
    )


def test_favoriting_missing_note_returns_404(favorites_path, local_notes):
    response = _client().post("/api/contents/favorites", json={"platform": "dy", "note_id": "gone"})

    assert response.status_code == 404
    assert content_favorites.load_contents() == []


class _FakeDownloadJob:
    def __init__(self, **kwargs) -> None:
        self.id = kwargs.get("id", "dl_abc123")
        self.title = kwargs.get("title", "成品标题")
        self.filename = kwargs.get("filename", "成品.mp4")
        self.path = kwargs.get("path", "data/downloads/成品.mp4")
        self.quality = kwargs.get("quality", "1080P")
        self.source = kwargs.get("source", "douyin")
        self.entry = kwargs.get("entry", "web")
        self.status = kwargs.get("status", "completed")
        self.url = kwargs.get("url", "https://v.douyin.com/XYZ123/")
        self.thumbnail = kwargs.get("thumbnail", "")
        self.finished_at = kwargs.get("finished_at", "2026-11-15T19:01:35")
        self.created_at = kwargs.get("created_at", "2026-11-15T19:01:31")


class _FakeDownloadManager:
    def __init__(self, jobs: list[_FakeDownloadJob]) -> None:
        self._jobs = jobs

    def list_jobs(self):
        class _Response:
            def __init__(self, jobs: list[_FakeDownloadJob]) -> None:
                self.jobs = jobs

        return _Response(self._jobs)


@pytest.fixture
def download_job(monkeypatch):
    """素材库里的成品是下载记录；收藏必须能按 job id 找到它。"""
    job = _FakeDownloadJob()
    monkeypatch.setattr(
        contents_router, "link_download_manager", _FakeDownloadManager([job])
    )
    return job


def test_favorite_download_material_by_prefixed_job_id(
    favorites_path, local_notes, download_job
):
    response = _client().post(
        "/api/contents/favorites", json={"platform": "dy", "note_id": "dl_abc123"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["note_id"] == "dl_abc123"
    assert body["title"] == "成品标题"
    assert body["available"] is True
    assert body["local_media"]["video"]["url"] == "/api/download/media/dl_abc123"


def test_legacy_stripped_download_favorite_still_links_job(
    favorites_path, local_notes, download_job
):
    # 旧版本把 dl_ 前缀裁掉后才落库，列表要继续能回链到成品
    content_favorites.save_content("dy", "abc123", {"title": "旧记录"})

    listed = _client().get("/api/contents/favorites").json()["favorites"]

    assert len(listed) == 1
    assert listed[0]["available"] is True
    assert listed[0]["local_media"]["video"]["url"] == "/api/download/media/dl_abc123"


def test_delete_download_favorite_also_matches_legacy_id(
    favorites_path, local_notes, download_job
):
    content_favorites.save_content("dy", "abc123", {"title": "旧记录"})

    response = _client().delete(
        "/api/contents/favorites", params={"platform": "dy", "note_id": "dl_abc123"}
    )

    assert response.status_code == 200
    assert content_favorites.load_contents() == []


def test_unavailable_favorite_keeps_snapshot(favorites_path, local_notes):
    client = _client()
    client.post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})
    local_notes.pop("dy:n1")

    listed = client.get("/api/contents/favorites").json()["favorites"]

    assert listed[0]["available"] is False
    assert listed[0]["title"] == "标题"


def test_saved_note_keeps_creator_hash_and_follows_creator_favorites(
    favorites_path, creator_favorites_path, local_notes
):
    local_notes["dy:n1"]["raw"] = {"creator_hash": CREATOR_HASH}
    client = _client()

    saved = client.post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})
    assert saved.status_code == 200
    assert saved.json()["creator_hash"] == CREATOR_HASH
    assert saved.json()["creator_favorited"] is False

    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A", "creator_hash": CREATOR_HASH}
    )

    listed = client.get("/api/contents/favorites").json()["favorites"]
    assert listed[0]["creator_favorited"] is True


def test_resolve_creator_uses_saved_hash_without_reading_online(
    favorites_path, creator_favorites_path, local_notes, monkeypatch
):
    local_notes["dy:n1"]["raw"] = {"creator_hash": CREATOR_HASH}
    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "sec_a",
            "nickname": "A",
            "unique_id": "uid_a",
            "creator_hash": CREATOR_HASH,
        }
    )
    _client().post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})

    async def _unexpected(_note_id):
        raise AssertionError("本地已有哈希时不应打开浏览器")

    monkeypatch.setattr(contents_router.douyin_resolver, "resolve_douyin_creator_from_note", _unexpected)

    response = _client().get(
        "/api/contents/favorites/creator", params={"platform": "dy", "note_id": "n1"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["creator_id"] == "sec_a"
    assert body["nickname"] == "A"
    assert body["creator_hash"] == CREATOR_HASH
    assert body["favorited"] is True


def test_resolve_creator_reads_note_detail_when_hash_is_unknown(
    favorites_path, creator_favorites_path, local_notes, monkeypatch
):
    _client().post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})
    seen = []

    async def _resolve(note_id):
        seen.append(note_id)
        return {
            "platform": "dy",
            "creator_id": "sec_new",
            "nickname": "新作者",
            "unique_id": "new_id",
            "short_id": "",
            "avatar": "https://img/avatar.jpg",
            "follower_count": 88,
            "creator_hash": "a" * 16,
            "source": "https://www.douyin.com/user/sec_new",
        }

    monkeypatch.setattr(contents_router.douyin_resolver, "resolve_douyin_creator_from_note", _resolve)

    response = _client().get(
        "/api/contents/favorites/creator", params={"platform": "dy", "note_id": "n1"}
    )

    assert seen == ["n1"]
    assert response.status_code == 200
    body = response.json()
    assert body["creator_id"] == "sec_new"
    assert body["nickname"] == "新作者"
    assert body["follower_count"] == 88
    assert body["favorited"] is False


def test_resolve_creator_marks_known_creator_as_favorited(
    favorites_path, creator_favorites_path, local_notes, monkeypatch
):
    _client().post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_new", "nickname": "新作者"}
    )

    async def _resolve(_note_id):
        return {
            "platform": "dy",
            "creator_id": "sec_new",
            "nickname": "新作者",
            "unique_id": "",
            "short_id": "",
            "avatar": "",
            "follower_count": 0,
            "creator_hash": "a" * 16,
            "source": "",
        }

    monkeypatch.setattr(contents_router.douyin_resolver, "resolve_douyin_creator_from_note", _resolve)

    body = _client().get(
        "/api/contents/favorites/creator", params={"platform": "dy", "note_id": "n1"}
    ).json()

    assert body["favorited"] is True


def test_resolve_creator_rejects_unsupported_platform_and_unknown_favorite(
    favorites_path, creator_favorites_path, local_notes
):
    client = _client()

    unsupported = client.get(
        "/api/contents/favorites/creator", params={"platform": "xhs", "note_id": "n1"}
    )
    assert unsupported.status_code == 400

    missing = client.get(
        "/api/contents/favorites/creator", params={"platform": "dy", "note_id": "n2"}
    )
    assert missing.status_code == 404


def test_resolve_creator_surfaces_resolution_failure(
    favorites_path, creator_favorites_path, local_notes, monkeypatch
):
    _client().post("/api/contents/favorites", json={"platform": "dy", "note_id": "n1"})

    async def _fail(_note_id):
        raise contents_router.douyin_resolver.CreatorResolveError("作品已删除或无权限观看", 422)

    monkeypatch.setattr(contents_router.douyin_resolver, "resolve_douyin_creator_from_note", _fail)

    response = _client().get(
        "/api/contents/favorites/creator", params={"platform": "dy", "note_id": "n1"}
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "作品已删除或无权限观看"


def test_deleting_a_note_removes_its_favorite(favorites_path, tmp_path, monkeypatch):
    _write_jsonl(
        tmp_path / "youtube" / "jsonl" / "detail_videos_2026-10-25.jsonl",
        [{"video_id": "target-vid", "title": "target note", "last_modify_ts": 1792682059798}],
    )
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    monkeypatch.setattr(data_router, "_RECORD_CACHE", {})
    monkeypatch.setattr(contents_router, "_collect_records", data_router._collect_records)
    monkeypatch.setattr(contents_router, "_local_media_index", data_router._local_media_index)

    client = _client()
    saved = client.post("/api/contents/favorites", json={"platform": "yt", "note_id": "target-vid"})
    assert saved.status_code == 200, saved.text

    deleted = client.post("/api/data/records/delete", json={"platform": "yt", "id": "target-vid"})
    assert deleted.status_code == 200, deleted.text

    assert content_favorites.load_contents() == []
