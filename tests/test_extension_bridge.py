# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""浏览器扩展投递接口：来源校验、请求体校验与任务拼装。"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.app_version import APP_VERSION
from api.routers import extension as extension_router_module
from api.services import link_download as ld

EXT_ORIGIN = "chrome-extension://abcdefghijklmnop"
PAGE_URL = "https://www.example.com/watch/123"
MEDIA_URL = "https://cdn.example.com/videos/clip.mp4"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    monkeypatch.setattr(ld, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(ld, "GROUPS_PATH", tmp_path / "groups.json")
    monkeypatch.setattr(ld, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(ld, "_login_cookie_dicts", lambda: [])
    current = ld.LinkDownloadManager()
    # 入队本体会真去下载；这里只验证任务拼装，直接短路
    monkeypatch.setattr(current, "_enqueue", lambda *args, **kwargs: None)
    monkeypatch.setattr(current, "schedule_cover_warmup", lambda job_id: None)
    return current


@pytest.fixture
def client(manager, monkeypatch):
    monkeypatch.setattr(extension_router_module, "link_download_manager", manager)
    app = FastAPI()
    app.include_router(extension_router_module.router, prefix="/api")
    return TestClient(app)


def _payload(url: str = MEDIA_URL, **overrides):
    item = {"url": url, "name": "clip", "size": 12345, "mime": "video/mp4"}
    item.update(overrides)
    return {
        "items": [item],
        "page_url": PAGE_URL,
        "title": "测试页面标题",
        "user_agent": "Mozilla/5.0 Extension",
        "cookies": [
            {"name": "sid", "value": "abc", "domain": ".example.com", "path": "/"},
            {"name": "other", "value": "xyz", "domain": ".other.com", "path": "/"},
        ],
    }


def test_ping_returns_app_version(client):
    response = client.get("/api/extension/ping")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["version"] == APP_VERSION


def test_ping_rejects_web_page_origin(client):
    response = client.get(
        "/api/extension/ping", headers={"Origin": "https://evil.example.com"}
    )
    assert response.status_code == 403


def test_submit_rejects_web_page_origin(client):
    response = client.post(
        "/api/extension/submit",
        json=_payload(),
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 403


def test_submit_requires_json_content_type(client):
    response = client.post(
        "/api/extension/submit",
        json=_payload(),
        headers={"Origin": EXT_ORIGIN, "Content-Type": "text/plain"},
    )
    assert response.status_code == 415


def test_submit_rejects_empty_items(client):
    response = client.post(
        "/api/extension/submit",
        json={"items": [], "page_url": PAGE_URL},
        headers={"Origin": EXT_ORIGIN},
    )
    assert response.status_code == 400


def test_submit_builds_job_with_browser_identity(client, manager):
    response = client.post(
        "/api/extension/submit", json=_payload(), headers={"Origin": EXT_ORIGIN}
    )

    assert response.status_code == 200, response.text
    jobs = response.json()["jobs"]
    assert len(jobs) == 1
    job = manager._jobs[jobs[0]["id"]]
    request = job["request"]
    assert request["mode"] == "direct"
    assert request["media_url"] == MEDIA_URL
    assert request["page_url"] == PAGE_URL
    headers = request["headers"]
    assert headers["Referer"] == PAGE_URL
    assert headers["User-Agent"] == "Mozilla/5.0 Extension"
    # 只带同域 cookie，别把别的站点的登录态泄给 CDN
    assert headers["Cookie"] == "sid=abc"
    assert job["size"] == 12345
    assert job["title"] == "测试页面标题"
    assert job["entry"] == "web"
    assert job["status"] == "downloading"


def test_submit_keeps_audio_track_hint(client, manager):
    payload = _payload(
        audio_url="https://cdn.example.com/videos/clip-audio.m4a"
    )

    response = client.post(
        "/api/extension/submit", json=payload, headers={"Origin": EXT_ORIGIN}
    )

    assert response.status_code == 200
    job = manager._jobs[response.json()["jobs"][0]["id"]]
    assert job["request"]["audio_url"].endswith("clip-audio.m4a")


def test_submit_dedupes_same_media_url(client, manager):
    payload = _payload()
    payload["items"] = [payload["items"][0], dict(payload["items"][0], name="clip2")]

    response = client.post(
        "/api/extension/submit", json=payload, headers={"Origin": EXT_ORIGIN}
    )

    assert response.status_code == 200
    jobs = response.json()["jobs"]
    assert len(jobs) == 2
    assert jobs[0]["id"] == jobs[1]["id"]
    assert len(manager._jobs) == 1


def test_parse_rejects_web_page_origin(client):
    response = client.post(
        "/api/extension/parse",
        json={"page_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 403


def test_parse_and_start_selected_quality(client, manager, monkeypatch):
    from api.schemas.link_download import LinkOption, LinkParseResponse

    async def fake_parse(raw_url: str, **kwargs):
        return manager._store_parse(
            url=raw_url,
            source="ytdlp",
            entry={
                "id": "yt1",
                "title": "Demo Video",
                "extractor_key": "Youtube",
                "formats": [
                    {
                        "format_id": "137",
                        "ext": "mp4",
                        "height": 1080,
                        "url": "https://cdn.example.com/1080.mp4",
                        "vcodec": "avc1",
                        "acodec": "mp4a",
                    }
                ],
            },
            options=[
                LinkOption(
                    id="137",
                    label="1080p",
                    format="mp4",
                    codec="avc1",
                    size=2048000,
                    height=1080,
                    source="ytdlp",
                )
            ],
            sniffed=[],
            elapsed=0.2,
            cookies=[],
            user_agent="Mozilla/5.0",
            http_headers=kwargs.get("http_headers"),
        )

    monkeypatch.setattr(manager, "parse", fake_parse)

    parse_resp = client.post(
        "/api/extension/parse",
        json={"page_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
        headers={"Origin": EXT_ORIGIN, "Accept-Language": "zh-CN"},
    )
    assert parse_resp.status_code == 200, parse_resp.text
    parsed = LinkParseResponse.model_validate(parse_resp.json())
    assert parsed.title == "Demo Video"
    assert len(parsed.options) == 1
    assert parsed.options[0].id == "137"

    start_resp = client.post(
        "/api/extension/start",
        json={"parse_id": parsed.parse_id, "option_id": "137"},
        headers={"Origin": EXT_ORIGIN},
    )
    assert start_resp.status_code == 200, start_resp.text
    jobs = start_resp.json()["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["entry"] == "web"
    assert jobs[0]["catalog"] == "social"
    assert jobs[0]["quality"] == "1080p"
