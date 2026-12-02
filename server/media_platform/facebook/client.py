# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Facebook 客户端：用浏览器渲染页面，从 DOM 里取公开内容。

Facebook 的内容全部在登录墙后面：未登录时 m.facebook.com 与
mbasic.facebook.com 都会跳到登录页，www.facebook.com 只给一个空的
React 壳子。所以这里起一个带登录 Cookie 的 Chromium 打开页面，等内容
渲染出来再从 DOM 里取。Cookie 由采集页或「平台配置」提供；没有 Cookie
时可以用可见窗口手动登录一次，登录态会写回这次会话。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from tools import utils

from .helpers import (
    build_posts_url,
    build_search_url,
    cookies_to_storage_state,
    has_login_cookie,
    parse_cookie_string,
)
from .parser import normalize_comment, normalize_post

# 页面内容是 React 渲染的，等它把内容挂上再取
RENDER_WAIT_MS = 2500
# 每滚动一次等页面加载新内容
SCROLL_WAIT_MS = 1500
# 最多滚动多少次
MAX_SCROLLS = 15
# 手动登录时最多等多久
DEFAULT_LOGIN_WAIT = 300

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

LOGIN_REQUIRED = (
    "Facebook 的内容需要登录：请在「平台配置」里粘贴登录后的 Cookie"
    "（至少包含 c_user 与 xs），或用可见窗口手动登录一次"
)

# 任务列表里紧跟在「平台需要登录」后面的补救说明，与 LOGIN_REQUIRED 分开写，
# 免得同一条提示在界面上出现两遍。
LOGIN_COOKIE_HINT = "Cookie 至少包含 c_user 与 xs；也可以在可见窗口手动登录一次。"
LOGIN_EXPIRED_HINT = "登录 Cookie 已失效，请在「平台配置」里重新粘贴。"
LOGIN_TIMEOUT_HINT = "等待登录超时，请在可见窗口里完成登录后重试。"


class FacebookFetchError(Exception):
    """Facebook 读取失败"""


class FacebookAuthError(FacebookFetchError):
    """Facebook 登录态缺失或被拒绝"""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


# 从 DOM 里取动态与评论。两段脚本共用一套取数逻辑：评论区里的每条评论
# 也是 role="article"，所以同一个脚本既能取动态也能取评论。
EXTRACT_ARTICLES_JS = r"""
() => {
  const textOf = (el) => {
    if (!el) return '';
    const value = el.innerText || el.textContent || '';
    return value.replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  };
  const attr = (el, name) => {
    if (!el || !el.getAttribute) return '';
    return el.getAttribute(name) || '';
  };
  const RESERVED = [
    'login', 'logout', 'signup', 'share', 'help', 'settings', 'notifications',
    'messages', 'watch', 'search', 'marketplace', 'groups', 'events', 'friends',
    'home', 'feed', 'pages', 'gaming', 'video', 'videos', 'reel', 'reels',
    'photo', 'photos', 'permalink.php', 'profile.php', 'story.php', 'policies',
    'privacy', 'terms', 'ads', 'jobs', 'about', 'contact', 'legal', 'safety'
  ];
  const POST_MARKERS = [
    'posts', 'permalink.php', 'videos', 'video', 'reel', 'reels', 'photo',
    'photos', 'watch', 'story.php'
  ];

  // 帖子弹层里的主帖会嵌套评论 article；取主帖字段时必须排除嵌套评论，
  // 否则正文、作者、图片和统计都会混进评论内容。
  const articles = Array.from(document.querySelectorAll('div[role="article"]'));
  return articles.map((art) => {
    const belongs = (el) => !!el && !!el.closest && el.closest('div[role="article"]') === art;

    let author = '';
    let authorUrl = '';
    const heading = Array.from(
      art.querySelectorAll('h2 a[href], h3 a[href], h4 a[href]')
    ).find(belongs);
    if (heading) {
      author = textOf(heading);
      authorUrl = attr(heading, 'href');
    }
    if (!author) {
      const fallback = Array.from(art.querySelectorAll('a[href]')).filter(belongs).find((a) => {
        const href = attr(a, 'href');
        // 评论作者的头像链接是带 comment_id 的完整地址，按路径判断是不是主页。
        let path = href;
        try {
          path = href.indexOf('http') === 0 ? new URL(href).pathname : href.split('?')[0];
        } catch (err) {
          path = href.split('?')[0];
        }
        const segments = path.split('/').filter(Boolean);
        if (segments.length !== 1) return false;
        const segment = segments[0].toLowerCase();
        if (segment === 'profile.php') return href.indexOf('id=') >= 0 && textOf(a).length > 0;
        if (RESERVED.indexOf(segment) >= 0) return false;
        return textOf(a).length > 0;
      });
      if (fallback) {
        author = textOf(fallback);
        authorUrl = attr(fallback, 'href');
      }
    }

    const bodyNode = Array.from(
      art.querySelectorAll('div[data-ad-comet-preview="message"]')
    ).find(belongs);
    let body = textOf(bodyNode);
    if (!body) {
      const blocks = Array.from(art.querySelectorAll('div[dir="auto"]'))
        .filter(belongs)
        .map(textOf)
        .filter((item) => item.length > 0);
      body = blocks.sort((a, b) => b.length - a.length)[0] || '';
    }

    let href = '';
    let timeText = '';
    let timeLabel = '';
    let timeTitle = '';
    let utime = '';
    const hasPostMarker = (a) => {
      const segments = attr(a, 'href').split('?')[0].split('/').filter(Boolean);
      return segments.some((s) => POST_MARKERS.indexOf(s.toLowerCase()) >= 0);
    };
    const links = Array.from(art.querySelectorAll('a[href]')).filter(belongs);
    // 主帖优先用不带 comment_id 的时间链接；评论的永久链接一定带 comment_id。
    const permalink =
      links.find((a) => hasPostMarker(a) && attr(a, 'href').indexOf('comment_id=') < 0) ||
      links.find(hasPostMarker);
    if (permalink) {
      href = attr(permalink, 'href');
      timeText = textOf(permalink);
      timeLabel = attr(permalink, 'aria-label');
      const abbr = permalink.querySelector('abbr');
      if (abbr) timeTitle = attr(abbr, 'title');
      const timed = Array.from(art.querySelectorAll('[data-utime]')).find(belongs);
      if (timed) utime = attr(timed, 'data-utime');
    }

    const images = Array.from(art.querySelectorAll('img'))
      .filter(belongs)
      .map((img) => ({
        src: img.currentSrc || img.src || '',
        width: img.naturalWidth || img.width || 0,
        height: img.naturalHeight || img.height || 0,
      }))
      .filter((item) => item.src.indexOf('http') === 0 && Math.max(item.width, item.height) >= 200);

    const videos = Array.from(art.querySelectorAll('video'))
      .filter(belongs)
      .map((video) => ({
        src: video.currentSrc || video.src || '',
        poster: video.poster || '',
      }))
      .filter((item) => item.src.indexOf('http') === 0);

    const labels = Array.from(art.querySelectorAll('[aria-label]'))
      .filter(belongs)
      .map((el) => attr(el, 'aria-label'))
      .filter((item) => item.length > 0 && item.length <= 120);

    const chunks = [];
    const walker = document.createTreeWalker(art, NodeFilter.SHOW_TEXT);
    let node = walker.nextNode();
    while (node) {
      const parent = node.parentElement;
      if (parent && parent.closest('div[role="article"]') === art) {
        const value = (node.nodeValue || '').replace(/\u00a0/g, ' ').trim();
        if (value) chunks.push(value);
      }
      node = walker.nextNode();
    }
    const lines = chunks.filter((item) => item.length <= 60);

    // 动作栏依次是赞 / 评论 / 分享；这三个纯数字用于校验与补全统计。
    const statTexts = [];
    const seenStats = {};
    Array.from(art.querySelectorAll('span, div'))
      .filter(belongs)
      .filter((el) => el.children.length === 0)
      .forEach((el) => {
        const value = (el.textContent || '').trim();
        if (!/^[\d.,]+\s*[KMB]?$/i.test(value) || seenStats[value]) return;
        seenStats[value] = true;
        statTexts.push(value);
      });

    return {
      domId: art.id || '',
      author: author,
      authorUrl: authorUrl,
      text: body,
      href: href,
      timeText: timeText,
      timeLabel: timeLabel,
      timeTitle: timeTitle,
      utime: utime,
      images: images,
      videos: videos,
      labels: labels,
      lines: lines,
      statTexts: statTexts.slice(0, 3),
      inDialog: !!art.closest('div[role="dialog"]'),
    };
  });
}
"""

# 照片直链里贴出的是照片，主帖并不是 article；页面上带一版不带 comment_id
# 的原帖链接，用它跳过去才能按帖子结构取到作者、正文、图片与统计。
RESOLVE_POST_LINKS_JS = r"""
() => Array.from(document.querySelectorAll('a[href]'))
  .map((a) => a.getAttribute('href') || '')
  .filter((href) => /\/posts\/|permalink\.php/.test(href))
  .filter((href) => href.indexOf('comment_id=') < 0)
"""

SCROLL_PAGE_JS = r"""
() => {
  const dialog = document.querySelector('div[role="dialog"]');
  if (dialog) {
    Array.from(dialog.querySelectorAll('div'))
      .filter((el) => el.scrollHeight > el.clientHeight + 40 && el.clientHeight > 200)
      .forEach((el) => el.scrollBy(0, 2000));
  }
  const root = document.scrollingElement || document.documentElement;
  if (root && root.scrollBy) root.scrollBy(0, 2000);
  return true;
}
"""


def _is_comment_article(raw: Dict) -> bool:
    """评论的永久链接带 ``comment_id``，主帖不会带。"""
    return "comment_id=" in str(raw.get("href") or "")


def _is_photo_permalink(url: str) -> bool:
    """照片直链：``/photo/?fbid=``、``/photo.php?fbid=``、``/<主页>/photos/...``。"""
    path = (urlsplit(str(url or "")).path or "").lower().rstrip("/")
    if path.endswith("/photo.php") or path == "/photo.php":
        return True
    segments = [segment for segment in path.split("/") if segment]
    return any(segment in ("photo", "photos") for segment in segments)


def _canonical_post_link(href: str) -> str:
    """把页面里的原帖链接清成可打开的地址：去掉追踪参数，保留 permalink.php 的 ID。"""
    absolute = _absolutize(href)
    if not absolute:
        return ""
    parts = urlsplit(absolute)
    path = parts.path or ""
    lowered = path.lower()
    if lowered.endswith("/permalink.php") or "/permalink.php" in lowered:
        params = parse_qs(parts.query)
        story_id = (params.get("story_fbid") or [""])[0]
        owner_id = (params.get("id") or [""])[0]
        if story_id and owner_id:
            return f"{parts.scheme}://{parts.netloc}{path}?story_fbid={story_id}&id={owner_id}"
        return ""
    if "/posts/" not in lowered and "/videos/" not in lowered:
        return ""
    return f"{parts.scheme}://{parts.netloc}{path}"


def _canonical_profile_link(href: str) -> str:
    """作者主页地址去掉追踪参数，保留 profile.php 的 id，保证作者标识稳定。"""
    absolute = _absolutize(href)
    if not absolute:
        return ""
    parts = urlsplit(absolute)
    path = parts.path or ""
    if path.lower().endswith("/profile.php"):
        owner_id = (parse_qs(parts.query).get("id") or [""])[0]
        if owner_id:
            return f"{parts.scheme}://{parts.netloc}{path}?id={owner_id}"
    return f"{parts.scheme}://{parts.netloc}{path}"


def _prefer_articles(
    raw_items: List[Dict], prefer_modal: bool = False, post_only: bool = False
) -> List[Dict]:
    """选真正要落盘的那批 article。

    - 帖子/照片永久链接会把主帖放在弹层里，页面上还有背景信息流；
      ``prefer_modal`` 时只要弹层内的 article。
    - ``post_only`` 时排除评论 article，避免把评论当成帖子。
    """
    items = list(raw_items or [])
    if not items:
        return items
    if prefer_modal:
        modal_items = [item for item in items if item.get("inDialog")]
        if modal_items and any(not _is_comment_article(item) for item in modal_items):
            items = modal_items
    if post_only:
        post_items = [item for item in items if not _is_comment_article(item)]
        if post_items:
            items = post_items
    return items


def _absolutize(url: str) -> str:
    """把页面里的相对地址补成完整地址。"""
    text = (url or "").strip()
    if not text:
        return ""
    if text.startswith("http"):
        return text
    if text.startswith("//"):
        return f"https:{text}"
    if text.startswith("/"):
        return f"https://www.facebook.com{text}"
    return ""


def _stable_id(seed: str) -> str:
    """给没有稳定 ID 的内容生成一个可重复的标识。"""
    return hashlib.sha1((seed or "").encode("utf-8", errors="ignore")).hexdigest()[:16]


class FacebookClient:
    """一次采集任务一个客户端：起浏览器、登录、渲染页面、取内容。"""

    def __init__(
        self,
        cookie: str = "",
        proxy: Optional[str] = None,
        request_timeout: int = 60,
        headless: bool = True,
        executable_path: str = "",
        login_wait_seconds: int = DEFAULT_LOGIN_WAIT,
    ):
        self._cookies = parse_cookie_string(cookie)
        self._proxy = (proxy or "").strip()
        self._timeout = max(20, int(request_timeout or 60))
        self._headless = bool(headless)
        self._executable_path = (executable_path or "").strip() or None
        self._login_wait = max(30, int(login_wait_seconds or DEFAULT_LOGIN_WAIT))
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._logged_in = False

    @property
    def proxy(self) -> Optional[str]:
        return self._proxy or None

    @property
    def is_logged_in(self) -> bool:
        return self._logged_in

    # ------------------------------------------------------------------ 启动

    async def connect(self) -> None:
        """起浏览器并确认登录态。

        有 Cookie 时直接用；没有 Cookie 且是无头模式时直接报错，不去白跑
        一遍页面；可见窗口则等用户手动登录。
        """
        if not has_login_cookie(self._cookies) and self._headless:
            raise FacebookAuthError(LOGIN_REQUIRED, LOGIN_COOKIE_HINT)

        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        launch_args: Dict[str, object] = {
            "headless": self._headless,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
            ],
        }
        if self._proxy:
            launch_args["proxy"] = {"server": self._proxy}
        if self._executable_path:
            launch_args["executable_path"] = self._executable_path

        try:
            self._browser = await self._playwright.chromium.launch(**launch_args)
            context_args: Dict[str, object] = {
                "locale": "zh-CN",
                "user_agent": USER_AGENT,
                "viewport": {"width": 1440, "height": 900},
            }
            if self._cookies:
                context_args["storage_state"] = cookies_to_storage_state(self._cookies)
            self._context = await self._browser.new_context(**context_args)
            self._context.set_default_timeout(self._timeout * 1000)
            self._context.set_default_navigation_timeout(self._timeout * 1000)
            self._page = await self._context.new_page()
            await self._page.goto("https://www.facebook.com/", wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001 - 起浏览器失败统一按连接失败报
            await self.close()
            raise FacebookFetchError(f"启动 Facebook 浏览器失败: {exc}") from exc

        if has_login_cookie(self._cookies):
            self._logged_in = await self._check_login()
            if not self._logged_in:
                await self.close()
                raise FacebookAuthError(
                    "Facebook 登录 Cookie 已失效：请在「平台配置」里重新粘贴",
                    LOGIN_EXPIRED_HINT,
                )
            return

        await self._wait_for_manual_login()

    async def _wait_for_manual_login(self) -> None:
        """可见窗口下等用户登录，登录态出现在 Cookie 里就算好了。"""
        utils.logger.info(
            "[FacebookClient] 等待在浏览器窗口里登录 Facebook，登录后会自动继续"
        )
        deadline = time.monotonic() + self._login_wait
        while time.monotonic() < deadline:
            await asyncio.sleep(2)
            if await self._check_login():
                self._logged_in = True
                utils.logger.info("[FacebookClient] 登录成功")
                return
        await self.close()
        raise FacebookAuthError(
            f"等待 Facebook 登录超时（{self._login_wait}s）：{LOGIN_REQUIRED}",
            LOGIN_TIMEOUT_HINT,
        )

    async def _check_login(self) -> bool:
        """看浏览器里有没有登录后才有的 Cookie。"""
        if self._context is None:
            return False
        try:
            cookies = await self._context.cookies("https://www.facebook.com")
        except Exception:  # noqa: BLE001 - 读不到就当没登录
            return False
        names = {str(item.get("name") or "") for item in cookies or []}
        return "c_user" in names and "xs" in names

    async def close(self) -> None:
        for closer in (
            getattr(self._context, "close", None),
            getattr(self._browser, "close", None),
        ):
            if closer is None:
                continue
            try:
                await closer()
            except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:  # noqa: BLE001 - 关闭失败不影响结果
                pass
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._logged_in = False

    # ------------------------------------------------------------------ 读取

    async def search(self, keyword: str, limit: int) -> List[Dict]:
        """按关键词搜索公开帖子。"""
        raw_items = await self._collect(build_search_url(keyword), limit)
        return self._to_posts(raw_items)

    async def fetch_page_posts(self, page: str, limit: int) -> List[Dict]:
        """读取主页的动态。"""
        raw_items = await self._collect(build_posts_url(page), limit)
        return self._to_posts(raw_items)

    async def fetch_post(self, url: str) -> Dict:
        """读取单条作品。照片直链先找到它所属的原帖再读，否则只会拿到评论。"""
        target_url = url
        if _is_photo_permalink(url):
            resolved = await self._resolve_post_permalink(url)
            if not resolved:
                raise FacebookFetchError(
                    f"无法定位照片所属的帖子，请改用帖子链接: {url}"
                )
            target_url = resolved
        raw_items = await self._collect(target_url, 1, prefer_modal=True, post_only=True)
        posts = self._to_posts(raw_items)
        if not posts:
            raise FacebookFetchError(f"作品不存在、已删除或不可见: {url}")
        return posts[0]

    async def fetch_comments(self, url: str, limit: int) -> List[Dict]:
        """读取作品下的评论。"""
        target_url = url
        if _is_photo_permalink(url):
            target_url = await self._resolve_post_permalink(url) or url
        raw_items = await self._collect(
            target_url, max(1, limit) + 1, max_scrolls=8, prefer_modal=True
        )
        # 评论的永久链接带 comment_id；主帖本身没有，不能算评论。
        comment_items = [raw for raw in raw_items if _is_comment_article(raw)]
        if not comment_items:
            # 旧版页面里没有评论永久链接时，仍按「第一条是作品」跳过
            comment_items = raw_items[1:]
        comments: List[Dict] = []
        for index, raw in enumerate(comment_items, start=1):
            comment = normalize_comment(
                {
                    "id": raw.get("domId") or _stable_id(
                        f"{raw.get('author')}|{raw.get('text')}|{index}"
                    ),
                    "parent_id": "0",
                    "text": raw.get("text"),
                    "author": raw.get("author"),
                    "author_id": _canonical_profile_link(
                        str(raw.get("authorUrl") or "")
                    ),
                    "likes": self._comment_likes(raw),
                    "time_text": raw.get("timeText"),
                    "time_label": raw.get("timeLabel"),
                }
            )
            if not comment["text"] and not comment["author"]:
                continue
            comments.append(comment)
            if len(comments) >= limit:
                break
        return comments

    async def _resolve_post_permalink(self, photo_url: str) -> str:
        """照片直链页上找它所属的原帖，返回清理后的帖子地址。"""
        if self._page is None:
            raise FacebookFetchError("Facebook 浏览器尚未启动，请重试")
        await self._goto(photo_url)
        links = await self._page.evaluate(RESOLVE_POST_LINKS_JS)
        for href in links or []:
            canonical = _canonical_post_link(str(href))
            if canonical:
                return canonical
        return ""

    async def _collect(
        self,
        url: str,
        limit: int,
        max_scrolls: int = MAX_SCROLLS,
        prefer_modal: bool = False,
        post_only: bool = False,
    ) -> List[Dict]:
        """打开页面、滚动加载，取够数量的原始结构。"""
        if self._page is None:
            raise FacebookFetchError("Facebook 浏览器尚未启动，请重试")
        await self._goto(url)

        collected: List[Dict] = []
        seen = set()
        for _ in range(max(1, max_scrolls)):
            raw_items = await self._page.evaluate(EXTRACT_ARTICLES_JS)
            raw_items = _prefer_articles(
                raw_items or [], prefer_modal=prefer_modal, post_only=post_only
            )
            fresh = 0
            for raw in raw_items:
                key = raw.get("href") or f"{raw.get('author')}|{raw.get('text')}"
                if not key or key in seen:
                    continue
                seen.add(key)
                collected.append(raw)
                fresh += 1
            if len(collected) >= limit:
                break
            if fresh == 0:
                break
            await self._page.evaluate(SCROLL_PAGE_JS)
            await self._page.wait_for_timeout(SCROLL_WAIT_MS)
        return collected[: max(1, limit)]

    async def _goto(self, url: str) -> None:
        """打开页面并等内容渲染出来。"""
        if self._page is None:
            raise FacebookFetchError("Facebook 浏览器尚未启动，请重试")
        try:
            await self._page.goto(url, wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001 - 导航失败按网络问题报
            raise FacebookFetchError(f"打开 Facebook 页面失败: {exc}") from exc
        try:
            await self._page.wait_for_selector(
                'div[role="article"]', timeout=self._timeout * 1000
            )
        except Exception:  # noqa: BLE001 - 没有内容时由调用方按空结果处理
            pass
        await self._page.wait_for_timeout(RENDER_WAIT_MS)

    # ------------------------------------------------------------------ 归一

    def _to_posts(self, raw_items: List[Dict]) -> List[Dict]:
        posts: List[Dict] = []
        for raw in raw_items or []:
            if _is_comment_article(raw):
                continue
            absolute = _absolutize(str(raw.get("href") or ""))
            url = _canonical_post_link(absolute) or absolute
            item = normalize_post(raw)
            item["url"] = url
            author_url = str(item.get("author_url") or "")
            if author_url:
                item["author_url"] = _canonical_profile_link(author_url)
            item["id"] = self._post_id(url, item)
            if not item["text"] and not item["medias"] and not url:
                continue
            posts.append(item)
        return posts

    @staticmethod
    def _post_id(url: str, item: Dict) -> str:
        from .helpers import extract_post_id

        post_id = extract_post_id(url)
        if post_id:
            return post_id
        return _stable_id(f"{url}|{item.get('text') or ''}")

    @staticmethod
    def _comment_likes(raw: Dict) -> int:
        from .parser import parse_counts

        counts = parse_counts(raw.get("labels") or [], raw.get("lines") or [])
        return counts["liked"]
