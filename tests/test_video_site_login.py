# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""视频站登录态探测的回归测试。

视频站的登录态不在 ``platform_auth`` 的账号里，而是落在嗅探/下载用的
Chromium profile 里。这里用临时 sqlite 造一个 Cookies 库，只验证判定逻辑：
不启动浏览器、不发网络请求。
"""

from __future__ import annotations

import json
import sqlite3
import time

import pytest

import paths
from api.services import platform_auth, video_site_login


def _chrome_us(offset_seconds: float = 0) -> int:
    return int((time.time() + 11644473600 + offset_seconds) * 1_000_000)


def _write_cookies(profile, rows) -> None:
    """在 profile/Default/Network/Cookies 里建一张最小 schema 的表。"""
    db_dir = profile / "Default" / "Network"
    db_dir.mkdir(parents=True, exist_ok=True)
    db = db_dir / "Cookies"
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "CREATE TABLE cookies (host_key TEXT, name TEXT, expires_utc INTEGER)"
        )
        conn.executemany("INSERT INTO cookies VALUES (?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def browser_env(tmp_path, monkeypatch):
    """把运行目录与浏览器数据目录都换成临时目录。"""
    runtime = tmp_path / ".runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    browser_data = tmp_path / "browser_data"
    browser_data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(paths, "BROWSER_DATA_DIR", browser_data)
    return browser_data


@pytest.fixture
def profile(browser_env):
    profile_dir = browser_env / "link_download_user_data_dir"
    profile_dir.mkdir(parents=True, exist_ok=True)
    return profile_dir


def test_catalog_lists_all_video_sites():
    """平台配置的视频站分组要能列全 7 个站，B 站继续留在自媒体分组。"""
    catalog = platform_auth.PLATFORM_CATALOG
    video = [name for name, meta in catalog.items() if meta["group"] == "video_site"]

    assert set(video) == {"qq", "youku", "iqiyi", "mgtv", "migu", "sohu", "hongguo"}
    assert catalog["bili"]["group"] == "domestic"


def test_list_platforms_overlays_video_login_state(browser_env, profile):
    """列表接口把视频站的真实登录状态覆盖到条目上，不再按账号 Cookie 判断。"""
    _write_cookies(profile, [("v.qq.com", "qq_openid", _chrome_us(3600))])

    entries = {item["platform"]: item for item in platform_auth.list_platforms()}
    qq = entries["qq"]

    assert qq["state"] == "missing"
    assert qq["configured"] is False
    assert qq["login_method"] == "browser"
    assert qq["supports_browser_login"] is True
    assert qq["login_url"] == "https://v.qq.com/"
    assert qq["accounts"] == []

    assert entries["hongguo"]["state"] == "not_required"
    assert entries["hongguo"]["supports_browser_login"] is False


def test_known_marker_means_logged_in(browser_env, profile):
    """优酷官方登记的登录 Cookie 在有效期内 → saved。"""
    _write_cookies(profile, [("youku.com", "P_sck", _chrome_us(3600))])

    result = video_site_login.check("youku")

    assert result["state"] == "saved"
    assert result["source"] == "browser"
    assert result["profile_logged_in"] is True


def test_youku_guest_cookies_are_not_login(browser_env, profile):
    """游客会话同样下发这些 Cookie（含 ctoken），单独出现不能报已登录。"""
    _write_cookies(
        profile,
        [
            ("youku.com", "ctoken", _chrome_us(86400)),
            ("youku.com", "P_gck", _chrome_us(86400)),
            ("youku.com", "disrd", _chrome_us(86400)),
            ("youku.com", "__puus", _chrome_us(86400)),
            ("youku.com", "login_index", _chrome_us(86400)),
        ],
    )

    result = video_site_login.check("youku")

    assert result["state"] == "missing"
    assert result["profile_logged_in"] is False


def test_stale_guest_markers_are_dropped(browser_env, profile):
    """旧版本把游客 Cookie 学成了标记：改判据后要作废，不能继续判登录。"""
    store_path = paths.RUNTIME_DIR / "video_site_login.json"
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text(
        json.dumps({"youku": {"markers": ["P_gck", "__puus"], "state": "saved"}}),
        "utf-8",
    )
    _write_cookies(profile, [("youku.com", "P_gck", _chrome_us(3600))])

    result = video_site_login.check("youku")

    assert result["state"] == "missing"
    store = json.loads(store_path.read_text("utf-8"))
    assert "P_gck" not in (store["youku"].get("markers") or [])


def test_legacy_false_positive_is_not_reported_as_expired(browser_env, profile):
    """旧判据留下的「登录过」要作废：游客态报 missing，而不是「登录已过期」。"""
    store_path = paths.RUNTIME_DIR / "video_site_login.json"
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text(
        json.dumps(
            {"youku": {"state": "saved", "ever_logged_in": True, "checked_at": ""}}
        ),
        "utf-8",
    )
    _write_cookies(profile, [("youku.com", "P_gck", _chrome_us(3600))])

    result = video_site_login.check("youku")

    assert result["state"] == "missing"
    assert result["ever_logged_in"] is False
    store = json.loads(store_path.read_text("utf-8"))
    assert store["youku"]["ever_logged_in"] is False
    assert store["youku"]["criteria"] == sorted(video_site_login.YOUKU_LOGIN_COOKIES)


def test_live_login_marks_saved_while_db_locked(browser_env, profile, monkeypatch):
    """登录窗口占着 Cookies 库时，浏览器内存里的 Cookie 也要能确认登录。"""
    _write_cookies(profile, [("youku.com", "P_gck", _chrome_us(3600))])
    assert video_site_login.check("youku")["state"] == "missing"

    video_site_login.record_live_login("youku", "P_sck")
    assert video_site_login.public("youku")["state"] == "saved"

    monkeypatch.setattr(video_site_login, "_read_cookie_rows", lambda path: None)
    result = video_site_login.check("youku")

    assert result["state"] == "saved"
    assert result["profile_logged_in"] is None


def test_live_login_ignores_guest_marker(browser_env, profile):
    _write_cookies(profile, [("youku.com", "P_gck", _chrome_us(3600))])

    video_site_login.record_live_login("youku", "P_gck")

    assert video_site_login.public("youku")["state"] == "missing"


def test_live_confirmation_does_not_linger(browser_env, profile, monkeypatch):
    _write_cookies(profile, [("youku.com", "P_gck", _chrome_us(3600))])
    video_site_login.record_live_login("youku", "P_sck")
    monkeypatch.setattr(video_site_login, "LIVE_LOGIN_TTL", -1)

    assert video_site_login.check("youku")["state"] == "expired"


def test_stale_expired_verdict_is_dropped_when_db_unreadable(browser_env, profile, monkeypatch):
    """旧版本按游客 Cookie 留下的 expired，不能因为库被占用就一直沿用。"""
    _write_cookies(profile, [("youku.com", "P_gck", _chrome_us(3600))])
    store = video_site_login._read_store()
    store["youku"] = {
        "state": "expired",
        "ever_logged_in": True,
        "criteria": sorted(video_site_login.YOUKU_LOGIN_COOKIES),
        "markers": [],
    }
    video_site_login._write_store(store)
    monkeypatch.setattr(video_site_login, "_read_cookie_rows", lambda path: None)

    assert video_site_login.check("youku")["state"] == "missing"


def test_real_expired_is_kept_when_db_unreadable(browser_env, profile, monkeypatch):
    _write_cookies(profile, [("youku.com", "P_sck", _chrome_us(-60))])
    store = video_site_login._read_store()
    store["youku"] = {
        "state": "expired",
        "ever_logged_in": True,
        "last_marker": "P_sck",
        "criteria": sorted(video_site_login.YOUKU_LOGIN_COOKIES),
        "markers": ["P_sck"],
    }
    video_site_login._write_store(store)
    monkeypatch.setattr(video_site_login, "_read_cookie_rows", lambda path: None)

    assert video_site_login.check("youku")["state"] == "expired"


def test_expired_marker_is_not_logged_in(browser_env, profile):
    """Cookie 已过期（expires_utc 早于现在）不能再算登录。"""
    _write_cookies(
        profile, [("youku.com", "P_sck", _chrome_us(-3600))]
    )

    result = video_site_login.check("youku")

    assert result["state"] == "missing"
    assert result["profile_logged_in"] is False


def test_marker_disappearing_after_login_reports_expired(browser_env, profile):
    """登录过一次、之后标记消失 → expired，而不是回到 missing。"""
    _write_cookies(profile, [("youku.com", "P_sck", _chrome_us(3600))])
    assert video_site_login.check("youku")["state"] == "saved"

    (profile / "Default" / "Network" / "Cookies").unlink()

    result = video_site_login.check("youku")
    assert result["state"] == "expired"
    assert video_site_login.public("youku")["expired_reason"] == ""


def test_baseline_learns_cookies_written_by_login(browser_env, profile):
    """没有已知标记的站点：打开登录窗口前记基线，登录后新增的 Cookie 变成标记。"""
    _write_cookies(profile, [("iqiyi.com", "P00001", _chrome_us(3600))])

    video_site_login.mark_opened("iqiyi")
    assert video_site_login.check("iqiyi")["state"] == "missing"

    # 登录过程往同一个库里追加了新的登录 Cookie
    conn = sqlite3.connect(profile / "Default" / "Network" / "Cookies")
    try:
        conn.execute(
            "INSERT INTO cookies VALUES (?, ?, ?)",
            ("passport.iqiyi.com", "P00003", _chrome_us(86400)),
        )
        conn.commit()
    finally:
        conn.close()

    result = video_site_login.check("iqiyi")
    assert result["state"] == "saved"

    store = json.loads((paths.RUNTIME_DIR / "video_site_login.json").read_text("utf-8"))
    assert "P00003" in store["iqiyi"]["markers"]
    # 基线用完即弃，避免下次把日常浏览的 Cookie 又当成登录标记
    assert "baseline" not in store["iqiyi"]


def test_stale_baseline_is_discarded(browser_env, profile, monkeypatch):
    """超过有效期的基线不再参与学习，只清掉。"""
    monkeypatch.setattr(video_site_login, "BASELINE_TTL", -1)
    _write_cookies(profile, [("iqiyi.com", "P00003", _chrome_us(3600))])

    video_site_login.mark_opened("iqiyi")
    result = video_site_login.check("iqiyi")

    assert result["state"] == "missing"
    store = json.loads((paths.RUNTIME_DIR / "video_site_login.json").read_text("utf-8"))
    assert "baseline" not in store["iqiyi"]
    assert "P00003" not in (store["iqiyi"].get("markers") or [])


def test_hongguo_needs_no_login(browser_env):
    """红果走匿名协议客户端，永远报 not_required。"""
    result = video_site_login.public("hongguo")

    assert result["state"] == "not_required"
    assert result["login_method"] == "none"
    assert result["supports_browser_login"] is False


def test_platform_for_url_maps_login_pages():
    assert video_site_login.platform_for_url("https://v.qq.com/") == "qq"
    assert video_site_login.platform_for_url("https://www.youku.com/") == "youku"
    assert video_site_login.platform_for_url("https://www.miguvideo.com/") == "migu"
    assert video_site_login.platform_for_url("") == ""
    assert video_site_login.platform_for_url("https://example.com/") == ""


def test_unreadable_db_keeps_previous_state(browser_env, profile, monkeypatch):
    """浏览器占用 profile 时库读不开：保留上次结论，不能误报登录失效。"""
    _write_cookies(profile, [("youku.com", "P_sck", _chrome_us(3600))])
    assert video_site_login.check("youku")["state"] == "saved"

    emitted = []
    monkeypatch.setattr(
        video_site_login.notifications, "emit", lambda **kwargs: emitted.append(kwargs)
    )
    # Windows 上 Chromium 占着 Cookies 库时，只读打开会失败
    monkeypatch.setattr(video_site_login, "_read_cookie_rows", lambda path: None)

    result = video_site_login.check("youku")

    assert result["state"] == "saved"
    assert result["profile_logged_in"] is None
    assert emitted == []
    assert video_site_login.public("youku")["state"] == "saved"


def test_unreadable_db_on_first_check_does_not_claim_login(browser_env, profile, monkeypatch):
    """首次校验就读不到库：只报未知，不能凭空说已登录，也不能说未登录。"""
    _write_cookies(profile, [("youku.com", "P_gck", _chrome_us(3600))])
    monkeypatch.setattr(video_site_login, "_read_cookie_rows", lambda path: None)

    result = video_site_login.check("youku")

    assert result["state"] == "missing"
    assert result["profile_logged_in"] is None


def test_unreadable_db_never_learns_baseline(browser_env, profile, monkeypatch):
    """读不全时不能把已有 Cookie 学成登录标记，否则会造成假登录。"""
    _write_cookies(profile, [("iqiyi.com", "P00001", _chrome_us(3600))])
    with monkeypatch.context() as locked:
        locked.setattr(video_site_login, "_read_cookie_rows", lambda path: None)
        video_site_login.mark_opened("iqiyi")
    store = json.loads((paths.RUNTIME_DIR / "video_site_login.json").read_text("utf-8"))
    assert store["iqiyi"]["baseline"] is None

    conn = sqlite3.connect(profile / "Default" / "Network" / "Cookies")
    try:
        conn.execute(
            "INSERT INTO cookies VALUES (?, ?, ?)",
            ("passport.iqiyi.com", "P00003", _chrome_us(86400)),
        )
        conn.commit()
    finally:
        conn.close()

    assert video_site_login.check("iqiyi")["state"] == "missing"
    store = json.loads((paths.RUNTIME_DIR / "video_site_login.json").read_text("utf-8"))
    assert "P00003" not in (store["iqiyi"].get("markers") or [])
