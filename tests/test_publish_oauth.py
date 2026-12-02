# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M1：loopback 回环 OAuth 的 state / PKCE / 回调与端口约束。"""

from __future__ import annotations

import base64
import hashlib
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from api.services.publish import credentials, oauth
from api.services.publish.base import PublishError


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    target = tmp_path / ".runtime" / "publish_credentials.json"
    monkeypatch.setattr(credentials, "store_path", lambda: target)
    monkeypatch.setattr(oauth.webbrowser, "open", lambda *args, **kwargs: True)


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self.content = b"{}"
        self._payload = payload

    def json(self):
        return self._payload


def _seed(flow: oauth.OAuthFlow, state: str = "state-abc") -> None:
    now = datetime.now(timezone.utc)
    flow._session = {
        "state": state,
        "verifier": "verifier-abc",
        "client_id": "client-id-123456",
        "client_secret": "secret-abcdefgh",
        "redirect_uri": "http://127.0.0.1:1/callback",
        "port": 1,
        "status": "pending",
        "message": "",
        "account_name": "",
        "created_at_dt": now,
        "expires_at_dt": now + timedelta(seconds=300),
        "server": None,
        "timer": None,
        "thread": None,
        "auth_url": "",
    }


def test_pkce_challenge_is_s256_of_verifier():
    verifier, challenge = oauth.make_pkce()

    assert 43 <= len(verifier) <= 128
    assert "=" not in challenge
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    assert challenge == expected


def test_state_is_unique():
    assert oauth.make_state() != oauth.make_state()


def test_auth_url_carries_offline_pkce_and_loopback_redirect():
    url = oauth.build_auth_url(
        "client-id-123456", "http://127.0.0.1:45678/callback", "state-abc", "challenge-xyz"
    )
    parsed = urllib.parse.urlparse(url)
    query = {key: value[0] for key, value in urllib.parse.parse_qs(parsed.query).items()}

    assert parsed.netloc == "accounts.google.com"
    assert query["access_type"] == "offline"       # 没有它拿不到 refresh_token
    assert query["prompt"] == "consent"
    assert query["code_challenge_method"] == "S256"
    assert query["code_challenge"] == "challenge-xyz"
    assert query["state"] == "state-abc"
    assert "youtube.upload" in query["scope"]
    assert "youtube.force-ssl" in query["scope"]
    assert query["redirect_uri"].startswith("http://127.0.0.1:")
    # 回调绝不能挂到主服务的 /api/* 下（docs/14 §11 陷阱 1）
    assert "/api/" not in query["redirect_uri"]


def test_exchange_code_posts_pkce_verifier(monkeypatch):
    captured = {}

    def fake_post(url, data=None, **kwargs):
        captured.update({"url": url, "data": data})
        return _FakeResponse(200, {"access_token": "at", "refresh_token": "rt"})

    monkeypatch.setattr(oauth.httpx, "post", fake_post)

    result = oauth.exchange_code("code-1", "verifier-abc", "cid", "sec", "http://127.0.0.1:1/callback")

    assert result["access_token"] == "at"
    assert captured["data"]["code_verifier"] == "verifier-abc"
    assert captured["data"]["grant_type"] == "authorization_code"
    assert captured["data"]["redirect_uri"] == "http://127.0.0.1:1/callback"


def test_exchange_code_http_error_becomes_publish_error(monkeypatch):
    monkeypatch.setattr(
        oauth.httpx,
        "post",
        lambda *args, **kwargs: _FakeResponse(400, {"error": "invalid_grant"}),
    )
    with pytest.raises(PublishError) as exc:
        oauth.exchange_code("code", "verifier", "cid", "sec", "http://127.0.0.1:1/callback")
    assert "invalid_grant" in exc.value.detail


def test_callback_rejects_mismatched_state_without_exchanging(monkeypatch):
    called = []
    monkeypatch.setattr(oauth, "exchange_code", lambda *args: called.append(1))
    flow = oauth.OAuthFlow()
    _seed(flow)

    ok, message = flow.handle_callback({"state": "wrong", "code": "code-1"})

    assert ok is False
    assert "state" in message
    assert called == []
    assert flow.status()["status"] == "failed"


def test_callback_success_persists_tokens_and_reports_status(monkeypatch):
    monkeypatch.setattr(
        oauth,
        "exchange_code",
        lambda *args: {
            "refresh_token": "refresh-new",
            "access_token": "access-new",
            "expires_in": 3600,
            "scope": "youtube.upload",
        },
    )
    monkeypatch.setattr(oauth, "fetch_account_info", lambda token: ("MediaCrawlerStudio", "UC123"))
    flow = oauth.OAuthFlow()
    _seed(flow)

    ok, _ = flow.handle_callback({"state": "state-abc", "code": "code-1"})

    assert ok is True
    assert flow.status()["status"] == "succeeded"
    assert flow.status()["account_name"] == "MediaCrawlerStudio"
    store = credentials._read()
    assert store["youtube"]["refresh_token"] == "refresh-new"
    assert store["youtube"]["channel_id"] == "UC123"


def test_loopback_server_round_trip_without_external_network(monkeypatch):
    """真起一个只绑 127.0.0.1 的临时 server，走完整回调，不碰 Google 域名。"""
    credentials.save_youtube_client("client-id-123456", "secret-abcdefgh")
    monkeypatch.setattr(
        oauth,
        "exchange_code",
        lambda *args: {
            "refresh_token": "refresh-loopback",
            "access_token": "access-loopback",
            "expires_in": 3600,
        },
    )
    monkeypatch.setattr(oauth, "fetch_account_info", lambda token: ("", ""))

    flow = oauth.OAuthFlow()
    try:
        started = flow.start()
        assert started["port"] > 0
        assert started["redirect_uri"].startswith("http://127.0.0.1:")
        assert "/api/" not in started["redirect_uri"]
        assert flow.status()["status"] == "pending"

        callback = (
            f"http://127.0.0.1:{started['port']}/callback"
            f"?code=fake-code&state={urllib.parse.quote(started['state'])}"
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(callback, timeout=10) as response:
            assert response.status == 200
            assert "授权完成" in response.read().decode("utf-8")

        assert flow.status()["status"] == "succeeded"
        assert credentials._read()["youtube"]["refresh_token"] == "refresh-loopback"
    finally:
        flow.shutdown_server()


def test_start_requires_cloud_project_credentials():
    flow = oauth.OAuthFlow()
    with pytest.raises(PublishError) as exc:
        flow.start()
    assert "Cloud 项目" in exc.value.message
