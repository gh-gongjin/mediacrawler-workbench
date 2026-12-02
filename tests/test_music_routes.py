# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐接口：平台清单、汽水搜索、任务取消、封面校验、歌词与会员入队门禁。"""

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import music as music_routes
from music.types import MusicError


class _FakeManager:
    def platforms(self):
        return [
            {
                "id": "qq",
                "name": "QQ音乐",
                "search": True,
                "login_url": "https://y.qq.com/",
                "note": "",
            }
        ]

    async def search(self, platform, keyword, page, limit):
        return {
            "platform": platform,
            "keyword": keyword,
            "page": page,
            "total": 1,
            "tracks": [
                {
                    "id": "abc",
                    "songmid": "7459967836317698085",
                    "platform": "soda",
                    "title": "晴天",
                    "artist": "周杰伦",
                    "duration": 240,
                    "vip": False,
                    "cover": "",
                    "qualities": [],
                    "max_quality": "",
                    "url": "https://music.douyin.com/qishui/share/track?track_id=7459967836317698085",
                    "size": 0,
                }
            ],
            "notice": "",
        }

    def cancel(self, job_id):
        raise MusicError("任务不存在或已被删除", status_code=404)

    async def cover(self, url):
        raise MusicError("封面地址无效")

    def read_lyrics(self, path):
        if path == "data/downloads/音乐/QQ音乐/张雨晴/十年.mp3":
            return {"filename": "十年.lrc", "content": "[00:15.69]如果那两个字没有颤抖\n"}
        raise MusicError("这首歌没有歌词", status_code=404)

    async def enqueue(self, platform, quality, tracks):
        raise MusicError(
            "会员曲目需要先登录",
            detail="请先在「QQ音乐」账号卡里登录，再重新获取并下载会员曲目。",
            status_code=401,
        )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(music_routes, "music_manager", _FakeManager())
    return TestClient(app)


def test_platforms_lists_capabilities(client):
    response = client.get("/api/music/platforms")

    assert response.status_code == 200
    assert response.json()["platforms"][0]["id"] == "qq"


def test_soda_search_returns_tracks(client):
    response = client.get("/api/music/search", params={"platform": "soda", "q": "晴天"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["tracks"][0]["songmid"] == "7459967836317698085"
    assert payload["tracks"][0]["title"] == "晴天"
    assert "media_url" not in payload["tracks"][0]


def test_cancel_unknown_job_returns_404(client):
    response = client.post("/api/music/jobs/missing/cancel")

    assert response.status_code == 404
    assert response.json()["detail"]["message"] == "任务不存在或已被删除"


def test_cover_rejects_non_http_url(client):
    response = client.get("/api/music/cover", params={"u": "file:///etc/passwd"})

    assert response.status_code == 400
    assert response.json()["detail"]["message"] == "封面地址无效"


def test_lyrics_returns_text_for_track(client):
    response = client.get(
        "/api/music/lyrics",
        params={"path": "data/downloads/音乐/QQ音乐/张雨晴/十年.mp3"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["filename"] == "十年.lrc"
    assert body["content"].startswith("[00:15.69]")


def test_lyrics_download_is_attachment(client):
    response = client.get(
        "/api/music/lyrics",
        params={"path": "data/downloads/音乐/QQ音乐/张雨晴/十年.mp3", "download": True},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "attachment" in response.headers["content-disposition"]
    assert "%E5%8D%81%E5%B9%B4.lrc" in response.headers["content-disposition"]


def test_lyrics_missing_returns_404(client):
    response = client.get(
        "/api/music/lyrics",
        params={"path": "data/downloads/音乐/QQ音乐/张雨晴/没有歌词.mp3"},
    )

    assert response.status_code == 404
    assert response.json()["detail"]["message"] == "这首歌没有歌词"


def test_enqueue_vip_without_login_returns_401(client):
    response = client.post(
        "/api/music/jobs",
        json={
            "platform": "qq",
            "quality": "auto",
            "tracks": [{"id": "vip1", "songmid": "vip1", "title": "会员曲", "vip": True}],
        },
    )

    assert response.status_code == 401
    assert response.json()["detail"]["message"] == "会员曲目需要先登录"
