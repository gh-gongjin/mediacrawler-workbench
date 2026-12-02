# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""扫码登录：会话状态机、二维码回传与登录态落盘。"""

import asyncio
import base64

import pytest

import paths
from api.services import platform_auth, scan_login

PNG_HEADER = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def store(tmp_path, monkeypatch):
    runtime = tmp_path / ".runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    return runtime


@pytest.fixture(autouse=True)
def clean_sessions():
    scan_login._SESSIONS.clear()
    yield
    scan_login._SESSIONS.clear()


class _FakeContext:
    def __init__(self, cookies=None, pages=None):
        self._cookies = cookies or []
        self.pages = list(pages or [])
        self.closed = False

    async def cookies(self):
        if self.closed:
            raise RuntimeError("Target closed")
        return self._cookies

    async def close(self):
        self.closed = True


def test_qr_data_url_detects_png():
    encoded = base64.b64encode(PNG_HEADER).decode("ascii")

    data_url = scan_login._qr_data_url(encoded)

    assert data_url.startswith("data:image/png;base64,")
    assert base64.b64decode(data_url.split(",", 1)[1]) == PNG_HEADER


def test_qr_data_url_accepts_data_url_and_rejects_empty():
    encoded = base64.b64encode(PNG_HEADER).decode("ascii")

    assert scan_login._qr_data_url(f"data:image/png;base64,{encoded}").startswith("data:image/png;base64,")
    assert scan_login._qr_data_url("") == ""
    assert scan_login._qr_data_url("not-base64!!") == ""


def test_start_rejects_platform_without_scan_login():
    # 视频站不在这里登录（登录发生在下载页的浏览器里），用它们验证拒绝分支；
    # 不能再拿 yt / ig 试探——它们已是可以打开登录窗口的真实平台
    with pytest.raises(ValueError):
        scan_login.start("qq")

    with pytest.raises(ValueError):
        scan_login.start("not-a-platform")


def test_x_opens_browser_login_for_manual_signin():
    # X 采集器不开浏览器，登录靠通用流程打开登录页、由用户手动登录后取 Cookie
    assert platform_auth.PLATFORM_CATALOG["x"]["scan"] is True
    spec = scan_login.PLATFORM_LOGIN["x"]
    assert spec["url"] == "https://x.com/i/flow/login"
    assert spec["home"] == "https://x.com"
    assert spec["module"] == "" and spec["class"] == ""


def test_tiktok_opens_browser_login_for_manual_signin():
    # TikTok 与 X 一样走通用流程：弹出登录页，登录完成识别到 sessionid 后自动保存
    assert platform_auth.PLATFORM_CATALOG["tk"]["scan"] is True
    spec = scan_login.PLATFORM_LOGIN["tk"]
    assert spec["url"] == "https://www.tiktok.com/login"
    assert spec["home"] == "https://www.tiktok.com"
    assert spec["module"] == "" and spec["class"] == ""


def test_facebook_opens_browser_login_for_manual_signin():
    # Facebook 与 X / TikTok 一致：弹出登录页，识别到 c_user + xs 后自动保存
    assert platform_auth.PLATFORM_CATALOG["fb"]["scan"] is True
    assert "fb" in platform_auth.NO_BROWSER_PLATFORMS
    spec = scan_login.PLATFORM_LOGIN["fb"]
    assert spec["url"] == "https://www.facebook.com/login"
    assert spec["home"] == "https://www.facebook.com"
    assert spec["module"] == "" and spec["class"] == ""


def test_youtube_opens_browser_login_for_manual_signin():
    # YouTube 没有二维码：开登录窗口让用户自己输账号，识别到 LOGIN_INFO / SAPISID 后自动保存。
    # scan_mode=browser 让前端不画二维码框、按钮写「打开登录窗口」。
    assert platform_auth.PLATFORM_CATALOG["yt"]["scan"] is True
    assert platform_auth.PLATFORM_CATALOG["yt"]["scan_mode"] == "browser"
    spec = scan_login.PLATFORM_LOGIN["yt"]
    assert spec["url"] == "https://www.youtube.com"
    assert spec["home"] == "https://www.youtube.com"
    assert spec["module"] == "" and spec["class"] == ""


@pytest.mark.parametrize("platform", ["yt", "x", "tk", "fb"])
def test_login_window_platforms_have_no_qrcode(platform):
    # 这几个平台的人工登录流程不会产出二维码，前端按 scan_mode=browser 不画二维码框
    assert platform_auth.PLATFORM_CATALOG[platform]["scan_mode"] == "browser"


def test_youtube_save_keeps_google_session_cookies():
    # 登录态横跨 youtube.com 与 google.com：SID / HSID 全在 google.com，
    # 只留 youtube.com 会让 Studio 打开后仍是未登录页
    cookies = [
        {"name": "LOGIN_INFO", "value": "x", "domain": ".youtube.com"},
        {"name": "VISITOR_INFO1_LIVE", "value": "x", "domain": ".youtube.com"},
        {"name": "SAPISID", "value": "x", "domain": ".google.com"},
        {"name": "SID", "value": "x", "domain": ".google.com"},
        {"name": "HSID", "value": "x", "domain": ".google.com"},
        {"name": "c_user", "value": "x", "domain": ".facebook.com"},
    ]

    kept = {cookie["name"] for cookie in scan_login._platform_cookies("yt", cookies)}

    assert {"LOGIN_INFO", "VISITOR_INFO1_LIVE", "SAPISID", "SID", "HSID"} <= kept
    assert "c_user" not in kept


def test_other_platforms_still_drop_foreign_domain_cookies():
    # 放宽 google.com 只对 yt 生效，别人的窗口里带回来的第三方 Cookie 照样丢掉
    cookies = [
        {"name": "sessionid", "value": "x", "domain": ".douyin.com"},
        {"name": "SID", "value": "x", "domain": ".google.com"},
    ]

    kept = {cookie["name"] for cookie in scan_login._platform_cookies("dy", cookies)}

    assert kept == {"sessionid"}


def test_start_rejects_second_scan_while_one_is_running():
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.status = scan_login.STATUS_WAITING
    scan_login._SESSIONS["dy-1"] = session

    with pytest.raises(ValueError):
        scan_login.start("dy")

    with pytest.raises(ValueError):
        scan_login.start("xhs")


def test_captured_qrcode_switches_session_to_waiting():
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    encoded = base64.b64encode(PNG_HEADER).decode("ascii")

    scan_login._capture_qr(session, encoded)

    assert session.status == scan_login.STATUS_WAITING
    assert session.qr_image.startswith("data:image/png;base64,")
    assert session.message == "浏览器窗口已打开，请用手机扫码"


def test_same_qrcode_does_not_keep_session_alive():
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    encoded = base64.b64encode(PNG_HEADER).decode("ascii")
    scan_login._capture_qr(session, encoded)
    stamp = session.updated_at

    scan_login._capture_qr(session, encoded)

    assert session.updated_at == stamp


def test_qr_fetcher_hook_captures_and_remembers_how_to_refetch(monkeypatch):
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    encoded = base64.b64encode(PNG_HEADER).decode("ascii")
    calls = []

    async def fake_find(page, selector):
        calls.append((page, selector))
        return encoded

    monkeypatch.setattr(scan_login.tools_utils, "find_login_qrcode", fake_find)
    originals, state = scan_login._patch_qr_fetchers(session)
    try:
        got = asyncio.run(scan_login.tools_utils.find_login_qrcode("PAGE", "SEL"))
    finally:
        for name, original in originals.items():
            setattr(scan_login.tools_utils, name, original)

    assert got == encoded
    assert session.qr_image.startswith("data:image/png;base64,")
    assert session.status == scan_login.STATUS_WAITING
    # 取法被记住了，二维码轮换时才能照着再取一次
    assert state.page == "PAGE"
    assert state.selector == "SEL"
    assert state.kind == "selector"
    assert calls == [("PAGE", "SEL")]


def test_refresh_loop_picks_up_rotated_qrcode(monkeypatch):
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    first = base64.b64encode(PNG_HEADER).decode("ascii")
    second = base64.b64encode(PNG_HEADER + b"rotated").decode("ascii")
    current = {"value": first}

    async def fake_find(page, selector):
        return current["value"]

    monkeypatch.setattr(scan_login.tools_utils, "find_login_qrcode", fake_find)
    monkeypatch.setattr(scan_login, "QR_REFRESH_SECONDS", 0.01)
    originals, state = scan_login._patch_qr_fetchers(session)
    try:
        asyncio.run(scan_login.tools_utils.find_login_qrcode("PAGE", "SEL"))
        before = session.qr_image

        async def _run():
            task = asyncio.create_task(scan_login._refresh_qr_loop(originals, state))
            await asyncio.sleep(0.05)
            current["value"] = second
            await asyncio.sleep(0.05)
            task.cancel()

        asyncio.run(_run())
    finally:
        for name, original in originals.items():
            setattr(scan_login.tools_utils, name, original)

    assert before != session.qr_image
    assert session.qr_image != before


def test_confirm_saves_cookies_into_platform_config(store):
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.status = scan_login.STATUS_WAITING
    session.context = _FakeContext(
        [{"name": "sessionid", "value": "abc", "expires": -1}, {"name": "ttwid", "value": "1"}]
    )
    scan_login._SESSIONS["dy-1"] = session

    asyncio.run(scan_login.confirm("dy-1"))

    assert session.status == scan_login.STATUS_SAVED
    assert platform_auth.get_cookies("dy") == "sessionid=abc; ttwid=1"
    record = platform_auth.get_record("dy")
    assert record["source"] == "scan"
    # 存完之后窗口自己收掉，不用用户再点一次
    assert session.context is None or session.context.closed is True


def test_save_keeps_only_platform_domain_cookies(store):
    # 扫码窗口会把第三方账号（谷歌）的 Cookie 一起交回来，不能存进平台配置
    session = scan_login.ScanSession(session_id="tk-1", platform="tk")
    session.status = scan_login.STATUS_WAITING

    scan_login._save(session, [
        {"name": "sessionid", "value": "abc", "domain": ".tiktok.com"},
        {"name": "ttwid", "value": "1", "domain": ".tiktok.com"},
        {"name": "NID", "value": "google", "domain": ".google.com"},
        {"name": "__Host-GAPS", "value": "google", "domain": "accounts.google.com"},
    ])

    assert session.status == scan_login.STATUS_SAVED
    assert platform_auth.get_cookies("tk") == "sessionid=abc; ttwid=1"


def test_save_facebook_keeps_own_cookies_and_drops_other_sites(store):
    session = scan_login.ScanSession(session_id="fb-1", platform="fb")
    session.status = scan_login.STATUS_WAITING

    scan_login._save(session, [
        {"name": "c_user", "value": "1000", "domain": ".facebook.com"},
        {"name": "xs", "value": "abc", "domain": ".facebook.com"},
        {"name": "fr", "value": "1", "domain": "www.facebook.com"},
        {"name": "NID", "value": "google", "domain": ".google.com"},
    ])

    assert session.status == scan_login.STATUS_SAVED
    assert platform_auth.get_cookies("fb") == "c_user=1000; xs=abc; fr=1"


def test_confirm_without_login_cookie_keeps_session_open(store):
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.status = scan_login.STATUS_WAITING
    session.context = _FakeContext([{"name": "ttwid", "value": "1"}])
    scan_login._SESSIONS["dy-1"] = session

    asyncio.run(scan_login.confirm("dy-1"))

    assert session.status == scan_login.STATUS_WAITING
    assert "还没识别到登录凭据" in session.message
    assert platform_auth.get_cookies("dy") == ""


def test_cancel_marks_session_cancelled():
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.status = scan_login.STATUS_WAITING
    session.context = _FakeContext()
    scan_login._SESSIONS["dy-1"] = session

    asyncio.run(scan_login.cancel("dy-1"))

    assert session.status == scan_login.STATUS_CANCELLED
    assert session.context.closed is True


def test_late_failure_does_not_overwrite_saved_session():
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.finish(scan_login.STATUS_SAVED, "已保存登录态，采集时直接复用")

    session.finish(scan_login.STATUS_FAILED, "扫码登录失败：窗口被关掉了")

    assert session.status == scan_login.STATUS_SAVED
    assert session.message == "已保存登录态，采集时直接复用"


def test_expired_session_is_purged():
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.updated_at = scan_login.time.time() - scan_login.SESSION_TTL_SECONDS - 10
    scan_login._SESSIONS["dy-1"] = session

    assert scan_login.get_session("dy-1") is None
    assert "dy-1" not in scan_login._SESSIONS


def test_expired_session_closes_its_browser_window():
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.updated_at = scan_login.time.time() - scan_login.SESSION_TTL_SECONDS - 10
    context = _FakeContext()
    session.context = context
    scan_login._SESSIONS["dy-1"] = session

    async def _run():
        loop = asyncio.get_running_loop()
        session.loop = loop
        scan_login.get_session("dy-1")
        await asyncio.sleep(0.05)

    asyncio.run(_run())

    assert context.closed is True


def test_launch_context_retries_with_a_fresh_profile_when_the_old_one_is_locked(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "BROWSER_DATA_DIR", tmp_path / "browser_data")
    monkeypatch.setattr(scan_login.BrowserLauncher, "detect_browser_paths",
                        lambda self: [r"C:\Program Files\Google\Chrome\Application\chrome.exe"])
    launched = []

    class FakeChromium:
        async def launch_persistent_context(self, user_data_dir, **kwargs):
            launched.append(user_data_dir)
            if len(launched) == 1:
                raise RuntimeError("已经在浏览器中打开")
            return "CONTEXT"

    class FakePlaywright:
        chromium = FakeChromium()

    result = asyncio.run(scan_login._launch_context(FakePlaywright(), "dy"))

    assert result == "CONTEXT"
    assert len(launched) == 2
    assert launched[0] != launched[1]


def test_launch_context_gives_a_readable_error_when_both_profiles_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "BROWSER_DATA_DIR", tmp_path / "browser_data")
    monkeypatch.setattr(scan_login.BrowserLauncher, "detect_browser_paths",
                        lambda self: [r"C:\Program Files\Google\Chrome\Application\chrome.exe"])

    class FakeChromium:
        async def launch_persistent_context(self, user_data_dir, **kwargs):
            raise RuntimeError("已经在浏览器中打开")

    class FakePlaywright:
        chromium = FakeChromium()

    with pytest.raises(scan_login.ScanError) as excinfo:
        asyncio.run(scan_login._launch_context(FakePlaywright(), "dy"))

    assert "扫码窗口启动失败" in str(excinfo.value)


def test_reset_scan_state_clears_the_whole_scan_profile():
    cleared = []
    evaluated = []

    class FakeContext:
        async def clear_cookies(self):
            cleared.append(True)

    class FakePage:
        async def evaluate(self, script):
            evaluated.append(script)

    asyncio.run(scan_login._reset_scan_state(FakeContext(), FakePage()))

    assert cleared == [True]
    # 抖音会用 localStorage 里的 HasUserLogin 判断登录，这块也得清
    assert any("localStorage.clear()" in script for script in evaluated)


def test_save_refuses_to_store_cookies_without_a_login_credential(store):
    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.status = scan_login.STATUS_WAITING

    scan_login._save(session, [{"name": "ttwid", "value": "1"}])

    assert session.status == scan_login.STATUS_FAILED
    assert "没有识别到该平台的登录凭据" in session.message
    assert platform_auth.get_cookies("dy") == ""


def test_endpoints_reject_unknown_platform_and_session():
    from fastapi.testclient import TestClient

    from api.main import app

    with TestClient(app) as client:
        # yt 现在是合法的「打开浏览器手动登录」平台，这里只能用真正不存在的平台验证 400，
        # 不能再拿真实平台试探——那会拉起浏览器窗口
        assert client.post("/api/platform-auth/not-a-platform/scan-login").status_code == 400
        assert client.get("/api/platform-auth/scan-login/nope").status_code == 404
        assert client.post("/api/platform-auth/scan-login/nope/confirm").status_code == 404
        assert client.delete("/api/platform-auth/scan-login/nope").status_code == 404


def test_status_endpoint_returns_session_fields():
    from fastapi.testclient import TestClient

    from api.main import app

    session = scan_login.ScanSession(session_id="dy-1", platform="dy")
    session.status = scan_login.STATUS_WAITING
    session.qr_image = "data:image/png;base64,AAAA"
    scan_login._SESSIONS["dy-1"] = session

    with TestClient(app) as client:
        body = client.get("/api/platform-auth/scan-login/dy-1").json()

    assert body["session_id"] == "dy-1"
    assert body["platform"] == "dy"
    assert body["status"] == "waiting"
    assert body["qr_image"].startswith("data:image/png;base64,")


class _FakePage:
    """够用的假页面：能 evaluate 登录判据，也能记录 goto 去了哪。"""

    def __init__(self, logged_in=False, logs_in_after_goto=False):
        self.logged_in = logged_in
        self.logs_in_after_goto = logs_in_after_goto
        self.gotos = []
        self.closed = False

    def is_closed(self):
        return self.closed

    async def evaluate(self, script):
        return self.logged_in

    async def goto(self, url, **_kwargs):
        self.gotos.append(url)
        if self.logs_in_after_goto:
            self.logged_in = True


def _yt_cookies(with_login_info=False):
    names = ["SID", "SAPISID", "__Secure-3PAPISID", "VISITOR_INFO1_LIVE"]
    if with_login_info:
        names.append("LOGIN_INFO")
    return [{"name": name, "value": "x", "domain": ".google.com"} for name in names]


def test_youtube_needs_login_info_not_just_google_session():
    # Google 登录完 SID / SAPISID 立刻就有，YouTube 的第一方 LOGIN_INFO 还没有。
    # 这种半截凭据不能算已登录，否则就是「刚登录成功就提示失效」。
    assert scan_login.has_valid_login("yt", _yt_cookies()) is False
    assert scan_login.has_valid_login("yt", _yt_cookies(with_login_info=True)) is True


def test_youtube_signin_hop_completes_the_session():
    # Google 已登录、YouTube 还没登录时，自动跳一次 signin 把最后一步补上
    async def run():
        page = _FakePage(logged_in=False, logs_in_after_goto=True)
        context = _FakeContext(_yt_cookies())
        state = {}
        ok = await scan_login._page_confirms_login("yt", context, page, state)
        return ok, page, state

    ok, page, state = asyncio.run(run())

    assert ok is True
    assert page.gotos == [scan_login.POST_LOGIN_SIGNIN_URL["yt"]]
    assert state["signin_done"] is True


def test_youtube_signin_hop_waits_until_google_login_exists():
    # Google 还没登录时跳过去只会撞上登录表单，不能跳
    async def run():
        page = _FakePage(logged_in=False)
        context = _FakeContext([{"name": "YSC", "value": "x", "domain": ".youtube.com"}])
        return await scan_login._page_confirms_login("yt", context, page, {}), page

    ok, page = asyncio.run(run())

    assert ok is False
    assert page.gotos == []


def test_youtube_signin_hop_runs_only_once():
    # 判断失败后不能每一轮都跳一次，会跟用户抢页面
    async def run():
        page = _FakePage(logged_in=False)
        context = _FakeContext(_yt_cookies())
        state = {"signin_done": True}
        return await scan_login._page_confirms_login("yt", context, page, state), page

    ok, page = asyncio.run(run())

    assert ok is False
    assert page.gotos == []


def test_platforms_without_page_judgement_keep_old_behaviour():
    # 没有页面判据的平台（抖音/快手等）不能被这层拦住
    async def run():
        page = _FakePage(logged_in=False)
        return await scan_login._page_confirms_login("dy", _FakeContext(), page, {})

    assert asyncio.run(run()) is True


def test_wait_for_browser_login_needs_page_confirmation(monkeypatch):
    # 只按 Cookie 名判会提前返回 True；页面说没登录就不能算成功
    monkeypatch.setattr(scan_login, "POST_SIGNIN_SETTLE_SECONDS", 0)

    async def run():
        page = _FakePage(logged_in=False)
        context = _FakeContext(_yt_cookies(with_login_info=True), pages=[page])
        session = scan_login.ScanSession(session_id="yt-1", platform="yt")
        session.status = scan_login.STATUS_WAITING
        return await scan_login._wait_for_browser_login(
            session, context, timeout_sec=0.05, page=page
        )

    assert asyncio.run(run()) is False


def test_platform_cookies_keep_one_copy_per_name():
    # 同名 Cookie 在 .youtube.com 与 .google.com 各有一份，只留站点自己的那份
    cookies = [
        {"name": "SID", "value": "google", "domain": ".google.com"},
        {"name": "SID", "value": "youtube", "domain": ".youtube.com"},
        {"name": "__Secure-1PSIDTS", "value": "google", "domain": ".google.com"},
        {"name": "__Secure-1PSIDTS", "value": "youtube", "domain": ".youtube.com"},
    ]

    kept = scan_login._platform_cookies("yt", cookies)

    assert [c["value"] for c in kept if c["name"] == "SID"] == ["youtube"]
    assert [c["value"] for c in kept if c["name"] == "__Secure-1PSIDTS"] == ["youtube"]


def test_platform_cookies_drop_google_subdomain_hosts():
    # accounts.google.com 上的同名 Cookie 不进 Cookie 串：浏览器发 youtube.com
    # 请求时本来也不会带它们
    cookies = [
        {"name": "SAPISID", "value": "account-host", "domain": "accounts.google.com"},
        {"name": "SAPISID", "value": "google-domain", "domain": ".google.com"},
        {"name": "__Host-GAPS", "value": "x", "domain": "accounts.google.com"},
    ]

    kept = scan_login._platform_cookies("yt", cookies)

    assert [(c["name"], c["value"]) for c in kept] == [("SAPISID", "google-domain")]
