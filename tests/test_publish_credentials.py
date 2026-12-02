# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M1：发布凭据独立 store、掩码、撤销与刷新失败不覆盖。"""

from __future__ import annotations

from pathlib import Path

import pytest

from api.services.publish import credentials
from api.services.publish.base import PublishError


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    target = tmp_path / ".runtime" / "publish_credentials.json"
    monkeypatch.setattr(credentials, "store_path", lambda: target)
    return target


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self.content = b"{}"
        self._payload = payload

    def json(self):
        return self._payload


def _seed_tokens():
    credentials.save_youtube_client("client-id-123456", "secret-abcdefgh")
    credentials.save_youtube_tokens(
        {
            "refresh_token": "refresh-original",
            "access_token": "access-old",
            "expires_in": 3600,
            "scope": "youtube.upload",
        }
    )


def test_store_is_physically_separate_and_has_no_studio_section(isolated_store):
    assert isolated_store.name == "publish_credentials.json"
    assert isolated_store != Path("platform_auth.json")
    raw = credentials._read()
    assert set(raw) == {"version", "youtube", "bilibili"}
    # Studio 通道零配置：这个 store 里不该出现任何 studio 字段
    assert "studio" not in raw
    assert not any("studio" in key.lower() for key in raw["youtube"])


def test_client_and_tokens_never_echo_secrets():
    _seed_tokens()
    status = credentials.youtube_status()
    text = str(status)

    assert status["authorized"] is True
    assert status["state"] == "saved"
    assert "secret-abcdefgh" not in text
    assert "refresh-original" not in text
    assert "access-old" not in text
    assert status["masked_client_id"] == credentials.mask_secret("client-id-123456")
    assert status["quota"]["limit"] == 100


def test_changing_cloud_project_invalidates_old_tokens():
    _seed_tokens()
    credentials.save_youtube_client("another-client-999", "another-secret-999")

    status = credentials.youtube_status()
    assert status["authorized"] is False
    assert status["state"] == "incomplete"
    assert credentials.youtube_client()["client_id"] == "another-client-999"


def test_masked_secret_echo_does_not_overwrite_or_clear_tokens():
    """页面回显的圆点不是凭据：点保存必须沿用已存 secret，且不清 refresh_token。"""
    _seed_tokens()

    credentials.save_youtube_client("client-id-123456", "•••••••••")

    raw = credentials._read()["youtube"]
    assert raw["client_secret"] == "secret-abcdefgh"
    assert raw["refresh_token"] == "refresh-original"
    assert credentials.youtube_status()["authorized"] is True


def test_rotating_secret_alone_keeps_refresh_token():
    """只换 secret 不代表换项目，旧 refresh_token 不能被清掉。"""
    _seed_tokens()

    credentials.save_youtube_client("client-id-123456", "rotated-secret-value")

    raw = credentials._read()["youtube"]
    assert raw["client_secret"] == "rotated-secret-value"
    assert raw["refresh_token"] == "refresh-original"


def test_revoke_clears_api_token_but_leaves_studio_login():
    _seed_tokens()
    result = credentials.revoke_youtube()

    assert result["ok"] is True
    assert result["authorization"]["authorized"] is False
    assert credentials._read()["youtube"]["refresh_token"] == ""
    assert credentials._read()["youtube"]["access_token"] == ""
    # Cloud 项目凭据保留，方便直接重新授权；不连带清掉
    assert credentials.youtube_client()["client_id"] == "client-id-123456"
    # Studio 走 platform_auth，撤销任何 api_v3 凭据都不改变它的登录态
    studio = credentials.studio_status(
        {"platform": "yt", "state": "saved", "configured": True, "name": "默认账号"}
    )
    assert studio["authorized"] is True
    assert studio["source"] == "platform_auth:yt"


def test_bilibili_requires_both_sessdata_and_bili_jct(monkeypatch):
    # 隔离平台配置：本例只验证「发布设置里手动存的那份」的口径
    monkeypatch.setattr(credentials.platform_auth, "get_cookies", lambda *a, **k: "")
    missing = credentials.bilibili_status()
    assert missing["authorized"] is False
    assert missing["state"] == "missing"

    incomplete = credentials.save_bilibili_cookies("SESSDATA=abc; DedeUserID=7")
    assert incomplete["authorized"] is False
    assert incomplete["state"] == "incomplete"
    assert "bili_jct" in incomplete["note"]

    full = credentials.save_bilibili_cookies("SESSDATA=abc; bili_jct=xyz; DedeUserID=7")
    assert full["authorized"] is True
    assert "xyz" not in str(full)


def test_bilibili_reuses_platform_scan_login(monkeypatch):
    """扫过码就不必再粘 Cookie：发布凭据为空时直接读平台配置的登录态。"""
    monkeypatch.setattr(
        credentials.platform_auth,
        "get_cookies",
        lambda *a, **k: "SESSDATA=scan-sess; bili_jct=scan-jct; DedeUserID=42",
    )
    status = credentials.bilibili_status()
    assert status["authorized"] is True
    assert status["state"] == "saved"
    assert status["account_name"] == "42"
    assert "平台配置" in status["note"]
    assert "scan-sess" not in str(status)

    values = credentials.bilibili_credentials()
    assert values["bili_jct"] == "scan-jct"
    assert values["dede_user_id"] == "42"


def test_email_as_client_id_is_rejected_without_wiping_token():
    """把邮箱填进 Client ID 时必须报错：不能借「换项目」把已授权的 token 清掉。"""
    _seed_tokens()
    before = credentials._read()["youtube"]

    with pytest.raises(PublishError) as error:
        credentials.save_youtube_client("gj597345445@gmail.com", "secret-abcdefgh")
    assert "邮箱" in str(error.value.message) + str(error.value.detail)

    after = credentials._read()["youtube"]
    assert after["client_id"] == before["client_id"]
    assert after["refresh_token"] == before["refresh_token"]


def test_blank_client_fields_keep_saved_values():
    """输入框留空=沿用已存值，不是清空。"""
    _seed_tokens()

    credentials.save_youtube_client("", "")

    store = credentials._read()["youtube"]
    assert store["client_id"] == "client-id-123456"
    assert store["refresh_token"] == "refresh-original"


def test_switching_cloud_project_backs_up_old_credentials():
    _seed_tokens()

    credentials.save_youtube_client("999999999999-newclient.apps.googleusercontent.com", "secret-abcdefgh")

    store = credentials._read()["youtube"]
    assert store["refresh_token"] == ""
    backup = credentials.store_path().with_name("publish_credentials.bak.json")
    assert backup.exists()
    assert "refresh-original" in backup.read_text(encoding="utf-8")


def test_refresh_failure_keeps_refresh_token(monkeypatch):
    _seed_tokens()
    monkeypatch.setattr(
        credentials.httpx,
        "post",
        lambda *args, **kwargs: _FakeResponse(400, {"error": "invalid_grant"}),
    )

    with pytest.raises(PublishError) as exc:
        credentials.refresh_access_token()

    assert "重新授权" in exc.value.message
    store = credentials._read()
    assert store["youtube"]["refresh_token"] == "refresh-original"
    assert store["youtube"]["token_state"] == "expired"
    assert credentials.youtube_status()["state"] == "expired"


def test_refresh_success_only_rotates_access_token(monkeypatch):
    _seed_tokens()
    monkeypatch.setattr(
        credentials.httpx,
        "post",
        lambda *args, **kwargs: _FakeResponse(
            200, {"access_token": "access-new", "expires_in": 3600}
        ),
    )

    token = credentials.refresh_access_token()

    assert token == "access-new"
    store = credentials._read()
    assert store["youtube"]["access_token"] == "access-new"
    assert store["youtube"]["refresh_token"] == "refresh-original"
    assert store["youtube"]["token_state"] == "valid"


def test_bump_quota_counts_uploads():
    first = credentials.bump_upload_quota()
    second = credentials.bump_upload_quota()

    assert first["used"] == 1
    assert second["used"] == 2
    assert first["limit"] == 100
    assert second["reset_at"]


def test_unknown_credential_source_is_never_authorized():
    status = credentials.authorization_for("somewhere:unknown")
    assert status["authorized"] is False
    assert "未知" in status["note"]


def test_proxy_for_bypasses_loopback_and_uses_configured_proxy(monkeypatch):
    monkeypatch.setattr(
        credentials.download_settings,
        "get",
        lambda: {"proxy": "http://127.0.0.1:7897"},
    )

    assert credentials.proxy_for("https://oauth2.googleapis.com/token") == "http://127.0.0.1:7897"
    assert credentials.proxy_for("https://www.googleapis.com/youtube/v3/videos") == "http://127.0.0.1:7897"
    # 离线测试用的本机回环地址必须直连，不能被强制塞进代理
    assert credentials.proxy_for("http://127.0.0.1:12345/session/1") is None
    assert credentials.proxy_for("http://localhost:1/x") is None


def test_refresh_request_carries_proxy(monkeypatch):
    _seed_tokens()
    monkeypatch.setattr(
        credentials.download_settings,
        "get",
        lambda: {"proxy": "http://127.0.0.1:7897"},
    )
    captured: dict = {}

    def _fake_post(url, **kwargs):
        captured.update(kwargs)
        return _FakeResponse(200, {"access_token": "access-new", "expires_in": 3600})

    monkeypatch.setattr(credentials.httpx, "post", _fake_post)

    credentials.refresh_access_token()

    assert captured.get("proxy") == "http://127.0.0.1:7897"
