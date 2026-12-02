# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""M2-a 榜单 / 分类歌单入口：服务端内置链接表。

这里只有静态数据，不发起任何平台请求。榜单与精选歌单本质上都是
「平台链接 → 曲目列表」，所以点开入口一律复用既有 ``provider.resolve()``，
不为每个 provider 重写一套浏览逻辑。表里的 ID 都按平台的公开链接格式
逐个实测过（2026-11-08），链接失效时 ``resolve()`` 会返回 404，由页面内
行内说明承接，不影响其它入口。

借鉴的是 Go Music DL 的接口形态（``/toplists`` / ``/playlist_categories`` /
``/category_playlists``），不含其 AGPL 代码，也不引入 ``music-lib``。
"""

from __future__ import annotations

import re
from typing import Any

# 汽水只有分享页与不稳定的公开目录，不挂榜单 / 分类入口
BROWSE_PLATFORMS = ("qq", "netease")
SODA_NOTE = "汽水音乐没有稳定的公开榜单与分类目录，请直接搜索或粘贴分享链接。"
UNSUPPORTED_NOTE = "该平台暂不支持榜单与分类歌单入口。"
UNKNOWN_CATEGORY_NOTE = "没有这个分类，请换一个分类。"

DEFAULT_LIMIT = 24
MAX_LIMIT = 60

ENTRY_FIELDS = ("entry_id", "platform", "name", "category", "kind", "url")

# 分类 id 是稳定键，三语言文案由前端按 browse.category.<id> 映射；name 是中文兜底
CATEGORIES = (
    ("hot", "热门"),
    ("new", "新歌"),
    ("rising", "飙升"),
    ("region", "地区"),
    ("style", "风格"),
    ("featured", "精选歌单"),
)

_QQ_URL = re.compile(r"^https://y\.qq\.com/n/ryqq/(?:toplist|playlist)/\d+$")
_NETEASE_URL = re.compile(r"^https://music\.163\.com/#/playlist\?id=\d+$")

_QQ_TOPLIST_URL = "https://y.qq.com/n/ryqq/toplist/{}"
_QQ_PLAYLIST_URL = "https://y.qq.com/n/ryqq/playlist/{}"
_NETEASE_PLAYLIST_URL = "https://music.163.com/#/playlist?id={}"


def _entry(
    platform: str, ident: str, name: str, category: str, kind: str, url: str
) -> dict[str, Any]:
    return {
        "entry_id": f"{platform}-{kind}-{ident}",
        "platform": platform,
        "name": name,
        "category": category,
        "kind": kind,
        "url": url,
    }


def _qq_toplist(ident: str, name: str, category: str) -> dict[str, Any]:
    return _entry(
        "qq", ident, name, category, "toplist", _QQ_TOPLIST_URL.format(ident)
    )


def _netease_toplist(ident: str, name: str, category: str) -> dict[str, Any]:
    return _entry(
        "netease", ident, name, category, "toplist", _NETEASE_PLAYLIST_URL.format(ident)
    )


def _qq_playlist(ident: str, name: str) -> dict[str, Any]:
    return _entry(
        "qq", ident, name, "featured", "playlist", _QQ_PLAYLIST_URL.format(ident)
    )


def _netease_playlist(ident: str, name: str) -> dict[str, Any]:
    return _entry(
        "netease",
        ident,
        name,
        "featured",
        "playlist",
        _NETEASE_PLAYLIST_URL.format(ident),
    )


ENTRIES: tuple[dict[str, Any], ...] = (
    # ---- QQ 音乐榜单 ----
    _qq_toplist("26", "巅峰榜·热歌", "hot"),
    _qq_toplist("60", "抖音热歌榜", "hot"),
    _qq_toplist("28", "巅峰榜·网络歌曲", "hot"),
    _qq_toplist("27", "巅峰榜·新歌", "new"),
    _qq_toplist("66", "ACG新歌榜", "new"),
    _qq_toplist("4", "巅峰榜·流行指数", "rising"),
    _qq_toplist("62", "飙升榜", "rising"),
    _qq_toplist("5", "巅峰榜·内地", "region"),
    _qq_toplist("6", "巅峰榜·港台", "region"),
    _qq_toplist("3", "巅峰榜·欧美", "region"),
    _qq_toplist("16", "巅峰榜·韩国", "region"),
    _qq_toplist("17", "巅峰榜·日本", "region"),
    _qq_toplist("65", "国风热歌榜", "style"),
    _qq_toplist("63", "DJ舞曲榜", "style"),
    _qq_toplist("36", "巅峰榜·K歌金曲", "style"),
    _qq_toplist("52", "巅峰榜·腾讯音乐人原创榜", "style"),
    # ---- 网易云音乐榜单 ----
    _netease_toplist("3778678", "热歌榜", "hot"),
    _netease_toplist("6723173524", "网络热歌榜", "hot"),
    _netease_toplist("3779629", "新歌榜", "new"),
    _netease_toplist("19723756", "飙升榜", "rising"),
    _netease_toplist("745956260", "网易云韩语榜", "region"),
    _netease_toplist("60198", "美国Billboard榜", "region"),
    _netease_toplist("991319590", "网易云中文说唱榜", "style"),
    _netease_toplist("71384707", "网易云古典榜", "style"),
    _netease_toplist("71385702", "网易云ACG榜", "style"),
    _netease_toplist("2884035", "原创榜", "style"),
    # ---- 精选歌单（同样复用 resolve 的歌单链接解析） ----
    _qq_playlist("7707261125", "甜度爆表 · 旋律说唱"),
    _qq_playlist("2968769762", "90 后的独家记忆"),
    _qq_playlist("7614366897", "侠气古风"),
    _qq_playlist("8081864568", "放空冥想"),
    _netease_playlist("14432865673", "兜风听老歌 · 经典旋律"),
    _netease_playlist("2340621859", "国电新势力"),
    _netease_playlist("13084513642", "国风热歌 · 壁上观"),
    _netease_playlist("7361890587", "日系动漫配乐"),
)


def is_whitelisted_url(url: str) -> bool:
    """只允许内置表里出现过的两类平台链接，避免把任意地址喂给 resolve。"""
    value = str(url or "").strip()
    return bool(_QQ_URL.match(value) or _NETEASE_URL.match(value))


def _normalize_platform(platform: str) -> str:
    return str(platform or "all").strip().lower() or "all"


def _allowed(platform: str) -> tuple[str, ...]:
    if platform == "all":
        return BROWSE_PLATFORMS
    if platform in BROWSE_PLATFORMS:
        return (platform,)
    return ()


def _platform_note(platform: str) -> str:
    return SODA_NOTE if platform == "soda" else UNSUPPORTED_NOTE


def _clamp_limit(limit: Any) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    if value <= 0:
        return DEFAULT_LIMIT
    return min(value, MAX_LIMIT)


def _select(platform: str, kind: str = "", category: str = "") -> list[dict[str, Any]]:
    allowed = _allowed(platform)
    return [
        dict(item)
        for item in ENTRIES
        if item["platform"] in allowed
        and (not kind or item["kind"] == kind)
        and (not category or item["category"] == category)
    ]


def toplists(platform: str = "all") -> dict[str, Any]:
    """只读：内置榜单入口。``total`` 就是本次 ``items`` 的长度（无分页）。"""
    name = _normalize_platform(platform)
    if not _allowed(name):
        return {"platform": name, "total": 0, "items": [], "note": _platform_note(name)}
    items = _select(name, kind="toplist")
    return {"platform": name, "total": len(items), "items": items, "note": ""}


def playlist_categories(platform: str = "all") -> dict[str, Any]:
    """只读：分类标签 + 该分类下当前平台可用的入口数。"""
    name = _normalize_platform(platform)
    if not _allowed(name):
        return {
            "platform": name,
            "total": 0,
            "categories": [],
            "note": _platform_note(name),
        }
    categories = [
        {"id": cat_id, "name": label, "count": len(_select(name, category=cat_id))}
        for cat_id, label in CATEGORIES
        if _select(name, category=cat_id)
    ]
    return {
        "platform": name,
        "total": len(categories),
        "categories": categories,
        "note": "",
    }


def category_playlists(
    platform: str = "all", category: str = "", limit: int = DEFAULT_LIMIT
) -> dict[str, Any]:
    """只读：某个分类下的链接入口（榜单与精选歌单都算，都是可 resolve 的链接）。"""
    name = _normalize_platform(platform)
    cat = str(category or "").strip()
    empty: dict[str, Any] = {
        "platform": name,
        "category": cat,
        "total": 0,
        "items": [],
        "note": "",
    }
    if not _allowed(name):
        return {**empty, "note": _platform_note(name)}
    if cat and cat not in dict(CATEGORIES):
        return {**empty, "note": UNKNOWN_CATEGORY_NOTE}
    items = _select(name, category=cat)[: _clamp_limit(limit)]
    return {
        "platform": name,
        "category": cat,
        "total": len(items),
        "items": items,
        "note": "",
    }
