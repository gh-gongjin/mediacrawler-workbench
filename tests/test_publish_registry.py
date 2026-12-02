# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布：平台/通道注册表与可发布作品列表。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.routers import library as library_router
from api.services.publish import credentials, registry, works


@pytest.fixture(autouse=True)
def isolated_publish_store(tmp_path, monkeypatch):
    """发布凭据读写全部落到 tmp，绝不碰用户真实 .runtime/。"""
    target = tmp_path / ".runtime" / "publish_credentials.json"
    monkeypatch.setattr(credentials, "store_path", lambda: target)


def _auth(platform: str, state: str, checked_at: str = "2026-11-12 09:41") -> dict:
    return {
        "platform": platform,
        "configured": state != "missing",
        "state": state,
        "name": "默认账号",
        "checked_at": checked_at,
    }


@pytest.fixture
def client():
    return TestClient(app)


def test_platforms_expose_visibility_fields_and_channels(monkeypatch):
    monkeypatch.setattr(
        registry.platform_auth,
        "list_platforms",
        lambda: [_auth("yt", "saved"), _auth("bili", "missing")],
    )

    data = registry.list_platforms()
    platforms = {item["code"]: item for item in data["platforms"]}

    youtube = platforms["youtube"]
    assert youtube["planned"] is False
    assert [item["code"] for item in youtube["visibilities"]] == [
        "private",
        "unlisted",
        "public",
    ]
    assert youtube["default_visibility"] == "private"
    assert [item["key"] for item in youtube["fields"]] == [
        "category_id",
        "playlist_id",
        "made_for_kids",
    ]
    # docs/14 v2：YouTube 双通道，官方 api_v3 排第一（默认优先级，2026-11 起）
    assert [item["code"] for item in youtube["channels"]] == ["api_v3", "studio"]
    assert youtube["channels"][0]["credential_source"] == "publish_credentials:youtube"
    assert youtube["channels"][0]["capabilities"]["resumable"] is True
    assert youtube["channels"][0]["capabilities"]["subtitles"] is True
    # 通道级可见性：Studio 没有「公开」这一档，前端据此禁用
    assert youtube["channels"][0]["visibilities"] == ["private", "unlisted", "public"]
    assert youtube["channels"][1]["visibilities"] == ["private", "unlisted"]
    assert youtube["channels"][1]["auth"]["platform"] == "yt"
    assert youtube["channels"][1]["credential_source"] == "platform_auth:yt"
    assert youtube["channels"][1]["capabilities"]["zero_config"] is True
    # 顺序仍是 api_v3 在前；但它没 OAuth 凭据（未就绪）时默认回落到 Studio，
    # 保证「没配 Cloud 项目也能先发」这条零配置路径不断。
    assert youtube["channels"][1]["default"] is True
    assert youtube["channels"][0]["ready"] is False
    assert youtube["channels"][1]["ready"] is True

    bilibili = platforms["bilibili"]
    assert bilibili["default_visibility"] == "draft"
    # 与 YouTube 的 studio 通道区分开，避免通道码撞车
    assert bilibili["channels"][0]["code"] == "bili_studio"
    assert bilibili["channels"][0]["credential_source"] == "publish_credentials:bilibili"
    assert bilibili["auth"]["state"] == "missing"
    # 草稿 + 公开两条路都已接入（公开走 /x/vu/web/add/v3，提交后进审核）
    assert bilibili["channels"][0]["visibilities"] == ["draft", "public"]

    # 抖音：零配置复用平台配置的扫码登录，只支持公开 / 仅自己可见
    douyin = platforms["douyin"]
    assert douyin["planned"] is False
    assert douyin["default_visibility"] == "private"
    assert [item["code"] for item in douyin["visibilities"]] == ["private", "public"]
    assert [item["code"] for item in douyin["channels"]] == ["douyin_creator"]
    channel = douyin["channels"][0]
    assert channel["credential_source"] == "platform_auth:dy"
    assert channel["auth"]["platform"] == "dy"
    assert channel["visibilities"] == ["private", "public"]
    assert channel["capabilities"]["zero_config"] is True
    assert channel["default"] is True


def test_channel_auth_platform_survives_missing_record(monkeypatch):
    """没有登录记录时也要给出平台代码，页面「去平台配置」才有落点。"""
    monkeypatch.setattr(registry.platform_auth, "list_platforms", lambda: [])

    platforms = {item["code"]: item for item in registry.list_platforms()["platforms"]}

    assert platforms["youtube"]["channels"][0]["auth"]["platform"] == "yt"
    assert platforms["youtube"]["auth"]["platform"] == "yt"
    assert platforms["youtube"]["channels"][0]["authorized"] is False
    assert platforms["bilibili"]["channels"][0]["auth"]["platform"] == "bili"
    assert platforms["bilibili"]["auth"]["state"] == "missing"
    assert platforms["douyin"]["channels"][0]["auth"]["platform"] == "dy"
    assert platforms["douyin"]["auth"]["state"] == "missing"


def test_channels_not_implemented_are_never_ready(monkeypatch):
    """关闸时（MW_PUBLISH_ENABLED=0）：即便各通道凭据全部齐全也一律不可发布。"""
    monkeypatch.setattr(registry.channels, "PUBLISH_ENABLED", False)
    monkeypatch.setattr(
        registry.platform_auth,
        "list_platforms",
        lambda: [_auth("yt", "saved"), _auth("bili", "saved"), _auth("dy", "saved")],
    )
    # 让 api_v3 / bili_studio 的独立凭据也处于「已授权」，验证 implemented 短路
    credentials.save_youtube_client("client-id-123456", "secret-abcdefgh")
    credentials.save_youtube_tokens({"refresh_token": "rt", "access_token": "at", "expires_in": 3600})
    credentials.save_bilibili_cookies("SESSDATA=abc; bili_jct=xyz; DedeUserID=7")

    data = registry.list_platforms()
    platforms = {item["code"]: item for item in data["platforms"]}
    channels = {
        item["code"]: item
        for platform in data["platforms"]
        for item in platform["channels"]
    }

    assert set(channels) == {"studio", "api_v3", "bili_studio", "douyin_creator"}
    for code, channel in channels.items():
        assert channel["authorized"] is True, code
        assert channel["ready"] is False, code
        assert "发布功能本次已关闭" in channel["reason"], code
    for code in ("youtube", "bilibili", "douyin"):
        assert platforms[code]["publish_ready"] is False
        assert platforms[code]["unavailable_reason"]

    assert data["implemented_channels"] == 0
    assert data["notice"]

    # 撤销 API 授权只影响 api_v3，Studio 仍显示已登录（docs/14 §12）
    credentials.revoke_youtube()
    after = {
        item["code"]: item
        for platform in registry.list_platforms()["platforms"]
        for item in platform["channels"]
    }
    assert after["api_v3"]["authorized"] is False
    assert after["studio"]["authorized"] is True
    assert after["bili_studio"]["authorized"] is True
    assert after["douyin_creator"]["authorized"] is True


def test_planned_platforms_have_no_channels(monkeypatch):
    monkeypatch.setattr(registry.platform_auth, "list_platforms", lambda: [])

    data = registry.list_platforms()
    planned = [item for item in data["platforms"] if item["planned"]]

    assert {item["code"] for item in planned} == {"xiaohongshu"}
    for item in planned:
        assert item["publish_ready"] is False
        assert item["available"] is False
        assert item["channels"] == []
        assert item["unavailable_reason"]


def test_expired_login_reason_asks_for_rescan(monkeypatch):
    monkeypatch.setattr(
        registry.platform_auth,
        "list_platforms",
        lambda: [_auth("bili", "expired")],
    )

    data = registry.list_platforms()
    bilibili = next(item for item in data["platforms"] if item["code"] == "bilibili")

    assert bilibili["auth"]["label"] == "登录已失效"
    assert "重新扫码" in bilibili["auth"]["note"]


def test_works_only_lists_local_video_files(tmp_path, monkeypatch):
    home = tmp_path / "home"
    media = home / "data" / "media"
    media.mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")

    with_sub = media / "with_sub.mp4"
    with_sub.write_bytes(b"fake-video")
    (media / "with_sub.zh.srt").write_text("1", encoding="utf-8")
    (media / "with_sub.en.srt").write_text("1", encoding="utf-8")

    plain = media / "plain.mp4"
    plain.write_bytes(b"fake-video-2")

    screenshot = media / "cover.png"
    screenshot.write_bytes(b"png")

    materials = [
        {
            "id": "social:bili:1",
            "type": "video",
            "title": "有字幕的片子",
            "author": "Nana",
            "platform_label": "B站",
            "source": "social",
            "local_path": "data/media/with_sub.mp4",
            "size": 10,
            "cover": "",
        },
        {
            "id": "social:bili:2",
            "type": "video",
            "title": "没有字幕的片子",
            "author": "Slow",
            "platform_label": "B站",
            "source": "social",
            "local_path": "data/media/plain.mp4",
            "cover": "https://example.com/cover.jpg",
        },
        {
            "id": "social:bili:3",
            "type": "image",
            "title": "图文",
            "local_path": "data/media/cover.png",
        },
        {
            "id": "social:bili:4",
            "type": "video",
            "title": "文件已经没了",
            "local_path": "data/media/gone.mp4",
        },
    ]
    monkeypatch.setattr(library_router, "collect_materials", lambda: materials)
    monkeypatch.setattr(
        works,
        "_probe",
        lambda path: {
            "duration": 149.7,
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "vcodec": "hevc",
            "has_audio": True,
        },
    )

    data = works.list_works()
    items = {item["title"]: item for item in data["items"]}

    assert set(items) == {"有字幕的片子", "没有字幕的片子"}
    # 口径改过：ready 恒为真不算状态，改成 todo（待发布）/ published
    assert data["counts"] == {"all": 2, "todo": 2, "published": 0, "sub": 1}

    sub_item = items["有字幕的片子"]
    assert sub_item["has_subtitle"] is True
    assert sub_item["subtitle_langs"] == ["zh", "en"]
    assert sub_item["path"] == "data/media/with_sub.mp4"
    assert sub_item["duration"] == 149.7
    assert sub_item["width"] == 1920
    assert sub_item["vcodec"] == "hevc"
    assert sub_item["thumb_url"].startswith("/api/publish/works/thumb?ref=")

    plain_item = items["没有字幕的片子"]
    assert plain_item["has_subtitle"] is False
    assert plain_item["cover"] == "https://example.com/cover.jpg"

    assert [item["title"] for item in works.list_works(subtitled=True)["items"]] == [
        "有字幕的片子"
    ]
    matched = works.list_works(keyword="slow")["items"]
    assert [item["title"] for item in matched] == ["没有字幕的片子"]
    # 搜索只认标题和作者：平台来源已经不在界面上显示，别让它悄悄命中
    assert works.list_works(keyword="B站")["items"] == []
    # 画幅 / 时长是探测后填的客观档位，探到的 1920×1080 应判为横屏、2 分 29 秒应进「1–3 分」
    assert items["有字幕的片子"]["ratio"] == "wide"
    assert items["有字幕的片子"]["duration_bucket"] == "m"
    assert [item["title"] for item in works.list_works(ratio="wide")["items"]] == [
        "有字幕的片子",
        "没有字幕的片子",
    ]
    assert works.list_works(ratio="tall")["items"] == []
    assert [item["title"] for item in works.list_works(duration="m")["items"]] == [
        "有字幕的片子",
        "没有字幕的片子",
    ]


def test_published_work_leaves_the_pending_list(tmp_path, monkeypatch):
    """待发布 = 本地有文件且没发成功；已发布的默认整条移出，开了开关才回来。"""
    home = tmp_path / "home"
    media = home / "data" / "media"
    media.mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")
    (media / "sent.mp4").write_bytes(b"sent")
    (media / "fresh.mp4").write_bytes(b"fresh")
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {"id": "social:dy:1", "type": "video", "title": "发过的", "local_path": "data/media/sent.mp4"},
            {"id": "social:dy:2", "type": "video", "title": "没发过的", "local_path": "data/media/fresh.mp4"},
        ],
    )
    monkeypatch.setattr(works, "_probe", lambda path: None)
    monkeypatch.setattr(works, "_published_work_counts", lambda: {"social:dy:1": 1})

    data = works.list_works()
    assert [item["title"] for item in data["items"]] == ["没发过的"]
    assert data["counts"] == {"all": 2, "todo": 1, "published": 1, "sub": 0}

    with_sent = works.list_works(include_published=True)["items"]
    assert [item["title"] for item in with_sent] == ["发过的", "没发过的"]
    sent = next(item for item in with_sent if item["id"] == "social:dy:1")
    assert sent["published"] is True
    assert sent["published_count"] == 1


def test_works_skips_files_outside_data_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"x")
    monkeypatch.setattr(paths, "DATA_HOME", home)
    monkeypatch.setattr(paths, "DATA_DIR", home / "data")
    monkeypatch.setattr(
        library_router,
        "collect_materials",
        lambda: [
            {
                "id": "web:1",
                "type": "video",
                "title": "越界文件",
                "local_path": "../outside.mp4",
            }
        ],
    )
    monkeypatch.setattr(works, "_probe", lambda path: None)

    assert works.list_works()["items"] == []


def test_work_thumb_unknown_ref_returns_404(client, monkeypatch):
    monkeypatch.setattr(library_router, "collect_materials", lambda: [])

    response = client.get("/api/publish/works/thumb", params={"ref": "missing:1"})

    assert response.status_code == 404


def test_publish_endpoints_registered(client, monkeypatch):
    monkeypatch.setattr(registry.platform_auth, "list_platforms", lambda: [])
    # 发布侧的 B站 凭据会回落读平台配置的扫码登录态；本机扫过码时会污染这里的
    # 「只给 SESSDATA 应判不完整」用例，所以先把平台 Cookie 隔离成空
    monkeypatch.setattr(credentials.platform_auth, "get_cookies", lambda *a, **k: "")
    monkeypatch.setattr(library_router, "collect_materials", lambda: [])
    # 本机真实数据里有一键出片成品 / 烧录成片；这里只验证端点注册，固定为空
    monkeypatch.setattr(works, "_highlight_work_pairs", lambda: [])
    monkeypatch.setattr(works, "_burn_work_pairs", lambda *args, **kwargs: [])

    platforms = client.get("/api/publish/platforms")
    works_response = client.get("/api/publish/works")

    assert platforms.status_code == 200
    assert works_response.status_code == 200
    assert works_response.json()["items"] == []
    assert [item["code"] for item in platforms.json()["platforms"][0]["channels"]] == [
        "api_v3",
        "studio",
    ]

    # M1 授权端点必须真的注册进 app（main.py:153 的 publish_router）
    auth = client.get("/api/publish/auth/status")
    assert auth.status_code == 200
    assert auth.json()["youtube"]["studio"]["source"] == "platform_auth:yt"
    assert auth.json()["youtube"]["api_v3"]["source"] == "publish_credentials:youtube"
    assert auth.json()["bilibili"]["source"] == "publish_credentials:bilibili"
    assert auth.json()["douyin"]["source"] == "platform_auth:dy"
    assert auth.json()["oauth"]["status"] in ("idle", "pending", "succeeded", "failed")
    assert client.get("/api/publish/auth/youtube/studio/status").status_code == 200
    assert client.get("/api/publish/auth/youtube/oauth").status_code == 200

    # 未配置 Cloud 项目凭据时 start 必须给可读错误，而不是起一个空 server
    assert client.post("/api/publish/auth/youtube/start").status_code == 400
    saved = client.post(
        "/api/publish/auth/youtube/client",
        json={"client_id": "client-id-123456", "client_secret": "secret-abcdefgh"},
    )
    assert saved.status_code == 200
    assert "secret-abcdefgh" not in str(saved.json())
    assert saved.json()["masked_client_id"].startswith("clie")

    bili = client.post(
        "/api/publish/auth/bilibili/save", json={"cookies": "SESSDATA=abc"}
    )
    assert bili.status_code == 200
    assert bili.json()["ok"] is False
    assert bili.json()["authorization"]["state"] == "incomplete"

    revoke = client.post("/api/publish/auth/youtube/revoke")
    assert revoke.status_code == 200
    assert revoke.json()["authorization"]["authorized"] is False
