# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Instagram 客户端：用 instaloader 读主页、作品与评论。

instaloader 是同步库，也没有代理参数，所以这里做两件事：
给它的 Context 换一个会挂代理的会话，把阻塞调用放进线程池。
匿名能读公开主页与作品；评论与私密内容必须登录。
"""

from __future__ import annotations

import asyncio
import calendar
import time
from functools import partial
from typing import Any, Dict, List

import instaloader
from instaloader.exceptions import (
    ConnectionException,
    LoginRequiredException,
    PrivateProfileNotFollowedException,
    ProfileNotExistsException,
    QueryReturnedNotFoundException,
    TooManyRequestsException,
)

from tools import utils

from .helpers import parse_cookie_string

DEFAULT_MIN_INTERVAL = 1.5


class InstagramFetchError(Exception):
    """Instagram 读取失败"""


class InstagramAuthError(InstagramFetchError):
    """Cookie 无法恢复登录态"""


def _describe_error(exc: Exception, target: str) -> str:
    """把 instaloader 的异常翻成能直接给用户看的一句话。"""
    if isinstance(exc, LoginRequiredException):
        return f"{target} 需要登录才能读取，请先在「平台配置」里填入 Instagram Cookie"
    if isinstance(exc, PrivateProfileNotFollowedException):
        return f"{target} 是私密内容，需要登录并关注后才能读取"
    if isinstance(exc, (ProfileNotExistsException, QueryReturnedNotFoundException)):
        return f"找不到 {target}"
    if isinstance(exc, TooManyRequestsException):
        return f"{target} 触发 Instagram 限流，请稍后再试"
    if isinstance(exc, ConnectionException):
        return f"{target} 网络请求失败: {exc}"
    return f"{target} 读取失败: {exc}"


def _to_timestamp(value) -> int:
    """instaloader 给的是 naive UTC datetime，换成秒级时间戳。"""
    if value is None:
        return 0
    return int(calendar.timegm(value.utctimetuple()))


class _ProxiedContext(instaloader.InstaloaderContext):
    """给 instaloader 的会话挂代理（上游没有代理支持）。"""

    def __init__(self, *args, proxy: str = "", **kwargs):
        self._mw_proxy = (proxy or "").strip()
        super().__init__(*args, **kwargs)
        self._apply_proxy(self._session)

    def _apply_proxy(self, session) -> None:
        if self._mw_proxy:
            session.proxies.update({"http": self._mw_proxy, "https": self._mw_proxy})

    def get_anonymous_session(self):
        session = super().get_anonymous_session()
        self._apply_proxy(session)
        return session


class InstagramClient:
    """一个客户端服务一次采集任务；Cookie 为空时只读公开内容。"""

    def __init__(
        self,
        proxy: str = "",
        request_timeout: int = 30,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        user_agent: str = "",
        cookie: str = "",
        username: str = "",
    ):
        self.proxy = (proxy or "").strip()
        self.request_timeout = max(5.0, float(request_timeout or 30))
        self.min_interval = max(0.0, float(min_interval))
        self._cookie = (cookie or "").strip()
        self._username = (username or "").strip().lstrip("@")
        self._last_request_at = 0.0
        self._loader = self._create_loader(user_agent)

    @property
    def is_logged_in(self) -> bool:
        return bool(self._loader.context.is_logged_in)

    def _create_loader(self, user_agent: str) -> instaloader.Instaloader:
        context = _ProxiedContext(
            sleep=True,
            quiet=True,
            user_agent=user_agent or None,
            max_connection_attempts=3,
            request_timeout=self.request_timeout,
            proxy=self.proxy,
        )
        loader = instaloader.Instaloader(
            sleep=True,
            quiet=True,
            user_agent=user_agent or None,
            download_pictures=False,
            download_videos=False,
            download_video_thumbnails=False,
            download_comments=False,
            save_metadata=False,
            post_metadata_txt_pattern="",
            max_connection_attempts=3,
            request_timeout=self.request_timeout,
        )
        # Instaloader 不接受外部传入的 context，只能建完再换
        discarded = loader.context
        loader.context = context
        discarded.close()
        return loader

    # ------------------------------------------------------------------ 登录

    async def connect(self) -> None:
        """有 Cookie 就恢复登录态；没有就保持匿名。"""
        if not self._cookie:
            return
        await asyncio.to_thread(self._restore_login)

    def _restore_login(self) -> None:
        cookies = parse_cookie_string(self._cookie).get_dict()
        if not cookies.get("sessionid"):
            raise InstagramAuthError("Cookie 里缺少 sessionid，无法恢复登录态")

        context = self._loader.context
        context._session = self._new_session(cookies)

        username = self._username
        if username:
            context.username = username
            utils.logger.info(f"[InstagramClient] 使用 Cookie 登录: {username}")
            return
        try:
            username = context.test_login()
        except Exception as exc:
            raise InstagramAuthError(f"无法确认 Cookie 的登录身份: {exc}") from exc
        if not username:
            raise InstagramAuthError("Cookie 已失效，Instagram 未返回登录身份，请重新导出")
        context.username = username
        utils.logger.info(f"[InstagramClient] Cookie 登录成功: {username}")

    def _new_session(self, cookies: Dict[str, str]):
        """按登录后的会话形状重建 session：带上登录后的头与 csrftoken。"""
        from requests import Session

        context = self._loader.context
        session = Session()
        session.cookies.update(
            {
                "sessionid": "",
                "mid": "",
                "ig_pr": "1",
                "ig_vw": "1920",
                "csrftoken": "",
                "s_network": "",
                "ds_user_id": "",
            }
        )
        session.headers.update(context._default_http_header())
        session.request = partial(session.request, timeout=self.request_timeout)
        session.cookies.update(cookies)
        csrf_token = cookies.get("csrftoken") or ""
        if csrf_token:
            session.headers.update({"X-CSRFToken": csrf_token})
        if self.proxy:
            session.proxies.update({"http": self.proxy, "https": self.proxy})
        return session

    async def close(self) -> None:
        try:
            self._loader.context.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ 读取

    async def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.min_interval:
            await asyncio.sleep(self.min_interval - elapsed)
        self._last_request_at = time.monotonic()

    async def fetch_profile(self, username: str) -> Dict[str, Any]:
        await self._throttle()
        return await asyncio.to_thread(self._fetch_profile_sync, username)

    def _fetch_profile_sync(self, username: str) -> Dict[str, Any]:
        try:
            profile = instaloader.Profile.from_username(self._loader.context, username)
            return {
                "username": profile.username,
                "user_id": str(profile.userid),
                "full_name": profile.full_name or "",
                "biography": profile.biography or "",
                "followers": int(profile.followers or 0),
                "followees": int(profile.followees or 0),
                "media_count": int(profile.mediacount or 0),
                "is_private": bool(profile.is_private),
                "profile_pic_url": profile.profile_pic_url,
            }
        except Exception as exc:
            raise InstagramFetchError(_describe_error(exc, f"账号 {username}")) from exc

    async def fetch_posts(self, username: str, limit: int) -> List[Dict[str, Any]]:
        await self._throttle()
        return await asyncio.to_thread(self._fetch_posts_sync, username, max(1, int(limit)))

    def _fetch_posts_sync(self, username: str, limit: int) -> List[Dict[str, Any]]:
        try:
            profile = instaloader.Profile.from_username(self._loader.context, username)
        except Exception as exc:
            raise InstagramFetchError(_describe_error(exc, f"账号 {username}")) from exc
        if profile.is_private and not profile.followed_by_viewer:
            raise InstagramFetchError(f"账号 {username} 是私密的，需要登录并关注后才能读取")

        posts: List[Dict[str, Any]] = []
        try:
            for post in profile.get_posts():
                posts.append(self._post_to_dict(post))
                if len(posts) >= limit:
                    break
        except Exception as exc:
            raise InstagramFetchError(_describe_error(exc, f"账号 {username} 的作品")) from exc
        return posts

    async def fetch_post(self, shortcode: str) -> Dict[str, Any]:
        await self._throttle()
        return await asyncio.to_thread(self._fetch_post_sync, shortcode)

    def _fetch_post_sync(self, shortcode: str) -> Dict[str, Any]:
        try:
            post = instaloader.Post.from_shortcode(self._loader.context, shortcode)
            return self._post_to_dict(post)
        except Exception as exc:
            raise InstagramFetchError(_describe_error(exc, f"作品 {shortcode}")) from exc

    async def fetch_comments(
        self, shortcode: str, limit: int, include_replies: bool = False
    ) -> List[Dict[str, Any]]:
        await self._throttle()
        return await asyncio.to_thread(
            self._fetch_comments_sync, shortcode, max(1, int(limit)), include_replies
        )

    def _fetch_comments_sync(
        self, shortcode: str, limit: int, include_replies: bool
    ) -> List[Dict[str, Any]]:
        if not self._loader.context.is_logged_in:
            raise InstagramFetchError(
                "读取评论需要登录，请先在「平台配置」里填入 Instagram Cookie"
            )
        try:
            post = instaloader.Post.from_shortcode(self._loader.context, shortcode)
            results: List[Dict[str, Any]] = []
            top_level = 0
            for comment in post.get_comments():
                if top_level >= limit:
                    break
                top_level += 1
                owner = getattr(comment, "owner", None)
                results.append(
                    {
                        "id": str(comment.id),
                        "parent_id": "0",
                        "text": comment.text or "",
                        "author": getattr(owner, "username", "") or "",
                        "author_id": str(getattr(owner, "userid", "") or ""),
                        "likes": int(comment.likes_count or 0),
                        "reply_count": 0,
                        "created_at": _to_timestamp(comment.created_at_utc),
                    }
                )
                if not include_replies:
                    continue
                for answer in comment.answers:
                    answer_owner = getattr(answer, "owner", None)
                    results.append(
                        {
                            "id": str(answer.id),
                            "parent_id": str(comment.id),
                            "text": answer.text or "",
                            "author": getattr(answer_owner, "username", "") or "",
                            "author_id": str(getattr(answer_owner, "userid", "") or ""),
                            "likes": int(answer.likes_count or 0),
                            "reply_count": 0,
                            "created_at": _to_timestamp(answer.created_at_utc),
                        }
                    )
            return results
        except Exception as exc:
            raise InstagramFetchError(
                _describe_error(exc, f"作品 {shortcode} 的评论")
            ) from exc

    # ------------------------------------------------------------------ 归一

    def _post_to_dict(self, post) -> Dict[str, Any]:
        """把 instaloader 的 Post 压成普通字典，核心层就不用认识它的类型。"""
        typename = str(post.typename or "")
        caption = post.caption or ""
        medias: List[tuple] = []
        if typename == "GraphSidecar":
            for node in post.get_sidecar_nodes():
                if node.is_video and node.video_url:
                    medias.append((node.video_url, "video"))
                elif node.display_url:
                    medias.append((node.display_url, "image"))
        else:
            if post.url:
                medias.append((post.url, "image"))
            if post.is_video and post.video_url:
                medias.append((post.video_url, "video"))

        return {
            "shortcode": post.shortcode,
            "media_id": str(post.mediaid),
            "post_url": f"https://www.instagram.com/p/{post.shortcode}/",
            "typename": typename,
            "is_video": bool(post.is_video),
            "caption": caption,
            "tags": list(post.caption_hashtags or []),
            "likes": int(post.likes or 0),
            "comment_count": int(post.comments or 0),
            "video_view_count": int(post.video_view_count or 0),
            "created_at": _to_timestamp(post.date_utc),
            "owner_username": post.owner_username or "",
            "owner_id": str(post.owner_id or ""),
            "location": str(post.location.name) if post.location else "",
            "media": medias,
        }
