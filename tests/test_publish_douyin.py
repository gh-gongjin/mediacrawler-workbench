# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音发布通道的离线断言。

不访问抖音：浏览器会话、页面步骤与读回全部替换成本地假实现，只验证
「零配置只读登录」「发布后必须读回」「未知可见性不算成功」这几条契约。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from api.services.publish import channels, credentials, registry
from api.services.publish.base import PublishError
from api.services.publish.channels import douyin_creator as dy
from api.services.publish.channels.base import UploadRequest


def _request(tmp_path: Path, **extra) -> UploadRequest:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"fake-video")
    base = {
        "platform": "douyin",
        "channel": "douyin_creator",
        "work_id": "work-1",
        "file_path": str(path),
        "title": "测试视频",
        "requested_visibility": "private",
    }
    base.update(extra)
    return UploadRequest(**base)


class FakePage:
    url = dy.UPLOAD_URL

    def goto(self, *_args, **_kwargs) -> None:
        return None

    def wait_for_timeout(self, _ms: int) -> None:
        return None


class FakeSession:
    def __init__(self, responses=None):
        self.page = FakePage()
        self.create_responses = list(responses or [])
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _stub_steps(monkeypatch, session: FakeSession, created: dict, managed=("", "仅自己可见")):
    monkeypatch.setattr(dy, "open_session", lambda request: session)
    monkeypatch.setattr(dy, "cookie_pairs", lambda account_id="": [{"name": "sessionid"}])
    for name in ("select_file", "fill_metadata", "choose_visibility", "click_publish"):
        monkeypatch.setattr(dy, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(dy, "wait_editor", lambda page, timeout_ms=0: True)
    monkeypatch.setattr(dy, "wait_upload_finished", lambda page, timeout_ms=0: True)
    monkeypatch.setattr(dy, "wait_create_response", lambda sess, timeout_ms=0: created)
    monkeypatch.setattr(dy, "read_manage_row", lambda page, title, timeout_ms=0: managed)


def test_success_reads_item_id_and_visibility(tmp_path, monkeypatch):
    session = FakeSession()
    _stub_steps(
        monkeypatch,
        session,
        {"status_code": 0, "item_id": "7400000000000000001"},
        ("", "仅自己可见"),
    )

    result = dy.DouyinCreatorProvider().run(_request(tmp_path))

    assert result.platform_item_id == "7400000000000000001"
    assert result.platform_url == "https://www.douyin.com/video/7400000000000000001"
    assert result.actual_visibility == "private"
    assert result.verified is True
    assert session.closed is True


def test_unknown_visibility_is_not_a_success(tmp_path, monkeypatch):
    session = FakeSession()
    _stub_steps(monkeypatch, session, {"status_code": 0, "item_id": "7400000000000000002"}, ("", ""))

    result = dy.DouyinCreatorProvider().run(_request(tmp_path))

    assert result.platform_item_id
    assert result.actual_visibility == "unknown"
    assert result.verified is False
    assert any("手动确认" in item for item in result.warnings)


def test_create_response_without_item_id_is_rejected(tmp_path, monkeypatch):
    session = FakeSession()
    _stub_steps(monkeypatch, session, {"status_code": 8, "status_msg": "审核驳回"})

    with pytest.raises(PublishError) as error:
        dy.DouyinCreatorProvider().run(_request(tmp_path))
    assert "拒绝了这次发布" in error.value.message
    assert "审核驳回" in error.value.detail
    assert session.closed is True


def test_precheck_requires_login_cookie(tmp_path, monkeypatch):
    monkeypatch.setattr(dy, "cookie_pairs", lambda account_id="": [])

    with pytest.raises(PublishError) as error:
        dy.DouyinCreatorProvider().precheck(_request(tmp_path))
    assert "扫码登录抖音" in error.value.message


def test_precheck_rejects_unsupported_visibility(tmp_path, monkeypatch):
    monkeypatch.setattr(dy, "cookie_pairs", lambda account_id="": [{"name": "sessionid"}])

    with pytest.raises(PublishError) as error:
        dy.DouyinCreatorProvider().precheck(_request(tmp_path, requested_visibility="draft"))
    assert "不支持该可见性" in error.value.message


def test_precheck_rejects_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(dy, "cookie_pairs", lambda account_id="": [{"name": "sessionid"}])
    request = _request(tmp_path)
    request.file_path = str(tmp_path / "gone.mp4")

    with pytest.raises(PublishError) as error:
        dy.DouyinCreatorProvider().precheck(request)
    assert error.value.status_code == 404


def test_extract_item_id_never_invents_a_value():
    assert dy.extract_item_id({"item_id": "7"}) == "7"
    assert dy.extract_item_id({"data": {"aweme_id": "8"}}) == "8"
    assert dy.extract_item_id({"status_code": 0}) == ""
    assert dy.extract_item_id({"item_id": "0"}) == ""
    assert dy.extract_item_id({"item_id": 0}) == ""
    assert dy.extract_item_id("nope") == ""


class FakeRow:
    def __init__(self, text: str):
        self.text = text

    def inner_text(self) -> str:
        return self.text


class FakeLocator:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class FakeManagePage:
    def __init__(self, rows):
        self.rows = rows

    def locator(self, selector):
        return FakeLocator(self.rows if selector == dy.MANAGE_ROW_SELECTORS[0] else [])


def test_read_manage_row_matches_title_and_label():
    page = FakeManagePage(
        [
            FakeRow("别的作品 公开"),
            FakeRow("测试视频 审核中 仅自己可见 /video/7400000000000000003"),
        ]
    )

    assert dy.read_manage_row(page, "测试视频", timeout_ms=0) == (
        "7400000000000000003",
        "仅自己可见",
    )


def test_read_manage_row_returns_unknown_when_label_missing():
    page = FakeManagePage([FakeRow("测试视频 审核中")])

    assert dy.read_manage_row(page, "测试视频", timeout_ms=0) == ("", "")


def test_cookie_pairs_follow_default_account(monkeypatch):
    seen = {}

    def fake_get_cookies(platform, account_id=""):
        seen["platform"] = platform
        seen["account_id"] = account_id
        return "sessionid=abc; sid_guard=xyz"

    monkeypatch.setattr(dy.platform_auth, "get_cookies", fake_get_cookies)
    monkeypatch.setattr(dy.platform_auth, "default_account_id", lambda platform: "acct-1")

    pairs = dy.cookie_pairs("")

    assert seen == {"platform": "dy", "account_id": "acct-1"}
    assert {item["domain"] for item in pairs} == {".douyin.com"}
    assert {item["name"] for item in pairs} == {"sessionid", "sid_guard"}


def test_cookie_pairs_drop_device_fingerprint_cookies(monkeypatch):
    """设备指纹 Cookie 与扫描浏览器绑定，搬进发布 profile 会触发风控拦截页。"""
    monkeypatch.setattr(
        dy.platform_auth,
        "get_cookies",
        lambda platform, account_id="": (
            "sessionid=abc; sid_guard=xyz; ttwid=t; "
            "bd_ticket_guard_client_data=bad; __security_mc_1_s_sdk_cert=bad; "
            "s_v_web_id=verify_bad; fpk1=bad"
        ),
    )

    names = {item["name"] for item in dy.cookie_pairs("acct-1")}

    assert names == {"sessionid", "sid_guard", "ttwid"}


def test_risk_page_detection_uses_on_page_text():
    assert dy.looks_like_risk_page({"text": "页面暂时无法打开 为保护账号安全，请刷新重试"}) is True
    assert dy.looks_like_risk_page({"excerpt": "<div>为保护账号安全</div>"}) is True
    assert dy.looks_like_risk_page({"text": "发布视频 发布图文"}) is False
    assert dy.looks_like_risk_page({}) is False


class _EmptyLocator:
    first = None

    def __init__(self):
        self.first = self

    def count(self) -> int:
        return 0

    def all(self):
        return []

    def inner_text(self) -> str:
        return ""


class FakeOption:
    """模拟「谁可以看」的 label[data-checked]：点一次，读一次状态。"""

    def __init__(self, states):
        self._states = list(states)
        self.clicks = 0

    def click(self) -> None:
        self.clicks += 1

    def get_attribute(self, name):
        if name != "data-checked" or not self._states:
            return None
        return self._states.pop(0) if len(self._states) > 1 else self._states[0]


class FakeSettingsPage:
    """记录滚动动作：发布设置区只有滚到底才渲染，先滚再找是硬要求。"""

    title = "抖音创作者中心"
    url = dy.UPLOAD_URL

    def __init__(self):
        self.ops = []
        self.mouse = self

    def evaluate(self, script):
        self.ops.append("scrollTo")
        return 0

    def wheel(self, *_args):
        self.ops.append("wheel")

    def wait_for_timeout(self, _ms: int) -> None:
        return None

    def locator(self, _selector):
        return _EmptyLocator()

    def content(self) -> str:
        return ""


def test_choose_visibility_scrolls_before_picking(monkeypatch):
    page = FakeSettingsPage()
    option = FakeOption(["true"])

    def fake_wait(page, key, timeout):
        page.ops.append(f"wait:{key}")
        return option

    monkeypatch.setattr(dy, "_wait_visible", fake_wait)

    dy.choose_visibility(page, "private")

    assert option.clicks == 1
    assert page.ops[0] == "scrollTo"
    assert "wait:private" in page.ops


def test_choose_visibility_fails_when_click_does_not_stick(monkeypatch):
    monkeypatch.setattr(dy, "VISIBILITY_CONFIRM_MS", 100)
    page = FakeSettingsPage()
    option = FakeOption(["false"])
    monkeypatch.setattr(dy, "_wait_visible", lambda page, key, timeout: option)

    with pytest.raises(PublishError) as error:
        dy.choose_visibility(page, "public")
    assert "没有生效" in error.value.message
    assert option.clicks == 1


def test_choose_visibility_reports_missing_option_evidence(monkeypatch):
    page = FakeSettingsPage()
    monkeypatch.setattr(dy, "_wait_visible", lambda page, key, timeout: None)

    with pytest.raises(PublishError) as error:
        dy.choose_visibility(page, "private")
    assert "选择可见性失败" in error.value.message
    assert "可见性选项=无" in error.value.detail


def test_douyin_status_never_reports_authorized_when_expired():
    saved = credentials.douyin_status(
        {"platform": "dy", "configured": True, "state": "saved", "name": "扫码账号", "checked_at": "x"}
    )
    assert saved["authorized"] is True
    assert saved["source"] == "platform_auth:dy"

    expired = credentials.douyin_status(
        {"platform": "dy", "configured": True, "state": "expired", "name": "扫码账号"}
    )
    assert expired["authorized"] is False
    assert "重新扫码" in expired["note"]


def test_registry_douyin_ready_follows_platform_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(channels, "PUBLISH_ENABLED", True)
    monkeypatch.setattr(credentials, "store_path", lambda: tmp_path / "publish_credentials.json")
    monkeypatch.setattr(
        registry.platform_auth,
        "list_platforms",
        lambda: [
            {"platform": "dy", "configured": True, "state": "saved", "name": "dy", "checked_at": "x"}
        ],
    )

    data = registry.list_platforms()
    douyin = next(item for item in data["platforms"] if item["code"] == "douyin")
    assert douyin["publish_ready"] is True
    assert douyin["channels"][0]["ready"] is True
    assert douyin["channels"][0]["code"] == "douyin_creator"

    monkeypatch.setattr(registry.platform_auth, "list_platforms", lambda: [])
    missing = next(
        item for item in registry.list_platforms()["platforms"] if item["code"] == "douyin"
    )
    assert missing["publish_ready"] is False
    assert "扫码登录抖音" in missing["unavailable_reason"]
