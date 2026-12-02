# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TikTok 接口客户端：TikTokApi + Cookie 登录。

TikTok 的网页接口要求浏览器签名（X-Bogus 等），TikTokApi 会在后台
起一个无头 Chromium 负责签名，所以这里对上层只暴露普通 HTTP 风格的
取数方法；用户只需要粘贴登录后的 Cookie（``sessionid`` 必填，
``msToken`` 可选）。
"""

from __future__ import annotations

import asyncio
import json
from typing import Dict, List, Optional, Tuple

from TikTokApi import TikTokApi
from TikTokApi.exceptions import (
    CaptchaException,
    EmptyResponseException,
    InvalidResponseException,
    NotFoundException,
    TikTokException,
)
from TikTokApi.stealth import stealth_async

from .helpers import (
    cookies_to_playwright,
    has_login_cookie,
    ms_token_from,
    parse_cookie_string,
)
from .parser import item_to_dict, user_to_dict

# 页面里图片、视频、字体这些大资源不影响签名，装载它们只会拖慢甚至卡住加载
HEAVY_RESOURCE_TYPES = ("image", "media", "font", "stylesheet")
# 导航等待上限（毫秒）
NAV_TIMEOUT_MS = 60_000
# 视频页里内嵌的完整作品数据（itemStruct），匿名访问时比签名接口可靠
UNIVERSAL_DATA_SELECTOR = "#__UNIVERSAL_DATA_FOR_REHYDRATION__"

# 失败时给用户看的最短一句
SEARCH_NEEDS_LOGIN = (
    "TikTok 的关键词搜索需要登录 Cookie：请在「平台配置」里粘贴登录后的 Cookie"
    "（至少包含 sessionid）"
)
COMMENTS_NEED_LOGIN = (
    "TikTok 的评论接口需要登录 Cookie：请在「平台配置」里粘贴登录后的 Cookie"
    "（至少包含 sessionid）"
)


class TikTokFetchError(Exception):
    """TikTok 请求失败"""


class TikTokAuthError(TikTokFetchError):
    """TikTok 登录态缺失或被拒绝"""


def _to_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class _SigningPage:
    """TikTokApi 建会话时会等首页 ``networkidle``，但登录后的首页一直在轮询接口，
    这个状态永远到不了，会话就卡到超时。签名只依赖页面里的 ``window.byted_acrawler``，
    用它就绪来判断页面可用，其余属性原样转给真正的页面。"""

    def __init__(self, page):
        self._page = page

    def __getattr__(self, name):
        return getattr(self._page, name)

    async def wait_for_load_state(self, state="load", timeout=None):
        if state != "networkidle":
            return await self._page.wait_for_load_state(state, timeout=timeout)
        try:
            await self._page.wait_for_function(
                "() => window.byted_acrawler !== undefined",
                timeout=timeout or 20_000,
            )
        except Exception:  # noqa: BLE001 - 拿不到签名对象时交给后面的调用报错
            pass


class TikTokClient:
    """对 TikTokApi 的薄封装：会话创建、错误翻译、结果转成普通字典。"""

    def __init__(
        self,
        cookie: str = "",
        ms_token: str = "",
        proxy: Optional[str] = None,
        request_timeout: int = 90,
        headless: bool = True,
        executable_path: str = "",
        nav_timeout_ms: int = NAV_TIMEOUT_MS,
    ):
        self._cookies = parse_cookie_string(cookie)
        self._ms_token = (ms_token or "").strip() or ms_token_from(self._cookies)
        self._proxy = (proxy or "").strip()
        self._timeout = max(30, int(request_timeout or 90))
        self._headless = bool(headless)
        self._executable_path = (executable_path or "").strip() or None
        self._nav_timeout = max(15_000, int(nav_timeout_ms or NAV_TIMEOUT_MS))
        self._api: Optional[TikTokApi] = None
        self._connected = False

    @property
    def proxy(self) -> Optional[str]:
        return self._proxy or None

    @property
    def is_logged_in(self) -> bool:
        return has_login_cookie(self._cookies)

    async def connect(self) -> None:
        """起一个用于签名的无头会话；有 Cookie 时一并带上。"""
        self._api = TikTokApi()
        proxies = [{"server": self._proxy}] if self._proxy else None
        ms_tokens = [self._ms_token] if self._ms_token else None
        cookies = cookies_to_playwright(self._cookies)
        # TikTokApi 7.3.3 的 cookies 参数只会取其中一条，还会被拆成
        # name/value 之类的假 Cookie，登录态改由 storage_state 交给浏览器上下文
        context_options: Dict[str, object] = {}
        if cookies:
            context_options["storage_state"] = {"cookies": cookies, "origins": []}
        try:
            await self._api.create_sessions(
                num_sessions=1,
                headless=self._headless,
                ms_tokens=ms_tokens,
                proxies=proxies,
                context_options=context_options,
                page_factory=self._make_page,
                suppress_resource_load_types=list(HEAVY_RESOURCE_TYPES),
                timeout=self._nav_timeout,
                sleep_after=3,
                allow_partial_sessions=True,
                min_sessions=1,
                executable_path=self._executable_path,
            )
        except Exception as exc:  # noqa: BLE001 - 起会话失败统一按连接失败报
            await self.close()
            raise TikTokFetchError(
                f"启动 TikTok 会话失败（需要 Playwright Chromium）: {exc}"
            ) from exc
        self._connected = True

    async def _make_page(self, context):
        """自己开页面：只等导航提交，不等 load 事件，页面卡在资源加载上时也能拿到会话。"""
        page = await context.new_page()
        page.set_default_navigation_timeout(self._nav_timeout)
        page.set_default_timeout(self._nav_timeout)
        await stealth_async(page)

        async def _route(route, request):
            if request.resource_type in HEAVY_RESOURCE_TYPES:
                await route.abort()
            else:
                await route.continue_()

        await page.route("**/*", _route)
        await page.goto(
            "https://www.tiktok.com", wait_until="commit", timeout=self._nav_timeout
        )
        return _SigningPage(page)

    async def close(self) -> None:
        api, self._api = self._api, None
        self._connected = False
        if api is None:
            return
        for step in (api.close_sessions, api.stop_playwright):
            try:
                await step()
            except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                pass

    # ------------------------------------------------------------------ 读取

    async def fetch_user(self, username: str) -> Dict:
        async def run():
            user = self._api.user(username=username)
            data = await user.info()
            return user_to_dict(data, username)

        return await self._run(run, "读取账号")

    async def fetch_user_videos(self, username: str, limit: int) -> Tuple[Dict, List[Dict]]:
        """返回 (账号资料, 作品列表)。"""

        async def run():
            user = self._api.user(username=username)
            data = await user.info()
            profile = user_to_dict(data, username)
            items: List[Dict] = []
            async for video in user.videos(count=max(1, limit)):
                raw = getattr(video, "as_dict", None)
                if raw:
                    items.append(item_to_dict(raw))
            return profile, items

        return await self._run(run, "读取账号作品")

    async def fetch_video(self, video_id: str, url: str = "") -> Dict:
        """读单条作品。

        视频页 HTML 里的 ``__UNIVERSAL_DATA_FOR_REHYDRATION__`` 带着完整
        itemStruct，登录与否都稳；签名接口反而容易被风控返回空响应，所以先从
        页面读，页面失败再退回接口。
        """

        async def run():
            item = await self._fetch_video_from_page(video_id, url)
            if not item and self.is_logged_in:
                try:
                    data = await self._api.make_request(
                        url="https://www.tiktok.com/api/item/detail/",
                        params={"itemId": video_id},
                    )
                    item = ((data or {}).get("itemInfo") or {}).get("itemStruct") or (data or {}).get("itemStruct")
                except (EmptyResponseException, InvalidResponseException):
                    item = None
            if not item:
                if not self.is_logged_in:
                    raise TikTokAuthError("TikTok 返回空响应：请登录后粘贴 Cookie，或稍后重试")
                raise TikTokFetchError(f"视频不存在、已删除或不可见: {video_id}")
            return item_to_dict(item)

        return await self._run(run, "读取视频")

    def _session_page(self):
        for session in getattr(self._api, "sessions", None) or []:
            page = getattr(session, "page", None)
            if page is not None:
                return page
        return None

    async def _fetch_video_from_page(self, video_id: str, url: str = "") -> Optional[Dict]:
        page = self._session_page()
        if page is None:
            return None
        target = url.strip() if url.strip().startswith("http") else f"https://www.tiktok.com/video/{video_id}"
        for _attempt in range(2):
            try:
                response = await page.goto(target, wait_until="domcontentloaded", timeout=self._nav_timeout)
                if response is not None and response.status >= 400:
                    continue
                await page.wait_for_selector(
                    UNIVERSAL_DATA_SELECTOR, state="attached", timeout=15_000
                )
                raw = await page.evaluate(
                    "() => (document.querySelector('#__UNIVERSAL_DATA_FOR_REHYDRATION__') || {}).textContent || ''"
                )
                data = json.loads(raw) if raw else {}
            except Exception:  # noqa: BLE001 - 页面兜底失败时按未登录提示处理
                continue
            detail = (data.get("__DEFAULT_SCOPE__") or {}).get("webapp.video-detail") or {}
            item = ((detail.get("itemInfo") or {}).get("itemStruct")) or {}
            if str(item.get("id") or "") == str(video_id):
                return item
        return None

    async def media_headers(self) -> Dict[str, str]:
        """视频 CDN 需要浏览器会话 Cookie（ttwid/msToken）才放行，下载器自己不带。"""
        page = self._session_page()
        context = getattr(page, "context", None)
        if context is None:
            return {"Referer": "https://www.tiktok.com/"}
        try:
            cookies = await context.cookies()
        except Exception:  # noqa: BLE001 - 取不到 Cookie 就按无 Cookie 请求
            cookies = []
        pairs: Dict[str, str] = {}
        for cookie in cookies or []:
            name = cookie.get("name")
            if name:
                pairs[str(name)] = str(cookie.get("value") or "")
        headers = {"Referer": "https://www.tiktok.com/"}
        if pairs:
            headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in pairs.items())
        return headers

    async def fetch_comments(self, video_id: str, limit: int) -> List[Dict]:
        async def run():
            comments: List[Dict] = []
            video = self._api.video(id=video_id)
            async for comment in video.comments(count=max(1, limit)):
                raw = getattr(comment, "as_dict", None) or {}
                if not raw:
                    continue
                user = raw.get("user") or {}
                comments.append(
                    {
                        "id": str(raw.get("cid") or ""),
                        "parent_id": str(raw.get("reply_id") or "0"),
                        "text": str(raw.get("text") or ""),
                        "author": str(user.get("nickname") or ""),
                        "author_id": str(user.get("uid") or ""),
                        "username": str(user.get("unique_id") or ""),
                        "likes": _to_int(raw.get("digg_count")),
                        "reply_count": _to_int(raw.get("reply_comment_total")),
                        "created_at": _to_int(raw.get("create_time")),
                    }
                )
            return comments

        return await self._run(run, "读取评论")

    async def search(self, keyword: str, limit: int) -> List[Dict]:
        async def run():
            items: List[Dict] = []
            async for video in self._api.search.search_type(
                keyword, "item", count=max(1, limit)
            ):
                raw = getattr(video, "as_dict", None)
                if raw:
                    items.append(item_to_dict(raw))
            return items

        return await self._run(run, "关键词搜索")

    # ------------------------------------------------------------------ 内部

    async def _run(self, factory, action: str):
        if self._api is None:
            raise TikTokFetchError("TikTok 会话尚未建立，请重试")
        try:
            return await asyncio.wait_for(factory(), timeout=self._timeout)
        except TikTokFetchError:
            raise
        except asyncio.TimeoutError as exc:
            raise TikTokFetchError(f"TikTok {action}超时（{self._timeout}s）") from exc
        except Exception as exc:  # noqa: BLE001 - 采集不能因单次请求崩溃
            raise self._translate(exc, action) from exc

    def _translate(self, exc: Exception, action: str = "") -> TikTokFetchError:
        """把 TikTokApi 的异常翻译成能直接给用户看的中文。"""
        text = str(exc)
        if isinstance(exc, CaptchaException):
            return TikTokFetchError("TikTok 弹出验证码，暂时无法采集；请稍后再试或更换网络/代理")
        if isinstance(exc, NotFoundException):
            return TikTokFetchError(f"TikTok 内容不存在或已被删除: {text}")
        if isinstance(exc, EmptyResponseException):
            if not self.is_logged_in:
                if action == "关键词搜索":
                    return TikTokAuthError(SEARCH_NEEDS_LOGIN)
                if action == "读取评论":
                    return TikTokAuthError(COMMENTS_NEED_LOGIN)
                return TikTokAuthError(
                    "TikTok 返回空响应：请登录后粘贴 Cookie，或稍后重试"
                )
            return TikTokFetchError(
                "TikTok 返回空响应（风控）：请在「平台配置」里更新 Cookie，或稍后重试"
            )
        if isinstance(exc, InvalidResponseException):
            return TikTokFetchError(f"TikTok 响应结构异常: {text}")
        if isinstance(exc, KeyError) and exc.args and exc.args[0] == "id":
            # 库里读不到 id 时说明返回的 user 是空的，多半被风控挡了
            return TikTokFetchError(
                "TikTok 没有返回账号信息：可能被风控拦截，或该账号需要登录后访问"
            )
        if isinstance(exc, TikTokException):
            return TikTokFetchError(f"TikTok 请求失败: {text}")
        return TikTokFetchError(f"TikTok {action or '请求'}失败: {text}")
