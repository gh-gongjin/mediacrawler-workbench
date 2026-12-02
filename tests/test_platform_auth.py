# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Platform login state: storage, endpoints and reuse by later crawls."""

import asyncio
import importlib
import json
import time
import urllib.parse
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.schemas import CrawlerStartRequest, LoginTypeEnum
from api.services import platform_auth
from api.services.crawler_manager import CrawlerManager

# api.services 包把 crawler_manager 这个名字换成了单例，模块本身从这里取
crawler_manager = importlib.import_module("api.services.crawler_manager")

DY_COOKIE = "sessionid=abc123; sid_guard=xyz; ttwid=1%7Cabc=="
OTHER_COOKIE = "web_session=zzz"
DY_COOKIE_2 = "sessionid=def456; sid_guard=uvtuv; ttwid=2%7Cdef=="


@pytest.fixture
def store(tmp_path, monkeypatch):
    runtime = tmp_path / ".runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    return runtime


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _offline_sniff(monkeypatch):
    """登录态校验的单测不能打真实平台接口：HTTP 嗅探一律报「无法判定」。"""

    async def _sniff(platform: str, cookie_str: str):
        return None, ""

    monkeypatch.setattr(platform_auth, "_lightweight_http_sniff", _sniff)


def test_cookie_values_keep_equals_sign():
    parsed = platform_auth.parse_cookie_string(DY_COOKIE)

    assert parsed["sessionid"] == "abc123"
    assert parsed["ttwid"] == "1%7Cabc=="


def test_save_list_and_delete(store):
    platform_auth.save_cookies("dy", DY_COOKIE, "抖音号")

    records = {item["platform"]: item for item in platform_auth.list_platforms()}
    dy = records["dy"]
    assert dy["configured"] is True
    assert dy["state"] == "saved"
    assert dy["account"] == "抖音号"
    assert dy["cookie_check"] == "ok"
    # 原文不出服务端，只回掩码预览
    assert dy["cookie_preview"] == "sessionid=***; sid_guard=***; ttwid=***"
    assert "abc123" not in json.dumps(dy, ensure_ascii=False)

    assert platform_auth.delete("dy") is True
    assert platform_auth.get_cookies("dy") == ""
    assert platform_auth.delete("dy") is False


def test_save_rejects_bad_input(store):
    with pytest.raises(ValueError):
        platform_auth.save_cookies("dy", "")
    with pytest.raises(ValueError):
        platform_auth.save_cookies("dy", "sessionid=***")
    with pytest.raises(ValueError):
        platform_auth.save_cookies("qq", "vqq cookie=1")
    with pytest.raises(ValueError):
        platform_auth.save_cookies("unknown-platform", "a=1")


def test_manual_cookie_wins_over_stored(store):
    platform_auth.save_cookies("dy", DY_COOKIE)

    cookies, login_type, source, used_account = platform_auth.resolve_crawl_login(
        "dy", OTHER_COOKIE, "cookie"
    )

    assert cookies == OTHER_COOKIE
    assert login_type == "cookie"
    assert source == "manual"


def test_stored_cookie_used_in_cookie_mode(store):
    platform_auth.save_cookies("dy", DY_COOKIE)

    cookies, login_type, source, used_account = platform_auth.resolve_crawl_login("dy", "", "cookie")

    assert cookies == DY_COOKIE
    assert login_type == "cookie"
    assert source == "platform_config"


def test_qrcode_mode_still_reuses_stored_cookie(store):
    # 远程订阅重构后的语义：采集页没手填 Cookie 时，无论登录方式选什么，
    # 都自动复用平台配置里保存的有效登录态，避免重复扫码。
    platform_auth.save_cookies("dy", DY_COOKIE)

    cookies, login_type, source, used_account = platform_auth.resolve_crawl_login("dy", "", "qrcode")

    assert cookies == DY_COOKIE
    assert login_type == "cookie"
    assert source == "platform_config"


def test_no_browser_platform_uses_stored_cookie_anyway(store):
    # 无浏览器平台只吃 Cookie 串，登录方式对它没有意义，login_type 原样透传；
    # Cookie 需含该平台要求的登录凭据名，否则会被判 incomplete 而不复用。
    yt_cookie = "SAPISID=abc; __Secure-3PAPISID=def; LOGIN_INFO=ghi"
    platform_auth.save_cookies("yt", yt_cookie)

    cookies, login_type, source, used_account = platform_auth.resolve_crawl_login("yt", "", "qrcode")

    assert cookies == yt_cookie
    assert login_type == "qrcode"
    assert source == "platform_config"


def test_endpoints_round_trip(client, store):
    listing = client.get("/api/platform-auth")
    assert listing.status_code == 200
    assert any(item["platform"] == "dy" for item in listing.json()["platforms"])

    saved = client.post(
        "/api/platform-auth/dy/cookies",
        json={"cookies": DY_COOKIE, "account": "号"},
    )
    assert saved.status_code == 200
    assert saved.json()["configured"] is True

    listed = client.get("/api/platform-auth").json()["platforms"]
    dy = next(item for item in listed if item["platform"] == "dy")
    assert dy["configured"] is True

    removed = client.delete("/api/platform-auth/dy")
    assert removed.status_code == 200
    assert removed.json()["removed"] is True

    assert client.post(
        "/api/platform-auth/dy/cookies", json={"cookies": "  "}
    ).status_code == 400


def test_check_endpoint_reports_static_cookie_verdict(client, store, monkeypatch):
    monkeypatch.setattr(
        platform_auth, "probe_login_state", _fake_probe(False)
    )
    monkeypatch.setattr(
        platform_auth, "_probe_douyin_api", _fake_api_probe(("unknown", "未探测"))
    )
    platform_auth.save_cookies("dy", "ttwid=1")

    response = client.post("/api/platform-auth/dy/check")

    assert response.status_code == 200
    body = response.json()
    assert body["cookie_check"] == "incomplete"
    assert body["state"] == "incomplete"
    assert body["profile_logged_in"] is False


def test_check_reports_api_blocked_while_still_saved(client, store, monkeypatch):
    """cookie 有效但接口被拒时，配置状态仍是已配置，可用性单独报。"""
    monkeypatch.setattr(platform_auth, "probe_login_state", _fake_probe(True))
    monkeypatch.setattr(
        platform_auth,
        "_probe_douyin_api",
        _fake_api_probe(("blocked", "抖音接口返回空响应（status=200）")),
    )
    platform_auth.save_cookies("dy", DY_COOKIE)

    body = client.post("/api/platform-auth/dy/check").json()

    assert body["state"] == "saved"
    assert body["api_check"] == "blocked"
    assert "空响应" in body["api_reason"]


def test_mark_api_result_surfaces_in_listing(client, store):
    platform_auth.save_cookies("dy", DY_COOKIE)
    platform_auth.mark_api_result("dy", False, "抖音接口返回空响应")

    dy = _dy_entry(client)
    assert dy["api_check"] == "blocked"
    assert dy["api_reason"] == "抖音接口返回空响应"
    # 配置状态不受影响：登录态本身是好的，坏的是服务端肯不肯给数据
    assert dy["state"] == "saved"

    platform_auth.mark_api_result("dy", True)

    dy = _dy_entry(client)
    assert dy["api_check"] == "ok"
    assert dy["api_reason"] == ""


def test_mark_api_result_ignores_platform_without_record(store):
    platform_auth.mark_api_result("dy", False, "不该炸")

    assert platform_auth.get_record("dy") is None


def test_probe_reports_unknown_without_creator(monkeypatch):
    monkeypatch.setattr(platform_auth, "_probe_creator_sec_uid", lambda: "")

    api_check, reason = asyncio.run(platform_auth._probe_douyin_api())

    assert api_check == "unknown"
    assert reason


def _local_shift(iso: str, seconds: int) -> str:
    """把记录时间挪几秒，返回与采集进度同款的「本机时区裸时间」。"""
    moment = datetime.fromisoformat(iso).astimezone() + timedelta(seconds=seconds)
    return moment.replace(tzinfo=None).isoformat(timespec="seconds")


def test_mark_login_expired_does_not_override_newer_login(store):
    """登录态在这次运行开始之后才更新的，这次运行的失效结论必须作废。

    真实事故：22:52:57 启动的采集撞的是旧 Cookie 的风控，22:53:05 用户重新
    扫码登录，22:53:13 那个老进程退出时把刚存好的登录态又标成失效，用户看到
    的是「刚登录就失效」。
    """
    platform_auth.save_cookies("dy", DY_COOKIE, source="scan")
    saved_at = platform_auth.get_record("dy")["updated_at"]

    result = platform_auth.mark_login_expired(
        "dy", "风控", run_started_at=_local_shift(saved_at, -8)
    )

    assert result["state"] == "saved"
    record = platform_auth.get_record("dy")
    assert not record.get("expired")
    assert record.get("cookie_check") != "expired"


def test_mark_login_expired_still_marks_stale_login(store):
    """运行在登录态保存之后启动的，失效结论照常生效。"""
    platform_auth.save_cookies("dy", DY_COOKIE, source="scan")
    saved_at = platform_auth.get_record("dy")["updated_at"]

    result = platform_auth.mark_login_expired(
        "dy", "风控", run_started_at=_local_shift(saved_at, 60)
    )

    assert result["state"] == "expired"


def test_api_ok_clears_stale_expired_flag(store):
    """实时读接口通了就该推翻陈旧的失效标记，不能出现「接口通着、列表写着失效」。"""
    platform_auth.save_cookies("dy", DY_COOKIE, source="scan")
    saved_at = platform_auth.get_record("dy")["updated_at"]
    platform_auth.mark_login_expired("dy", "风控", run_started_at=_local_shift(saved_at, 60))
    assert platform_auth.get_record("dy")["expired"] is True

    platform_auth.mark_api_result("dy", True)

    record = platform_auth.get_record("dy")
    assert record["api_check"] == "ok"
    assert not record.get("expired")
    assert record.get("expired_reason") == ""
    assert platform_auth._public_record("dy", record)["state"] == "saved"


def _dy_cookie_with_sid(ttl_seconds: int) -> str:
    issued = int(time.time()) - 3600
    guard = urllib.parse.quote(f"abc|{issued}|{ttl_seconds}", safe="")
    return f"sessionid=abc123; sid_guard={guard}; sessionid_ss=abc123"


def _sniff(store, monkeypatch):
    monkeypatch.setattr(platform_auth, "has_local_profile_login_marker", lambda *a, **k: False)
    monkeypatch.setattr(platform_auth, "has_expired_profile_cookies", lambda *a, **k: False)
    return asyncio.run(platform_auth.sniff_platforms())


def test_sniff_blocked_with_valid_sid_guard_stays_saved(store, monkeypatch):
    """接口被风控拦但 sid_guard 未到期 => 被拦 ≠ 过期，不标失效、不弹「凭证已失效」。"""
    platform_auth.save_cookies("dy", _dy_cookie_with_sid(60 * 86400), source="scan")
    platform_auth.mark_api_result("dy", False, "抖音接口返回的不是 JSON")

    _sniff(store, monkeypatch)

    record = platform_auth.get_record("dy")
    assert record.get("api_check") == "blocked"
    assert not record.get("expired")
    assert platform_auth._record_state(record, "dy") == "saved"


def test_sniff_blocked_with_expired_sid_guard_marks_expired(store, monkeypatch):
    """sid_guard 真到期且接口被拦 => 照常标失效，提示重新扫码。"""
    platform_auth.save_cookies("dy", _dy_cookie_with_sid(1800), source="scan")
    platform_auth.mark_api_result("dy", False, "抖音接口返回的不是 JSON")

    _sniff(store, monkeypatch)

    record = platform_auth.get_record("dy")
    assert record.get("expired") is True
    assert platform_auth._record_state(record, "dy") == "expired"


def test_sniff_blocked_without_sid_guard_keeps_old_behavior(store, monkeypatch):
    """没有 sid_guard 可判时间时，blocked 仍按旧逻辑标失效，不误放行。"""
    platform_auth.save_cookies("dy", "sessionid=abc123; sessionid_ss=abc123", source="scan")
    platform_auth.mark_api_result("dy", False, "抖音接口返回的不是 JSON")

    _sniff(store, monkeypatch)

    record = platform_auth.get_record("dy")
    assert record.get("expired") is True


def _dy_entry(client) -> dict:
    listing = client.get("/api/platform-auth").json()["platforms"]
    return next(item for item in listing if item["platform"] == "dy")


def _fake_api_probe(result):
    async def _probe():
        return result

    return _probe


def _fake_probe(result: bool):
    async def _probe(
        platform: str, account_id: str = "", ignore_saved_cookie_text: bool = False
    ) -> bool:
        return result

    return _probe


def test_crawl_uses_stored_cookie_when_page_is_empty(store, monkeypatch, tmp_path):
    platform_auth.save_cookies("dy", DY_COOKIE)
    monkeypatch.setattr(crawler_manager, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(crawler_manager, "CRAWLER_LOG_DIR", tmp_path)

    captured = {}

    class _FakeProcess:
        def poll(self):
            return None

    def _fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return _FakeProcess()

    monkeypatch.setattr(crawler_manager.subprocess, "Popen", _fake_popen)

    async def _fake_headless(self, config, login_source="none", force_headed=False):
        captured["login_source"] = login_source
        return True

    monkeypatch.setattr(crawler_manager.CrawlerManager, "_resolve_headless", _fake_headless)

    manager = CrawlerManager()
    config = CrawlerStartRequest(
        platform="dy",
        login_type=LoginTypeEnum.COOKIE,
        crawler_type="creator",
        creator_ids="123",
    )

    asyncio.run(manager.start(config))

    cmd = captured["cmd"]
    assert "--cookies" in cmd
    assert cmd[cmd.index("--cookies") + 1] == DY_COOKIE
    assert cmd[cmd.index("--lt") + 1] == "cookie"
    assert captured["login_source"] == "platform_config"
    assert manager.current_config.cookies == DY_COOKIE


def test_second_account_keeps_its_own_cookie(store):
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=second["account_id"])

    cookies, login_type, source, used_account = platform_auth.resolve_crawl_login(
        "dy", "", "cookie", second["account_id"]
    )

    assert cookies == DY_COOKIE
    assert login_type == "cookie"
    assert source == "platform_config"
    # 显式指定的账号被原样采用
    assert used_account == second["account_id"]
    # 默认账号没有被第二个账号的 Cookie 写穿
    assert platform_auth.get_cookies("dy") == ""
    assert platform_auth.get_cookies("dy", first["account_id"]) == ""


def test_delete_default_account_promotes_remaining(store):
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=second["account_id"])
    platform_auth.set_default_account("dy", second["account_id"])

    assert platform_auth.delete_account("dy", second["account_id"]) is True

    dy = next(item for item in platform_auth.list_platforms() if item["platform"] == "dy")
    assert dy["default_account_id"] == first["account_id"]
    assert dy["account_count"] == 1
    assert dy["is_default"] is True


def test_unknown_account_is_rejected(store):
    platform_auth.create_account("dy", name="主号")

    with pytest.raises(ValueError):
        platform_auth.resolve_crawl_login("dy", "", "cookie", "deadbeef")
    with pytest.raises(ValueError):
        platform_auth.save_cookies("dy", DY_COOKIE, account_id="deadbeef")

    assert platform_auth.get_cookies("dy", "deadbeef") == ""


def test_v1_store_migrates_to_one_default_account(store):
    (store / "platform_auth.json").write_text(
        json.dumps(
            {
                "dy": {
                    "platform": "dy",
                    "source": "cookie",
                    "cookies": DY_COOKIE,
                    "account": "老账号",
                    "updated_at": "",
                    "checked_at": "",
                    "cookie_check": "ok",
                    "profile_logged_in": True,
                }
            }
        ),
        encoding="utf-8",
    )

    # 读旧文件拿到的是默认账号；写一次之后落成 v2
    assert platform_auth.get_cookies("dy") == DY_COOKIE
    platform_auth.update_account("dy", platform_auth.get_record("dy")["account_id"], name="改名后")

    data = json.loads((store / "platform_auth.json").read_text(encoding="utf-8"))
    assert data["version"] == 2
    dy = data["platforms"]["dy"]
    assert len(dy["accounts"]) == 1
    assert dy["accounts"][0]["name"] == "改名后"
    # 老记录里的 account 备注保留下来，前端展示不丢信息
    assert dy["accounts"][0]["account"] == "老账号"


def test_account_endpoints_round_trip(client, store):
    created = client.post(
        "/api/platform-auth/dy/accounts", json={"name": "小号"}
    ).json()
    account_id = created["account_id"]
    assert created["name"] == "小号"

    saved = client.post(
        "/api/platform-auth/dy/cookies",
        json={"cookies": DY_COOKIE, "account_id": account_id},
    )
    assert saved.status_code == 200
    assert saved.json()["cookie_check"] == "ok"

    dy = _dy_entry(client)
    assert dy["account_count"] == 1
    assert dy["accounts"][0]["account_id"] == account_id
    assert dy["accounts"][0]["cookie_check"] == "ok"

    renamed = client.patch(
        f"/api/platform-auth/dy/accounts/{account_id}", json={"name": "备用号"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "备用号"

    assert client.post(
        f"/api/platform-auth/dy/accounts/{account_id}/default"
    ).status_code == 200
    assert client.delete(
        f"/api/platform-auth/dy/accounts/{account_id}"
    ).json()["removed"] is True
    assert _dy_entry(client)["account_count"] == 0


def test_pick_account_rotates_between_healthy_accounts(store):
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=first["account_id"])
    platform_auth.save_cookies("dy", DY_COOKIE_2, account_id=second["account_id"])

    picks = [platform_auth.pick_account_for_run("dy") for _ in range(4)]

    # 健康账号之间均匀轮换，游标持久化在存储里，跨调用连续
    assert picks == [
        first["account_id"],
        second["account_id"],
        first["account_id"],
        second["account_id"],
    ]


def test_pick_account_skips_unhealthy_accounts(store):
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=first["account_id"])
    platform_auth.save_cookies("dy", DY_COOKIE_2, account_id=second["account_id"])
    # 让主号失效：过期标记足够让 _record_state 离开 saved
    platform_auth.mark_login_expired("dy", reason="测试失效", account_id=first["account_id"])

    picks = [platform_auth.pick_account_for_run("dy") for _ in range(3)]

    assert picks == [second["account_id"]] * 3


def test_pick_account_falls_back_to_default_when_nothing_healthy(store):
    only = platform_auth.create_account("dy", name="主号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=only["account_id"])
    platform_auth.mark_login_expired("dy", reason="测试失效", account_id=only["account_id"])

    assert platform_auth.pick_account_for_run("dy") == only["account_id"]
    assert platform_auth.pick_account_for_run("xhs") == ""


def test_resolve_crawl_login_rotates_when_no_account_specified(store):
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=first["account_id"])
    platform_auth.save_cookies("dy", DY_COOKIE_2, account_id=second["account_id"])

    first_pick = platform_auth.resolve_crawl_login("dy", "", "cookie")
    second_pick = platform_auth.resolve_crawl_login("dy", "", "cookie")

    assert first_pick[2] == "platform_config"
    assert second_pick[2] == "platform_config"
    assert first_pick[3] != second_pick[3]
    assert {first_pick[3], second_pick[3]} == {first["account_id"], second["account_id"]}
    assert first_pick[0] in (DY_COOKIE, DY_COOKIE_2)


def test_resolve_crawl_login_scan_profile_account_rotates_too(store):
    # 扫码登录存的账号（凭据在浏览器 profile、cookies 为空）同样参与轮换
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.sync_scan_credentials(
        "dy", account_id=first["account_id"], profile_logged_in=True
    )
    platform_auth.sync_scan_credentials(
        "dy", account_id=second["account_id"], profile_logged_in=True
    )

    first_pick = platform_auth.resolve_crawl_login("dy", "", "qrcode")
    second_pick = platform_auth.resolve_crawl_login("dy", "", "qrcode")

    assert first_pick[2] == "platform_config_profile"
    assert second_pick[2] == "platform_config_profile"
    assert {first_pick[3], second_pick[3]} == {first["account_id"], second["account_id"]}


def test_rotation_cursor_survives_store_rewrite(store):
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=first["account_id"])
    platform_auth.save_cookies("dy", DY_COOKIE_2, account_id=second["account_id"])
    platform_auth.pick_account_for_run("dy")

    # 一次无关写入（改备注）后游标仍在，下一次轮到另一个账号而不是从头开始
    platform_auth.update_account("dy", first["account_id"], name="改名的主号")

    data = json.loads((store / "platform_auth.json").read_text(encoding="utf-8"))
    cursor = data["platforms"]["dy"].get("rotation_cursor")
    assert cursor in (first["account_id"], second["account_id"])
    nxt = platform_auth.pick_account_for_run("dy")
    assert nxt != cursor


def test_progress_settings_keep_request_account(store):
    first = platform_auth.create_account("dy", name="主号")
    second = platform_auth.create_account("dy", name="小号")
    platform_auth.save_cookies("dy", DY_COOKIE, account_id=first["account_id"])
    platform_auth.save_cookies("dy", DY_COOKIE_2, account_id=second["account_id"])

    manager = CrawlerManager(platform="dy")

    def merged_config(account_id: str):
        """模拟 start() 的真实链路：resolve 轮换出账号后回写 config。"""
        request = CrawlerStartRequest(
            platform="dy",
            crawler_type="search",
            keywords="测试",
            login_type=LoginTypeEnum.COOKIE,
            account_id=account_id,
        )
        cookies, login_type, source, resolved = platform_auth.resolve_crawl_login(
            "dy", request.cookies, request.login_type.value, request.account_id
        )
        return request.model_copy(
            update={
                "cookies": cookies,
                "login_type": LoginTypeEnum(login_type),
                "account_id": resolved,
            }
        )

    # 自动轮换：settings 留请求原始值（''），progress 记录解析后的账号
    built_auto = manager._build_progress(merged_config(""), request_account_id="")
    assert built_auto["settings"]["account_id"] == ""
    assert built_auto["account_id"] in (first["account_id"], second["account_id"])
    assert built_auto["account_name"] in ("主号", "小号")

    # 显式指定：settings 与 progress 都是那个账号，重试时钉住
    built_pinned = manager._build_progress(
        merged_config(first["account_id"]), request_account_id=first["account_id"]
    )
    assert built_pinned["settings"]["account_id"] == first["account_id"]
    assert built_pinned["account_id"] == first["account_id"]
    assert built_pinned["account_name"] == "主号"


def test_dedupe_cookie_string_keeps_one_value_per_name():
    # .youtube.com 与 .google.com 各存一份 __Secure-1PSIDTS，拼成一条 Cookie 头
    # 时同名冲突，Google 会直接回 302 → accounts.google.com/CookieMismatch
    raw = "SID=a; __Secure-1PSIDTS=old; YSC=b; __Secure-1PSIDTS=new"
    assert platform_auth.dedupe_cookie_string(raw) == "SID=a; __Secure-1PSIDTS=new; YSC=b"


def test_dedupe_cookie_string_handles_values_with_equals():
    raw = "VISITOR_PRIVACY_METADATA=CgJTRxIEGgAgFg%3D%3D; SID=a; SID=b"
    assert platform_auth.dedupe_cookie_string(raw) == "VISITOR_PRIVACY_METADATA=CgJTRxIEGgAgFg%3D%3D; SID=b"
