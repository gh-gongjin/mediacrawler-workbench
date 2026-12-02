# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Resolve creator nicknames / handles into platform creator ids.

Douyin keeps its own signed-page resolver in :mod:`douyin_resolver`; this module
dispatches per platform and normalises every candidate to one shape so the
crawler UI can treat them the same:

    {"creator_id", "sec_uid", "nickname", "unique_id", "short_id",
     "follower_count", "aweme_count", "avatar"}

Bilibili's user search is public and only needs the wbi signature, so it runs on
plain HTTP. Toutiao's user tab is server-rendered, so it only needs a visible
browser (see :mod:`toutiao_resolver`).
"""

import asyncio
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from media_platform.bilibili.help import BilibiliSign
from tools.creator_resolution_cache import lookup as lookup_creator
from tools.httpx_util import make_async_client

from .douyin_resolver import ResolverUnavailable, resolve_douyin_creators
from .toutiao_resolver import resolve_toutiao_creators

RESOLVE_PLATFORMS = ("dy", "bili", "tt")

_BILI_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
_BILI_SEARCH_URL = "https://api.bilibili.com/x/web-interface/wbi/search/type"
_BILI_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
    ),
    "Referer": "https://search.bilibili.com/",
}

_CANDIDATE_LIMIT = 8
_PAGE_SIZE = 20


def _candidate(
    creator_id: str,
    nickname: str = "",
    *,
    unique_id: str = "",
    short_id: str = "",
    follower_count: int = 0,
    aweme_count: int = 0,
    avatar: str = "",
) -> Dict[str, Any]:
    return {
        "creator_id": creator_id,
        # Only Douyin has sec_uids; the field stays for the older UI contract.
        "sec_uid": "",
        "nickname": nickname,
        "unique_id": unique_id,
        "short_id": short_id,
        "follower_count": max(int(follower_count or 0), 0),
        "aweme_count": max(int(aweme_count or 0), 0),
        "avatar": avatar,
    }


def _sort_candidates(candidates: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Put the account whose name is the query itself first."""
    key = query.strip().casefold()

    def matches(candidate: Dict[str, Any]) -> bool:
        return any(
            str(candidate.get(field) or "").strip().casefold() == key
            for field in ("nickname", "unique_id", "short_id")
        )

    return [item for item in candidates if matches(item)] + [
        item for item in candidates if not matches(item)
    ]


def _https(url: str) -> str:
    text = str(url or "").strip()
    return f"https:{text}" if text.startswith("//") else text


def _cached_candidate(platform: str, query: str) -> Optional[Dict[str, Any]]:
    cached = lookup_creator(platform, query)
    if not cached:
        return None
    creator_id = str(cached.get("sec_uid") or "").strip()
    if not creator_id:
        return None
    return _candidate(creator_id, str(cached.get("nickname") or query))


def _split_cached(
    platform: str, queries: List[str]
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    resolved: Dict[str, Dict[str, Any]] = {}
    pending: List[str] = []
    for query in queries:
        cached = _cached_candidate(platform, query)
        if cached:
            resolved[query] = {"query": query, "candidates": [cached], "error": None}
        else:
            pending.append(query)
    return resolved, pending


def _fail(
    resolved: Dict[str, Dict[str, Any]], queries: List[str], message: str
) -> None:
    for query in queries:
        resolved.setdefault(
            query, {"query": query, "candidates": [], "error": message}
        )


async def _bilibili_wbi_keys() -> Tuple[str, str]:
    try:
        async with make_async_client(headers=_BILI_HEADERS) as client:
            response = await client.get(_BILI_NAV_URL, timeout=15)
        payload = response.json()
    except Exception as exc:  # noqa: BLE001 - 网络异常原样转成一句人话
        raise ResolverUnavailable(f"无法连接 B站接口：{exc}", reason="network") from exc
    wbi = ((payload or {}).get("data") or {}).get("wbi_img") or {}
    img_url = str(wbi.get("img_url") or "")
    sub_url = str(wbi.get("sub_url") or "")
    if not img_url or not sub_url:
        raise ResolverUnavailable(
            "B站没有返回搜索签名密钥，可能被风控拦截，请稍后再试"
        )
    return (
        img_url.rsplit("/", 1)[-1].split(".")[0],
        sub_url.rsplit("/", 1)[-1].split(".")[0],
    )


async def _search_bilibili_users(
    keyword: str, keys: Tuple[str, str]
) -> List[Dict[str, Any]]:
    params = {
        "search_type": "bili_user",
        "keyword": keyword,
        "page": 1,
        "page_size": _PAGE_SIZE,
    }
    signed = BilibiliSign(keys[0], keys[1]).sign(params)
    try:
        async with make_async_client(headers=_BILI_HEADERS) as client:
            response = await client.get(
                f"{_BILI_SEARCH_URL}?{urlencode(signed)}", timeout=20
            )
        payload = response.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"B站搜索请求失败：{exc}") from exc
    if payload.get("code") != 0:
        raise RuntimeError(str(payload.get("message") or "B站搜索被拒绝"))

    candidates: List[Dict[str, Any]] = []
    for item in ((payload.get("data") or {}).get("result")) or []:
        creator_id = str(item.get("mid") or "").strip()
        if not creator_id:
            continue
        candidates.append(
            _candidate(
                creator_id,
                str(item.get("uname") or "").strip(),
                follower_count=item.get("fans") or 0,
                aweme_count=item.get("videos") or 0,
                avatar=_https(item.get("upic") or ""),
            )
        )
    return _sort_candidates(candidates, keyword)[:_CANDIDATE_LIMIT]


async def _resolve_bilibili(queries: List[str]) -> List[Dict[str, Any]]:
    resolved, pending = _split_cached("bili", queries)
    if pending:
        try:
            keys = await _bilibili_wbi_keys()
        except ResolverUnavailable as exc:
            _fail(resolved, pending, str(exc))
        else:
            for index, query in enumerate(pending):
                if index:
                    await asyncio.sleep(0.6)
                try:
                    candidates = await _search_bilibili_users(query, keys)
                    resolved[query] = {
                        "query": query,
                        "candidates": candidates,
                        "error": None,
                    }
                except Exception as exc:  # noqa: BLE001 - 单个词失败不拖累其它词
                    resolved[query] = {
                        "query": query,
                        "candidates": [],
                        "error": str(exc)[:300],
                    }
    return [resolved[query] for query in queries]


async def resolve_creators(
    platform: str, queries: List[str]
) -> List[Dict[str, Any]]:
    """Resolve nicknames / handles for one platform into creator-id candidates."""
    values: List[str] = []
    for query in queries:
        text = str(query or "").strip()
        if text and text not in values:
            values.append(text)
    if not values:
        return []

    if platform == "dy":
        results = await resolve_douyin_creators(values)
        for result in results:
            for candidate in result.get("candidates") or []:
                candidate["creator_id"] = candidate.get("sec_uid") or ""
        return results
    if platform == "bili":
        return await _resolve_bilibili(values)
    if platform == "tt":
        return await resolve_toutiao_creators(values)
    raise ValueError(f"Creator resolution does not support platform {platform!r}")
