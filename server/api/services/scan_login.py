# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""扫码登录：借用各平台现成的扫码流程，把登录态存进平台配置。

每个平台的 ``media_platform/<平台>/login.py`` 里已经写好了「打开登录页 →
找到二维码 → 等用户扫 → 判断登录成功」这一整套流程，这里只补三件事：

1. 在 API 进程里起一个有头浏览器，把该平台的登录页打开；
2. 把登录流程里的二维码从「PIL 本机弹窗」换成「回传给前端」；
3. 登录成功后把浏览器里的 Cookie 取出来，写进平台配置。

登录流程本身仍然由各平台的 login 类负责，平台页面改版时改那边即可。
"""

import asyncio
import base64
import functools
import importlib
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import config
import paths
from tools import utils as tools_utils
from tools.account_profile import profile_dir as account_profile_dir
from tools.account_profile import profile_key
from tools.browser_launcher import BrowserLauncher

from . import platform_auth
from .login_probe import has_valid_login

# 各平台的扫码登录入口：登录类 + 登录页 + 登录成功后回访的首页（回访是为了
# 让平台把主域名的登录 Cookie 也发下来，比如微博的 SUB）
PLATFORM_LOGIN: Dict[str, Dict[str, str]] = {
    "dy": {
        "module": "media_platform.douyin.login",
        "class": "DouYinLogin",
        "url": "https://www.douyin.com",
        "home": "https://www.douyin.com",
    },
    "ks": {
        "module": "media_platform.kuaishou.login",
        "class": "KuaishouLogin",
        "url": "https://www.kuaishou.com?isHome=1",
        "home": "https://www.kuaishou.com",
    },
    "bili": {
        "module": "media_platform.bilibili.login",
        "class": "BilibiliLogin",
        "url": "https://www.bilibili.com",
        "home": "https://www.bilibili.com",
    },
    "xhs": {
        "module": "media_platform.xhs.login",
        "class": "XiaoHongShuLogin",
        "url": "https://www.xiaohongshu.com",
        "home": "https://www.xiaohongshu.com",
    },
    "wb": {
        "module": "media_platform.weibo.login",
        "class": "WeiboLogin",
        "url": "https://passport.weibo.com/sso/signin?entry=miniblog&source=miniblog",
        "home": "https://www.weibo.com",
    },
    "tieba": {
        "module": "media_platform.tieba.login",
        "class": "BaiduTieBaLogin",
        "url": "https://tieba.baidu.com",
        "home": "https://tieba.baidu.com",
    },
    "zhihu": {
        "module": "media_platform.zhihu.login",
        "class": "ZhiHuLogin",
        "url": "https://www.zhihu.com/signin",
        "home": "https://www.zhihu.com",
    },
    "tt": {
        "module": "",
        "class": "",
        "url": "https://www.toutiao.com",
        "home": "https://www.toutiao.com",
    },
    "yt": {
        "module": "",
        "class": "",
        "url": "https://www.youtube.com",
        "home": "https://www.youtube.com",
    },
    "tk": {
        "module": "",
        "class": "",
        "url": "https://www.tiktok.com/login",
        "home": "https://www.tiktok.com",
    },
    "fb": {
        "module": "",
        "class": "",
        "url": "https://www.facebook.com/login",
        "home": "https://www.facebook.com",
    },
    "x": {
        "module": "",
        "class": "",
        "url": "https://x.com/i/flow/login",
        "home": "https://x.com",
    },
    "ig": {
        "module": "",
        "class": "",
        "url": "https://www.instagram.com/accounts/login/",
        "home": "https://www.instagram.com",
    },
    # 网盘没有二维码流程：打开登录页，用户在窗口里登录，轮询到 __puus 就存盘
    "pan_quark": {
        "module": "",
        "class": "",
        "url": "https://pan.quark.cn/",
        "home": "https://pan.quark.cn/",
    },
    "pan_uc": {
        "module": "",
        "class": "",
        "url": "https://drive.uc.cn/",
        "home": "https://drive.uc.cn/",
    },
}

# 保存登录态时，除平台自己的域名外还要一起留下的 Cookie 域名。
# YouTube 的登录态横跨 youtube.com 与 google.com（SID / HSID / SSID / APISID
# 都在 google.com），只留 youtube.com 会让 Studio 打开后仍是未登录页。
EXTRA_COOKIE_DOMAINS: Dict[str, tuple] = {
    "yt": ("google.com",),
}

# Google 账号登录成功不等于 YouTube 登录成功。YouTube 的第一方会话
# （LOGIN_INFO + __Secure-1/3PSIDTS）只有在走一遍 YouTube 的 signin 跳转后
# 才会下发；只带着 Google 会话打开 youtube.com，页面仍是未登录，Studio 也发
# 不了东西。这组值就是那把钥匙：浏览器侧真判登录的 JS，以及缺这一步时要跳的
# 地址（passive=true，Google 已登录时会直接过，不再要求输入密码）。
LOGIN_PAGE_CHECK_JS: Dict[str, str] = {
    "yt": "() => !!(window.ytcfg && window.ytcfg.get && window.ytcfg.get('LOGGED_IN'))",
}

POST_LOGIN_SIGNIN_URL: Dict[str, str] = {
    "yt": (
        "https://accounts.google.com/ServiceLogin?service=youtube&uilel=3"
        "&passive=true&continue=https%3A%2F%2Fwww.youtube.com%2F"
    ),
}

# 跳 signin 之前得先确认 Google 那边已经登录（否则只会跳到登录表单）。
PRESIGNIN_COOKIE_NAMES: Dict[str, tuple] = {
    "yt": ("SAPISID",),
}

# 跳完 signin 给页面留一点时间落 Cookie（LOGIN_INFO / PSIDTS）
POST_SIGNIN_SETTLE_SECONDS = 3.0

STATUS_STARTING = "starting"
STATUS_WAITING = "waiting"
STATUS_SAVED = "saved"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

# 已经到终态的会话不再被后来的流程改写
TERMINAL_STATUS = (STATUS_SAVED, STATUS_FAILED, STATUS_CANCELLED)

# 会话最长保留时间，超时后由清理逻辑回收
SESSION_TTL_SECONDS = 20 * 60

# 二维码会过期轮换，按这个节奏重新取一次，前端显示的始终是当前那张
QR_REFRESH_SECONDS = 15

# 平台登录流程里取二维码的入口，两个都接管：截下来回传前端，
# 同时记住取法，好在二维码轮换时照着再取一次
QR_FETCHER_ATTRS = ("find_login_qrcode", "find_qrcode_img_from_canvas")

_LOCK = threading.RLock()
_SESSIONS: Dict[str, "ScanSession"] = {}


class ScanError(Exception):
    """可以直接给用户看的失败原因。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class ScanSession:
    """一次扫码登录的过程状态。"""

    session_id: str
    platform: str
    account_id: str = ""
    status: str = STATUS_STARTING
    qr_image: str = ""
    message: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    context: Any = None
    task: Any = None
    loop: Any = None
    cancel_requested: bool = False

    def touch(self) -> None:
        self.updated_at = time.time()

    def finish(self, status: str, message: str) -> None:
        """落到终态；已经落过终态就不改写，避免迟到的失败盖掉已保存。"""
        if self.status not in TERMINAL_STATUS:
            self.status = status
            self.message = message
        self.touch()

    def public(self) -> dict:
        return {
            "session_id": self.session_id,
            "platform": self.platform,
            "account_id": self.account_id,
            "status": self.status,
            "qr_image": self.qr_image,
            "message": self.message,
            "created_at": _now(),
        }


def _detect_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def _qr_data_url(qr_code: str) -> str:
    """把登录流程里的二维码图片转成前端能直接显示的 data URL。"""
    text = str(qr_code or "")
    if "," in text and text.strip().startswith("data:"):
        text = text.split(",", 1)[1]
    try:
        raw = base64.b64decode(text, validate=False)
    except Exception:  # noqa: BLE001 - 二维码拿不到就当没有
        return ""
    if not raw:
        return ""
    return f"data:{_detect_mime(raw)};base64,{base64.b64encode(raw).decode('ascii')}"


async def _close_context(context: Any) -> None:
    try:
        await context.close()
    except Exception:  # noqa: BLE001 - 窗口可能已经关了
        pass


async def _launch_context(playwright: Any, platform: str, account_id: str = "") -> Any:
    """起扫码用的浏览器窗口。

    profile 目录被上一次没关干净的窗口占着时，Chrome 会直接拒绝启动
    （"已经在浏览器中打开"），这时换一个干净的目录重试一次。
    """
    browser_paths = BrowserLauncher().detect_browser_paths()
    if not browser_paths:
        raise ScanError("未检测到 Chrome / Edge 浏览器，无法打开扫码登录窗口")

    tag = profile_key(platform, account_id)
    cdp_profile = account_profile_dir(platform, account_id, cdp=True)
    base_profile = paths.BROWSER_DATA_DIR / f"scan_{tag}_user_data_dir"
    launch_args = [
        # 不用 viewport 模拟：override 只作用于主框架，登录页的滑块 iframe 仍按真实
        # 窗口渲染，父/子度量不一致时鼠标事件进不了验证页，拖不动滑块。
        "--window-size=1280,900",
        "--disable-blink-features=AutomationControlled",
        "--test-type",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if os.uname().sysname == "Darwin" if hasattr(os, "uname") else False:
        launch_args.extend(["--use-mock-keychain", "--password-store=basic"])
    for attempt, profile in enumerate([
        cdp_profile,
        base_profile,
        paths.BROWSER_DATA_DIR / f"scan_{tag}_user_data_dir_{int(time.time())}",
    ]):
        profile.mkdir(parents=True, exist_ok=True)
        try:
            return await playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile),
                headless=False,
                executable_path=browser_paths[0],
                no_viewport=True,
                args=launch_args,
            )
        except Exception:  # noqa: BLE001 - 占用了就换目录再来
            continue
    raise ScanError("扫码窗口启动失败，可能是上一次的扫码窗口没关干净，关掉该平台的浏览器窗口后重试")


def _purge_expired() -> None:
    now = time.time()
    for session_id, session in list(_SESSIONS.items()):
        if now - session.updated_at <= SESSION_TTL_SECONDS:
            continue
        _SESSIONS.pop(session_id, None)
        session.cancel_requested = True
        # 会话过期时浏览器窗口也要收掉，不能留一个没人管的窗口
        context = session.context
        loop = session.loop
        if context is None or loop is None:
            continue
        try:
            loop.call_soon_threadsafe(lambda: asyncio.ensure_future(_close_context(context)))
        except RuntimeError:  # noqa: BLE001 - 循环已经关了
            pass


def get_session(session_id: str) -> Optional[ScanSession]:
    with _LOCK:
        _purge_expired()
        return _SESSIONS.get(session_id)


def _capture_qr(session: "ScanSession", qr_code: str) -> None:
    """登录流程交出来的二维码：转成 data URL 存进会话。"""
    data_url = _qr_data_url(qr_code)
    if not data_url:
        return
    if data_url == session.qr_image:
        # 同一张图重复送到，不更新时间戳，超时回收才不会被拖住
        return
    session.qr_image = data_url
    if session.status == STATUS_STARTING:
        session.status = STATUS_WAITING
        session.message = "浏览器窗口已打开，请用手机扫码"
    session.touch()


@dataclass
class _QrFetcher:
    """记住平台是怎么把二维码取出来的，二维码轮换时照着再取一次。"""

    session: "ScanSession"
    page: Any = None
    selector: str = ""
    kind: str = ""


def _patch_qr_fetchers(session: "ScanSession") -> tuple[Dict[str, Any], _QrFetcher]:
    """接管平台取二维码的动作。返回原实现和取法记录。"""
    originals: Dict[str, Any] = {name: getattr(tools_utils, name) for name in QR_FETCHER_ATTRS}
    state = _QrFetcher(session=session)

    async def find_login_qrcode(page: Any, selector: str) -> str:
        result = await originals["find_login_qrcode"](page, selector)
        state.page, state.selector, state.kind = page, selector, "selector"
        _capture_qr(session, result)
        return result

    async def find_qrcode_img_from_canvas(page: Any, canvas_selector: str) -> str:
        result = await originals["find_qrcode_img_from_canvas"](page, canvas_selector)
        state.page, state.selector, state.kind = page, canvas_selector, "canvas"
        _capture_qr(session, result)
        return result

    tools_utils.find_login_qrcode = find_login_qrcode
    tools_utils.find_qrcode_img_from_canvas = find_qrcode_img_from_canvas
    return originals, state


async def _refresh_qr_loop(originals: Dict[str, Any], state: _QrFetcher) -> None:
    """二维码过期会换一张，定时重新取，前端展示的不能是过期那张。"""
    while True:
        await asyncio.sleep(QR_REFRESH_SECONDS)
        page, selector, kind = state.page, state.selector, state.kind
        if page is None or not selector:
            continue
        try:
            if kind == "canvas":
                raw = await asyncio.wait_for(
                    originals["find_qrcode_img_from_canvas"](page, selector), timeout=8)
            else:
                raw = await asyncio.wait_for(
                    originals["find_login_qrcode"](page, selector), timeout=8)
        except Exception:  # noqa: BLE001 - 这一轮取不到就等下一轮
            continue
        _capture_qr(state.session, raw)


def _load_login_class(platform: str):
    spec = PLATFORM_LOGIN[platform]
    module = importlib.import_module(spec["module"])
    return getattr(module, spec["class"])


def start(platform: str, account_id: str = "") -> ScanSession:
    """开始一次扫码登录，返回会话；同一平台同时只允许一次。"""
    if platform not in PLATFORM_LOGIN:
        raise ValueError(f"该平台不支持扫码登录：{platform}")
    if platform not in platform_auth.PLATFORM_CATALOG:
        raise ValueError(f"不支持的平台：{platform}")
    target = str(account_id or "").strip()
    if target and platform_auth.get_record(platform, target) is None:
        raise ValueError("指定的账号不存在或已被删除")

    with _LOCK:
        _purge_expired()
        for session in _SESSIONS.values():
            if session.status in (STATUS_STARTING, STATUS_WAITING):
                # 二维码是从全局的 utils.show_qrcode 拦下来的，同一时间只能有一个扫码流程
                raise ValueError(f"已有扫码登录正在进行中（{session.platform}），请先完成或取消")
        session = ScanSession(session_id=platform + "-" + str(int(time.time() * 1000)),
                              platform=platform, account_id=target)
        _SESSIONS[session.session_id] = session

    try:
        session.loop = asyncio.get_running_loop()
        session.task = session.loop.create_task(_run_login(session))
    except RuntimeError:
        # 没有事件循环可挂（同步调用），只能退回去同步跑
        _SESSIONS.pop(session.session_id, None)
        raise ValueError("扫码登录需要在服务进程内运行")
    return session


async def cancel(session_id: str) -> Optional[ScanSession]:
    """取消一次扫码登录：关掉浏览器窗口。"""
    session = get_session(session_id)
    if session is None:
        return None
    if session.status in TERMINAL_STATUS:
        return session
    session.cancel_requested = True
    session.finish(STATUS_CANCELLED, "浏览器窗口已关闭")
    context = session.context
    if context is not None:
        await _close_context(context)
    return session


async def confirm(session_id: str) -> Optional[ScanSession]:
    """用户点了「我已扫码」：立刻看一眼浏览器里的登录凭据，到位就存盘。"""
    session = get_session(session_id)
    if session is None:
        return None
    if session.status in TERMINAL_STATUS:
        return session

    context = session.context
    if context is None:
        session.message = "浏览器还没就绪，请稍候再试"
        session.touch()
        return session

    try:
        cookies = await context.cookies()
    except Exception as exc:  # noqa: BLE001 - 浏览器被关掉了
        session.finish(STATUS_FAILED, f"读取登录态失败：{exc}")
        return session

    if not has_valid_login(session.platform, cookies):
        session.message = "还没识别到登录凭据，确认扫码完成后再点一次"
        session.touch()
        return session

    _save(session, cookies)
    if session.status == STATUS_SAVED:
        # 存好了就把窗口收掉，登录流程还挂在页面上的等待也一并结束
        session.cancel_requested = True
        await _close_context(context)
    return session


def _platform_cookies(platform: str, cookies: list) -> list:
    """只留该平台自己的 Cookie，外加判定登录用的关键名字。

    扫码窗口会把同一浏览器里别的站点（例如第三方账号登录时的谷歌）的 Cookie
    一起交回来：存进平台配置既没用，注入浏览器时还可能因为前缀规则整批被拒。
    ``EXTRA_COOKIE_DOMAINS`` 里的域名是例外：YouTube 的登录态本身横跨
    ``youtube.com`` 与 ``google.com``，只留 youtube.com 会把 ``SAPISID`` 之外的
    一整套 Google 会话 Cookie 丢掉，Studio 那边打开会是未登录页。

    同名 Cookie 最后只留一份：``.youtube.com`` 与 ``.google.com`` 各存一份
    ``__Secure-1PSIDTS`` 之类的轮换标记，拼成一条 Cookie 头就是同名冲突。
    """
    site = str((platform_auth.PLATFORM_CATALOG.get(platform) or {}).get("domain") or "")
    site = site.lstrip(".").lower()
    extras = tuple(item for item in EXTRA_COOKIE_DOMAINS.get(platform, ()) if item)
    kept = []
    for cookie in cookies:
        name = str(cookie.get("name") or "").strip()
        if not name:
            continue
        domain = str(cookie.get("domain") or "").lstrip(".").lower()
        if not site or not domain:
            kept.append(cookie)
            continue
        if domain == site or domain.endswith("." + site) or site.endswith("." + domain):
            kept.append(cookie)
            continue
        # 附加域只认主域本身：Google 还会往 accounts.google.com / myaccount.google.com
        # 各发一份同名 Cookie，收进来就是重复项。
        if any(domain == item for item in extras):
            kept.append(cookie)
    return _dedupe_cookie_domains(kept, site)


def _dedupe_cookie_domains(cookies: list, site: str) -> list:
    """同名 Cookie 只留一份，优先站点自己的域（与浏览器发给该站点的取法一致）。"""
    best: Dict[str, tuple] = {}
    order = []
    for cookie in cookies:
        name = str(cookie.get("name") or "").strip()
        rank = _domain_rank(str(cookie.get("domain") or ""), site)
        if name not in best:
            order.append(name)
            best[name] = (rank, cookie)
        elif rank < best[name][0]:
            best[name] = (rank, cookie)
    return [best[name][1] for name in order]


def _domain_rank(domain: str, site: str) -> tuple:
    """越小越优先：站点自己的域 → 域层级更具体的 → 其余。"""
    bare = str(domain or "").lstrip(".").lower()
    own = 0 if site and (bare == site or bare.endswith("." + site)) else 1
    return (own, -bare.count("."))


def _save(session: ScanSession, cookies: list) -> None:
    """把浏览器里的 Cookie 写进平台配置。"""
    cookies = _platform_cookies(session.platform, cookies)
    cookie_str = "; ".join(
        f"{cookie.get('name')}={cookie.get('value')}" for cookie in cookies if cookie.get("name")
    )
    if not cookie_str.strip():
        session.finish(STATUS_FAILED, "扫码完成但没取到 Cookie，登录态没有生效")
        return
    if not has_valid_login(session.platform, cookies):
        # 平台自己的登录流程说有登录，但按该平台的登录凭据判断并没有拿到，
        # 这种 cookie 存下来整理时也用不上，不如直接报出来让人重扫
        session.finish(STATUS_FAILED, "扫码后没有识别到该平台的登录凭据，请重新扫码")
        return
    try:
        platform_auth.sync_scan_credentials(
            session.platform,
            cookie_str,
            account="",
            profile_logged_in=True,
            account_id=session.account_id,
        )
    except ValueError as exc:
        session.finish(STATUS_FAILED, str(exc))
        return

    session.finish(STATUS_SAVED, "已保存登录态，整理时直接复用")


async def _page_confirms_login(
    platform: str, context: Any, page: Any, state: Dict[str, bool]
) -> bool:
    """页面自己说已登录才算数；顺手把「差最后一步」的平台补完。

    只按 Cookie 名判定会在 YouTube 上撒谎：Google 一登录完 SID / SAPISID 就
    到位了，YouTube 的 LOGIN_INFO 却要再走一遍 signin 跳转才发下来。这时候存
    下去的是一份「Google 已登录、YouTube 未登录」的半截凭据，几分钟后自动巡检
    就把它判成失效——用户看到的就是「刚登录成功就提示失效」。

    所以这里以页面为准：没有专属判据的平台直接放行（保持原行为），有判据的
    平台要页面明确说已登录；发现 Google 会话已就绪但 YouTube 还没登录时，自动
    跳一次 signin 把最后一步补上。
    """
    script = LOGIN_PAGE_CHECK_JS.get(platform)
    if not script:
        return True
    if await _eval_login_js(page, script):
        return True

    signin_url = POST_LOGIN_SIGNIN_URL.get(platform)
    gate_names = PRESIGNIN_COOKIE_NAMES.get(platform) or ()
    if not signin_url or not gate_names or state.get("signin_done"):
        return False
    try:
        cookies = await context.cookies()
    except Exception:  # noqa: BLE001 - 读不到就当作还没登录
        return False
    if not any(str(item.get("name") or "") in gate_names for item in cookies):
        return False

    state["signin_done"] = True
    try:
        await page.goto(signin_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(POST_SIGNIN_SETTLE_SECONDS)
    except Exception:  # noqa: BLE001 - 跳失败不致命，继续轮询 Cookie
        return False
    return await _eval_login_js(page, script)


async def _eval_login_js(page: Any, script: str) -> bool:
    """页面侧登录判据；页面在别的主机上（例如 accounts.google.com）时按未登录算。"""
    try:
        return bool(await page.evaluate(script))
    except Exception:  # noqa: BLE001 - 没有 ytcfg 的页面或已跳走
        return False


async def _wait_for_browser_login(
    session: ScanSession, context: Any, timeout_sec: int = 180, page: Any = None
) -> bool:
    """当自动提取二维码失败或用户在已打开的浏览器窗口中直接操作登录时，持续轮询浏览器 Cookie 直到登录成功或关窗。"""
    if session.status == STATUS_STARTING:
        session.status = STATUS_WAITING
    session.message = "请在打开的浏览器窗口中完成扫码或登录，登录成功后将自动识别并保存"
    session.touch()

    deadline = time.time() + timeout_sec
    state: Dict[str, bool] = {}
    while time.time() < deadline and not session.cancel_requested:
        if session.status in TERMINAL_STATUS:
            return session.status == STATUS_SAVED
        try:
            pages = getattr(context, "pages", []) or []
            if not pages or all(p.is_closed() for p in pages):
                return False
            if page is None or page.is_closed():
                page = pages[-1]
            if not await _page_confirms_login(session.platform, context, page, state):
                await asyncio.sleep(1.5)
                continue
            cookies = await context.cookies()
            if has_valid_login(session.platform, cookies):
                return True
        except Exception:
            return False
        await asyncio.sleep(1.5)
    return False


async def _reset_scan_state(context: Any, page: Any) -> None:
    """把扫码专用 profile 里留着的旧登录态清掉。

    已经登录过时，页面不会再出登录入口与二维码，扫码流程就卡死了；
    抖音还会拿 localStorage 里的 HasUserLogin 判断登录，留着同样会被当成已登录。
    Playwright 的 domain 过滤匹配不上 ".bilibili.com" 这种带点的 cookie 域名，
    而扫码用的 profile 本来就只服务这一个平台，直接全清最稳。
    """
    try:
        await context.clear_cookies()
    except Exception:  # noqa: BLE001 - 清不掉就按原来的状态往下走
        pass
    try:
        await page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
    except Exception:  # noqa: BLE001 - 有些页面不让清
        pass


async def _run_login(session: ScanSession) -> None:
    """跑一次扫码登录：开浏览器 → 出二维码 → 等扫描 → 存 Cookie。"""
    platform = session.platform
    spec = PLATFORM_LOGIN[platform]

    previous_login_type = getattr(config, "LOGIN_TYPE", "")
    original_show_qrcode = tools_utils.show_qrcode

    tools_utils.show_qrcode = functools.partial(_capture_qr, session)
    originals, qr_state = _patch_qr_fetchers(session)
    refresh_task: Optional[asyncio.Task] = None
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            context = await _launch_context(playwright, platform, session.account_id)
            session.context = context
            refresh_task = asyncio.create_task(_refresh_qr_loop(originals, qr_state))
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(spec["url"], wait_until="domcontentloaded", timeout=60000)
                # 扫码是为了换一份新登录态：先把扫码专用 profile 里该平台的旧 cookie 清掉，
                # 已经登录过时页面不会再出登录入口与二维码
                await _reset_scan_state(context, page)
                await page.reload(wait_until="domcontentloaded", timeout=60000)

                if spec.get("module") and spec.get("class"):
                    login_class = _load_login_class(platform)
                    login = login_class("qrcode", context, page, "", "")
                    try:
                        await login.begin()
                    except BaseException as login_exc:  # noqa: BLE001
                        if session.cancel_requested:
                            session.finish(STATUS_CANCELLED, "已取消")
                            return
                        if session.status == STATUS_SAVED:
                            return
                        # 若页面二维码选择器一时未匹配或用户正在浏览器窗口中手动验证/扫码，
                        # 保持浏览器窗口开启并持续检测 Cookie，直到登录完成或用户关闭窗口
                        logged_in = await _wait_for_browser_login(session, context, page=page)
                        if not logged_in and session.status not in TERMINAL_STATUS:
                            raise login_exc
                else:
                    logged_in = await _wait_for_browser_login(session, context, timeout_sec=300, page=page)
                    if not logged_in and session.status not in TERMINAL_STATUS:
                        raise ScanError("未检测到登录成功状态，请完成登录后重试")

                if session.cancel_requested:
                    session.finish(STATUS_CANCELLED, "已取消")
                    return
                if session.status == STATUS_SAVED:
                    return

                # 登录成功后回访首页，让平台把主域名的登录 Cookie 也发下来
                try:
                    await page.goto(spec["home"], wait_until="domcontentloaded", timeout=30000)
                    await asyncio.sleep(2)
                    if platform == "wb":
                        await page.goto("https://m.weibo.cn", wait_until="domcontentloaded", timeout=30000)
                        await asyncio.sleep(2)
                except Exception:  # noqa: BLE001 - 回访失败不影响已拿到的登录态
                    pass

                cookies = await context.cookies()
                if not has_valid_login(platform, cookies):
                    # 有些平台写主域 Cookie 稍慢，再等最多 15 秒
                    await _wait_for_browser_login(session, context, timeout_sec=15, page=page)
                    cookies = await context.cookies()
                _save(session, cookies)
            finally:
                if refresh_task is not None:
                    refresh_task.cancel()
                session.context = None
                try:
                    await context.close()
                except Exception:  # noqa: BLE001 - 关窗失败无所谓
                    pass
    except BaseException as exc:  # noqa: BLE001 - 登录类用 sys.exit() 表示失败
        if session.cancel_requested:
            session.finish(STATUS_CANCELLED, "已取消")
        else:
            session.finish(STATUS_FAILED, _failure_message(exc))
    finally:
        tools_utils.show_qrcode = original_show_qrcode
        for name, original in originals.items():
            setattr(tools_utils, name, original)
        config.LOGIN_TYPE = previous_login_type


def _failure_message(exc: BaseException) -> str:
    text = str(exc).strip()
    if isinstance(exc, SystemExit):
        return "扫码登录没有完成：二维码超时或被风控，请重试"
    if isinstance(exc, ScanError):
        return text
    if not text:
        return f"扫码登录失败：{type(exc).__name__}"
    return f"扫码登录失败：{text}"
