# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2 · 通道注册表、发布总闸与「请求成功 != 发布成功」模板不变量。

这里同时验证方案 §10 的两条看似矛盾的要求：
上传实现落地后 ``implemented_channels == 4``；但 M3 任务接口没接好之前
运行页面的 ``publish_ready`` 仍是 False（不会出现「按钮可点却没反应」）。
"""

from __future__ import annotations

import pytest

from api.services.publish import channels, credentials, registry
from api.services.publish.base import PublishError
from api.services.publish.channels.base import (
    UploadProvider,
    UploadRequest,
    UploadResult,
    normalize_visibility,
)


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    target = tmp_path / ".runtime" / "publish_credentials.json"
    monkeypatch.setattr(credentials, "store_path", lambda: target)


def _all_authorized(monkeypatch):
    monkeypatch.setattr(
        registry.platform_auth,
        "list_platforms",
        lambda: [
            {"platform": "yt", "configured": True, "state": "saved", "name": "yt", "checked_at": "x"},
            {"platform": "bili", "configured": True, "state": "saved", "name": "bili", "checked_at": "x"},
            {"platform": "dy", "configured": True, "state": "saved", "name": "dy", "checked_at": "x"},
        ],
    )
    credentials.save_youtube_client("client-id-123456", "secret-abcdefgh")
    credentials.save_youtube_tokens({"refresh_token": "rt", "access_token": "at", "expires_in": 3600})
    credentials.save_bilibili_cookies("SESSDATA=abc; bili_jct=xyz; DedeUserID=7")


def _channel_map(data):
    return {
        item["code"]: item
        for platform in data["platforms"]
        for item in platform["channels"]
    }


def _request(tmp_path) -> UploadRequest:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"x")
    return UploadRequest(
        platform="youtube", channel="studio", work_id="w:1",
        file_path=str(path), title="t",
    )


def test_four_providers_registered(monkeypatch):
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", False)
    assert set(channels.IMPLEMENTATIONS) == {
        "studio",
        "api_v3",
        "bili_studio",
        "douyin_creator",
    }
    assert channels.implemented_codes() == []
    for code, provider in channels.IMPLEMENTATIONS.items():
        assert provider.code == code
        assert provider.platform in ("youtube", "bilibili", "douyin")
    with pytest.raises(PublishError):
        channels.get_provider("not-a-channel")


def test_run_is_blocked_when_gate_is_off(tmp_path, monkeypatch):
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", False)
    with pytest.raises(PublishError) as error:
        channels.run(_request(tmp_path))
    assert "发布功能已被关闭" in error.value.message


def test_gate_is_on_by_default():
    """默认启动就该能发布：不需要任何启动参数。"""
    import os

    if os.getenv("MW_PUBLISH_ENABLED", "").strip().lower() in ("0", "false", "no", "off"):
        pytest.skip("本次运行显式关闭了发布总闸")
    assert channels.PUBLISH_ENABLED is True
    assert channels.implemented_codes() == [
        "studio",
        "api_v3",
        "bili_studio",
        "douyin_creator",
    ]


def test_gate_closed_keeps_running_page_unchanged(monkeypatch):
    _all_authorized(monkeypatch)
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", False)

    data = registry.list_platforms()
    assert data["implemented_channels"] == 0
    assert data["notice"]
    assert all(not item["ready"] for item in _channel_map(data).values())
    for platform in data["platforms"]:
        if not platform["planned"]:
            assert platform["publish_ready"] is False


def test_gate_open_reaches_four_ready_channels_after_m3(monkeypatch):
    """M3 已移除任务接口闸门：总闸开启且授权齐全时四条通道真的 ready。"""
    _all_authorized(monkeypatch)
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)

    data = registry.list_platforms()
    items = _channel_map(data)
    assert data["implemented_channels"] == 4
    assert set(items) == {"studio", "api_v3", "bili_studio", "douyin_creator"}
    assert all(item["implemented"] is True for item in items.values())
    assert all(item["authorized"] is True for item in items.values())
    assert all(item["ready"] is True for item in items.values())
    assert data["notice"] == ""
    for platform in data["platforms"]:
        if not platform["planned"]:
            assert platform["publish_ready"] is True


def test_gate_is_not_dead_when_m3_lands(monkeypatch):
    """M3 移除闸门后四条通道必须真的 ready，守卫不能是永远 false 的死闸。"""
    _all_authorized(monkeypatch)
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)
    monkeypatch.setattr(channels, "M3_GATE_REASON", "")

    data = registry.list_platforms()
    items = _channel_map(data)
    assert data["implemented_channels"] == 4
    assert all(item["ready"] is True for item in items.values())
    assert data["notice"] == ""
    youtube = next(item for item in data["platforms"] if item["code"] == "youtube")
    assert youtube["publish_ready"] is True
    # 撤销 API 授权不能让整个 YouTube 平台消失（docs/14 §12）
    credentials.revoke_youtube()
    after = _channel_map(registry.list_platforms())
    assert after["api_v3"]["ready"] is False
    assert after["studio"]["ready"] is True
    youtube_after = next(
        item for item in registry.list_platforms()["platforms"] if item["code"] == "youtube"
    )
    assert youtube_after["publish_ready"] is True


def test_smoke_never_uploads_anything(monkeypatch):
    """无凭据时所有自检都只报状态，不起浏览器、不产生作品。"""
    # 抖音通道零配置读平台扫码登录；本机真扫过码时必须隔离，否则会真的起浏览器
    from api.services.publish.channels import douyin_creator

    monkeypatch.setattr(douyin_creator.platform_auth, "get_cookies", lambda *a, **k: "")
    for code in channels.IMPLEMENTATIONS:
        result = channels.smoke(code)
        assert result["channel"] == code
        assert result["ok"] is False


class StubProvider(UploadProvider):
    code = "stub"
    platform = "youtube"

    def __init__(self, readback_value="", item_id="id-1"):
        self.readback_value = readback_value
        self.item_id = item_id
        self.steps = []

    def precheck(self, request):
        self.steps.append("precheck")

    def upload(self, request):
        self.steps.append("upload")
        return UploadResult(platform_item_id=self.item_id)

    def readback(self, request, result):
        self.steps.append("readback")
        return self.readback_value


def test_template_forces_readback_and_unknown_is_failure(tmp_path):
    provider = StubProvider(readback_value="")
    result = provider.run(_request(tmp_path))
    assert provider.steps == ["precheck", "upload", "readback"]
    assert result.actual_visibility == "unknown"
    assert result.verified is False
    assert any("手动确认" in item for item in result.warnings)


def test_template_rejects_missing_platform_item_id(tmp_path):
    with pytest.raises(PublishError) as error:
        StubProvider(item_id="").run(_request(tmp_path))
    assert "没有拿到平台作品 ID" in error.value.message


def test_template_warns_on_visibility_mismatch(tmp_path):
    request = _request(tmp_path)
    request.requested_visibility = "unlisted"
    result = StubProvider(readback_value="私密").run(request)
    assert result.actual_visibility == "private"
    assert any("以平台结果为准" in item for item in result.warnings)


def test_visibility_whitelist_never_guesses():
    assert normalize_visibility("private") == "private"
    assert normalize_visibility("私密") == "private"
    assert normalize_visibility("PUBLIC") == "public"
    assert normalize_visibility("草稿") == "draft"
    for raw in ("", None, 1, "未公开", "something-else", "private-ish"):
        assert normalize_visibility(raw) == "unknown"
