# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""抖音创作中心网页上传通道（发布侧，docs/14 §8）。

零配置的来源：登录态只读 ``platform_auth`` 的 ``dy`` 扫码结果，不新增发布
凭据、不写回、不碰采集账号的轮换游标；请求没带账号时跟随 ``default_account_id``
（只读语义，不是会写游标的 ``pick_account_for_run``）。

上传走创作中心页面（``creator.douyin.com/creator-micro/content/upload``）：

1. 选文件 → 等编辑器出现 → 填标题（≤30 字）与简介（标签写成 ``#tag``）；
2. 选「公开 / 仅自己可见」→ 等上传完成、发布按钮可点 → 点「发布」；
3. **读回**：拦截 ``/web/api/media/aweme/create`` 的**响应**拿作品 ID，
   可见性到内容管理页按标题找行读状态文案；读不到就是 ``unknown`` 并给警示，
   绝不当成功，也绝不回显请求值。

AGENTS.md §4 是硬约束：有头 + 窗口在屏幕外，启动参数只写一份
（``browser_args.PUBLISH_HEADFUL_ARGS``），不走 ``BrowserLauncher`` 的有头分支。

Cookie 只注入登录凭证白名单（``AUTH_COOKIE_NAMES``）：实测把采集 Cookie 全量
灌进新 profile 时，``bd_ticket_guard_*`` / ``__security_*`` / ``s_v_web_id`` 等
设备指纹与当前浏览器不匹配，创作中心直接返回「为保护账号安全」拦截页；只带
会话 Cookie 则首页与上传页都能正常打开。

最大工程风险：创作中心 DOM 改版。选择器全在 ``SELECTORS``；超时/空结果一律
先 ``describe_page`` 读现场再出文案，不猜「被风控」。``smoke()`` 只读：打开上传页、
数文件输入框，不传文件、不点发布。
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import paths
from api.services import platform_auth
from api.services.login_probe import LOGIN_COOKIE_NAMES

from .. import browser_args
from ..base import PublishError
from .base import UploadProvider, UploadRequest, UploadResult, ensure_local_file

UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"
MANAGE_URL = "https://creator.douyin.com/creator-micro/content/manage"
WATCH_URL = "https://www.douyin.com/video/"
CREATE_API_HINT = "/web/api/media/aweme/create"

EDITOR_TIMEOUT_MS = 60000
UPLOAD_FINISH_TIMEOUT_MS = 180000
UPLOAD_FINISH_MAX_MS = 900000
CREATE_RESPONSE_TIMEOUT_MS = 120000
MANAGE_READY_TIMEOUT_MS = 45000
LABEL_GRACE_MS = 20000
CONFIRM_TIMEOUT_MS = 5000
VISIBILITY_CONFIRM_MS = 5000
_POLL_MS = 500

# 抖音标题上限 30 字、简介 1000 字；标签在简介里写成 #tag。
TITLE_LIMIT = 30
DESC_LIMIT = 1000

# 只注入登录凭证；设备指纹 Cookie（bd_ticket_guard_* / __security_* / s_v_web_id
# / fpk* 等）与扫描时的浏览器绑定，搬进发布 profile 会触发「为保护账号安全」。
AUTH_COOKIE_NAMES = (
    "sessionid",
    "sessionid_ss",
    "sid_guard",
    "sid_tt",
    "uid_tt",
    "uid_tt_ss",
    "ttwid",
    "odin_tt",
    "UIFID",
    "UIFID_TEMP",
    "passport_csrf_token",
    "passport_csrf_token_default",
    "passport_auth_mix_state",
    "passport_assist_user",
    "IsDouyinActive",
    "login_time",
    "sid_ucp_v1",
    "ssid_ucp_v1",
)

# 创作中心的内容管理页把作品状态写成文案；只认白名单里的可见性标签。
MANAGE_VISIBILITY_LABELS = ("仅自己可见", "公开", "好友可见", "私密")
MANAGE_ROW_SELECTORS = (
    "[data-e2e='video-item']",
    "div[class*='video-card']",
    "div[class*='work-card']",
)
VIDEO_ID_RE = re.compile(r"/video/(\d{8,})")

# UI 改版时只改这里；每项都是候选选择器，按顺序命中第一个。
SELECTORS: Dict[str, Tuple[str, ...]] = {
    "file_input": ("input[type=file]",),
    "title": (
        "input[placeholder*='作品标题']",
        "input[placeholder*='标题']",
        "textarea[placeholder*='标题']",
    ),
    "description": (
        "div[data-placeholder*='作品简介']",
        "div[data-placeholder*='简介']",
        "textarea[placeholder*='简介']",
        "div[contenteditable='true']",
    ),
    # 2026-11-23 实测：可见性在「发布设置」区，首屏不渲染，滚到底才出现；
    # 选项是 label[data-checked] 单选，文案「公开 / 好友可见 / 仅自己可见」。
    "private": (
        "label:text-is('仅自己可见')",
        "label:has-text('仅自己可见')",
        "text=仅自己可见",
    ),
    "public": (
        "label:text-is('公开')",
        "label:has-text('公开')",
        "text=公开",
    ),
    "confirm": (
        "button:has-text('确认发布')",
        "button:has-text('确定')",
    ),
}

_LOG = logging.getLogger(__name__)


def _publish_profile_dir() -> Path:
    """发布用独立 profile，避免和采集浏览器抢同一个 user_data_dir 锁。"""
    return Path(paths.BROWSER_DATA_DIR) / "publish_dy"


def resolved_account_id(account_id: str = "") -> str:
    """请求没带账号就跟随默认账号（只读，不写采集轮换游标）。"""
    account_id = str(account_id or "").strip()
    if account_id:
        return account_id
    try:
        return str(platform_auth.default_account_id("dy") or "")
    except Exception:  # noqa: BLE001 - 读不到账号时按空串走，由登录态判定报错
        return ""


def cookie_pairs(account_id: str = "") -> List[Dict[str, Any]]:
    """把采集 Cookie 按登录凭证白名单转成 Playwright add_cookies 的形状。

    创作中心与主站同域，扫码登录的 ``sessionid`` / ``sid_guard`` 直接可用；
    设备指纹 Cookie 必须丢掉，否则会拿到风控拦截页。未配置 / 失效时返回
    空列表，由调用方判未登录。
    """
    raw = platform_auth.get_cookies("dy", resolved_account_id(account_id))
    if not raw:
        return []
    parsed = platform_auth.parse_cookie_string(raw)
    wanted = set(AUTH_COOKIE_NAMES)
    return [
        {"name": name, "value": value, "domain": ".douyin.com", "path": "/", "secure": True}
        for name, value in parsed.items()
        if name in wanted and value
    ]


def inject_login_cookies(context: Any, account_id: str = "") -> int:
    pairs = cookie_pairs(account_id)
    if not pairs:
        return 0
    try:
        context.add_cookies(pairs)
    except Exception as exc:  # noqa: BLE001 - 注入失败交给随后的登录态判定
        _LOG.warning("注入抖音登录 Cookie 失败：%s", type(exc).__name__)
        return 0
    return len(pairs)


def logged_in(context: Any) -> bool:
    """只按 cookie 名精确比对；不读 document.cookie、不信页面 JS 标记。"""
    wanted = set(LOGIN_COOKIE_NAMES.get("dy") or ())
    if not wanted:
        return False
    try:
        names = {str(item.get("name") or "") for item in context.cookies()}
    except Exception:  # noqa: BLE001
        return False
    return bool(names & wanted)


def describe_page(page: Any) -> Dict[str, Any]:
    """超时 / 空结果时先读现场，再决定文案；不许猜原因。"""
    evidence: Dict[str, Any] = {
        "title": "",
        "url": "",
        "file_inputs": 0,
        "excerpt": "",
        "text": "",
    }
    for key, getter in (("title", "title"), ("url", "url")):
        try:
            value = getattr(page, getter)
            evidence[key] = str(value() if callable(value) else value)
        except Exception:  # noqa: BLE001
            pass
    try:
        evidence["file_inputs"] = int(page.locator(SELECTORS["file_input"][0]).count())
    except Exception:  # noqa: BLE001
        pass
    try:
        evidence["excerpt"] = re.sub(r"\s+", " ", str(page.content())[:400])[:180]
    except Exception:  # noqa: BLE001
        pass
    try:
        evidence["text"] = re.sub(r"\s+", " ", str(page.locator("body").inner_text()))[:200]
    except Exception:  # noqa: BLE001
        pass
    return evidence


# 创作中心对可疑会话返回的拦截页文案；命中了才说「风控」，不靠猜。
RISK_PAGE_MARKERS = ("为保护账号安全", "页面暂时无法打开")


def looks_like_risk_page(evidence: Dict[str, Any]) -> bool:
    haystack = f"{evidence.get('text') or ''}{evidence.get('excerpt') or ''}"
    return any(marker in haystack for marker in RISK_PAGE_MARKERS)


def _risk_page_error(page: Any, evidence: Optional[Dict[str, Any]] = None) -> PublishError:
    evidence = evidence if evidence is not None else describe_page(page)
    return PublishError(
        "抖音创作中心拦截了当前会话",
        "现场：页面显示「为保护账号安全」拦截页。请到「平台配置」重新扫码登录"
        "抖音后再试；若反复出现，请先在浏览器里打开创作中心确认账号状态。"
        f"地址={evidence['url']!r}。",
    )


def _first(page: Any, key: str) -> Any:
    for selector in SELECTORS[key]:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0:
                return locator
        except Exception:  # noqa: BLE001 - 候选不命中就试下一个
            continue
    return None


def _find_visible(page: Any, key: str) -> Any:
    for selector in SELECTORS[key]:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0 and locator.is_visible():
                return locator
        except Exception:  # noqa: BLE001
            continue
    return None


def _wait_visible(page: Any, key: str, timeout_ms: int) -> Any:
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    while True:
        target = _find_visible(page, key)
        if target is not None:
            return target
        if time.monotonic() >= deadline:
            return None
        _sleep(page, _POLL_MS)


def _sleep(page: Any, ms: int) -> None:
    try:
        page.wait_for_timeout(ms)
    except Exception:  # noqa: BLE001 - 假页面没有这个方法
        time.sleep(ms / 1000.0)


def _evidence_error(page: Any, step: str) -> PublishError:
    evidence = describe_page(page)
    if looks_like_risk_page(evidence):
        return _risk_page_error(page, evidence)
    return PublishError(
        f"抖音创作中心{step}失败",
        "现场：页面标题={title!r}、地址={url!r}、文件输入框={file_inputs} 个。"
        "请确认已登录创作中心且页面未要求验证；若 UI 已改版需更新选择器。".format(**evidence),
    )


class DouyinSession:
    """持有一个浏览器会话；测试可注入同名鸭子类型对象，不依赖 Playwright。"""

    def __init__(self, page: Any, context: Any = None, playwright: Any = None):
        self.page = page
        self.context = context
        self.playwright = playwright
        self.create_responses: List[dict] = []
        if page is not None:
            self._collect_responses(page)

    def _collect_responses(self, page: Any) -> None:
        def handler(response: Any) -> None:
            try:
                if CREATE_API_HINT not in str(response.url):
                    return
                payload = response.json()
            except Exception:  # noqa: BLE001 - 响应体拿不到就等超时报现场
                return
            if isinstance(payload, dict):
                self.create_responses.append(payload)

        try:
            page.on("response", handler)
        except Exception:  # noqa: BLE001 - 假页面没有事件总线
            pass

    def close(self) -> None:
        for target in (self.context, self.playwright):
            if target is None:
                continue
            try:
                target.close() if hasattr(target, "close") else target.stop()
            except Exception:  # noqa: BLE001 - 关浏览器失败不影响已完成的上传结果
                _LOG.warning("关闭发布浏览器会话失败：%s", type(target).__name__)


def open_session(request: UploadRequest) -> DouyinSession:
    """真机：起有头屏外浏览器 → 注入 Cookie → 开创作中心上传页。

    测试 monkeypatch 这个函数即可跑完整流程，不需要真的连抖音。
    """
    from playwright.sync_api import sync_playwright

    profile = _publish_profile_dir()
    profile.mkdir(parents=True, exist_ok=True)
    driver = sync_playwright().start()
    try:
        context = driver.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            headless=browser_args.PUBLISH_HEADFUL,
            args=list(browser_args.PUBLISH_HEADFUL_ARGS),
            executable_path=browser_args.chrome_executable() or None,
            viewport={"width": 1280, "height": 900},
            accept_downloads=True,
        )
    except Exception as exc:  # noqa: BLE001
        driver.stop()
        raise PublishError("启动发布浏览器失败", f"{type(exc).__name__}: {exc}") from exc

    # 旧版本把全量 Cookie 注入过这个 profile，残留的设备指纹会继续触发拦截页；
    # 每轮清空后只写回登录凭证白名单，结果可复现。
    try:
        context.clear_cookies()
    except Exception:  # noqa: BLE001 - 清不掉就按现有 Cookie 继续，登录态判定兜底
        pass
    injected = inject_login_cookies(context, request.account_id)
    if not logged_in(context):
        try:
            context.pages and context.pages[0].wait_for_timeout(6000)
        except Exception:  # noqa: BLE001
            pass
    if not logged_in(context):
        DouyinSession(None, context, driver).close()
        raise PublishError(
            "抖音登录态不可用，请到「平台配置」扫码登录抖音",
            f"只读检查未发现关键 Cookie（{', '.join(LOGIN_COOKIE_NAMES.get('dy') or ())}）；"
            f"注入 {injected} 条。",
        )
    page = context.pages[0] if context.pages else context.new_page()
    try:
        page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=45000)
    except Exception as exc:  # noqa: BLE001
        evidence = describe_page(page)
        DouyinSession(page, context, driver).close()
        if looks_like_risk_page(evidence):
            raise _risk_page_error(page, evidence) from exc
        raise PublishError(
            "打开抖音创作中心上传页超时",
            f"现场：标题={evidence['title']!r}、地址={evidence['url']!r}。"
            "浏览器已按要求有头屏外启动，请先确认网络与登录态。",
        ) from exc
    # SPA 渲染后先认拦截页，避免白等 60 秒再报「改版」
    _sleep(page, 1500)
    early = describe_page(page)
    if looks_like_risk_page(early):
        DouyinSession(page, context, driver).close()
        raise _risk_page_error(page, early)
    try:
        page.wait_for_selector(SELECTORS["file_input"][0], state="attached", timeout=EDITOR_TIMEOUT_MS)
    except Exception:  # noqa: BLE001
        evidence = describe_page(page)
        DouyinSession(page, context, driver).close()
        if looks_like_risk_page(evidence):
            raise _risk_page_error(page, evidence)
        raise PublishError(
            "抖音创作中心上传页没有文件输入框",
            f"等了 {EDITOR_TIMEOUT_MS // 1000} 秒仍没找到 input[type=file]。"
            f"现场：标题={evidence['title']!r}、地址={evidence['url']!r}、"
            f"正文开头={evidence['excerpt']!r}。创作中心改版时先改 SELECTORS。",
        )
    return DouyinSession(page, context, driver)


def select_file(page: Any, file_path: str) -> None:
    target = _first(page, "file_input")
    if target is None:
        raise _evidence_error(page, "选择文件")
    try:
        target.set_input_files(file_path)
    except Exception as exc:  # noqa: BLE001
        raise _evidence_error(page, "选择文件") from exc


def wait_editor(page: Any, timeout_ms: int = EDITOR_TIMEOUT_MS) -> bool:
    return _wait_visible(page, "title", timeout_ms) is not None


def fill_metadata(page: Any, request: UploadRequest) -> None:
    title = (request.title or "").strip()[:TITLE_LIMIT]
    if title:
        target = _wait_visible(page, "title", EDITOR_TIMEOUT_MS)
        if target is None:
            raise _evidence_error(page, "填写标题")
        try:
            target.fill(title)
        except Exception as exc:  # noqa: BLE001
            raise _evidence_error(page, "填写标题") from exc
    desc = (request.description or "").strip()
    tags = " ".join(f"#{tag.lstrip('#')}" for tag in request.tags if str(tag or "").strip())
    desc = f"{desc}\n{tags}".strip()[:DESC_LIMIT]
    if not desc:
        return
    target = _find_visible(page, "description")
    if target is None:
        # 简介是可选字段；没有输入框时把标签留在警示里，不把上传卡死
        request.warnings.append("未找到简介输入框，标签没有写入，请到创作中心手动补充。")
        return
    try:
        target.fill(desc)
    except Exception:  # noqa: BLE001 - 富文本编辑器偶尔拒 fill，退回键盘输入
        try:
            target.click()
            page.keyboard.type(desc)
        except Exception as exc:  # noqa: BLE001
            raise _evidence_error(page, "填写简介") from exc


def _radio_snapshot(page: Any) -> str:
    """现场加一条「当前可见性选项」：下次改版时直接看哪几个选项在、谁被选中。"""
    parts: List[str] = []
    try:
        for label in page.locator("label[data-checked]").all()[:16]:
            text = re.sub(r"\s+", "", str(label.inner_text()))
            if not text:
                continue
            state = "on" if str(label.get_attribute("data-checked")) == "true" else "off"
            parts.append(f"{text}={state}")
    except Exception:  # noqa: BLE001
        return ""
    return ",".join(parts)


def choose_visibility(page: Any, visibility: str) -> None:
    """只支持公开 / 仅自己可见；草稿不在本通道（没有可读回的作品 ID）。

    「谁可以看」位于「发布设置」区，首屏之外要先滚到底才会渲染；点完还要
    确认 ``data-checked`` 变成 true，抖音偶尔点了不生效。
    """
    if visibility not in ("private", "public"):
        raise PublishError(
            "抖音通道不支持该可见性",
            "可选「公开」或「仅自己可见」；草稿请到创作中心手动保存。",
        )
    scroll_to_publish_settings(page)
    target = _wait_visible(page, visibility, 15000)
    if target is None:
        scroll_to_publish_settings(page)
        target = _wait_visible(page, visibility, 5000)
    if target is None:
        raise PublishError(
            "抖音创作中心选择可见性失败",
            f"滚动到发布设置后仍找不到「{'仅自己可见' if visibility == 'private' else '公开'}」选项。"
            f"现场：页面标题={describe_page(page)['title']!r}、"
            f"可见性选项={_radio_snapshot(page) or '无'}；若 UI 已改版需更新选择器。",
        )
    try:
        target.click()
    except Exception as exc:  # noqa: BLE001
        raise _evidence_error(page, "选择可见性") from exc
    deadline = time.monotonic() + VISIBILITY_CONFIRM_MS / 1000.0
    while True:
        try:
            checked = str(target.get_attribute("data-checked") or "")
        except Exception:  # noqa: BLE001 - 老页面没有 data-checked，点完即算
            return
        if checked == "true":
            return
        if time.monotonic() >= deadline:
            raise PublishError(
                "抖音选择可见性没有生效",
                f"已点击目标选项但页面未标为选中；现场：可见性选项={_radio_snapshot(page) or '无'}。"
                "请到创作中心手动确认可见性后再发布。",
            )
        _sleep(page, 300)


def scroll_to_publish_settings(page: Any) -> None:
    """滚到底让「发布设置」区渲染：不滚动时该区块在有头窗口里根本不存在。"""
    for action in (
        lambda: page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)"),
        lambda: page.mouse.wheel(0, 2500),
        lambda: page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)"),
    ):
        try:
            action()
        except Exception:  # noqa: BLE001 - 假页面没有这些方法
            continue
        _sleep(page, 500)


PUBLISH_TEXTS = ("发布", "立即发布")


def _publish_button(page: Any) -> Any:
    """按可见 + 可用 + 精确文案挑「发布」按钮，避开「定时发布 / 存草稿」。"""
    try:
        buttons = page.locator("button").all()
    except Exception:  # noqa: BLE001
        return None
    for button in buttons:
        try:
            text = re.sub(r"\s+", "", str(button.inner_text()))
            if text in PUBLISH_TEXTS and button.is_visible() and button.is_enabled():
                return button
        except Exception:  # noqa: BLE001
            continue
    return None


def wait_upload_finished(page: Any, timeout_ms: int = UPLOAD_FINISH_TIMEOUT_MS) -> bool:
    """等「发布」按钮可点：文件还在传时它是禁用的，提前点会留下半成品。"""
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    while True:
        if _publish_button(page) is not None:
            return True
        if time.monotonic() >= deadline:
            return False
        _sleep(page, 1000)


def click_publish(page: Any) -> None:
    target = _publish_button(page)
    if target is None:
        raise _evidence_error(page, "点击发布")
    try:
        target.click()
    except Exception as exc:  # noqa: BLE001
        raise _evidence_error(page, "点击发布") from exc
    # 页面可能弹「确认发布」：出现就点，不出现不当作错误
    confirm = _wait_visible(page, "confirm", CONFIRM_TIMEOUT_MS)
    if confirm is not None:
        try:
            confirm.click()
        except Exception:  # noqa: BLE001 - 点不到交给响应超时报现场
            pass


ITEM_ID_KEYS = ("item_id", "aweme_id", "awemeId", "itemId", "video_id")


def extract_item_id(payload: Any) -> str:
    """从 create 接口响应里取作品 ID；认不出就返回空串，不许编占位值。"""
    if not isinstance(payload, dict):
        return ""
    for key in ITEM_ID_KEYS:
        value = payload.get(key)
        if value not in (None, "", 0, "0"):
            return str(value)
    for key in ("data", "aweme", "video", "item"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            found = extract_item_id(nested)
            if found:
                return found
    return ""


def wait_create_response(session: DouyinSession, timeout_ms: int = CREATE_RESPONSE_TIMEOUT_MS) -> dict:
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    while True:
        for payload in list(session.create_responses):
            if extract_item_id(payload):
                return payload
        if time.monotonic() >= deadline:
            return {}
        _sleep(session.page, _POLL_MS)


def _manage_rows(page: Any) -> list:
    for selector in MANAGE_ROW_SELECTORS:
        try:
            rows = page.locator(selector).all()
        except Exception:  # noqa: BLE001
            rows = []
        if rows:
            return rows
    return []


def _row_text(row: Any) -> str:
    try:
        return re.sub(r"\s+", " ", str(row.inner_text()))
    except Exception:  # noqa: BLE001
        return ""


def read_manage_row(page: Any, title: str, timeout_ms: int = MANAGE_READY_TIMEOUT_MS) -> Tuple[str, str]:
    """到内容管理页按标题找行，读 (作品 ID, 可见性文案)；读不到返回空串。

    刚发布的作品先是「审核中」，可见性标签可能晚一点才渲染，所以先等出带
    ID 的行，再给一段额外时间等标签；超时如实返回空标签（unknown）。
    """
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    found: Tuple[str, str] = ("", "")
    label_deadline: Optional[float] = None
    while True:
        for row in _manage_rows(page):
            text = _row_text(row)
            if title and title[:20] not in text:
                continue
            item_id = ""
            match = VIDEO_ID_RE.search(text)
            if match:
                item_id = match.group(1)
            visibility = next((label for label in MANAGE_VISIBILITY_LABELS if label in text), "")
            if item_id:
                if visibility:
                    return item_id, visibility
                if not found[0]:
                    found = (item_id, "")
                    label_deadline = time.monotonic() + LABEL_GRACE_MS / 1000.0
            elif visibility and not found[1]:
                found = ("", visibility)
        now = time.monotonic()
        if found[0] and label_deadline is not None and now >= label_deadline:
            return found
        if now >= deadline:
            return found
        reload_page = getattr(page, "reload", None)
        if not callable(reload_page):
            return found
        _sleep(page, 3000)
        try:
            reload_page(wait_until="domcontentloaded", timeout=45000)
        except Exception:  # noqa: BLE001
            return found


def _upload_timeout_ms(request: Any) -> int:
    try:
        size_mb = max(0.0, float(request.path.stat().st_size) / (1024 * 1024))
    except OSError:
        size_mb = 0.0
    return int(min(UPLOAD_FINISH_MAX_MS, max(UPLOAD_FINISH_TIMEOUT_MS, size_mb * 2500)))


class DouyinCreatorProvider(UploadProvider):
    code = "douyin_creator"
    platform = "douyin"

    def precheck(self, request: UploadRequest) -> None:
        ensure_local_file(request)
        if request.requested_visibility not in ("private", "public"):
            raise PublishError(
                "抖音通道不支持该可见性",
                "可选「公开」或「仅自己可见」；草稿请到创作中心手动保存。",
            )
        if not cookie_pairs(request.account_id):
            raise PublishError(
                "抖音登录态不可用，请到「平台配置」扫码登录抖音",
                "发布复用采集登录态，不需要单独授权；扫码一次即可。",
            )

    def upload(self, request: UploadRequest) -> UploadResult:
        session = open_session(request)
        warnings = request.warnings
        item_id = ""
        manage_text = ""
        try:
            page = session.page
            select_file(page, str(request.path))
            request.emit(0.1, "已选择文件")
            if not wait_editor(page):
                evidence = describe_page(page)
                if looks_like_risk_page(evidence):
                    raise _risk_page_error(page, evidence)
                raise PublishError(
                    "抖音创作中心编辑器没有出现",
                    f"选完文件后等了 {EDITOR_TIMEOUT_MS // 1000} 秒仍没有标题输入框。"
                    f"现场：页面标题={evidence['title']!r}、地址={evidence['url']!r}、"
                    f"文件输入框={evidence['file_inputs']} 个。"
                    "可能是文件格式被拒或页面改版，请到创作中心手动确认。",
                )
            fill_metadata(page, request)
            request.emit(0.3, "已填写作品信息")
            choose_visibility(page, request.requested_visibility)
            if not wait_upload_finished(page, _upload_timeout_ms(request)):
                evidence = describe_page(page)
                raise PublishError(
                    "等待视频上传完成超时，已中止发布",
                    f"等了 {_upload_timeout_ms(request) // 1000} 秒「发布」按钮仍不可点。"
                    f"现场：页面标题={evidence['title']!r}。"
                    "为避免留下半成品，本次没有点发布；请确认网络与文件大小后重试。",
                )
            request.emit(0.5, "视频已上传，提交发布")
            click_publish(page)
            request.emit(0.8, "已提交发布，等待平台响应")
            payload = wait_create_response(session)
            if not payload:
                evidence = describe_page(page)
                raise PublishError(
                    "抖音没有返回发布结果",
                    f"点「发布」后等了 {CREATE_RESPONSE_TIMEOUT_MS // 1000} 秒仍未收到"
                    f" {CREATE_API_HINT} 的响应。现场：页面标题={evidence['title']!r}、"
                    f"地址={evidence['url']!r}。请到创作中心确认作品是否已生成，避免重复发布。",
                )
            status_code = payload.get("status_code", payload.get("code"))
            item_id = extract_item_id(payload)
            if not item_id:
                detail = f"响应 status_code={status_code}、status_msg={payload.get('status_msg') or ''}".strip()
                raise PublishError(
                    "抖音创作中心拒绝了这次发布",
                    detail + "；请到创作中心确认是否已有作品，避免重复发布。",
                )
            request.emit(0.9, "已拿到作品 ID，读回作品状态")
            readback_page = page
            try:
                readback_page.goto(MANAGE_URL, wait_until="domcontentloaded", timeout=45000)
            except Exception:  # noqa: BLE001 - 读回失败不回滚已成功的发布
                pass
            managed_id, manage_text = read_manage_row(readback_page, request.title)
            if managed_id and not item_id:
                item_id = managed_id
            if not manage_text:
                warnings.append("内容管理页未读到可见性标签，状态需人工确认。")
        finally:
            session.close()

        result = UploadResult()
        result.platform_item_id = item_id
        result.platform_url = f"{WATCH_URL}{item_id}" if item_id else ""
        result.platform_fields = {
            "visibility_text": manage_text,
            "readback_source": "creator_manage_dom",
        }
        request.emit(1.0, "上传流程结束")
        return result

    def readback(self, request: UploadRequest, result: UploadResult) -> str:
        return str(result.platform_fields.get("visibility_text") or "")

    def smoke(self, account_id: str = "") -> Dict[str, Any]:
        """只读自检：起浏览器、注入 Cookie、打开上传页、数文件输入框；不传文件。"""
        request = UploadRequest(
            platform=self.platform,
            channel=self.code,
            work_id="smoke",
            file_path="",
            title="",
            account_id=account_id,
        )
        pairs = cookie_pairs(account_id)
        if not pairs:
            return {"channel": self.code, "ok": False, "reason": "没有可用的 dy 登录 Cookie"}
        try:
            session = open_session(request)
        except PublishError as exc:
            return {"channel": self.code, "ok": False, "reason": exc.message, "detail": exc.detail}
        try:
            evidence = describe_page(session.page)
            ok = bool(evidence["file_inputs"])
            if ok:
                reason = ""
            elif looks_like_risk_page(evidence):
                reason = "创作中心返回「为保护账号安全」拦截页，请重新扫码登录抖音再试"
            else:
                reason = "上传页未找到文件输入框，创作中心 UI 可能已改版"
            return {
                "channel": self.code,
                "ok": ok,
                "reason": reason,
                "injected_cookies": len({str(item.get("name") or "") for item in pairs}),
                "logged_in": logged_in(session.context) if session.context else False,
                "evidence": evidence,
            }
        finally:
            session.close()


__all__ = [
    "AUTH_COOKIE_NAMES",
    "CREATE_API_HINT",
    "DouyinCreatorProvider",
    "DouyinSession",
    "MANAGE_URL",
    "RISK_PAGE_MARKERS",
    "SELECTORS",
    "UPLOAD_URL",
    "choose_visibility",
    "click_publish",
    "cookie_pairs",
    "describe_page",
    "extract_item_id",
    "fill_metadata",
    "inject_login_cookies",
    "logged_in",
    "looks_like_risk_page",
    "open_session",
    "read_manage_row",
    "resolved_account_id",
    "scroll_to_publish_settings",
    "select_file",
    "wait_create_response",
    "wait_editor",
    "wait_upload_finished",
]
