# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载记录来源：旧记录按 URL 域名回推，新记录按 entry，列表可按入口筛选。"""

import json

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import link_download as link_router
from api.services import link_download


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    # 这里只验证来源过滤，平台默认分组会干扰计数
    monkeypatch.setattr(link_download, "SEED_VIDEO_PLATFORM_GROUPS", False)
    current = link_download.LinkDownloadManager()
    monkeypatch.setattr(link_download, "link_download_manager", current)
    monkeypatch.setattr(link_router, "link_download_manager", current)
    cases = [
        ("dl_qq", "https://v.qq.com/x/cover/mzc00200.html", None, "2026-10-27T10:00:00"),
        ("dl_bili", "https://www.bilibili.com/video/BV1xx", None, "2026-10-27T10:01:00"),
        ("dl_youku", "https://v.youku.com/v_show/id_XNT.html", "video", "2026-10-27T10:02:00"),
        ("dl_site", "https://example.com/clip-01.mp4", "web", "2026-10-27T10:03:00"),
        ("dl_bad", "https://v.qq.com.evil.test/x.html", None, "2026-10-27T10:04:00"),
    ]
    for job_id, url, entry, created_at in cases:
        job = {
            "id": job_id,
            "filename": f"{job_id}.mp4",
            "status": "completed",
            "url": url,
            "created_at": created_at,
            "finished_at": created_at,
        }
        if entry:
            job["entry"] = entry
        current._jobs[job_id] = job
    return current


def test_entry_inferred_from_url_for_legacy_jobs(manager):
    entries = {job.id: job.entry for job in manager.list_jobs().jobs}
    assert entries == {
        "dl_qq": "video",
        "dl_bili": "web",
        "dl_youku": "video",
        "dl_site": "web",
        "dl_bad": "web",
    }


def test_job_catalog_puts_shared_social_links_under_social(manager):
    """手机分享的作品走下载通道也算自媒体，采集结果不该在「网页」重复列出。"""
    catalogs = {job.id: job.catalog for job in manager.list_jobs().jobs}
    assert catalogs == {
        "dl_qq": "video",
        "dl_bili": "social",
        "dl_youku": "video",
        "dl_site": "web",
        "dl_bad": "web",
    }


def test_list_jobs_filters_entry(manager):
    assert [job.id for job in manager.list_jobs("video").jobs] == ["dl_youku", "dl_qq"]
    assert [job.id for job in manager.list_jobs("web").jobs] == ["dl_bad", "dl_site", "dl_bili"]
    assert len(manager.list_jobs().jobs) == 5


def test_jobs_endpoint_filters_entry(manager):
    client = TestClient(app)
    video = client.get("/api/download/jobs", params={"entry": "video"})
    assert video.status_code == 200
    assert [job["id"] for job in video.json()["jobs"]] == ["dl_youku", "dl_qq"]
    assert client.get("/api/download/jobs", params={"entry": "album"}).status_code == 422


def test_group_entry_filter_and_inheritance(manager):
    client = TestClient(app)
    created = client.post("/api/download/groups", json={"name": "追番", "entry": "video"})
    assert created.status_code == 200
    group = created.json()
    assert group["entry"] == "video"
    # 下级分组随上级入口，即使请求里写了别的
    child = client.post(
        "/api/download/groups",
        json={"name": "第二季", "parent_id": group["id"], "entry": "web"},
    )
    assert child.json()["entry"] == "video"
    video = client.get("/api/download/groups", params={"entry": "video"}).json()["groups"]
    assert [item["name"] for item in video] == ["追番", "第二季"]
    assert client.get("/api/download/groups", params={"entry": "web"}).json()["groups"] == []
    assert client.get("/api/download/groups", params={"entry": "album"}).status_code == 422


def test_assign_group_rejects_other_entry(manager):
    client = TestClient(app)
    group_id = client.post(
        "/api/download/groups", json={"name": "追番", "entry": "video"}
    ).json()["id"]
    ok = client.patch(f"/api/download/jobs/dl_youku/group", json={"group_id": group_id})
    assert ok.status_code == 200
    assert ok.json()["group_id"] == group_id
    bad = client.patch(f"/api/download/jobs/dl_site/group", json={"group_id": group_id})
    assert bad.status_code == 400


def test_legacy_group_entry_inferred_from_its_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(link_download, "SEED_VIDEO_PLATFORM_GROUPS", False)
    (tmp_path / "groups.json").write_text(
        json.dumps(
            [
                {"id": "g_video", "name": "追番"},
                {"id": "g_web", "name": "素材"},
                {"id": "g_empty", "name": "空组"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    jobs = [
        ("dl_1", "https://v.qq.com/x/1.html", "g_video", "2026-10-27T10:00:00"),
        ("dl_2", "https://example.com/b.mp4", "g_web", "2026-10-27T10:01:00"),
        ("dl_3", "https://v.youku.com/x/2.html", "g_web", "2026-10-27T10:02:00"),
        ("dl_4", "https://example.com/d.mp4", "g_web", "2026-10-27T10:03:00"),
    ]
    (tmp_path / "jobs.json").write_text(
        json.dumps(
            [
                {
                    "id": job_id,
                    "filename": f"{job_id}.mp4",
                    "status": "completed",
                    "url": url,
                    "group_id": group_id,
                    "created_at": created_at,
                }
                for job_id, url, group_id, created_at in jobs
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    current = link_download.LinkDownloadManager()
    entries = {group.name: group.entry for group in current.list_groups().groups}
    assert entries == {"追番": "video", "素材": "web", "空组": "web"}


def _write_store(tmp_path, jobs, groups):
    (tmp_path / "groups.json").write_text(json.dumps(groups, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")


def test_social_shared_downloads_do_not_keep_web_auto_groups(tmp_path, monkeypatch):
    """手机分享的自媒体作品改归自媒体后，按标题自动建的网页分组不能留在网页里。"""
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(link_download, "SEED_VIDEO_PLATFORM_GROUPS", False)
    _write_store(
        tmp_path,
        [
            {
                "id": "dl_share",
                "filename": "dl_share.mp4",
                "status": "completed",
                "url": "https://v.douyin.com/iAbCdEf/",
                "group_id": "g_share",
                "auto_group": "#椅子瑜伽动作摆拍",
                "created_at": "2026-11-14T09:16:15",
            },
            {
                "id": "dl_page",
                "filename": "dl_page.mp4",
                "status": "completed",
                "url": "https://example.com/clip.mp4",
                "group_id": "g_manual",
                "created_at": "2026-11-14T09:17:15",
            },
        ],
        [
            {
                "id": "g_share",
                "name": "#椅子瑜伽动作摆拍",
                "series_name": "#椅子瑜伽动作摆拍",
                "entry": "web",
                "created_at": "2026-11-14T09:16:15",
            },
            {"id": "g_manual", "name": "素材", "entry": "web", "created_at": "2026-11-14T09:16:20"},
        ],
    )
    current = link_download.LinkDownloadManager()
    assert [group.name for group in current.list_groups("web").groups] == ["素材"]
    assert current._jobs["dl_share"]["group_id"] is None
    assert "auto_group" not in current._jobs["dl_share"]


def test_repair_episode_jobs_skips_social_titles(tmp_path, monkeypatch):
    """只有网页素材才按剧名自动分组；手机分享的作品不再生成新的标题分组。"""
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(link_download, "SEED_VIDEO_PLATFORM_GROUPS", False)
    _write_store(
        tmp_path,
        [
            {
                "id": "dl_share",
                "filename": "dl_share.mp4",
                "status": "completed",
                "url": "https://v.douyin.com/iAbCdEf/",
                "title": "某短剧-第1集",
                "quality": "第1集",
                "entry": "web",
                "created_at": "2026-11-14T09:16:15",
            },
            {
                "id": "dl_page",
                "filename": "dl_page.mp4",
                "status": "completed",
                "url": "https://example.com/clip.mp4",
                "title": "网页短剧-第1集",
                "quality": "第1集",
                "entry": "web",
                "created_at": "2026-11-14T09:17:15",
            },
        ],
        [],
    )
    current = link_download.LinkDownloadManager()
    assert not current._jobs["dl_share"].get("group_id")
    assert current._jobs["dl_page"].get("group_id")
    names = [group.name for group in current.list_groups("web").groups]
    assert len(names) == 1 and names[0].startswith("网页短剧")

