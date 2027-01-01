# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""采集素材库：类型归一、聚合视图、筛选与本地目录打开。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.routers import data as data_router
from api.routers import library as library_router


class _FakeLinkGroup:
    def __init__(self, group_id: str, name: str) -> None:
        self.id = group_id
        self.name = name


class _FakeLinkJob:
    def __init__(self, **kwargs: Any) -> None:
        self.id = kwargs.get("id", "dl_1")
        self.title = kwargs.get("title", "成品")
        self.filename = kwargs.get("filename", "成品.mp4")
        self.path = kwargs.get("path", "data/downloads/成品.mp4")
        self.quality = kwargs.get("quality", "1080P")
        self.source = kwargs.get("source", "yt-dlp")
        self.entry = kwargs.get("entry", "video")
        self.status = kwargs.get("status", "completed")
        self.size = kwargs.get("size", 1024)
        self.url = kwargs.get("url", "https://www.iqiyi.com/v_x.html")
        self.thumbnail = kwargs.get("thumbnail", "")
        self.group_id = kwargs.get("group_id", "g_1")
        self.created_at = kwargs.get("created_at", "2026-10-30T10:00:00")
        self.finished_at = kwargs.get("finished_at", "2026-10-30T10:05:00")
        self.creator_id = kwargs.get("creator_id", "")
        self.creator_hash = kwargs.get("creator_hash", "")
        self.note_id = kwargs.get("note_id", "")
        self.creator_nickname = kwargs.get("creator_nickname", "")


class _FakeLinkManager:
    def __init__(self, jobs: list[_FakeLinkJob], groups: list[_FakeLinkGroup]) -> None:
        self._jobs = jobs
        self._groups = groups
        self.deleted: list[tuple[str, bool]] = []

    def raw_jobs(self) -> list[dict[str, Any]]:
        return [
            {
                "id": job.id,
                "creator_id": job.creator_id,
                "creator_hash": job.creator_hash,
                "note_id": job.note_id,
                "creator_nickname": job.creator_nickname,
            }
            for job in self._jobs
        ]

    async def delete(self, job_id: str, delete_file: bool = False) -> None:
        self.deleted.append((job_id, delete_file))

    def list_jobs(self, entry: str | None = None) -> Any:
        jobs = self._jobs if entry is None else [job for job in self._jobs if job.entry == entry]

        class _Response:
            def __init__(self, items: list[_FakeLinkJob]) -> None:
                self.jobs = items

        return _Response(jobs)

    def list_groups(self, entry: str | None = None) -> Any:
        class _Response:
            def __init__(self, items: list[_FakeLinkGroup]) -> None:
                self.groups = items

        return _Response(self._groups)

    @staticmethod
    def social_group_map() -> dict[str, str]:
        return {}

    @staticmethod
    def _extract_job_episode_num(job: dict[str, Any]) -> int | None:
        return None


@pytest.fixture
def library_env(tmp_path, monkeypatch):
    """把素材库指向临时数据目录，并挡掉真实下载记录。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(data_router, "DATA_DIR", data_dir)
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", data_dir)
    # 直播录制记录也在运行时目录里，不隔离的话真实录制会漏进临时素材库
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    # 音乐成品也并进素材库，测试期间必须挡住真实下载目录
    monkeypatch.setattr(paths, "DOWNLOADS_DIR", data_dir / "downloads")
    data_router._RECORD_CACHE.clear()
    data_router._invalidate_caches()
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager([], []),
    )
    library_router._MATERIALS_CACHE["key"] = None
    return tmp_path


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------- 类型归一


def test_normalize_type_prefers_explicit_platform_field():
    assert library_router.normalize_material_type({"post_type": "article"}, None, []) == "article"
    assert library_router.normalize_material_type({"post_type": "video"}, None, []) == "video"
    assert library_router.normalize_material_type({"post_type": "image_text"}, None, []) == "gallery"


def test_normalize_type_maps_video_type_without_local_media():
    assert library_router.normalize_material_type({"video_type": "video"}, None, []) == "video"
    assert library_router.normalize_material_type({"video_type": "Video"}, None, []) == "video"


def test_normalize_type_maps_douyin_aweme_type():
    assert library_router.normalize_material_type({"aweme_type": "68"}, None, []) == "gallery"
    assert library_router.normalize_material_type({"aweme_type": "0"}, None, []) == "video"


def test_normalize_type_falls_back_to_local_media():
    assert (
        library_router.normalize_material_type({}, {"video": {"path": "a.mp4"}}, []) == "video"
    )
    assert (
        library_router.normalize_material_type({}, {"images": [{"path": "a.jpg"}]}, []) == "gallery"
    )
    assert library_router.normalize_material_type({}, None, ["a.jpg", "b.jpg"]) == "gallery"
    assert library_router.normalize_material_type({}, None, []) == "article"


# --------------------------------------------------------------------- 聚合视图


def test_library_lists_social_notes_with_type_and_local_state(library_env):
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "111",
                "aweme_type": "68",
                "title": "图文作品",
                "nickname": "作者甲",
                "aweme_url": "https://www.douyin.com/video/111",
                "create_time": 1792760682,
            },
            {
                "aweme_id": "222",
                "aweme_type": "0",
                "title": "视频作品",
                "nickname": "作者乙",
                "aweme_url": "https://www.douyin.com/video/222",
                "create_time": 1792760700,
            },
        ],
    )
    media_dir = data_dir / "dy" / "media" / "222"
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "video.mp4").write_bytes(b"0" * 16)

    client = TestClient(app)
    response = client.get("/api/library/items")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    kinds = {item["title"]: item["type"] for item in payload["items"]}
    assert kinds["图文作品"] == "gallery"
    assert kinds["视频作品"] == "video"
    local = {item["title"]: item for item in payload["items"]}
    assert local["视频作品"]["local"] is True
    assert local["视频作品"]["local_path"] == "data/dy/media/222/video.mp4"
    assert local["图文作品"]["local"] is False
    assert payload["facets"]["sources"]["social"] == 2
    assert payload["facets"]["types"]["video"] == 1


def test_library_lists_bilibili_video_without_local_media(library_env):
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "bilibili" / "jsonl" / "detail_contents_2026-11-28.jsonl",
        [
            {
                "video_id": "117533910827234",
                "video_type": "video",
                "title": "B站视频作品",
                "desc": "视频简介",
                "nickname": "作者甲",
                "video_url": "https://www.bilibili.com/video/av117533910827234",
                "video_cover_url": "https://example.com/cover.jpg",
                "create_time": 1793442600,
            }
        ],
    )

    response = TestClient(app).get("/api/library/items?platform=bili")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["id"] == "social:bili:117533910827234"
    assert item["type"] == "video"
    assert item["local"] is False
    assert item["cover"].startswith("/api/data/cover-cache/bili/117533910827234?u=")
    assert payload["facets"]["types"]["video"] == 1


def test_library_links_bilibili_aid_record_to_bvid_video(library_env):
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "bili" / "jsonl" / "detail_contents_2026-11-28.jsonl",
        [{
            "video_id": "117533910827234",
            "video_type": "video",
            "title": "已下载的B站视频",
            "desc": "视频简介",
            "nickname": "作者甲",
            "video_url": "https://www.bilibili.com/video/av117533910827234",
            "video_cover_url": "https://example.com/cover.jpg",
            "create_time": 1793442600,
        }],
    )
    media_dir = data_dir / "bili" / "media" / "BV1b7xr6AEhR"
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(b"0" * 16)

    response = TestClient(app).get("/api/library/items?platform=bili")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["id"] == "social:bili:117533910827234"
    assert item["type"] == "video"
    assert item["local"] is True
    assert item["local_path"] == "data/bili/media/BV1b7xr6AEhR/video.mp4"


def test_library_filters_by_local_path(library_env):
    """任务页按本地文件找所属素材，比如从摘要任务跳回素材详情。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {"aweme_id": "111", "aweme_type": "0", "title": "作品甲", "create_time": 1792760682},
            {"aweme_id": "222", "aweme_type": "0", "title": "作品乙", "create_time": 1792760700},
        ],
    )
    for note_id in ("111", "222"):
        media_dir = data_dir / "dy" / "media" / note_id
        media_dir.mkdir(parents=True, exist_ok=True)
        (media_dir / "video.mp4").write_bytes(b"0" * 16)

    payload = TestClient(app).get(
        "/api/library/items", params={"path": "data/dy/media/222/video.mp4"}
    ).json()

    assert payload["total"] == 1
    assert payload["items"][0]["title"] == "作品乙"
    # 分面仍按全量统计，不会被 path 收窄成只剩一个选项
    assert payload["facets"]["sources"]["social"] == 2


def test_library_returns_every_local_image_of_a_gallery_note(library_env):
    """图文素材的整组本地图片都要出现在 media_paths 里，详情页才翻得动。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {"aweme_id": "333", "aweme_type": "68", "title": "四图作品", "create_time": 1792760682},
            {"aweme_id": "334", "aweme_type": "68", "title": "实况图文", "create_time": 1792760690},
            {"aweme_id": "444", "aweme_type": "0", "title": "视频作品", "create_time": 1792760700},
        ],
    )
    gallery = data_dir / "dy" / "media" / "333"
    gallery.mkdir(parents=True)
    for name in ("004.jpeg", "001.jpeg", "003.jpeg", "002.jpeg"):
        (gallery / name).write_bytes(b"x" * 8)

    live = data_dir / "dy" / "media" / "334"
    live.mkdir(parents=True)
    for name in ("001.jpeg", "002.jpeg", "003.jpeg"):
        (live / name).write_bytes(b"w" * 8)
    (live / "002-live.mp4").write_bytes(b"v" * 16)

    video_dir = data_dir / "dy" / "media" / "444"
    video_dir.mkdir(parents=True)
    (video_dir / "video.mp4").write_bytes(b"z" * 16)
    (video_dir / "001.jpeg").write_bytes(b"y" * 8)
    (video_dir / "002.jpeg").write_bytes(b"y" * 8)

    items = {
        item["title"]: item
        for item in TestClient(app).get("/api/library/items").json()["items"]
    }
    assert items["四图作品"]["media_paths"] == [
        f"data/dy/media/333/{name}" for name in ("001.jpeg", "002.jpeg", "003.jpeg", "004.jpeg")
    ]
    assert items["四图作品"]["local_path"] == "data/dy/media/333/001.jpeg"
    # 实况图文会被索引挑走一张当封面，但它同样是正文，不能少给
    assert items["实况图文"]["media_paths"] == [
        f"data/dy/media/334/{name}" for name in ("001.jpeg", "002.jpeg", "003.jpeg")
    ]
    # 视频多的那张是海报，不该混进正文图片里
    assert items["视频作品"]["media_paths"] == []


def test_library_skips_generated_cover_in_gallery(library_env):
    """重采生成的 cover.jpg 只是首图的副本，不能混进图文正文多出一张。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [{"aweme_id": "335", "aweme_type": "68", "title": "重采封面图集", "create_time": 1792760700}],
    )
    gallery = data_dir / "dy" / "media" / "335"
    gallery.mkdir(parents=True)
    for name in ("001.jpeg", "002.jpeg"):
        (gallery / name).write_bytes(b"x" * 8)
    (gallery / "cover.jpg").write_bytes(b"c" * 8)

    items = {
        item["title"]: item
        for item in TestClient(app).get("/api/library/items").json()["items"]
    }
    assert items["重采封面图集"]["media_paths"] == [
        "data/dy/media/335/001.jpeg",
        "data/dy/media/335/002.jpeg",
    ]
    assert "cover.jpg" in items["重采封面图集"]["cover"]


def test_library_filters_by_source_and_type(library_env, monkeypatch):
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [{"aweme_id": "111", "aweme_type": "0", "title": "视频作品", "create_time": 1792760682}],
    )
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [_FakeLinkJob(id="dl_1", entry="video", title="优酷第一集")],
            [_FakeLinkGroup("g_1", "优酷")],
        ),
    )

    client = TestClient(app)
    video_only = client.get("/api/library/items", params={"source": "video"}).json()
    assert video_only["total"] == 1
    assert video_only["items"][0]["platform_label"] == "优酷"
    assert video_only["items"][0]["local"] is False

    article_only = client.get("/api/library/items", params={"type": "article"}).json()
    assert article_only["total"] == 0

    searched = client.get("/api/library/items", params={"q": "优酷"}).json()
    assert searched["total"] == 1
    assert searched["items"][0]["title"] == "优酷第一集"


# --------------------------------------------------------------------- 本地目录


def test_library_includes_music_tracks(library_env):
    """音乐采集的成品也要出现在素材库，并按 audio 类型归类。"""
    folder = library_env / "data" / "downloads" / "音乐" / "QQ音乐" / "周杰伦"
    folder.mkdir(parents=True)
    (folder / "七里香.flac").write_bytes(b"0" * 32)
    (folder / "七里香.json").write_text(
        json.dumps(
            {
                "platform": "qq",
                "title": "七里香",
                "artist": "周杰伦",
                "album": "七里香",
                "duration": 299,
                "quality": "flac",
                "source_url": "https://y.qq.com/n/ryqq/songDetail/004Z8Ihr0JIu5s",
                "collected_at": "2026-11-06T12:00:00",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client = TestClient(app)
    payload = client.get("/api/library/items", params={"source": "music"}).json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["type"] == "audio"
    assert item["title"] == "七里香"
    assert item["author"] == "周杰伦"
    assert item["platform"] == "qq"
    assert item["local"] is True
    assert item["local_path"] == "data/downloads/音乐/QQ音乐/周杰伦/七里香.flac"
    assert item["url"] == "https://y.qq.com/n/ryqq/songDetail/004Z8Ihr0JIu5s"


def test_library_facets_keep_other_dimensions_selectable(library_env, monkeypatch):
    """按某一维度筛选后，其余维度的计数要跟着收窄，但不能把别的来源筛没了。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {"aweme_id": "111", "aweme_type": "0", "title": "视频作品", "create_time": 1792760682},
            {"aweme_id": "222", "aweme_type": "68", "title": "图文作品", "create_time": 1792760690},
        ],
    )
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [_FakeLinkJob(id="dl_1", entry="video", title="优酷第一集")],
            [_FakeLinkGroup("g_1", "优酷")],
        ),
    )

    client = TestClient(app)
    payload = client.get("/api/library/items", params={"source": "social"}).json()

    assert payload["total"] == 2
    # 来源分面按全量算，选中社交后仍能看见其他来源的数量
    assert payload["facets"]["sources"] == {
        "social": 2,
        "video": 1,
        "web": 0,
        "music": 0,
        "live": 0,
        "compose": 0,
        "ebooks": 0,
    }
    # 类型分面按其余条件算，社交里只有一条视频
    assert payload["facets"]["types"] == {"video": 1, "gallery": 1, "article": 0, "audio": 0}
    # 平台分面同理，只剩社交的平台
    assert [item["key"] for item in payload["facets"]["platforms"]] == ["dy"]


def test_reveal_rejects_path_outside_data_home(library_env):
    client = TestClient(app)
    response = client.post("/api/library/reveal", json={"path": "../outside.mp4"})
    assert response.status_code == 400


def test_reveal_reports_missing_file(library_env):
    client = TestClient(app)
    response = client.post("/api/library/reveal", json={"path": "data/downloads/不存在.mp4"})
    assert response.status_code == 404


# --------------------------------------------------------------------- 删除


def test_delete_removes_social_record(library_env):
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [{"aweme_id": "111", "aweme_type": "0", "title": "视频作品", "create_time": 1792760682}],
    )
    client = TestClient(app)
    response = client.post("/api/library/delete", json={"ids": ["social:dy:111"]})
    assert response.status_code == 200
    assert response.json()["deleted"] == 1
    assert client.get("/api/library/items").json()["total"] == 0


# --------------------------------------------------------------------- 重拉归并


def _write_download(root: Path, name: str) -> str:
    relative = f"data/downloads/2026-10-30/{name}"
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"0" * 16)
    return relative


def test_library_merges_repull_jobs_into_source_material(library_env, monkeypatch):
    """重新拉取生成的下载记录要并回原素材，不能多出一模一样的重复素材。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "222",
                "aweme_type": "0",
                "title": "视频作品",
                "nickname": "作者乙",
                "aweme_url": "https://www.douyin.com/video/222",
                "create_time": 1792760700,
            }
        ],
    )
    new_path = _write_download(library_env, "b.mp4")
    old_path = _write_download(library_env, "a.mp4")
    # 真实管理器按创建时间倒序返回，新记录在前
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [
                _FakeLinkJob(
                    id="dl_new", entry="web", url="https://www.douyin.com/video/222",
                    path=new_path, created_at="2026-10-30T16:52:00",
                    finished_at="2026-10-30T16:53:00",
                ),
                _FakeLinkJob(
                    id="dl_old", entry="web", url="https://www.douyin.com/video/222",
                    path=old_path, created_at="2026-10-30T16:51:00",
                    finished_at="2026-10-30T16:52:00",
                ),
            ],
            [],
        ),
    )

    client = TestClient(app)
    payload = client.get("/api/library/items").json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["source"] == "social"
    assert item["title"] == "视频作品"
    assert item["local"] is True
    assert item["local_path"] == new_path


def test_library_keeps_single_standalone_material_per_url(library_env, monkeypatch):
    """同一条链接重复重拉且没有原素材时，只保留最新一条成品。

    「独立」指不在任何分组里、也没有集号：这类下载没有别的维度可区分，
    只能按 url 收敛。带分组或集号的（短剧多集、图集多张）不受影响。
    """
    data_dir = library_env / "data"
    new_path = _write_download(library_env, "b.mp4")
    old_path = _write_download(library_env, "a.mp4")
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [
                _FakeLinkJob(
                    id="dl_new", entry="web", group_id="",
                    url="https://www.toutiao.com/video/770",
                    path=new_path, created_at="2026-10-30T16:52:00",
                    finished_at="2026-10-30T16:53:00",
                ),
                _FakeLinkJob(
                    id="dl_old", entry="web", group_id="",
                    url="https://www.toutiao.com/video/770",
                    path=old_path, created_at="2026-10-30T16:51:00",
                    finished_at="2026-10-30T16:52:00",
                ),
            ],
            [],
        ),
    )

    client = TestClient(app)
    payload = client.get("/api/library/items").json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["id"] == "web:dl_new"
    assert item["local_path"] == new_path


def test_library_classifies_shared_social_links_as_social(library_env, monkeypatch):
    """手机分享的作品链接也走 entry="web" 的下载通道，要按域名归回自媒体平台。"""
    share_path = _write_download(library_env, "share.mp4")
    page_path = _write_download(library_env, "page.mp4")
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [
                _FakeLinkJob(
                    id="dl_share", entry="web", group_id="",
                    url="https://v.douyin.com/B_F_NAf2_fk/",
                    title="抖音分享作品", path=share_path,
                ),
                _FakeLinkJob(
                    id="dl_page", entry="web", group_id="",
                    url="https://example.com/article/1",
                    title="普通网页视频", path=page_path,
                ),
            ],
            [],
        ),
    )

    payload = TestClient(app).get("/api/library/items").json()
    by_id = {item["id"]: item for item in payload["items"]}
    assert by_id["social:dl_share"]["source"] == "social"
    assert by_id["social:dl_share"]["platform"] == "dy"
    assert by_id["social:dl_share"]["platform_label"] == "抖音"
    assert by_id["social:dl_share"]["batch_label"] == "抖音"
    assert by_id["web:dl_page"]["source"] == "web"
    assert by_id["web:dl_page"]["platform_label"] == "example.com"
    assert payload["facets"]["sources"]["social"] == 1
    assert payload["facets"]["sources"]["web"] == 1


def test_library_delete_routes_social_downloads_to_download_manager(library_env, monkeypatch):
    """归到自媒体来源的分享下载，删除要删下载任务与文件，不能当成作品记录。"""
    manager = _FakeLinkManager(
        [
            _FakeLinkJob(
                id="dl_share", entry="web", group_id="",
                url="https://v.douyin.com/B_F_NAf2_fk/",
                title="抖音分享作品", path=_write_download(library_env, "share.mp4"),
            )
        ],
        [],
    )
    monkeypatch.setattr(library_router, "link_download_manager", manager)

    response = TestClient(app).post(
        "/api/library/delete", json={"ids": ["social:dl_share"]}
    )
    assert response.status_code == 200
    assert response.json()["deleted"] == 1
    assert manager.deleted == [("dl_share", True)]


def test_library_keeps_grouped_episodes_sharing_one_url(library_env, monkeypatch):
    """短剧多集共享同一个页面 url，靠集号区分——不能被「同 url 收敛」合掉。"""
    ep1_path = _write_download(library_env, "ep1.mp4")
    ep2_path = _write_download(library_env, "ep2.mp4")
    manager = _FakeLinkManager(
        [
            _FakeLinkJob(
                id="dl_ep2", entry="web", group_id="g_9", title="某剧-第2集",
                url="https://www.iqiyi.com/v_series.html",
                path=ep2_path, created_at="2026-10-30T16:52:00",
                finished_at="2026-10-30T16:53:00",
            ),
            _FakeLinkJob(
                id="dl_ep1", entry="web", group_id="g_9", title="某剧-第1集",
                url="https://www.iqiyi.com/v_series.html",
                path=ep1_path, created_at="2026-10-30T16:51:00",
                finished_at="2026-10-30T16:52:00",
            ),
        ],
        [_FakeLinkGroup("g_9", "某剧")],
    )
    episodes = {"某剧-第1集": 1, "某剧-第2集": 2}
    manager._extract_job_episode_num = lambda job: episodes.get(str(job.get("title") or ""))
    monkeypatch.setattr(library_router, "link_download_manager", manager)

    client = TestClient(app)
    payload = client.get("/api/library/items").json()
    assert payload["total"] == 2
    assert {item["id"] for item in payload["items"]} == {"web:dl_ep1", "web:dl_ep2"}


def test_library_does_not_list_music_downloads_as_web(library_env, monkeypatch):
    """音乐成品由音乐来源单独收录，遗留的本地下载记录不能再出现在网页页签。"""
    music_path = "data/downloads/音乐/QQ音乐/张雨晴/十年 (温柔女版).mp3"
    target = library_env / music_path
    target.parent.mkdir(parents=True)
    target.write_bytes(b"0" * 16)
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [
                _FakeLinkJob(
                    id="dl_music",
                    source="local",
                    entry="video",
                    group_id="",
                    url="",
                    title="十年 (温柔女版)",
                    filename="十年 (温柔女版).mp3",
                    path=music_path,
                )
            ],
            [],
        ),
    )

    client = TestClient(app)
    payload = client.get("/api/library/items").json()

    assert payload["total"] == 0
    assert payload["facets"]["sources"]["web"] == 0
    assert payload["facets"]["sources"]["video"] == 0


def test_library_repull_replaces_local_video_file(library_env, monkeypatch):
    """已落盘的视频素材重拉后，本地文件要换成重拉的高清成品。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "222",
                "aweme_type": "0",
                "title": "视频作品",
                "aweme_url": "https://www.douyin.com/video/222",
                "create_time": 1792760700,
            }
        ],
    )
    media_dir = data_dir / "dy" / "media" / "222"
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "video.mp4").write_bytes(b"0" * 16)
    hd_path = _write_download(library_env, "hd.mp4")
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [
                _FakeLinkJob(
                    id="dl_hd", entry="web", url="https://www.douyin.com/video/222",
                    path=hd_path, quality="1080P",
                    created_at="2026-10-30T17:00:00", finished_at="2026-10-30T17:01:00",
                )
            ],
            [],
        ),
    )

    client = TestClient(app)
    payload = client.get("/api/library/items").json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["local"] is True
    assert item["local_path"] == hd_path


# --------------------------------------------------------------------- 创作者全名


def test_library_recovers_full_names_from_creator_favorites(library_env, monkeypatch):
    """收藏创作者的原始昵称按 creator_hash 映射回素材库，历史脱敏名恢复全名。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "111",
                "aweme_type": "0",
                "title": "视频作品",
                "create_time": 1792760682,
                "creator_hash": "a1b2c3d4e5f60718",
                "nickname": "美***呀",
            },
            {
                "aweme_id": "222",
                "aweme_type": "68",
                "title": "图文作品",
                "create_time": 1792760690,
                "creator_hash": "ffffffffffffffff",
                "nickname": "懵***干",
            },
        ],
    )
    monkeypatch.setattr(
        library_router.creator_favorites,
        "load_favorites",
        lambda: [
            {
                "platform": "dy",
                "creator_id": "MS4wLjABAAAA",
                "creator_hash": "a1b2c3d4e5f60718",
                "nickname": "美艳子呀",
            }
        ],
    )

    client = TestClient(app)
    payload = client.get("/api/library/items").json()

    by_id = {item["id"].rsplit(":", 1)[-1]: item for item in payload["items"]}
    # 哈希对上：脱敏名恢复成收藏里的全名
    assert by_id["111"]["author"] == "美艳子呀"
    # 哈希对不上：维持提取层原样
    assert by_id["222"]["author"] == "懵***干"
    # 创作者分面跟着用全名
    creators = {item["name"]: item["count"] for item in payload["facets"]["creators"]}
    assert creators == {"美艳子呀": 1, "懵***干": 1}


# --------------------------------------------------------------------- 媒体流式响应


def test_media_endpoint_handles_unicode_filename(library_env):
    """中文/emoji 文件名走 RFC 5987 Content-Disposition，不再 Latin-1 编码炸 500。"""
    video = (
        library_env
        / "data"
        / "downloads"
        / "2026-11-01"
        / "www.bilibili.com"
        / "✨剧名❗《残灯》p02 越狱风云-1080p.mp4"
    )
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00\x00\x00 ftypisom" + b"\x00" * 64)

    client = TestClient(app)
    response = client.get(
        "/api/data/media/downloads/2026-11-01/www.bilibili.com/"
        "%E2%9C%A8%E5%89%A7%E5%90%8D%E2%9D%97%E3%80%8A%E6%AE%8B%E7%81%AF%E3%80%8B"
        "p02%20%E8%B6%8A%E7%8B%B1%E9%A3%8E%E4%BA%91-1080p.mp4",
        headers={"Range": "bytes=0-15"},
    )
    assert response.status_code == 206
    assert response.content[:4] == b"\x00\x00\x00 "
    disposition = response.headers["Content-Disposition"]
    disposition.encode("latin-1")  # 头必须能 latin-1 编码，否则 Starlette 直接 500
    assert "filename*=UTF-8''" in disposition


def test_note_detail_builds_markdown_for_toutiao_article_and_local_images(library_env):
    """头条等非网页平台的文章素材应从 body_text/desc 与本地配图构建正文 Markdown。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "toutiao" / "jsonl" / "search_posts_2026-11-02.jsonl",
        [
            {
                "post_id": "7700112233",
                "post_type": "article",
                "title": "头条图文文章标题",
                "desc": "头条文章摘要",
                "body_text": "第一段正文内容\n第二段正文内容",
                "nickname": "头条作者",
                "post_url": "https://www.toutiao.com/article/7700112233/",
                "create_time": 1793600000,
            }
        ],
    )
    media_dir = data_dir / "tt" / "media" / "7700112233"
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "001.jpg").write_bytes(b"img1")
    (media_dir / "002.jpg").write_bytes(b"img2")

    client = TestClient(app)
    resp = client.get("/api/library/note-detail", params={"platform": "tt", "note_id": "7700112233"})
    assert resp.status_code == 200
    detail = resp.json()
    assert "第一段正文内容\n\n第二段正文内容" in detail["content_markdown"]
    assert "![](/api/data/media/tt/media/7700112233/001.jpg)" in detail["content_markdown"]
    assert "![](/api/data/media/tt/media/7700112233/002.jpg)" in detail["content_markdown"]
    assert detail["images"] == [
        "/api/data/media/tt/media/7700112233/001.jpg",
        "/api/data/media/tt/media/7700112233/002.jpg",
    ]

def test_note_detail_keeps_article_image_between_paragraphs(library_env):
    """有 body_blocks 时按采集顺序还原图文，不能把配图全堆到正文末尾。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "toutiao" / "jsonl" / "detail_posts_2026-11-06.jsonl",
        [
            {
                "post_id": "7705000000000000001",
                "post_type": "article",
                "title": "图文混排文章",
                "body_text": "第一段\n第二段\n第三段",
                "body_blocks": [
                    {"kind": "text", "text": "第一段"},
                    {"kind": "text", "text": "第二段"},
                    {
                        "kind": "image",
                        "url": "https://p3-sign.toutiaoimg.com/a.jpg?_iz=30575&x-signature=abc",
                    },
                    {"kind": "text", "text": "第三段"},
                ],
                "nickname": "头条作者",
                "post_url": "https://www.toutiao.com/article/7705000000000000001/",
                "create_time": 1793600000,
            }
        ],
    )
    media_dir = data_dir / "tt" / "media" / "7705000000000000001"
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "001.jpg").write_bytes(b"img1")

    client = TestClient(app)
    resp = client.get(
        "/api/library/note-detail",
        params={"platform": "tt", "note_id": "7705000000000000001"},
    )
    assert resp.status_code == 200
    markdown = resp.json()["content_markdown"]

    # 图片落在第二段和第三段之间，且用已落盘的本地文件（数量对得上才替换）
    assert markdown == (
        "第一段\n\n"
        "第二段\n\n"
        "![](/api/data/media/tt/media/7705000000000000001/001.jpg)\n\n"
        "第三段"
    )


def test_note_detail_falls_back_to_remote_image_when_local_count_differs(library_env):
    """本地图数量与正文图片数对不上时保留远端地址，避免张冠李戴。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "toutiao" / "jsonl" / "detail_posts_2026-11-06.jsonl",
        [
            {
                "post_id": "7705000000000000002",
                "post_type": "article",
                "title": "本地缺图",
                "body_text": "第一段",
                "body_blocks": [
                    {"kind": "text", "text": "第一段"},
                    {"kind": "image", "url": "https://p3-sign.toutiaoimg.com/a.jpg"},
                    {"kind": "image", "url": "https://p3-sign.toutiaoimg.com/b.jpg"},
                ],
                "nickname": "头条作者",
                "post_url": "https://www.toutiao.com/article/7705000000000000002/",
                "create_time": 1793600000,
            }
        ],
    )
    media_dir = data_dir / "tt" / "media" / "7705000000000000002"
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "001.jpg").write_bytes(b"img1")

    client = TestClient(app)
    resp = client.get(
        "/api/library/note-detail",
        params={"platform": "tt", "note_id": "7705000000000000002"},
    )
    markdown = resp.json()["content_markdown"]

    assert "![](https://p3-sign.toutiaoimg.com/a.jpg)" in markdown
    assert "![](https://p3-sign.toutiaoimg.com/b.jpg)" in markdown
    assert "/api/data/media/tt/media/7705000000000000002/001.jpg" not in markdown


# --------------------------------------------------------------------- 时间轴


def test_library_sorts_by_collected_time_not_publish_time(library_env):
    """素材库排序列叫「采集时间」，默认顺序必须按落库时间走。

    一条「发布得早、采得晚」的素材要排在「发布得晚、采得早」的前面——按发布时间
    排会让刚采到的旧作品沉到一堆旧素材底下，看起来就是排序坏了。
    """
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "publish_new_collect_old",
                "aweme_type": "0",
                "title": "发布晚采得早",
                "nickname": "作者甲",
                "aweme_url": "https://www.douyin.com/video/p1",
                "create_time": 1793600000,
                "last_modify_ts": 1792000000000,
            },
            {
                "aweme_id": "publish_old_collect_new",
                "aweme_type": "0",
                "title": "发布早采得晚",
                "nickname": "作者甲",
                "aweme_url": "https://www.douyin.com/video/p2",
                "create_time": 1791000000,
                "last_modify_ts": 1793000000000,
            },
        ],
    )

    client = TestClient(app)
    payload = client.get("/api/library/items").json()
    assert [item["title"] for item in payload["items"]] == ["发布早采得晚", "发布晚采得早"]

    by_title = {item["title"]: item for item in payload["items"]}
    assert by_title["发布早采得晚"]["collected_at"] == 1793000000
    assert by_title["发布早采得晚"]["published_at"] == 1791000000
    assert by_title["发布晚采得早"]["collected_at"] == 1792000000
    assert by_title["发布晚采得早"]["published_at"] == 1793600000


def test_library_batch_crawl_burst_sorts_by_publish_time_desc(library_env):
    """同一创作者连续批量采集的作品，平台按「最新→最老」逐页抓，
    导致最老作品最后落库拿到最大 collected_at。
    默认 sort=time 应保持新批次在前，但同批次内按发布时间倒序排列。
    """
    data_dir = library_env / "data"
    # 模拟 1 小时前的另一位创作者采集
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-29.jsonl",
        [
            {
                "aweme_id": "other_earlier",
                "aweme_type": "0",
                "title": "早期批次作品",
                "nickname": "作者乙",
                "aweme_url": "https://www.douyin.com/video/o1",
                "create_time": 1793900000,
                "last_modify_ts": 1793000000000,
            },
        ],
    )
    # 模拟同一批次按 最新→最老 抓取 3 条，last_modify_ts 每次递增 2 秒
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "burst_newest",
                "aweme_type": "0",
                "title": "最新发布",
                "nickname": "抑郁鱼",
                "aweme_url": "https://www.douyin.com/video/b1",
                "create_time": 1793500000,
                "last_modify_ts": 1793003600000,
            },
            {
                "aweme_id": "burst_middle",
                "aweme_type": "0",
                "title": "中间发布",
                "nickname": "抑郁鱼",
                "aweme_url": "https://www.douyin.com/video/b2",
                "create_time": 1793300000,
                "last_modify_ts": 1793003602000,
            },
            {
                "aweme_id": "burst_oldest",
                "aweme_type": "0",
                "title": "最早发布",
                "nickname": "抑郁鱼",
                "aweme_url": "https://www.douyin.com/video/b3",
                "create_time": 1793100000,
                "last_modify_ts": 1793003604000,
            },
        ],
    )

    client = TestClient(app)
    payload = client.get("/api/library/items", params={"sort": "time"}).json()
    assert [item["title"] for item in payload["items"]] == [
        "最新发布",
        "中间发布",
        "最早发布",
        "早期批次作品",
    ]


def test_library_sort_by_published_time(library_env):
    """sort=published 按作品原始发布时间倒序排列，忽略采集时间先后。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "pub_old_col_new",
                "aweme_type": "0",
                "title": "发得早采得晚",
                "nickname": "作者甲",
                "aweme_url": "https://www.douyin.com/video/p1",
                "create_time": 1791000000,
                "last_modify_ts": 1793000000000,
            },
            {
                "aweme_id": "pub_new_col_old",
                "aweme_type": "0",
                "title": "发得晚采得早",
                "nickname": "作者乙",
                "aweme_url": "https://www.douyin.com/video/p2",
                "create_time": 1793600000,
                "last_modify_ts": 1792000000000,
            },
        ],
    )

    client = TestClient(app)
    payload = client.get("/api/library/items", params={"sort": "published"}).json()
    assert [item["title"] for item in payload["items"]] == ["发得晚采得早", "发得早采得晚"]


def test_library_time_filter_uses_collected_time(library_env):
    """时间筛选跟列头是同一根时间轴，否则筛出来的和看到的对不上。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "collect_old",
                "aweme_type": "0",
                "title": "早采",
                "nickname": "作者甲",
                "aweme_url": "https://www.douyin.com/video/c1",
                "create_time": 1793600000,
                "last_modify_ts": 1792000000000,
            },
            {
                "aweme_id": "collect_new",
                "aweme_type": "0",
                "title": "晚采",
                "nickname": "作者甲",
                "aweme_url": "https://www.douyin.com/video/c2",
                "create_time": 1791000000,
                "last_modify_ts": 1793000000000,
            },
        ],
    )

    client = TestClient(app)
    since = datetime.fromtimestamp(1792500000).isoformat()
    payload = client.get("/api/library/items", params={"since": since}).json()
    assert [item["title"] for item in payload["items"]] == ["晚采"]


def test_library_download_material_separates_collected_from_published(library_env, monkeypatch):
    """下载成品只有落库时间，没有作品发布时间，不能拿完成时间冒充发布时间。"""
    finished = "2026-10-30T10:05:00"
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [
                _FakeLinkJob(
                    id="dl_time",
                    entry="video",
                    url="https://www.iqiyi.com/v_time.html",
                    path=_write_download(library_env, "t.mp4"),
                    created_at="2026-10-30T10:00:00",
                    finished_at=finished,
                )
            ],
            [_FakeLinkGroup("g_1", "爱奇艺")],
        ),
    )

    client = TestClient(app)
    payload = client.get("/api/library/items").json()
    assert payload["total"] == 1
    item = payload["items"][0]
    assert item["published_at"] is None
    assert item["collected_at"] == library_router._published_at(finished)


# --------------------------------------------------------------------- 聚合缓存


def test_library_reuses_material_cache_until_data_changes(library_env, monkeypatch):
    """签名不变时直接复用聚合结果，调用方就地改字段也不能污染缓存模板。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [
            {
                "aweme_id": "333",
                "aweme_type": "0",
                "title": "缓存作品",
                "nickname": "作者丙",
                "aweme_url": "https://www.douyin.com/video/333",
                "create_time": 1792760700,
            }
        ],
    )
    calls = {"count": 0}
    original = library_router._social_materials

    def counting_social():
        calls["count"] += 1
        return original()

    monkeypatch.setattr(library_router, "_social_materials", counting_social)

    first = library_router.collect_materials()
    second = library_router.collect_materials()
    assert calls["count"] == 1
    assert [item["id"] for item in first] == [item["id"] for item in second]

    second[0]["author"] = "就地污染"
    second[0]["hidden"] = True
    third = library_router.collect_materials()
    assert third[0]["author"] != "就地污染"
    assert "hidden" not in third[0]


def test_library_material_cache_invalidates_when_download_jobs_change(library_env):
    """新完成的下载任务要立刻出现在素材里，不能等缓存自然过期。"""
    manager: _FakeLinkManager = library_router.link_download_manager
    assert not any(
        item["ref"].get("job_id") == "dl_cache" for item in library_router.collect_materials()
    )

    manager._jobs.append(
        _FakeLinkJob(
            id="dl_cache",
            entry="video",
            url="https://www.iqiyi.com/v_cache.html",
            path=_write_download(library_env, "cache.mp4"),
        )
    )

    refreshed = library_router.collect_materials()
    assert any(item["ref"].get("job_id") == "dl_cache" for item in refreshed)


# --------------------------------------------------------------------- 封面缩略图


def test_thumb_url_rewrites_only_local_media():
    assert library_router._thumb_url("/api/data/media/dy/media/1/cover.jpg") == (
        "/api/data/thumb/dy/media/1/cover.jpg"
    )
    assert library_router._thumb_url("https://cdn.example/a.jpg") == "https://cdn.example/a.jpg"
    assert library_router._thumb_url("") == ""


def test_library_covers_point_at_thumbnail_endpoints(library_env, monkeypatch):
    """列表封面别让浏览器解原图：本地图走 /api/data/thumb，下载封面带 thumb=1。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [{"aweme_id": "111", "aweme_type": "68", "title": "图文作品", "create_time": 1792760682}],
    )
    media_dir = data_dir / "dy" / "media" / "111"
    media_dir.mkdir(parents=True)
    (media_dir / "cover.jpg").write_bytes(b"\xff\xd8" + b"0" * 16)
    (media_dir / "001.jpeg").write_bytes(b"\xff\xd8" + b"0" * 16)
    monkeypatch.setattr(
        library_router,
        "link_download_manager",
        _FakeLinkManager(
            [
                _FakeLinkJob(
                    id="dl_1",
                    entry="web",
                    path=_write_download(library_env, "成品.mp4"),
                    thumbnail="https://cdn.example/a.jpg",
                )
            ],
            [_FakeLinkGroup("g_1", "网页")],
        ),
    )

    payload = TestClient(app).get("/api/library/items").json()
    covers = {item["title"]: item["cover"] for item in payload["items"]}

    assert covers["图文作品"].startswith("/api/data/thumb/dy/media/111/cover.jpg?v=")
    assert covers["成品"] == "/api/download/cover/dl_1?thumb=1"


def test_library_cover_url_changes_when_cover_is_replaced(library_env, monkeypatch):
    """重采封面原地覆盖同名文件，URL 必须跟着文件变化，否则浏览器一直用旧图。"""
    data_dir = library_env / "data"
    _write_jsonl(
        data_dir / "douyin" / "jsonl" / "detail_contents_2026-10-30.jsonl",
        [{"aweme_id": "222", "aweme_type": "0", "title": "视频作品", "create_time": 1792760682}],
    )
    media_dir = data_dir / "dy" / "media" / "222"
    media_dir.mkdir(parents=True)
    cover = media_dir / "cover.jpg"
    cover.write_bytes(b"\xff\xd8" + b"0" * 16)
    monkeypatch.setattr(
        library_router, "link_download_manager", _FakeLinkManager([], [])
    )

    def cover_of(title: str) -> str:
        items = TestClient(app).get("/api/library/items").json()["items"]
        return next(item["cover"] for item in items if item["title"] == title)

    first = cover_of("视频作品")
    stamp = cover.stat().st_mtime_ns + 10_000
    os.utime(cover, ns=(stamp, stamp))
    second = cover_of("视频作品")

    assert first.startswith("/api/data/thumb/dy/media/222/cover.jpg?v=")
    assert second.startswith("/api/data/thumb/dy/media/222/cover.jpg?v=")
    assert first != second


def test_music_cover_uses_thumbnail_endpoint(monkeypatch):
    from music.service import music_manager

    monkeypatch.setattr(
        music_manager,
        "library",
        lambda: {
            "groups": [
                {
                    "tracks": [
                        {
                            "path": "downloads/音乐/QQ音乐/周杰伦/七里香.flac",
                            "cover_path": "downloads/音乐/QQ音乐/周杰伦/七里香.jpg",
                            "title": "七里香",
                        }
                    ]
                }
            ]
        },
    )

    materials = library_router._music_materials()

    from urllib.parse import unquote

    assert unquote(materials[0]["cover"]) == (
        "/api/data/thumb/downloads/音乐/QQ音乐/周杰伦/七里香.jpg"
    )


def test_social_download_material_marks_creator_resolvable(library_env, monkeypatch):
    from api.services.link_download import link_download_manager  # noqa: F401  (打桩用)

    douyin_job = _FakeLinkJob(
        id="dl_dy1", url="https://v.douyin.com/z56fhTD_D60/", entry="web",
        path="data/downloads/dy.mp4",
    )
    web_job = _FakeLinkJob(
        id="dl_web1", url="https://dsdj.ai/zh-TW?video=1", entry="web",
        path="data/downloads/web.mp4",
    )
    monkeypatch.setattr(
        library_router, "link_download_manager", _FakeLinkManager([douyin_job, web_job], [])
    )

    materials = library_router._download_materials({})
    by_id = {item["id"]: item for item in materials}

    douyin = by_id["social:dl_dy1"]
    assert douyin["platform"] == "dy"
    assert douyin["creator_resolvable"] is True
    assert by_id["web:dl_web1"]["creator_resolvable"] is False


def test_social_download_material_exposes_linked_creator(library_env, monkeypatch):
    """反查过作者后素材直接带 creator_id，再点收藏不用重开浏览器。"""
    linked = _FakeLinkJob(
        id="dl_dy2",
        url="https://v.douyin.com/z56fhTD_D60/",
        entry="web",
        path="data/downloads/dy2.mp4",
        creator_id="sec_a",
        creator_hash="d501bd13e40326a1",
        note_id="770",
        creator_nickname="愚民阿昌",
    )
    monkeypatch.setattr(
        library_router, "link_download_manager", _FakeLinkManager([linked], [])
    )

    materials = library_router._download_materials({})

    material = materials[0]
    assert material["creator_id"] == "sec_a"
    assert material["creator_hash"] == "d501bd13e40326a1"
    assert material["note_id"] == "770"
    # 视频生成 / 发布页按作者搜索靠这个字段
    assert material["author"] == "愚民阿昌"


def test_download_materials_keeps_one_card_per_file(library_env, monkeypatch):
    """同一文件跨两个分组各留一条记录时素材库只出一条，且保留真实下载那条。"""
    path = "data/downloads/2026-11-26/红果短剧/困兽之战/困兽之战-第1集.mp4"
    real_job = _FakeLinkJob(
        id="dl_real",
        title="困兽之战-第1集",
        filename="困兽之战-第1集.mp4",
        path=path,
        source="红果短剧",
        entry="video",
        group_id="g_video",
        created_at="2026-11-26T14:31:13",
    )
    local_job = _FakeLinkJob(
        id="dl_local",
        title="困兽之战-第1集",
        filename="困兽之战-第1集.mp4",
        path=path,
        source="local",
        entry="web",
        url="",
        group_id="g_web",
        created_at="2026-11-26T14:30:20",
    )
    monkeypatch.setattr(
        library_router, "link_download_manager", _FakeLinkManager([real_job, local_job], [])
    )

    materials = library_router._download_materials({})

    assert len(materials) == 1
    assert materials[0]["id"] == "video:dl_real"


def test_collect_materials_uses_ttl_cache_and_invalidation(library_env, monkeypatch):
    library_router.invalidate_materials_cache()
    calls = {"base": 0}

    def _fake_base():
        calls["base"] += 1
        return [{"id": "social:1", "source": "social", "platform": "dy", "type": "video", "local": True}]

    monkeypatch.setattr(library_router, "_base_materials", _fake_base)
    monkeypatch.setattr(library_router, "_music_materials", lambda: [])
    monkeypatch.setattr(library_router, "_live_materials", lambda: [])
    monkeypatch.setattr(library_router, "_compose_materials", lambda: [])
    monkeypatch.setattr(library_router, "_ebook_materials", lambda: [])

    assert len(library_router.collect_materials()) == 1
    assert len(library_router.collect_materials()) == 1
    assert calls["base"] == 1

    library_router.invalidate_materials_cache()
    assert len(library_router.collect_materials()) == 1
    assert calls["base"] == 2


def test_matches_duration_size_broken_and_extended_keyword(library_env):
    base_filters = {
        "source": "all",
        "platform": "all",
        "type": "all",
        "local": "all",
        "favorited": "all",
        "batch": "all",
        "author": "all",
        "hidden": "hide",
        "hidden_ids": set(),
        "keyword": "",
        "broken": "all",
        "min_duration": None,
        "max_duration": None,
        "min_size": None,
        "max_size": None,
    }
    mat = {
        "id": "social:x1",
        "source": "social",
        "platform": "dy",
        "type": "video",
        "local": True,
        "local_path": "downloads/missing_file_xyz.mp4",
        "batch_id": "",
        "title": "标题A",
        "author": "作者B",
        "excerpt": "包含深度学习字幕内容",
        "duration": 120,
        "size": 25 * 1024 * 1024,
        "collected_at": 1700000000,
    }
    assert library_router._matches(mat, {**base_filters, "keyword": "深度学习"}) is True
    assert library_router._matches(mat, {**base_filters, "min_duration": 60, "max_duration": 300}) is True
    assert library_router._matches(mat, {**base_filters, "max_duration": 60}) is False
    assert library_router._matches(mat, {**base_filters, "min_size": 10 * 1024 * 1024}) is True
    assert library_router._matches(mat, {**base_filters, "max_size": 10 * 1024 * 1024}) is False
    assert library_router._matches(mat, {**base_filters, "broken": "yes"}) is True
