# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""YouTube Studio 浏览器自动化通道（docs/14 §8.2）。

零配置的来源：登录态只读 ``platform_auth`` 的 ``yt`` Cookie，不新增 store、
不写回、不碰采集账号的轮换游标。这是「发布授权 != 采集登录」的唯一例外。

AGENTS.md §4 在本通道是硬约束：有头 + 窗口在屏幕外，启动参数全发布侧只写
一份（``browser_args.PUBLISH_HEADFUL_ARGS``），用 ``launch_persistent_context``
直接控，不走 ``BrowserLauncher.launch_browser``（有头分支会加
``--start-maximized`` 把窗口弹到屏幕上）。登录态判定只看 ``context.cookies()``
里的 cookie 名，不读 ``document.cookie.includes``，也不先信页面 JS 标记。

最大工程风险：Studio **没有结构化可见性接口**。上传完成后到视频列表页读 DOM
状态标签；解析不出一律 ``actual_visibility = unknown`` 并给警示，绝不当成功。
大文件失败只能整体重传，且可能已在平台留下重复作品，所以禁止自动 failover。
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

# 必须走 www.youtube.com/upload 这个入口，它会重定向到
# studio.youtube.com/channel/<频道 ID>/videos/upload 并**自动弹出上传对话框**。
# 直接打开 studio.youtube.com/channel/videos/upload（占位频道 ID）会被 Studio
# 判成无效路由，只渲染一张「糟糕，出了点问题」的错误页，且没有输入框可点。
STUDIO_UPLOAD_URL = "https://www.youtube.com/upload"
# 对话框是异步渲染的：domcontentloaded 之后还要等 Studio 前端把上传组件挂上。
UPLOAD_DIALOG_TIMEOUT_MS = 30000
# 选完文件后 Studio 还要把「上传」视图切成「详细信息」表单，实测 3~6 秒
# （``ytcp-uploads-dialog`` 已在但 ``#title-textarea`` 还没挂上）。
METADATA_FORM_TIMEOUT_MS = 60000
# 2024 之后的 Studio 把可见性放到第 4 步「公开范围」，要点几次「继续」才渲染。
VISIBILITY_STEP_TIMEOUT_MS = 30000
SAVE_BUTTON_TIMEOUT_MS = 30000
KIDS_QUESTION_TIMEOUT_MS = 8000
# 保存之后 Studio 还要把上传与转码跑完；这时导航走会把上传掐断，
# 作品只剩「草稿」而且没有视频 ID，读回必然失败。
DIALOG_CLOSE_TIMEOUT_MS = 90000
# 对话框收尾按文件大小放宽：118MB + 转码，90 秒必然不够（2026-11-14 实测 112 秒
# 全程里就有 90 秒耗在这里）。封顶 20 分钟，避免异常任务永久占住单线程队列。
DIALOG_CLOSE_MAX_MS = 1200000
LIST_READY_TIMEOUT_MS = 60000
UPLOAD_FINISH_TIMEOUT_MS = 180000
# 上传窗口也按文件大小放宽（每 MB 2.5 秒），封顶 15 分钟
UPLOAD_FINISH_MAX_MS = 900000
# 有了视频 ID 之后，再给平台这么久把可见性标签渲染出来
LABEL_GRACE_MS = 30000
# 上传没跑完就点「保存」，Studio 只会把作品留成草稿并且不生成视频 ID
_UPLOADING_HINTS = ("正在上传", "正在保存")
_UPLOAD_DONE_HINTS = ("上传完毕", "处理中", "正在检查", "检查完毕")
_POLL_MS = 500
STUDIO_VIDEOS_URL = "https://studio.youtube.com/channel/videos"
WATCH_URL = "https://www.youtube.com/watch?v="
CHANNEL_ID_RE = re.compile(r"/channel/(UC[\w-]{20,})")
VIDEO_ID_RE = re.compile(r"/video/([\w-]{11})|youtu\.be/([\w-]{11})")
# 列表行里的可见性现在是纯文本，没有 #privacy-status 节点
VISIBILITY_LABELS = ("私享", "不公开列出", "公开", "草稿", "私密")

# UI 改版时只改这里，不散落到各步骤里；每项都是候选选择器，按顺序命中第一个。
SELECTORS: Dict[str, Tuple[str, ...]] = {
    "file_input": ("input[type=file]", "input#file-input"),
    "title": ("#title-textarea #textbox", "#title-textarea", "[aria-label*='标题']"),
    "description": ("#description-textarea #textbox", "#description-textarea"),
    "tags": ("#tags-container input", "[aria-label*='标签']"),
    # 新版 Studio 的必填项「内容是否面向儿童」；不回答「保存」永远是灰的。
    # Studio 改版后这个单选框换过宿主元素（paper-radio / ytcp-radio / 原生 input），
    # 这里同时保留 name 与可见文案两种兜底，任何一版都能命中。
    "kids_not": (
        "tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']",
        "ytcp-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']",
        "input[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']",
        "[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']",
        "tp-yt-paper-radio-button:has-text('不，内容不是面向儿童的')",
        "ytcp-radio-button:has-text('不，内容不是面向儿童的')",
        "text=不，内容不是面向儿童的",
    ),
    "private": ("tp-yt-paper-radio-button[name='PRIVATE']", "[name='PRIVATE']"),
    "unlisted": ("tp-yt-paper-radio-button[name='UNLISTED']", "[name='UNLISTED']"),
    "next": ("#next-button",),
    # 四步对话框把所有步骤都渲染进 DOM，隐藏的 #done-button 也算 count=1，
    # 所以要按「可见」挑，不能只按 count。
    "save": ("#done-button", "#save-button", "ytcp-button#done-button", "[aria-label*='保存']"),
    "draft": ("[aria-label*='存草稿']", "#draft-button"),
    "rows": ("#video-list ytcp-video-row", "ytcp-video-row"),
    "dialog": ("ytcp-uploads-dialog",),
    "row_title": ("#video-title", ".video-title"),
    "row_visibility": ("#privacy-status", ".privacy-status", "[aria-label*='可见']"),
    "row_link": ("a#video-title", "a[href*='watch']"),
}

_LOG = logging.getLogger(__name__)


def _publish_profile_dir() -> Path:
    """发布用独立 profile，避免和采集浏览器抢同一个 user_data_dir 锁。"""
    return Path(paths.BROWSER_DATA_DIR) / "publish_yt"


def cookie_pairs(account_id: str = "") -> List[Dict[str, Any]]:
    """把采集 Cookie 转成 Playwright add_cookies 的形状。

    只取保存的有效 Cookie 串；未配置 / 失效时返回空列表，由调用方判未登录。
    Google 账号域与 YouTube 域都要注入，否则 Studio 第一个请求仍是匿名的。
    """
    raw = platform_auth.get_cookies("yt", account_id)
    if not raw:
        return []
    parsed = platform_auth.parse_cookie_string(raw)
    pairs: List[Dict[str, Any]] = []
    # 必须按域注入而不是按 url：Studio 在 studio.youtube.com 上，只写
    # www.youtube.com 的 host-only Cookie 根本带不到那边，打开就是登录页。
    # __Host- 前缀的 Cookie 反倒不能带 Domain，只能落到具体主机上。
    for domain in (".youtube.com", ".google.com"):
        for name, value in parsed.items():
            if name.startswith("__Host-"):
                continue
            pairs.append(
                {"name": name, "value": value, "domain": domain, "path": "/", "secure": True}
            )
    for name, value in parsed.items():
        if not name.startswith("__Host-"):
            continue
        for url in ("https://www.youtube.com", "https://accounts.google.com"):
            pairs.append({"name": name, "value": value, "url": url, "secure": True})
    return pairs


def inject_login_cookies(context: Any, account_id: str = "") -> int:
    """开页之前注入。失败只记 warning，不许把发布带崩（AGENTS.md §4）。"""
    pairs = cookie_pairs(account_id)
    if not pairs:
        return 0
    try:
        context.add_cookies(pairs)
    except Exception as exc:  # noqa: BLE001 - 注入失败由后续登录态判定给出可读错误
        _LOG.warning("注入 YouTube 登录 Cookie 失败：%s", type(exc).__name__)
        return 0
    return len(pairs)


def logged_in(context: Any) -> bool:
    """只按 cookie 名精确比对；不读 document.cookie、不先信 localStorage 标记。"""
    wanted = set(LOGIN_COOKIE_NAMES.get("yt") or ())
    if not wanted:
        return False
    try:
        names = {str(item.get("name") or "") for item in context.cookies()}
    except Exception:  # noqa: BLE001 - 拿不到 cookies 一律判未登录
        return False
    return bool(names & wanted)


def describe_page(page: Any) -> Dict[str, Any]:
    """超时 / 空结果时先读现场，再决定文案；不许猜「被判成自动化」。"""
    evidence: Dict[str, Any] = {"title": "", "url": "", "file_inputs": 0, "excerpt": ""}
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
    return evidence


def _first(page: Any, key: str) -> Any:
    for selector in SELECTORS[key]:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0:
                return locator
        except Exception:  # noqa: BLE001 - 候选选择器不命中就试下一个
            continue
    return None


def _sleep(page: Any, ms: int) -> None:
    """优先用 Playwright 的等待（不会被误判成死循环），测试里换成真实 sleep。"""
    try:
        page.wait_for_timeout(ms)
    except Exception:  # noqa: BLE001 - 假页面没有这个方法
        time.sleep(ms / 1000.0)


def _find_visible(page: Any, key: str) -> Any:
    """按「真的可见」挑元素。

    新版 Studio 的四步对话框把所有步骤都渲染进 DOM：文件还没选完时
    ``#done-button``（保存）``count()`` 就已经是 1，只是 ``visible=False``。
    以前只判 count 就直接点，Playwright 会报元素不可见。
    """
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


def _evidence_error(page: Any, step: str) -> PublishError:
    evidence = describe_page(page)
    return PublishError(
        f"YouTube Studio {step}失败",
        "现场：页面标题={title!r}、地址={url!r}、文件输入框={file_inputs} 个。"
        "请确认已登录 Studio 且页面未要求验证；若 UI 已改版需更新选择器。".format(**evidence),
    )


class StudioSession:
    """持有一个浏览器会话；测试可注入同名鸭子类型对象，不依赖 Playwright。"""

    def __init__(self, page: Any, context: Any = None, playwright: Any = None):
        self.page = page
        self.context = context
        self.playwright = playwright

    def close(self) -> None:
        for target in (self.context, self.playwright):
            if target is None:
                continue
            try:
                target.close() if hasattr(target, "close") else target.stop()
            except Exception:  # noqa: BLE001 - 关浏览器失败不影响已完成的上传结果
                _LOG.warning("关闭发布浏览器会话失败：%s", type(target).__name__)


def open_session(request: UploadRequest) -> StudioSession:
    """真机：起有头屏外浏览器 → 注入 Cookie → 开 Studio 上传页。

    测试 monkeypatch 这个函数即可跑完整流程，不需要真的连 YouTube。
    """
    # 延迟导入：离线测试与只查询 /platforms 的请求都不需要加载 Playwright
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

    injected = inject_login_cookies(context, request.account_id)
    if not logged_in(context):
        # 页面 JS 可能晚一点才把 cookie 写全；最多等 6 秒后重新按 cookie 名判定
        try:
            context.pages and context.pages[0].wait_for_timeout(6000)
        except Exception:  # noqa: BLE001
            pass
    if not logged_in(context):
        session = StudioSession(None, context, driver)
        session.close()
        raise PublishError(
            "YouTube 登录态不可用，请到「平台配置」重新粘贴 Cookie",
            f"只读检查未发现关键 Cookie（{', '.join(LOGIN_COOKIE_NAMES.get('yt') or ())}）；"
            f"注入 {injected} 条。",
        )
    page = context.pages[0] if context.pages else context.new_page()
    try:
        page.goto(STUDIO_UPLOAD_URL, wait_until="domcontentloaded", timeout=45000)
    except Exception as exc:  # noqa: BLE001
        evidence = describe_page(page)
        StudioSession(page, context, driver).close()
        raise PublishError(
            "打开 YouTube Studio 上传页超时",
            f"现场：标题={evidence['title']!r}、地址={evidence['url']!r}。"
            "浏览器已按要求有头屏外启动，请先确认网络与登录态。",
        ) from exc
    if not _wait_upload_dialog(page):
        evidence = describe_page(page)
        StudioSession(page, context, driver).close()
        raise PublishError(
            "YouTube Studio 上传对话框没有出现",
            f"等了 {UPLOAD_DIALOG_TIMEOUT_MS // 1000} 秒仍没有文件输入框。"
            f"现场：标题={evidence['title']!r}、地址={evidence['url']!r}、"
            f"正文开头={evidence['excerpt']!r}。Studio 改版时先改 SELECTORS 里的"
            " file_input，再复跑 smoke。",
        )
    return StudioSession(page, context, driver)


def _wait_upload_dialog(page: Any, timeout_ms: int = UPLOAD_DIALOG_TIMEOUT_MS) -> bool:
    """等到上传对话框里的文件输入框出现；不 sleep 定长，避免慢网误判失败。"""
    try:
        page.wait_for_selector(SELECTORS["file_input"][0], state="attached", timeout=timeout_ms)
    except Exception:  # noqa: BLE001 - 超时交给调用方读现场
        return False
    return True


def select_file(page: Any, file_path: str) -> None:
    target = _first(page, "file_input")
    if target is None:
        raise _evidence_error(page, "选择文件")
    try:
        target.set_input_files(file_path)
    except Exception as exc:  # noqa: BLE001
        raise _evidence_error(page, "选择文件") from exc


def wait_metadata_form(page: Any, timeout_ms: int = METADATA_FORM_TIMEOUT_MS) -> bool:
    """等「详细信息」表单出现。

    ``set_input_files`` 一返回时 ``ytcp-uploads-dialog`` 已经在页面上，但标题
    输入框还要 3~6 秒才挂上（Studio 前端要先切视图）。以前选完文件立刻 fill，
    必然拿不到标题框，报「填写title失败」，而现场看文件输入框却是好的。
    """
    return _wait_visible(page, "title", timeout_ms) is not None


def _kids_answer_checked(target: Any) -> Optional[bool]:
    """读取「不是面向儿童」的单选状态；读不出来返回 None，交给调用方保守处理。"""
    try:
        aria = str(target.get_attribute("aria-checked") or "")
    except Exception:  # noqa: BLE001
        aria = ""
    if aria == "true":
        return True
    if aria == "false":
        return False
    try:
        return bool(target.is_checked())
    except Exception:  # noqa: BLE001 - 自定义单选框没有 is_checked
        return None


def answer_kids_question(page: Any) -> bool:
    """回答必填的「内容是否面向儿童」→「不，内容不是面向儿童的」。

    新版 Studio 不回答这一题，「保存」按钮永远是 disabled。这是替用户做的
    法定声明，调用方必须把这件事写进结果警示，不许悄悄点过去。
    老版 UI 没有这道题时返回 False，不当作错误。

    2026-11 实测 Studio 换过单选框宿主，点一下宿主元素不一定切换选中态；
    这里点完会读 ``aria-checked`` / ``is_checked``，没选中就补点内部 input
    和可见文案，避免出现「工具以为点了、页面仍提示需要回答此问题」。
    """
    target = _wait_visible(page, "kids_not", KIDS_QUESTION_TIMEOUT_MS)
    if target is None:
        return False
    if _kids_answer_checked(target) is True:
        return True
    try:
        target.click()
    except Exception:  # noqa: BLE001 - 点不动就交给后面的兜底
        pass
    if _kids_answer_checked(target) is not False:
        # None = 宿主不是标准 input，读不到状态；点击动作已完成，按成功处理
        return True
    # 点宿主没切换：再点它内部的真实 radio。
    try:
        nested = target.locator("input[type=radio]")
        if nested.count() > 0:
            nested.first.check(force=True)
            if _kids_answer_checked(target) is not False:
                return True
    except Exception:  # noqa: BLE001
        pass
    # 最后按可见文案点一次；Studio 新版的 label 会代理到内部 input。
    try:
        label = page.locator("text=不，内容不是面向儿童的").first
        if label.count() > 0 and label.is_visible():
            label.click()
    except Exception:  # noqa: BLE001
        pass
    return _kids_answer_checked(target) is not False


def open_visibility_step(page: Any, timeout_ms: int = VISIBILITY_STEP_TIMEOUT_MS) -> bool:
    """把对话框推进到「公开范围」这一步。

    新版 Studio 的对话框是四步（详细信息 → 视频元素 → 检查 → 公开范围），
    可见性单选项只有最后一步才渲染。老版 UI 一开始就有单选，直接返回 True。
    """
    if _find_visible(page, "private") is not None:
        return True
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        nxt = _find_visible(page, "next")
        if nxt is None:
            break
        try:
            nxt.click()
        except Exception:  # noqa: BLE001
            break
        _sleep(page, 1200)
        if _find_visible(page, "private") is not None:
            return True
    return _find_visible(page, "private") is not None


def fill_metadata(page: Any, request: UploadRequest) -> None:
    for key, value in (("title", request.title[:100]), ("description", request.description[:5000])):
        if not value:
            continue
        target = _wait_visible(page, key, METADATA_FORM_TIMEOUT_MS)
        if target is None:
            raise _evidence_error(page, f"填写{key}")
        try:
            target.fill(value)
        except Exception as exc:  # noqa: BLE001
            raise _evidence_error(page, f"填写{key}") from exc
    tags = ",".join(request.tags)
    if tags:
        target = _first(page, "tags")
        if target is not None:
            try:
                target.fill(tags[:500])
            except Exception:  # noqa: BLE001 - 标签是可选字段
                _LOG.warning("填写 Studio 标签失败，继续上传")


def choose_visibility(page: Any, visibility: str) -> None:
    """本期只允许 private / unlisted / draft；公开必须到平台手动操作。"""
    if visibility == "public":
        raise PublishError(
            "Studio 通道不支持直接发布公开视频",
            "请先在平台完成合规确认，或改用 Data API v3 通道；公开需到 YouTube 手动操作。",
        )
    if visibility == "draft":
        return
    key = "private" if visibility != "unlisted" else "unlisted"
    target = _wait_visible(page, key, VISIBILITY_STEP_TIMEOUT_MS)
    if target is None:
        raise _evidence_error(page, "选择可见性")
    try:
        target.click()
    except Exception as exc:  # noqa: BLE001
        raise _evidence_error(page, "选择可见性") from exc


def finalize(page: Any, visibility: str) -> str:
    """区分「保存草稿」与「保存/发布」两个动作，返回实际点下的动作名。"""
    if visibility == "draft":
        draft = _wait_visible(page, "draft", 3000)
        if draft is not None:
            try:
                draft.click()
                return "保存草稿"
            except Exception:  # noqa: BLE001 - 点不到再退回普通保存
                pass
        # 新版 Studio 已经取消「存草稿」按钮：私享保存本身就是草稿态
    target = _wait_visible(page, "save", SAVE_BUTTON_TIMEOUT_MS)
    if target is None:
        raise _evidence_error(page, "确认最终落点")
    try:
        target.click()
    except Exception as exc:  # noqa: BLE001
        raise _evidence_error(page, "确认最终落点") from exc
    return "保存（非公开）"


def channel_page_url(page: Any, suffix: str) -> str:
    """把当前频道 ID 拼回目标页地址。

    Studio 的列表页必须带真实频道 ID（``/channel/UC.../videos``）；写成
    ``/channel/videos`` 会被重定向到频道首页，一个 ``ytcp-video-row`` 都没有，
    读回只能拿到空值。频道 ID 从当前地址里取，取不到就返回空串——不许猜。
    """
    try:
        current = str(page.url)
    except Exception:  # noqa: BLE001
        return ""
    match = CHANNEL_ID_RE.search(current)
    if not match:
        return ""
    return f"https://studio.youtube.com/channel/{match.group(1)}/{suffix}"


def _dialog_text(page: Any) -> str:
    target = _first(page, "dialog")
    if target is None:
        return ""
    try:
        return re.sub(r"\s+", " ", str(target.inner_text()))
    except Exception:  # noqa: BLE001
        return ""


def wait_upload_finished(page: Any, timeout_ms: int = UPLOAD_FINISH_TIMEOUT_MS) -> bool:
    """等文件真的传完再点「保存」。

    上传进行中时对话框里会写「正在上传 / 正在保存」，这时候点保存只会把作品
    存成草稿：列表里是一条没有视频链接的「草稿」行，读回永远拿不到视频 ID
    （真机验证过三次，全部卡在这里）。等上传归零、对话框显示「上传完毕」或
    「处理中」再保存，作品才会真正落到频道上。

    判定只在**读到完成提示**时放行：对话框还在但两种字样都没读到，说明组件
    正好在重渲染（第 4 步切页最常见），不能当成「已传完」——上一轮 118MB
    的视频就是在这里被提前放行，保存后只剩草稿。对话框整个消失才算没有可等
    的上传（页面已被关掉或压根没渲染上传组件）。
    """
    if timeout_ms is None:
        timeout_ms = UPLOAD_FINISH_TIMEOUT_MS
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    while True:
        if _find_visible(page, "dialog") is None:
            return True
        text = _dialog_text(page)
        if any(hint in text for hint in _UPLOAD_DONE_HINTS):
            return True
        if time.monotonic() >= deadline:
            return False
        _sleep(page, 1000)


def wait_dialog_closed(page: Any, timeout_ms: int = DIALOG_CLOSE_TIMEOUT_MS) -> bool:
    """等上传对话框关掉：关掉才说明保存与上传都收尾了。

    保存只是把设置写回；上传还在跑的时候跳去列表页会把它掐断，作品退化成
    「草稿」且没有视频 ID——2026-11-14 那条失败记录就是这样来的。
    """
    deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
    while True:
        if _find_visible(page, "dialog") is None:
            return True
        if time.monotonic() >= deadline:
            return False
        _sleep(page, _POLL_MS)


def _upload_timeout_ms(request: Any) -> int:
    """按文件大小给上传窗口：118MB 只给 180 秒，家庭上行根本传不完。

    基线仍是 ``UPLOAD_FINISH_TIMEOUT_MS``，按每 MB 2.5 秒追加，封顶 15 分钟。
    """
    try:
        size_mb = max(0.0, float(request.path.stat().st_size) / (1024 * 1024))
    except OSError:
        size_mb = 0.0
    return int(min(UPLOAD_FINISH_MAX_MS, max(UPLOAD_FINISH_TIMEOUT_MS, size_mb * 2500)))


def _dialog_close_timeout_ms(request: Any) -> int:
    """按文件大小给「对话框收尾」窗口，避免 90 秒就判定失败。"""
    try:
        size_mb = max(0.0, float(request.path.stat().st_size) / (1024 * 1024))
    except OSError:
        size_mb = 0.0
    return int(min(DIALOG_CLOSE_MAX_MS, max(DIALOG_CLOSE_TIMEOUT_MS, size_mb * 3000)))


def _new_tab(page: Any) -> Any:
    """同浏览器上下文里另开一个标签页读列表，不打断原页还在跑的上传。"""
    try:
        return page.context.new_page()
    except Exception:  # noqa: BLE001 - 测试替身或受限页面没有 context
        return None


def _row_visibility_text(row: Any) -> str:
    """可见性现在是行里的纯文本（``#privacy-status`` 已经没有了）。"""
    label = _first(row, "row_visibility")
    if label is not None:
        try:
            text = str(label.inner_text()).strip()
            if text:
                return text
        except Exception:  # noqa: BLE001
            pass
    try:
        row_text = str(row.inner_text())
    except Exception:  # noqa: BLE001
        return ""
    for name in VISIBILITY_LABELS:
        if name in row_text:
            return name
    return ""


def _list_rows(page: Any, wait_ms: int = 15000) -> list:
    """等列表首屏渲染出第一批行（Studio 是异步组件，domcontentloaded 后还空着）。"""
    deadline = time.monotonic() + wait_ms / 1000.0
    while True:
        try:
            rows = page.locator(SELECTORS["rows"][0]).all()
        except Exception:  # noqa: BLE001
            rows = []
        if rows or time.monotonic() >= deadline:
            return rows
        _sleep(page, _POLL_MS)


def _match_row(row: Any, title: str) -> Optional[Tuple[str, str]]:
    """返回 (视频 ID, 可见性文本)；标题不匹配返回 None。"""
    title_locator = _first(row, "row_title")
    try:
        row_title = str(title_locator.inner_text() if title_locator else "")
    except Exception:  # noqa: BLE001
        return None
    if title and title[:40] not in row_title:
        return None
    visibility_text = _row_visibility_text(row)
    href = ""
    link = _first(row, "row_link")
    if link is not None:
        try:
            href = str(link.get_attribute("href") or "")
        except Exception:  # noqa: BLE001
            href = ""
    match = VIDEO_ID_RE.search(href) or re.search(r"[?&]v=([\w-]{11})", href)
    item_id = next((group for group in (match.groups() if match else ()) if group), "") if match else ""
    return item_id, visibility_text


def read_video_row(
    page: Any,
    title: str,
    timeout_ms: Optional[int] = None,
) -> Tuple[str, str, str]:
    """到列表页按标题找行，读 (视频 ID, 可见性文本, 链接)。

    刚保存完的作品在列表里先是「正在检查 / 待处理」，这时已经有 ``/video/<id>``
    链接但还没有可见性标签；标签要等平台处理完才出现。所以分两段等：先等出
    带 ID 的那一行，再给它一段额外时间等标签，超时就如实返回空标签（unknown）。
    绝不拿「草稿」当成功。
    """
    target = channel_page_url(page, "videos") or STUDIO_VIDEOS_URL
    limit = LIST_READY_TIMEOUT_MS if timeout_ms is None else timeout_ms
    deadline = time.monotonic() + max(0.0, limit / 1000.0)
    fallback: Tuple[str, str, str] = ("", "", "")
    found: Tuple[str, str, str] = ("", "", "")
    label_deadline: Optional[float] = None
    loaded = False
    while True:
        if not loaded:
            try:
                page.goto(target, wait_until="domcontentloaded", timeout=45000)
                loaded = True
            except Exception:  # noqa: BLE001
                return found if found[0] else fallback
        for row in _list_rows(page):
            matched = _match_row(row, title)
            if matched is None:
                continue
            item_id, visibility_text = matched
            if item_id:
                if visibility_text:
                    return item_id, visibility_text, f"{WATCH_URL}{item_id}"
                if not found[0]:
                    found = (item_id, "", f"{WATCH_URL}{item_id}")
                    label_deadline = time.monotonic() + LABEL_GRACE_MS / 1000.0
            elif not found[0] and not fallback[1]:
                # 同名草稿没有视频链接，先记下可见性，继续等真正的那一条
                fallback = ("", visibility_text, "")
        now = time.monotonic()
        if found[0] and label_deadline is not None and now >= label_deadline:
            return found
        reload_page = getattr(page, "reload", None)
        if not callable(reload_page):
            # 没有刷新能力（测试替身 / 受限页面）：这一页就是能拿到的全部信息
            return found if found[0] else fallback
        if not found[0] and now >= deadline:
            return fallback
        _sleep(page, 6000)
        try:
            reload_page(wait_until="domcontentloaded", timeout=45000)
        except Exception:  # noqa: BLE001
            return found if found[0] else fallback


class YoutubeStudioProvider(UploadProvider):
    code = "studio"
    platform = "youtube"

    def precheck(self, request: UploadRequest) -> None:
        ensure_local_file(request)
        if request.requested_visibility == "public":
            raise PublishError(
                "Studio 通道不支持直接发布公开视频",
                "Studio 上传后只能停在私密/不公开；需要公开请切到「Data API v3」通道，"
                "或在完成后到 Studio 手动改为公开。",
            )
        if not cookie_pairs(request.account_id):
            raise PublishError(
                "YouTube 登录态不可用，请到「平台配置」重新粘贴 Cookie",
                "Studio 通道复用采集登录态，不需要单独 OAuth 授权。",
            )

    def upload(self, request: UploadRequest) -> UploadResult:
        if request.upload_session_uri:
            # Studio 没有断点续传能力，带着 session URI 重来只会产生重复作品
            raise PublishError(
                "Studio 通道不支持断点续传",
                "大文件请改用 Data API v3 通道；重试前先到 Studio 确认是否已生成作品。",
            )
        session = open_session(request)
        # 警示直接写进请求：上传中途抛错时结果对象还不存在，失败记录也要能看到
        # 「哪一步超时」，否则用户只看到「失败」两个字。
        warnings = request.warnings
        try:
            page = session.page
            select_file(page, str(request.path))
            request.emit(0.1, "已选择文件")
            if not wait_metadata_form(page):
                evidence = describe_page(page)
                raise PublishError(
                    "YouTube Studio 详细信息表单没有出现",
                    f"选完文件后等了 {METADATA_FORM_TIMEOUT_MS // 1000} 秒仍没有标题输入框。"
                    f"现场：页面标题={evidence['title']!r}、地址={evidence['url']!r}、"
                    f"文件输入框={evidence['file_inputs']} 个。"
                    "可能是文件格式被拒或上传组件没起来，请到 Studio 手动确认。",
                )
            request.emit(0.15, "详细信息表单已就绪")
            fill_metadata(page, request)
            if answer_kids_question(page):
                # 这是替用户做的法定声明，必须留在结果里，不能只写日志
                warnings.append(
                    "已按「内容不是面向儿童的」提交儿童内容声明（Studio 必填项）；"
                    "如与实际不符请到 Studio 修改。"
                )
            request.emit(0.3, "已填写作品信息")
            if not open_visibility_step(page):
                raise _evidence_error(page, "打开「公开范围」步骤")
            choose_visibility(page, request.requested_visibility)
            if not wait_upload_finished(page, _upload_timeout_ms(request)):
                # 上传没传完就点保存 = 必定留一条没有 ID 的草稿，所以这里宁可中止，
                # 也不要制造一条「保存成功」的假记录。
                evidence = describe_page(page)
                raise PublishError(
                    "等待上传完成超时，已中止保存",
                    f"等了 {_upload_timeout_ms(request) // 1000} 秒仍未读到「上传完毕 / 处理中」，"
                    "为避免在频道里留下一条没有视频 ID 的草稿，本次没有点保存。"
                    f"现场：页面标题={evidence['title']!r}。"
                    "请确认网络与文件大小后重试；Studio 里若已有草稿请先删除。",
                )
            action = finalize(page, request.requested_visibility)
            request.emit(0.8, action)
            if request.requested_visibility == "draft" and action != "保存草稿":
                warnings.append(
                    "Studio 新版已没有「存草稿」按钮，本次按私享保存；"
                    "作品已存在频道里，可在 Studio 继续编辑或删除。"
                )
            closed = wait_dialog_closed(page, _dialog_close_timeout_ms(request))
            if not closed:
                warnings.append(
                    "保存后上传对话框一直没有关闭，读回改用新标签页，不打断仍在进行中的上传。"
                )
            request.emit(0.9, "已保存，读回频道状态")
            readback_page = page if closed else (_new_tab(page) or page)
            item_id, visibility_text, url = read_video_row(readback_page, request.title)
            if not item_id and visibility_text == "草稿":
                if closed:
                    raise PublishError(
                        "作品在 Studio 里仍是草稿，没有生成视频 ID",
                        "上传没有跑完就跳走了页面（或网络中断），草稿里能看到这条作品但没有视频 ID。"
                        "请到 Studio 内容页确认：需要的话手动发布或删除，再回到这里重试。",
                    )
                raise PublishError(
                    "作品仍是草稿：上传还没有收尾",
                    "保存已提交，但上传对话框一直没有关闭，说明文件还在写。"
                    "本次没有跳转原页面，上传会继续在 Studio 里完成；"
                    "请过几分钟到 Studio 内容页确认：出现视频 ID 就是成功，只剩草稿请删除后重试。",
                )
        finally:
            session.close()

        result = UploadResult()
        # 警示已经写在 request.warnings 里，由 UploadProvider.run 统一合并去重
        # 列表页读不到 ID 时用文件 hash 之外的稳定占位是**不允许**的：宁可空着
        result.platform_item_id = item_id
        result.platform_url = url
        result.platform_fields = {
            "final_action": action if item_id or visibility_text else "",
            "visibility_text": visibility_text,
            "readback_source": "studio_video_list_dom",
        }
        if not visibility_text:
            result.warnings.append("Studio 列表页未读到可见性标签，状态需人工确认。")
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
            return {"channel": self.code, "ok": False, "reason": "没有可用的 yt 登录 Cookie"}
        try:
            session = open_session(request)
        except PublishError as exc:
            return {"channel": self.code, "ok": False, "reason": exc.message, "detail": exc.detail}
        try:
            evidence = describe_page(session.page)
            ok = bool(evidence["file_inputs"])
            return {
                "channel": self.code,
                "ok": ok,
                "reason": "" if ok else "上传页未找到文件输入框，Studio UI 可能已改版",
                "injected_cookies": len({str(item.get("name") or "") for item in pairs}),
                "logged_in": logged_in(session.context) if session.context else False,
                "evidence": evidence,
            }
        finally:
            session.close()


__all__ = [
    "SELECTORS",
    "STUDIO_UPLOAD_URL",
    "STUDIO_VIDEOS_URL",
    "StudioSession",
    "YoutubeStudioProvider",
    "answer_kids_question",
    "choose_visibility",
    "cookie_pairs",
    "describe_page",
    "fill_metadata",
    "finalize",
    "inject_login_cookies",
    "logged_in",
    "open_session",
    "open_visibility_step",
    "read_video_row",
    "select_file",
    "wait_dialog_closed",
    "wait_metadata_form",
    "wait_upload_finished",
]
