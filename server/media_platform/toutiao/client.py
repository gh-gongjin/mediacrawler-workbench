# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条客户端：有头浏览器 + 页面内 fetch。

头条的列表、评论、回复接口在页面上下文里直接可用，不需要 `_signature`
一类的签名参数（见 docs/头条采集一期方案.md 4.4 节），所以这里用
``page.evaluate(fetch)`` 取 JSON，签名与会话全部交给页面自己处理。

浏览器沿用抖音的骨架：``CDPBrowserManager`` 起有头 Chrome、注入
``stealth.min.js``；启动失败时回退到 Playwright 自带 Chromium。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from typing import Deque, Dict, List, Optional
from urllib.parse import urlencode, urlsplit

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from tools import utils
from tools.cdp_browser import CDPBrowserManager
from tools.httpx_util import make_async_client

from .exception import ToutiaoAuthError, ToutiaoFetchError, ToutiaoPageError
from .helpers import (
    TOUTIAO_HOSTS,
    build_author_url,
    build_author_url_by_id,
    build_search_url,
    extract_author_token,
    parse_cookie_string,
)
from .parser import (
    SEARCH_TAB_USER,
    extract_render_data,
    extract_search_cards,
    extract_search_user_cards,
    parse_article_snapshot,
    parse_micro_detail,
    parse_search_user,
    parse_video_detail,
)

# 作者作品流的三个分类（pc_profile_article 不能翻页，一期不用）
FEED_CATEGORY_ALL = "profile_all"
FEED_CATEGORY_VIDEO = "pc_profile_video"
FEED_CATEGORY_UGC = "pc_profile_ugc"

FEED_PATH = "/api/pc/list/user/feed"
COMMENTS_PATH = "/article/v4/tab_comments/"
REPLIES_PATH = "/2/comment/v4/reply_list/"

HOME_URL = "https://www.toutiao.com/"

# 分享短链 302 的 Location 偶尔缺失，此时真实地址会放在返回页的 <a href> 里
_SHORT_LINK_HREF = re.compile(
    r'href="(https?://[^"]*?toutiao\.com/(?:article|video|group|w)/[^"]+)"'
)

# 微头条详情走 m 站分享页：桌面 UA 会被 302 到 www 的 JS 壳页拿不到内嵌数据，
# 移动 UA 匿名访问就直接返回带 RENDER_DATA 的服务端渲染页
MICRO_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

DEFAULT_REQUEST_TIMEOUT = 45
DEFAULT_MIN_INTERVAL = 1.2
# 页面导航完成后等脚本把会话准备好（标题落下来通常意味着页面脚本已跑过）
PAGE_READY_TIMEOUT_MS = 8000
PAGE_SETTLE_MS = 400
# 每滑动一次等懒加载图片换真图
ARTICLE_SCROLL_STEPS = 4
ARTICLE_SCROLL_WAIT_MS = 600
# 每个接口最多留几份响应做兜底
CAPTURED_LIMIT = 3

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--exclude-switches=enable-automation",
    "--no-first-run",
    "--no-default-browser-check",
]

# 在页面上下文里发请求：拿回状态码与解析后的 JSON，失败原因带回 Python
FETCH_JSON_JS = r"""
async (path) => {
  try {
    const response = await fetch(path, {
      credentials: 'include',
      headers: { 'accept': 'application/json, text/plain, */*' },
    });
    const text = await response.text();
    let body = null;
    try { body = JSON.parse(text); } catch (error) { body = null; }
    return {
      status: response.status,
      body: body,
      text: body ? '' : String(text || '').slice(0, 300),
    };
  } catch (error) {
    return { status: 0, body: null, text: String((error && error.message) || error) };
  }
}
"""

# 文章详情页快照：正文、标题、发布时间、懒加载图片
ARTICLE_SNAPSHOT_JS = r"""
() => {
  const textOf = (el) => (el ? String(el.innerText || '').trim() : '');
  const metaContent = (name) => {
    const el = document.querySelector(`meta[name="${name}"], meta[property="${name}"]`);
    return el ? String(el.getAttribute('content') || '').trim() : '';
  };
  const article = document.querySelector('.syl-article-base, tt-article-content, article');
  const meta = document.querySelector('.article-meta');
  // 只在正文容器里找：整页找会抓到悬浮小窗里的推荐视频，把无关内容当成本文媒体
  const video = article ? article.querySelector('video') : null;
  return {
    url: location.href,
    title: textOf(document.querySelector('h1')) || metaContent('og:title'),
    description: metaContent('description') || metaContent('og:description'),
    body_text: article ? String(article.innerText || '').trim() : '',
    images: article ? Array.from(article.querySelectorAll('img')).map((img) => ({
      src: img.getAttribute('src') || '',
      dataSrc: img.getAttribute('data-src') || '',
      dataOriginal: img.getAttribute('data-original') || '',
      current: img.currentSrc || '',
      srcset: img.getAttribute('srcset') || '',
    })) : [],
    // 正文是图文混排，只留一个 images 数组会丢掉图片所在的段落位置，
    // 详情页只能把图全堆到文末。这里按 DOM 顺序输出 text / image 块。
    blocks: article ? Array.from(article.children).reduce((out, el) => {
      const tag = String(el.tagName || '').toUpperCase();
      const text = tag === 'IMG' ? '' : String(el.innerText || '').trim();
      if (text) out.push({ kind: 'text', text });
      const imgs = tag === 'IMG' ? [el] : Array.from(el.querySelectorAll('img'));
      imgs.forEach((img) => out.push({
        kind: 'image',
        src: img.getAttribute('src') || '',
        dataSrc: img.getAttribute('data-src') || '',
        dataOriginal: img.getAttribute('data-original') || '',
        current: img.currentSrc || '',
        srcset: img.getAttribute('srcset') || '',
      }));
      return out;
    }, []) : [],
    time_text: textOf(meta),
    video_url: video ? String(video.currentSrc || video.getAttribute('src') || '') : '',
  };
}
"""

# 搜索结果是服务端渲染的：卡片以 JSON 内嵌在 script 里，取法来自 2026-10-30 抓包
SEARCH_CARDS_JS = r"""
() => Array.from(document.querySelectorAll('script'))
  .map((s) => (s.textContent || '').trim())
  .filter((t) => t.startsWith('{"data"') || t.startsWith('{"extraData"'))
"""

# 搜索页出现这些文案就是被挡在人机验证上了
SEARCH_VERIFY_TEXTS = ("请完成安全验证", "拖动滑块", "安全验证")

# 搜索页出现这段文案表示「这一页没有结果」
SEARCH_NO_RESULT_TEXT = "未找到相关结果"


def _capture_kind(url: str) -> str:
    if FEED_PATH in url:
        return "feed"
    if COMMENTS_PATH in url:
        return "comments"
    if REPLIES_PATH in url:
        return "replies"
    return ""


class ToutiaoClient:
    """头条页面客户端：浏览器生命周期、页面内请求、详情页快照。"""

    def __init__(
        self,
        cookie: str = "",
        proxy: Optional[str] = None,
        headless: bool = False,
        request_timeout: int = DEFAULT_REQUEST_TIMEOUT,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        user_agent: str = "",
    ):
        self._cookie = (cookie or "").strip()
        self._proxy = (proxy or "").strip()
        self._headless = bool(headless)
        self._timeout_ms = max(15, int(request_timeout or DEFAULT_REQUEST_TIMEOUT)) * 1000
        self._min_interval = max(0.0, float(min_interval or 0))
        self._user_agent = (user_agent or "").strip()
        self._last_request_at = 0.0

        self._playwright: Optional[Playwright] = None
        self._cdp: Optional[CDPBrowserManager] = None
        self._fallback_browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        # 接口页固定在头条站点上，详情页会被页面脚本跳转，分开放互不打扰
        self._page: Optional[Page] = None
        self._detail_page: Optional[Page] = None
        self._captured: Dict[str, Deque[Dict]] = {}

    @property
    def proxy(self) -> Optional[str]:
        return self._proxy or None

    # ------------------------------------------------------------------ 生命周期

    async def start(self) -> None:
        """起浏览器、注入 Cookie、开一个工作页。"""
        if self._context is not None:
            return
        self._playwright = await async_playwright().start()
        try:
            self._context = await self._launch_context()
            await self._apply_cookies()
            self._page = await self._new_page()
            self._detail_page = await self._new_page()
        except Exception:
            await self.close()
            raise

    async def _new_page(self) -> Page:
        assert self._context is not None
        page = await self._context.new_page()
        page.set_default_navigation_timeout(self._timeout_ms)
        page.set_default_timeout(self._timeout_ms)
        page.on("response", self._on_response)
        return page

    async def _launch_context(self) -> BrowserContext:
        assert self._playwright is not None
        try:
            self._cdp = CDPBrowserManager()
            context = await self._cdp.launch_and_connect(
                playwright=self._playwright,
                playwright_proxy={"server": self._proxy} if self._proxy else None,
                user_agent=self._user_agent or None,
                headless=self._headless,
            )
            await self._cdp.add_stealth_script()
            return context
        except Exception as exc:  # noqa: BLE001 - 起不来就换自带浏览器再试一次
            utils.logger.warning(
                f"[ToutiaoClient] CDP 启动失败，回退到 Playwright 自带浏览器: {exc}"
            )
            if self._cdp is not None:
                await self._cdp.cleanup(force=True)
                self._cdp = None
            self._fallback_browser = await self._playwright.chromium.launch(
                headless=self._headless, args=LAUNCH_ARGS
            )
            return await self._fallback_browser.new_context(
                viewport={"width": 1920, "height": 1080},
                locale="zh-CN",
                user_agent=self._user_agent or None,
            )

    async def _apply_cookies(self) -> None:
        if self._context is None:
            return
        cookies = parse_cookie_string(self._cookie)
        if not cookies:
            return
        await self._context.add_cookies(
            [
                {"name": name, "value": value, "domain": ".toutiao.com", "path": "/"}
                for name, value in cookies.items()
            ]
        )
        utils.logger.info(f"[ToutiaoClient] 已注入 {len(cookies)} 项 Cookie")

    async def close(self) -> None:
        page, self._page = self._page, None
        detail_page, self._detail_page = self._detail_page, None
        for item in (page, detail_page):
            if item is None:
                continue
            try:
                await item.close()
            except Exception:  # noqa: BLE001 - 页面可能已被用户关掉
                pass

        if self._cdp is not None:
            try:
                await self._cdp.cleanup()
            except Exception as exc:  # noqa: BLE001
                utils.logger.warning(f"[ToutiaoClient] 关闭浏览器失败: {exc}")
            self._cdp = None
        elif self._fallback_browser is not None:
            try:
                await self._fallback_browser.close()
            except Exception:  # noqa: BLE001
                pass
            self._fallback_browser = None

        self._context = None
        playwright, self._playwright = self._playwright, None
        if playwright is not None:
            try:
                await playwright.stop()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ 短链解链

    async def resolve_short_url(self, short_url: str) -> str:
        """把分享短链（``/is/<code>/``）换成真实作品地址。

        头条短链对桌面 UA 和移动 UA 都返回干净的 302，``Location`` 直接就是
        ``/article/<id>/`` 一类的作品页，所以这里用 httpx 拿一次就够，
        不必动浏览器。返回空串表示没解出来，调用方按原始报错处理。
        """
        url = (short_url or "").strip()
        if not url:
            return ""
        if "://" not in url:
            url = f"https://{url}"

        try:
            async with make_async_client(proxy=self.proxy, follow_redirects=False) as client:
                utils.logger.info(f"[ToutiaoClient.resolve_short_url] 解析分享短链: {url}")
                response = await client.get(url, timeout=10)
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location", "")
                    if location:
                        utils.logger.info(
                            f"[ToutiaoClient.resolve_short_url] 跳转到: {location}"
                        )
                        return location
                # 没有 Location 时退回页面里的 <a href>（头条的 200 兜底页）
                match = _SHORT_LINK_HREF.search(response.text or "")
                if match:
                    resolved = match.group(1).replace("&amp;", "&")
                    utils.logger.info(
                        f"[ToutiaoClient.resolve_short_url] 从页面提取到: {resolved}"
                    )
                    return resolved
                utils.logger.warning(
                    f"[ToutiaoClient.resolve_short_url] 短链未解析出作品地址，"
                    f"状态码 {response.status_code}"
                )
        except Exception as exc:  # noqa: BLE001 - 解链失败按原样报错，不中断整轮
            utils.logger.error(f"[ToutiaoClient.resolve_short_url] 解析短链失败: {exc}")
        return ""

    # ------------------------------------------------------------------ 读接口

    async def fetch_feed(
        self,
        token: str,
        category: str = FEED_CATEGORY_ALL,
        cursor: int = 0,
    ) -> Dict:
        """作者作品流的一页；cursor 传上一页的 ``next.max_behot_time``。"""
        await self._ensure_author_page(token)
        query = urlencode(
            {
                "category": category,
                "token": token,
                "max_behot_time": max(0, int(cursor or 0)),
                "aid": 24,
                "app_name": "toutiao_web",
            }
        )
        return await self._fetch_json(f"{FEED_PATH}?{query}", "feed")

    async def fetch_comments(self, post_id: str, offset: int = 0, count: int = 20) -> Dict:
        """一级评论的一页；``offset`` 传上一页响应里的同名字段。"""
        await self._ensure_toutiao_origin()
        query = urlencode(
            {
                "aid": 24,
                "app_name": "toutiao_web",
                "offset": max(0, int(offset or 0)),
                "count": max(1, int(count or 20)),
                "group_id": post_id,
                "item_id": post_id,
            }
        )
        return await self._fetch_json(f"{COMMENTS_PATH}?{query}", "comments")

    async def fetch_replies(self, comment_id: str, offset: int = 0, count: int = 20) -> Dict:
        """二级回复的一页；``offset`` 在 ``data`` 里。"""
        await self._ensure_toutiao_origin()
        query = urlencode(
            {
                "aid": 24,
                "app_name": "toutiao_web",
                "id": comment_id,
                "offset": max(0, int(offset or 0)),
                "count": max(1, int(count or 20)),
                "repost": 0,
            }
        )
        return await self._fetch_json(f"{REPLIES_PATH}?{query}", "replies")

    async def fetch_article_detail(self, url: str) -> Dict:
        """打开文章页，滚动触发懒加载后取统一字段。"""
        page = self._detail_page
        if page is None:
            raise ToutiaoFetchError("浏览器尚未启动")
        await self._goto(url, page)
        try:
            for _ in range(ARTICLE_SCROLL_STEPS):
                await page.mouse.wheel(0, 2400)
                await asyncio.sleep(ARTICLE_SCROLL_WAIT_MS / 1000)
            snapshot = await page.evaluate(ARTICLE_SNAPSHOT_JS)
        except Exception as exc:  # noqa: BLE001
            raise ToutiaoPageError(f"读取文章页失败: {url} ({exc})") from exc
        info = parse_article_snapshot(snapshot or {})
        if not info.get("title") and not info.get("body_text"):
            raise ToutiaoPageError(f"文章页没有正文，可能已删除或不可见: {url}")
        return info

    async def fetch_video_detail(self, url: str) -> Dict:
        """打开视频页，从 RENDER_DATA 取播放地址与统计。"""
        page = self._detail_page
        if page is None:
            raise ToutiaoFetchError("浏览器尚未启动")
        await self._goto(url, page)
        try:
            html = await page.content()
        except Exception as exc:  # noqa: BLE001
            raise ToutiaoPageError(f"读取视频页失败: {url} ({exc})") from exc
        payload = extract_render_data(html)
        if not payload:
            raise ToutiaoPageError(f"视频页缺少内嵌数据，可能已删除或不可见: {url}")
        info = parse_video_detail(payload)
        if not info.get("video_url"):
            raise ToutiaoPageError(f"视频页没有播放地址: {url}")
        return info

    async def fetch_micro_detail(self, url: str) -> Dict:
        """取微头条详情：移动 UA 拉 m 站分享页，从 RENDER_DATA 解全文与配图。

        用 ``context.request`` 的上下文级请求，不依赖任何页面存活。
        """
        if self._context is None:
            raise ToutiaoFetchError("浏览器尚未启动")
        try:
            response = await self._context.request.get(url, headers={"User-Agent": MICRO_USER_AGENT})
        except Exception as exc:  # noqa: BLE001
            raise ToutiaoPageError(f"读取微头条页失败: {url} ({exc})") from exc
        if response.status != 200:
            raise ToutiaoPageError(f"微头条页请求异常（HTTP {response.status}）: {url}")
        html = await response.text()
        payload = extract_render_data(html)
        if not payload:
            raise ToutiaoPageError(f"微头条页缺少内嵌数据，可能已删除或不可见: {url}")
        info = parse_micro_detail(payload)
        if not info.get("body_text"):
            raise ToutiaoPageError(f"微头条页没有正文，可能已删除或不可见: {url}")
        return info

    # ------------------------------------------------------------------ 搜索

    async def fetch_search_page(
        self,
        keyword: str,
        tab: str,
        page_num: int = 0,
    ) -> List[Dict]:
        """搜索结果的一页，返回原生结果卡片。

        搜索页是服务端渲染的，卡片数据直接内嵌在 ``<script>`` 里，
        不需要页面内再发接口请求（见 docs/头条采集二期方案.md 4.1）。
        """
        page = self._page
        if page is None:
            raise ToutiaoFetchError("浏览器尚未启动")
        url = build_search_url(keyword, tab, page_num)
        scripts = await self._load_search_page(page, url)

        cards = extract_search_cards(scripts)
        if cards:
            return cards
        if scripts:
            # 页面渲染出了卡片脚本但没有一条原生内容（页脚、搜索框这类装饰卡被过滤掉了），
            # 说明这一页没有结果，不是页面坏了
            return []
        if await self._is_verify_page(page):
            raise ToutiaoFetchError(
                "头条搜索触发了人机验证，请先在浏览器里手动搜索一次该关键词，再重试"
            )
        raise ToutiaoPageError(
            f"搜索页没有渲染出结果卡片：关键词「{keyword}」页签 {tab} 第 {page_num} 页"
        )

    async def fetch_search_users(
        self,
        keyword: str,
        page_num: int = 0,
    ) -> List[Dict]:
        """按昵称搜作者，返回一页作者候选。

        用户页签同样是服务端渲染：作者卡以 ``26-user_cluster`` 内嵌在
        ``<script>`` 里，没有需要签名的接口。
        """
        page = self._page
        if page is None:
            raise ToutiaoFetchError("浏览器尚未启动")
        url = build_search_url(keyword, SEARCH_TAB_USER, page_num)
        scripts = await self._load_search_page(page, url)

        cards = extract_search_user_cards(scripts)
        users = [user for user in (parse_search_user(card) for card in cards) if user]
        if users:
            return users
        if scripts:
            return []
        if await self._is_verify_page(page):
            raise ToutiaoFetchError(
                "头条搜索触发了人机验证，请先在浏览器里手动搜索一次该关键词，再重试"
            )
        raise ToutiaoPageError(
            f"搜索页没有渲染出作者卡片：关键词「{keyword}」第 {page_num} 页"
        )

    async def _load_search_page(self, page: Page, url: str) -> List[str]:
        """打开搜索页并取出内嵌的卡片脚本。

        头条搜索页在浏览器里还没有搜索会话时，第一个请求会回「未找到相关
        结果」；同一个地址再请求一次就能拿到结果，所以这里自动重试一次。
        """
        scripts: List[str] = []
        for _attempt in range(2):
            await self._goto(url, page, check_state=False)
            await self._wait_search_cards(page)
            try:
                scripts = list(await page.evaluate(SEARCH_CARDS_JS) or [])
            except Exception as exc:  # noqa: BLE001
                raise ToutiaoPageError(f"读取搜索页失败: {url} ({exc})") from exc
            if not await self._is_no_result_page(page):
                break
        return scripts

    async def _wait_search_cards(self, page: Page) -> None:
        """等结果卡片内嵌数据落到 DOM 里。"""
        try:
            await page.wait_for_function(
                """() => Array.from(document.querySelectorAll('script')).some((s) => {
                    const t = (s.textContent || '').trim();
                    return t.startsWith('{"data"') || t.startsWith('{"extraData"');
                })""",
                timeout=PAGE_READY_TIMEOUT_MS,
            )
        except PlaywrightTimeoutError:
            # 拿不到卡片时由调用方区分「验证页」和「改版」
            pass
        await asyncio.sleep(PAGE_SETTLE_MS / 1000)

    async def _is_verify_page(self, page: Page) -> bool:
        try:
            content = await page.content()
        except Exception:  # noqa: BLE001
            return False
        return any(text in content for text in SEARCH_VERIFY_TEXTS)

    async def _is_no_result_page(self, page: Page) -> bool:
        """页面是否写着「未找到相关结果」。"""
        try:
            content = await page.content()
        except Exception:  # noqa: BLE001
            return False
        return SEARCH_NO_RESULT_TEXT in content

    # ------------------------------------------------------------------ 页面

    async def open_author(self, token: str) -> None:
        await self._goto(build_author_url(token))

    async def open_author_by_id(self, user_id: str) -> str:
        """打开数字 ID 主页，返回页面重定向后的作者 token。"""
        await self._goto(build_author_url_by_id(user_id))
        return self.current_author_token()

    def current_author_token(self) -> str:
        if self._page is None:
            return ""
        return extract_author_token(self._page.url or "")

    async def _ensure_author_page(self, token: str) -> None:
        assert self._page is not None
        path = f"/c/user/token/{token}"
        if path in (self._page.url or ""):
            return
        await self.open_author(token)

    async def _ensure_toutiao_origin(self) -> None:
        assert self._page is not None
        host = urlsplit(self._page.url or "").hostname or ""
        if host in TOUTIAO_HOSTS:
            return
        await self._goto(HOME_URL)

    async def _goto(self, url: str, page: Optional[Page] = None, check_state: bool = True) -> None:
        page = page or self._page
        if page is None:
            raise ToutiaoFetchError("浏览器尚未启动")
        await self._throttle()
        try:
            await page.goto(url, wait_until="domcontentloaded")
        except PlaywrightTimeoutError as exc:
            raise ToutiaoFetchError(f"打开页面超时: {url}") from exc
        except Exception as exc:  # noqa: BLE001
            raise ToutiaoFetchError(f"打开页面失败: {url} ({exc})") from exc
        await self._wait_page_ready(page)
        if not check_state:
            # 搜索页的标题就是「关键词 - 头条搜索」，关键词里带 404 或「安全验证」
            # 会被误判成错误页，这类页面自己判断状态
            return
        try:
            title = await page.title()
        except Exception:  # noqa: BLE001 - 页面可能已关闭
            title = ""
        if "安全验证" in title or "访问验证" in title:
            raise ToutiaoFetchError(
                "头条要求人机验证，请稍后重试，或先在浏览器里手动打开一次头条"
            )
        # 作者注销、作品下架时页面仍是 HTTP 200，只是标题变成 404 错误页；
        # 不拦住的话后面调接口只会拿到空响应，错误信息看不出真正原因
        if "404" in title or "页面不存在" in title:
            raise ToutiaoPageError(f"页面不存在（404），可能已注销或下架: {url}")

    async def _wait_page_ready(self, page: Optional[Page] = None) -> None:
        """等页面脚本跑起来：标题和首访 Cookie 都是脚本落下的。

        作者页刚 domcontentloaded 时调列表接口会拿到空响应体（HTTP 200、
        Content-Length 0），等到标题出现后再请求就正常了。
        """
        page = page or self._page
        if page is None:
            return
        try:
            await page.wait_for_function(
                "() => document.title.trim().length > 0",
                timeout=PAGE_READY_TIMEOUT_MS,
            )
        except PlaywrightTimeoutError:
            utils.logger.warning("[ToutiaoClient] 页面标题迟迟没有出现，继续尝试")
        await asyncio.sleep(PAGE_SETTLE_MS / 1000)

    async def _fetch_json(self, path: str, kind: str) -> Dict:
        if self._page is None:
            raise ToutiaoFetchError("浏览器尚未启动")

        result: Dict = {}
        for attempt in (1, 2):
            await self._throttle()
            try:
                result = await self._page.evaluate(FETCH_JSON_JS, path) or {}
            except Exception as exc:  # noqa: BLE001
                message = str(exc)
                if attempt == 1 and "Execution context was destroyed" in message:
                    # 页面自己跳转会把执行上下文拆掉，等新页面就绪再发一次
                    utils.logger.warning(
                        f"[ToutiaoClient] {kind} 请求时页面发生跳转，重试一次"
                    )
                    await self._wait_page_ready()
                    continue
                raise ToutiaoFetchError(f"页面内请求失败: {exc}") from exc

            status = int(result.get("status") or 0)
            body = result.get("body")
            if status == 200 and isinstance(body, dict):
                return body

            snippet = str(result.get("text") or "")[:200]
            if status == 200 and not snippet and attempt == 1:
                # 空响应体是页面会话还没准备好的表现，等一次再重试
                utils.logger.warning(
                    f"[ToutiaoClient] {kind} 接口返回空响应，等页面就绪后重试"
                )
                await self._wait_page_ready()
                continue
            if status in (401, 403):
                raise ToutiaoAuthError(
                    f"头条拒绝了请求（HTTP {status}），请检查登录态后重试"
                )
            if status == 0:
                raise ToutiaoFetchError(f"页面内请求没有发出: {snippet}")
            raise ToutiaoFetchError(
                f"头条接口返回异常（HTTP {status}）: {snippet}"
            )
        raise ToutiaoFetchError("头条接口连续返回空响应，请稍后重试")

    async def _throttle(self) -> None:
        if self._min_interval > 0:
            wait = self._min_interval - (time.monotonic() - self._last_request_at)
            if wait > 0:
                await asyncio.sleep(wait)
        self._last_request_at = time.monotonic()

    # ------------------------------------------------------------------ 响应兜底

    def _on_response(self, response) -> None:
        kind = _capture_kind(response.url)
        if not kind or response.status != 200:
            return
        try:
            asyncio.get_running_loop().create_task(self._remember_response(kind, response))
        except RuntimeError:
            pass

    async def _remember_response(self, kind: str, response) -> None:
        try:
            body = await response.json()
        except Exception:  # noqa: BLE001 - 不是 JSON 或响应体已释放
            return
        if not isinstance(body, dict):
            return
        bucket = self._captured.get(kind)
        if bucket is None:
            bucket = deque(maxlen=CAPTURED_LIMIT)
            self._captured[kind] = bucket
        bucket.append(body)

    def last_captured(self, kind: str) -> Optional[Dict]:
        """页面自己发出的同类请求里最近一份 JSON，页面内 fetch 失败时兜底。"""
        bucket = self._captured.get(kind)
        return bucket[-1] if bucket else None

    def captured(self, kind: str) -> List[Dict]:
        return list(self._captured.get(kind) or [])
