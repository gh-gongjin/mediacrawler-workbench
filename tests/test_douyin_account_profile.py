# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音取数必须打开「用户真正登录的那个 profile」。

扫码登录写进的是账号目录（`cdp_dy__<id>_user_data_dir`），无账号的旧目录
`cdp_dy_user_data_dir` 往往一个人都没登录过。取数路径不跟随默认账号时，
明明登录了也会报「抖音登录状态不可用，请先扫码登录一次」。
"""

import pytest

from api.services import douyin_resolver, platform_auth
from api.services.login_probe import profile_dir

FULL_COOKIES = "sessionid=abc; sid_guard=def; sessionid_ss=ghi"
ACCOUNT_ID = "9e7f157f"


def _record(account_id, cookies=FULL_COOKIES, expired=False):
    return {
        "account_id": account_id,
        "platform": "dy",
        "source": "scan",
        "cookies": "" if expired else cookies,
        "expired": expired,
        "profile_logged_in": True,
    }


def _patch_store(monkeypatch, default_id, records):
    bucket = {"default_account_id": default_id, "accounts": records}
    monkeypatch.setattr(platform_auth, "_read_store", lambda: {"dy": bucket})


def test_default_account_id_follows_healthy_default(monkeypatch):
    _patch_store(
        monkeypatch, ACCOUNT_ID, [_record(ACCOUNT_ID), _record("other")]
    )

    assert platform_auth.default_account_id("dy") == ACCOUNT_ID


def test_default_account_id_falls_back_to_healthy_account(monkeypatch):
    """默认账号失效时别用它 —— 换一个真能用账号的 profile。"""
    _patch_store(
        monkeypatch,
        ACCOUNT_ID,
        [_record(ACCOUNT_ID, expired=True), _record("other")],
    )

    assert platform_auth.default_account_id("dy") == "other"


def test_default_account_id_returns_default_when_all_expired(monkeypatch):
    """全都不健康时仍指向默认账号，让报错说的是用户正在用的那个号。"""
    _patch_store(
        monkeypatch,
        ACCOUNT_ID,
        [_record(ACCOUNT_ID, expired=True), _record("other", expired=True)],
    )

    assert platform_auth.default_account_id("dy") == ACCOUNT_ID


def test_default_account_id_without_default_uses_first(monkeypatch):
    _patch_store(monkeypatch, "", [_record("first"), _record("second")])

    assert platform_auth.default_account_id("dy") == "first"


def test_default_account_id_without_accounts_is_empty(monkeypatch):
    _patch_store(monkeypatch, "", [])

    assert platform_auth.default_account_id("dy") == ""
    assert platform_auth.default_account_id("ks") == ""


def test_profile_dir_follows_default_account(monkeypatch):
    monkeypatch.setattr(
        douyin_resolver, "default_account_id", lambda platform: ACCOUNT_ID
    )

    resolved = douyin_resolver._profile_dir()

    assert resolved == profile_dir("dy", ACCOUNT_ID)
    assert resolved.name == f"cdp_dy__{ACCOUNT_ID}_user_data_dir"


def test_profile_dir_keeps_legacy_dir_without_account(monkeypatch):
    monkeypatch.setattr(douyin_resolver, "default_account_id", lambda platform: "")

    assert douyin_resolver._profile_dir().name == "cdp_dy_user_data_dir"


@pytest.mark.parametrize("name", ["sessionid", "sid_guard", "sessionid_ss"])
def test_has_login_cookie_accepts_any_known_name(name):
    assert douyin_resolver._has_login_cookie({name: "value"}) is True


def test_has_login_cookie_rejects_unrelated_cookies():
    """`csrf_session_id` 之类的名字不算登录证据 —— 子串判断踩过这个坑。"""
    assert douyin_resolver._has_login_cookie({"csrf_session_id": "x"}) is False
    assert douyin_resolver._has_login_cookie({"LOGIN_STATUS": "1"}) is False
    assert douyin_resolver._has_login_cookie({}) is False


class FakePage:
    def __init__(self, local_storage=None, wait_succeeds=False):
        self.value = local_storage
        self.wait_succeeds = wait_succeeds
        self.wait_calls = 0

    async def wait_for_function(self, *_args, **_kwargs):
        self.wait_calls += 1
        if not self.wait_succeeds:
            raise TimeoutError("page never wrote the flag")
        self.value = "1"

    async def evaluate(self, *_args, **_kwargs):
        return self.value


class FakeContext:
    def __init__(self, snapshots):
        self.snapshots = list(snapshots)
        self.cookie_calls = 0

    async def cookies(self):
        index = min(self.cookie_calls, len(self.snapshots) - 1)
        self.cookie_calls += 1
        return [{"name": key, "value": value} for key, value in self.snapshots[index].items()]


@pytest.mark.asyncio
async def test_login_cookies_trusts_cookie_and_skips_waiting():
    page = FakePage(local_storage=None, wait_succeeds=False)
    context = FakeContext([{"sessionid": "s1", "sid_guard": "g"}])

    cookie_dict, cookie_str = await douyin_resolver._login_cookies(page, context)

    assert cookie_dict["sessionid"] == "s1"
    assert "sessionid=s1" in cookie_str
    assert page.wait_calls == 0, "有登录 cookie 就不该再等页面标记"
    assert context.cookie_calls == 1


@pytest.mark.asyncio
async def test_login_cookies_waits_for_late_page_flag():
    """页面 JS 后写标记：等一次，且等完重新取 cookie。"""
    page = FakePage(local_storage=None, wait_succeeds=True)
    context = FakeContext([{}, {"sessionid": "late"}])

    cookie_dict, _ = await douyin_resolver._login_cookies(page, context)

    assert page.wait_calls == 1
    assert context.cookie_calls == 2
    assert cookie_dict["sessionid"] == "late"


@pytest.mark.asyncio
async def test_login_cookies_reports_missing_login():
    page = FakePage(local_storage=None, wait_succeeds=False)
    context = FakeContext([{"csrf_session_id": "x"}])

    with pytest.raises(douyin_resolver.ResolverUnavailable) as exc_info:
        await douyin_resolver._login_cookies(page, context)

    assert "请先扫码登录" in str(exc_info.value)
