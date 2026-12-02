# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""下载成品按「日期 / 平台 / 作品」分层落盘，重启后子目录不能丢。"""

import json
import time
from datetime import datetime
from pathlib import Path

import pytest

from api.services import link_download


@pytest.fixture
def store(tmp_path, monkeypatch):
    download_dir = tmp_path / "downloads"
    monkeypatch.setattr(link_download, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(link_download, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(link_download, "DOWNLOAD_DIR", download_dir)
    return download_dir


def test_subdir_uses_day_and_site(store):
    subdir = link_download._download_subdir("https://cn.pornhub.com/view/video.php?id=1")

    assert subdir.parts[0] == datetime.now().strftime("%Y-%m-%d")
    assert subdir.parts[1] == "cn.pornhub.com"
    assert len(subdir.parts) == 2


def test_video_site_uses_chinese_platform_name(store):
    subdir = link_download._download_subdir("https://v.qq.com/x/cover/mzc002/y0041.html")

    assert subdir.parts[1] == "腾讯视频"


def test_work_title_adds_one_level(store):
    subdir = link_download._download_subdir("https://v.qq.com/x/y0041.html", "仙逆")

    assert subdir.parts[2] == "仙逆"


def test_unknown_host_falls_back_to_other(store):
    assert link_download._download_subdir("").parts[1] == "其他"


@pytest.mark.asyncio
async def test_start_lands_in_day_and_site_folder(store, monkeypatch):
    manager = link_download.LinkDownloadManager()

    async def _gallery(_url):
        return (
            [
                link_download.SniffedMedia(
                    id="g1",
                    url="https://pbs.twimg.com/media/x.jpg",
                    name="x.jpg",
                    kind="direct",
                    label="图片 1/1",
                    format="JPG",
                    merge=False,
                    size=None,
                )
            ],
            "图集标题",
        )

    monkeypatch.setattr(manager, "_extract", lambda _url: {})
    monkeypatch.setattr(manager, "_try_gallery", _gallery)
    monkeypatch.setattr(manager, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(link_download, "_login_cookie_dicts", lambda: [])

    result = await manager.parse("https://x.com/thief090/status/1")
    job = await manager.start(result.parse_id, "g1")

    base = Path(manager._jobs[job.id]["_base"])
    assert base.parent.parent == store / datetime.now().strftime("%Y-%m-%d")
    assert base.parent.name == "x.com"
    assert base.parent.parent.parent == store


def test_persisted_base_keeps_subfolder(store):
    manager = link_download.LinkDownloadManager()
    manager._jobs["dl_1"] = {
        "id": "dl_1",
        "filename": "仙逆-第03话.mp4",
        "status": "completed",
        "path": "",
        "created_at": "2026-10-29T10:00:00",
        "_base": str(store / "2026-10-29" / "腾讯视频" / "仙逆" / "仙逆-第03话"),
    }
    manager._persist()

    saved = json.loads(link_download.JOBS_PATH.read_text(encoding="utf-8"))
    assert saved[0]["base"] == "2026-10-29/腾讯视频/仙逆/仙逆-第03话"

    reloaded = link_download.LinkDownloadManager()
    assert reloaded._jobs["dl_1"]["_base"] == str(
        store / "2026-10-29" / "腾讯视频" / "仙逆" / "仙逆-第03话"
    )


def test_orphan_in_subfolder_is_adopted(store):
    nested = store / "2026-10-29" / "cn.pornhub.com"
    nested.mkdir(parents=True)
    (nested / "clip.mp4").write_bytes(b"x" * 100)

    manager = link_download.LinkDownloadManager()

    jobs = manager.list_jobs().jobs
    assert [job.filename for job in jobs] == ["clip.mp4"]
    assert manager._jobs[jobs[0].id]["_base"] == str(nested / "clip")


def test_same_name_in_two_folders_keeps_both(store):
    for folder in ("2026-10-28/cn.pornhub.com", "2026-10-29/cn.pornhub.com"):
        target = store / folder
        target.mkdir(parents=True)
        (target / "clip.mp4").write_bytes(b"x" * 100)

    manager = link_download.LinkDownloadManager()

    assert len(manager.list_jobs().jobs) == 2


def test_nested_file_is_not_adopted_twice(store):
    nested = store / "2026-10-29" / "cn.pornhub.com"
    nested.mkdir(parents=True)
    (nested / "clip.mp4").write_bytes(b"x" * 100)
    link_download.JOBS_PATH.write_text(
        json.dumps(
            [
                {
                    "id": "dl_1",
                    "filename": "clip.mp4",
                    "status": "completed",
                    "path": "",
                    "created_at": "2026-10-29T10:00:00",
                    "base": "2026-10-29/cn.pornhub.com/clip",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    manager = link_download.LinkDownloadManager()

    assert [job.id for job in manager.list_jobs().jobs] == ["dl_1"]


def test_music_folder_is_not_adopted_as_download(store):
    """音乐成品归音乐库管，对账不能把歌与封面补成网页下载记录。"""
    music = store / link_download.MUSIC_DIR_NAME / "QQ音乐" / "张雨晴"
    music.mkdir(parents=True)
    (music / "十年 (温柔女版).mp3").write_bytes(b"x" * 100)
    (music / "十年 (温柔女版)-cover.jpg").write_bytes(b"x" * 50)

    manager = link_download.LinkDownloadManager()

    assert manager.list_jobs().jobs == []


def test_historical_music_local_jobs_are_dropped(store):
    """早期版本误收的音乐本地记录在启动时清掉，其余记录保持不变。"""
    link_download.JOBS_PATH.write_text(
        json.dumps(
            [
                {
                    "id": "dl_music",
                    "title": "十年 (温柔女版)",
                    "filename": "十年 (温柔女版).mp3",
                    "status": "completed",
                    "source": "local",
                    "path": f"data/downloads/{link_download.MUSIC_DIR_NAME}/QQ音乐/张雨晴/十年 (温柔女版).mp3",
                    "created_at": "2026-11-07T19:29:35",
                },
                {
                    "id": "dl_keep",
                    "filename": "clip.mp4",
                    "status": "completed",
                    "path": "data/downloads/2026-10-29/cn.pornhub.com/clip.mp4",
                    "created_at": "2026-10-29T10:00:00",
                    "base": "2026-10-29/cn.pornhub.com/clip",
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    manager = link_download.LinkDownloadManager()

    assert list(manager._jobs) == ["dl_keep"]
    saved = json.loads(link_download.JOBS_PATH.read_text(encoding="utf-8"))
    assert [item["id"] for item in saved] == ["dl_keep"]


def _youku_stream_parse(title: str, *, locked: bool) -> dict:
    """优酷分片流的解析缓存：清单文件名是 CDN 哈希，标题由视频站整理提供。"""
    return {
        "url": "https://v.youku.com/v_show/id_XNjUyMTEyMDIzMg==.html",
        "title": title,
        "title_locked": locked,
        "thumbnail": "https://m.ykimg.com/054101016AF5CEA801B54315CC355E37",
        "source": "sniff",
        "options": [],
        "sniffed": [
            {
                "id": "s0",
                "url": (
                    "http://valipl10.cp31.ott.cibntv.net/6572615889C47721478B63C22/"
                    "03000700006AF5C9964E8B4FE2F64DFE849224-73C0-42C2-982A-E41EC4806D14.m3u8"
                    "?type=mp4&duration=1301"
                ),
                "name": "03000700006AF5C9964E8B4FE2F64DFE849224-73C0-42C2-982A-E41EC4806D14.m3u8",
                "kind": "stream",
                "label": "592p · HLS",
                "format": "HLS",
                "merge": True,
                "size": 220795491,
            }
        ],
        "cookies": [],
        "user_agent": "",
        "http_headers": {},
        "created": time.time(),
    }


def _bare_manager(monkeypatch):
    manager = link_download.LinkDownloadManager()
    monkeypatch.setattr(manager, "_spawn", lambda _job_id: None)
    monkeypatch.setattr(link_download, "_login_cookie_dicts", lambda: [])
    return manager


@pytest.mark.asyncio
async def test_explicit_episode_title_wins_over_hash_stream_name(store, monkeypatch):
    """视频站整理按「作品 集号 集标题」命名，优酷清单的哈希名不能覆盖它。"""
    manager = _bare_manager(monkeypatch)
    manager._parses["p1"] = _youku_stream_parse("沧元图 第103话 此人类必须警惕！", locked=True)

    job = await manager.start("p1", "s0", entry="video", work="沧元图")

    assert job.title == "沧元图 第103话 此人类必须警惕！"
    assert job.filename == "沧元图 第103话 此人类必须警惕！.mp4"
    assert Path(manager._jobs[job.id]["_base"]).parent.name == "沧元图"


@pytest.mark.asyncio
async def test_hash_stream_name_does_not_replace_page_title(store, monkeypatch):
    """没显式标题时也一样：哈希名没有信息量，保留解析到的页面标题。"""
    manager = _bare_manager(monkeypatch)
    manager._parses["p2"] = _youku_stream_parse("沧元图", locked=False)

    job = await manager.start("p2", "s0", entry="video")

    assert job.title == "沧元图"
    assert job.filename == "沧元图.mp4"


def test_hash_like_stem_detection():
    assert link_download._hash_like_stem(
        "03000700006AF5C9964E8B4FE2F64DFE849224-73C0-42C2-982A-E41EC4806D14"
    )
    assert not link_download._hash_like_stem("为母则淫-第2集")
    assert not link_download._hash_like_stem("master")


def test_job_platform_name_uses_video_site_chinese_name(store):
    assert (
        link_download.job_platform_name("https://v.youku.com/v_show/id_XNjUy.html")
        == "优酷"
    )
    assert (
        link_download.job_platform_name("https://v.qq.com/x/cover/mzc002/y0041.html")
        == "腾讯视频"
    )


def test_job_platform_name_maps_social_codes(store):
    assert link_download.job_platform_name("https://v.douyin.com/abc/") == "抖音"
    assert link_download.job_platform_name("https://www.xiaohongshu.com/explore/1") == "小红书"


def test_job_platform_name_empty_for_plain_web(store):
    assert link_download.job_platform_name("https://cn.pornhub.com/view/video.php?id=1") == ""


def test_public_job_exposes_platform_name(store):
    """采集结果详情与列表要显示「优酷」，不是裸域名 v.youku.com。"""
    manager = link_download.LinkDownloadManager()
    manager._jobs = {
        "dl_x": {
            "id": "dl_x",
            "title": "沧元图 第103话",
            "filename": "沧元图 第103话.mp4",
            "path": "data/downloads/2026-11-14/优酷/沧元图/沧元图 第103话.mp4",
            "quality": "592p · HLS",
            "source": "浏览器嗅探",
            "entry": "video",
            "status": "completed",
            "url": "https://v.youku.com/v_show/id_XNjUyMTEyMDIzMg==.html",
            "created_at": "2026-11-14T19:04:17",
        }
    }

    job = manager.list_jobs().jobs[0]

    assert job.platform == "优酷"
    assert job.url.startswith("https://v.youku.com/")
