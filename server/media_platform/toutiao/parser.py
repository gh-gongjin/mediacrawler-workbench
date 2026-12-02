# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条响应解析：列表条目、搜索卡片、详情页快照、评论与回复 -> 统一字段。

字段口径来自 2026-10-30 的真实抓包（见 docs/头条采集一期方案.md 第 4 节、
docs/头条采集二期方案.md 第 4 节）。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote

from .helpers import build_post_url, clean_text, parse_beijing_time, strip_html, to_int

CELL_TYPE_VIDEO = 0
CELL_TYPE_MICRO = 32
CELL_TYPE_ARTICLE = 60

POST_TYPE_ARTICLE = "article"
POST_TYPE_MICRO = "micro"
POST_TYPE_VIDEO = "video"

# 搜索结果页签（docs/头条采集二期方案.md 4.1）
SEARCH_TAB_INFORMATION = "information"
SEARCH_TAB_VIDEO = "video"
SEARCH_TAB_WEITOUTIAO = "weitoutiao"
# 作者搜索页签：搜出来的是人，不是作品
SEARCH_TAB_USER = "user"

# 搜索结果里原生内容的 template_key 白名单。
# 站外网页(67-toutiao_web)、热点榜(76-undefined)、视频合集(26-video_oracle)、
# 用户卡(26-user_cluster)都不在表里；资讯卡的 cell_type 是空值，
# 按 cell_type 判黑名单会把资讯卡全丢掉，所以只认 template_key。
SEARCH_TEMPLATE_KEYS = {
    "undefined-default": POST_TYPE_ARTICLE,
    "video-undefined-default": POST_TYPE_VIDEO,
    "50-undefined": POST_TYPE_MICRO,
}

# 作者卡模板：用户页签与综合页签里的作者卡都是它
SEARCH_TEMPLATE_USER = "26-user_cluster"

_RENDER_DATA = re.compile(r'<script[^>]+id="RENDER_DATA"[^>]*>(.*?)</script>', re.S)
_DATA_IMAGE = "data:image/"


def pick_image_url(value: Any) -> str:
    """从 url / url_list / image_list 任一写法里取第一张可用的图。"""
    if isinstance(value, str):
        return "" if value.startswith(_DATA_IMAGE) else value
    if isinstance(value, list):
        for item in value:
            url = pick_image_url(item)
            if url:
                return url
        return ""
    if isinstance(value, dict):
        for key in ("url", "main_url", "cover_url", "poster"):
            url = str(value.get(key) or "").strip()
            if url and not url.startswith(_DATA_IMAGE):
                return url
        for key in ("url_list", "image_list"):
            url = pick_image_url(value.get(key))
            if url:
                return url
    return ""


def first_srcset_url(value: str) -> str:
    """从 ``srcset`` 里取第一个候选地址（``url 640w, url2 1280w``）。"""
    first = str(value or "").split(",")[0].strip()
    return first.split()[0] if first else ""


# 头条懒加载期间的骨架图 / loading 占位图，不是作品配图
_PLACEHOLDER_IMAGE_HINTS = ("loading_textpage", "toutiaoicon_loading")


def is_placeholder_image(url: str) -> bool:
    text = str(url or "")
    return any(hint in text for hint in _PLACEHOLDER_IMAGE_HINTS)


def post_type_of(item: Dict) -> str:
    """列表条目的内容形态：微头条 / 视频 / 图文。

    以 ``cell_type`` 为准：图文里嵌了视频时 ``video_duration`` 也会非空，
    单看时长会把这类文章误判成视频（详情页会 302 回 /article/）。
    """
    cell = item.get("cell_type")
    if cell is not None:
        cell_type = to_int(cell)
        if cell_type == CELL_TYPE_MICRO:
            return POST_TYPE_MICRO
        if cell_type == CELL_TYPE_ARTICLE:
            return POST_TYPE_ARTICLE
        if cell_type == CELL_TYPE_VIDEO:
            return POST_TYPE_VIDEO
    if item.get("has_video") or to_int(item.get("video_duration")) > 0:
        return POST_TYPE_VIDEO
    return POST_TYPE_ARTICLE


def _author_of(item: Dict) -> Tuple[str, str]:
    user = item.get("user_info") or item.get("user") or {}
    if not isinstance(user, dict):
        return "", ""
    name = str(user.get("name") or user.get("screen_name") or "").strip()
    user_id = str(user.get("user_id") or user.get("id") or "").strip()
    return name, user_id


def _images_of(item: Dict, *fields: str) -> List[str]:
    seen: List[str] = []
    for field in fields:
        for entry in item.get(field) or []:
            url = pick_image_url(entry)
            if url and url not in seen:
                seen.append(url)
    return seen


def parse_feed_item(item: Dict) -> Optional[Dict]:
    """把列表条目转成统一作品字段；没有作品 ID 的条目丢弃。"""
    post_type = post_type_of(item)

    if post_type == POST_TYPE_MICRO:
        post_id = str(item.get("thread_id_str") or item.get("thread_id") or "").strip()
        content = strip_html(str(item.get("content") or ""))
        images = _images_of(item, "origin_image_list", "large_image_list", "thumb_image_list")
        info = {
            "post_id": post_id,
            "post_url": build_post_url(POST_TYPE_MICRO, post_id) if post_id else "",
            "post_type": POST_TYPE_MICRO,
            "title": "",
            "desc": content[:500],
            "body_text": content,
            "body_images": images,
            "cover_url": images[0] if images else "",
            "video_url": "",
            "duration": 0,
            "created_at": to_int(item.get("create_time") or item.get("publish_time")),
            "liked_count": to_int(item.get("digg_count")),
            "comment_count": to_int(item.get("comment_count")),
            "tags": "",
        }
    elif post_type == POST_TYPE_VIDEO:
        post_id = str(item.get("group_id") or item.get("item_id") or item.get("id") or "").strip()
        cover = (
            pick_image_url(item.get("ugc_video_cover"))
            or pick_image_url(item.get("thumb_image_list"))
            or pick_image_url((item.get("video_detail_info") or {}).get("detail_video_large_image"))
        )
        info = {
            "post_id": post_id,
            "post_url": build_post_url(POST_TYPE_VIDEO, post_id) if post_id else "",
            "post_type": POST_TYPE_VIDEO,
            "title": str(item.get("title") or "").strip(),
            "desc": str(item.get("abstract") or "").strip()[:500],
            "body_text": "",
            "body_images": [cover] if cover else [],
            "cover_url": cover,
            "video_url": "",
            "duration": to_int(item.get("video_duration")),
            "created_at": to_int(item.get("create_time") or item.get("publish_time")),
            "liked_count": to_int(item.get("digg_count") or item.get("like_count")),
            "comment_count": to_int(item.get("comment_count")),
            "tags": "",
        }
    else:
        post_id = str(item.get("group_id") or item.get("item_id") or item.get("id") or "").strip()
        cover = (
            pick_image_url(item.get("large_image_list"))
            or pick_image_url(item.get("middle_image"))
            or pick_image_url(item.get("image_list"))
        )
        images = _images_of(item, "image_list")
        info = {
            "post_id": post_id,
            "post_url": build_post_url(POST_TYPE_ARTICLE, post_id) if post_id else "",
            "post_type": POST_TYPE_ARTICLE,
            "title": str(item.get("title") or "").strip(),
            "desc": str(item.get("abstract") or "").strip()[:500],
            "body_text": "",
            "body_images": images,
            "cover_url": cover or (images[0] if images else ""),
            "video_url": "",
            "duration": to_int(item.get("video_duration")),
            "created_at": to_int(item.get("publish_time") or item.get("behot_time")),
            "liked_count": to_int(item.get("digg_count") or item.get("like_count")),
            "comment_count": to_int(item.get("comment_count")),
            "tags": "",
        }

    if not info["post_id"]:
        return None
    info["author"], info["author_id"] = _author_of(item)
    return info


def next_cursor(body: Dict) -> int:
    """下一页游标：作者作品流用 ``next.max_behot_time``。"""
    nxt = body.get("next")
    if isinstance(nxt, dict):
        return to_int(nxt.get("max_behot_time"))
    return 0


def has_more(body: Dict) -> bool:
    return bool(body.get("has_more"))


def _search_thread_id(card: Dict) -> str:
    """微头条搜索卡的 ID：顶层 id，或内嵌的 thread_base.thread_id。"""
    thread_id = card.get("id")
    if not thread_id:
        raw = card.get("raw_thread_data") or {}
        base = raw.get("thread_base") if isinstance(raw, dict) else {}
        thread_id = (base or {}).get("thread_id")
    return str(thread_id or "").strip()


def _search_post_id(card: Dict) -> str:
    template = str(card.get("template_key") or "")
    if SEARCH_TEMPLATE_KEYS.get(template) == POST_TYPE_MICRO:
        return _search_thread_id(card)
    return str(card.get("group_id") or card.get("item_id") or card.get("id") or "").strip()


def _search_card_candidates(payload: Dict) -> List[Dict]:
    """从 script JSON 里找出卡片本体。

    真实页面里两种写法都出现过：顶层 ``data``，以及顶层 ``extraData``
    （卡片可能在 extraData 里，也可能再嵌一层 data）。
    """
    candidates: List[Dict] = []
    for key in ("data", "extraData"):
        value = payload.get(key)
        if not isinstance(value, dict):
            continue
        candidates.append(value)
        inner = value.get("data")
        if isinstance(inner, dict):
            candidates.append(inner)
    return candidates


def extract_search_cards(script_texts: Iterable[str]) -> List[Dict]:
    """从搜索页的 ``<script>`` 文本里取出原生结果卡片。

    搜索页是服务端渲染的，结果卡片以 JSON 内嵌在 script 里，顶层是
    ``{"data": {...}}`` 或 ``{"extraData": ...}``；这里只保留白名单里的
    原生内容卡片，并按 (类型, 作品 ID) 去重。
    """
    return _extract_search_cards(script_texts, set(SEARCH_TEMPLATE_KEYS))


def extract_search_user_cards(script_texts: Iterable[str]) -> List[Dict]:
    """取出搜索页里的用户卡片（作者卡片）。

    用户页签（``pd=user``）与综合页签里的作者卡都是 ``26-user_cluster``，
    卡片里有昵称、数字用户 ID、头像和粉丝数。
    """
    return _extract_search_cards(script_texts, {SEARCH_TEMPLATE_USER})


def _extract_search_cards(script_texts: Iterable[str], templates: set) -> List[Dict]:
    cards: List[Dict] = []
    seen = set()
    for text in script_texts or []:
        raw = (text or "").strip()
        if not (raw.startswith('{"data"') or raw.startswith('{"extraData"')):
            continue
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        for data in _search_card_candidates(payload):
            template = str(data.get("template_key") or "").strip()
            if template not in templates:
                continue
            post_id = _search_post_id(data)
            if not post_id:
                continue
            fingerprint = (template, post_id)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            cards.append(data)
            break
    return cards


def parse_search_user(card: Dict) -> Optional[Dict]:
    """把一张用户卡片转成创作者候选字段。

    数字用户 ID 就能当头条创作者 ID 用：作者页 ``/c/user/<数字ID>/`` 会
    重定向到 token 页，采集端已经能处理这种输入。
    """
    user_id = str(card.get("user_id") or card.get("id") or "").strip()
    if not user_id:
        return None
    nickname = str(card.get("name") or card.get("screen_name") or "").strip()
    doc_url = ""
    doc = card.get("aladdin_doc") or {}
    items = doc.get("items") if isinstance(doc, dict) else None
    for item in items or []:
        if isinstance(item, dict) and item.get("doc_url"):
            doc_url = str(item["doc_url"]).strip()
            break
    return {
        "creator_id": user_id,
        "nickname": nickname,
        "avatar": str(card.get("avatar_url") or "").strip(),
        "follower_count": to_int(card.get("follow_count")),
        "media_id": str(card.get("media_id") or "").strip(),
        "source_url": doc_url,
    }


def parse_search_item(card: Dict) -> Optional[Dict]:
    """把一张搜索结果卡片转成统一作品字段。"""
    template = str(card.get("template_key") or "").strip()
    post_type = SEARCH_TEMPLATE_KEYS.get(template)
    if not post_type:
        return None

    if post_type == POST_TYPE_MICRO:
        post_id = _search_thread_id(card)
        content = strip_html(str(card.get("content") or ""))
        images = _images_of(card, "image_list")
        info = {
            "post_id": post_id,
            "post_url": build_post_url(POST_TYPE_MICRO, post_id) if post_id else "",
            "post_type": POST_TYPE_MICRO,
            "title": "",
            "desc": content[:500],
            "body_text": content,
            "body_images": images,
            "cover_url": images[0] if images else "",
            "video_url": "",
            "duration": 0,
            "created_at": to_int(card.get("publish_time") or card.get("create_time")),
            "liked_count": to_int(card.get("digg_count")),
            "comment_count": to_int(card.get("comment_count")),
            "tags": "",
        }
    elif post_type == POST_TYPE_VIDEO:
        post_id = _search_post_id(card)
        cover = (
            pick_image_url(card.get("image_url"))
            or pick_image_url(card.get("large_image_url"))
            or pick_image_url(card.get("middle_image_url"))
            or pick_image_url(card.get("image_list"))
        )
        info = {
            "post_id": post_id,
            "post_url": build_post_url(POST_TYPE_VIDEO, post_id) if post_id else "",
            "post_type": POST_TYPE_VIDEO,
            "title": str(card.get("title") or "").strip(),
            "desc": str(card.get("abstract") or "").strip()[:500],
            "body_text": "",
            "body_images": [cover] if cover else [],
            "cover_url": cover,
            "video_url": "",
            "duration": to_int(card.get("video_duration")),
            "created_at": to_int(card.get("publish_time") or card.get("create_time")),
            "liked_count": to_int(card.get("digg_count")),
            "comment_count": to_int(card.get("comment_count")),
            "tags": "",
        }
    else:
        post_id = _search_post_id(card)
        images = _images_of(card, "image_list")
        cover = pick_image_url(card.get("image_url")) or (images[0] if images else "")
        info = {
            "post_id": post_id,
            "post_url": build_post_url(POST_TYPE_ARTICLE, post_id) if post_id else "",
            "post_type": POST_TYPE_ARTICLE,
            "title": str(card.get("title") or "").strip(),
            "desc": str(card.get("abstract") or "").strip()[:500],
            "body_text": "",
            "body_images": images,
            "cover_url": cover,
            "video_url": "",
            "duration": to_int(card.get("video_duration")),
            "created_at": to_int(card.get("publish_time") or card.get("create_time")),
            "liked_count": to_int(card.get("digg_count")),
            "comment_count": to_int(card.get("comment_count")),
            "tags": "",
        }

    if not info["post_id"]:
        return None
    info["author"] = str(card.get("source") or card.get("media_name") or "").strip()
    info["author_id"] = str(card.get("user_id") or "").strip()
    return info


def image_url_from(raw: Any) -> str:
    """从一个 img 快照里取真实图片地址。

    头条正文图是懒加载的：``src`` 常是 ``data:`` 占位或 loading 骨架图，
    真实地址（带 ``x-expires`` / ``x-signature`` 签名）只落在 ``data-src``。
    所以顺序是 current → data-src → data-original → src → srcset，
    ``data-src`` 必须排在裸 ``src`` 前面，否则会抓到骨架图。
    """
    if not isinstance(raw, dict):
        return pick_image_url(raw)

    candidates = [
        raw.get("current"),
        raw.get("dataSrc"),
        raw.get("dataOriginal"),
        raw.get("src"),
    ]
    srcset = str(raw.get("srcset") or "").strip()
    if srcset:
        candidates.append(first_srcset_url(srcset))

    for candidate in candidates:
        picked = pick_image_url(candidate)
        if picked and not is_placeholder_image(picked):
            return picked
    return ""


def parse_article_snapshot(snapshot: Dict) -> Dict:
    """把文章详情页的 DOM 快照转成统一作品字段。

    快照字段由 client 从页面取：``title`` / ``author`` / ``time_text`` /
    ``body_text`` / ``images`` / ``blocks`` / ``description`` / ``url`` / ``video_url``。

    ``blocks`` 是按 DOM 顺序排好的 text/image 块，用来保住图文混排的位置；
    只有 ``images`` 的老快照仍按原逻辑只收集图片列表。
    """
    url = str(snapshot.get("url") or "")
    match = re.search(r"/article/([0-9]{10,25})", url)
    post_id = match.group(1) if match else ""

    images: List[str] = []
    body_blocks: List[Dict] = []

    raw_blocks = snapshot.get("blocks")
    if isinstance(raw_blocks, list) and raw_blocks:
        for block in raw_blocks:
            if not isinstance(block, dict):
                continue
            if str(block.get("kind") or "") == "image":
                url_value = image_url_from(block)
                if not url_value:
                    continue
                body_blocks.append({"kind": "image", "url": url_value})
                if url_value not in images:
                    images.append(url_value)
            else:
                text = clean_text(str(block.get("text") or ""))
                if text:
                    body_blocks.append({"kind": "text", "text": text})
    else:
        for raw in snapshot.get("images") or []:
            url_value = image_url_from(raw)
            if url_value and url_value not in images:
                images.append(url_value)

    return {
        "post_id": post_id,
        "post_url": url or (build_post_url(POST_TYPE_ARTICLE, post_id) if post_id else ""),
        "post_type": POST_TYPE_ARTICLE,
        "title": str(snapshot.get("title") or "").strip(),
        "desc": str(snapshot.get("description") or "").strip()[:500],
        "body_text": clean_text(str(snapshot.get("body_text") or "")),
        "body_images": images,
        "body_blocks": body_blocks,
        "cover_url": images[0] if images else "",
        "video_url": str(snapshot.get("video_url") or "").strip(),
        "duration": 0,
        "created_at": parse_beijing_time(str(snapshot.get("time_text") or "")),
        "liked_count": 0,
        "comment_count": 0,
        "tags": "",
        "author": str(snapshot.get("author") or "").strip(),
        "author_id": "",
    }


def extract_render_data(html_text: str) -> Optional[Dict]:
    """取页面里 ``<script id="RENDER_DATA">`` 的 JSON（URL 编码过）。"""
    match = _RENDER_DATA.search(html_text or "")
    if not match:
        return None
    try:
        return json.loads(unquote(match.group(1)))
    except (ValueError, TypeError):
        return None


def parse_video_detail(payload: Optional[Dict]) -> Dict:
    """把视频页的 RENDER_DATA 转成统一作品字段。"""
    data = (payload or {}).get("data") or {}
    initial = data.get("initialVideo") or {}
    play = initial.get("videoPlayInfo") or {}
    video_list = play.get("video_list") or []
    main_url = ""
    for entry in video_list:
        if isinstance(entry, dict) and entry.get("main_url"):
            main_url = str(entry["main_url"])
            break

    post_id = str(initial.get("groupId") or initial.get("itemId") or initial.get("group_id") or "").strip()
    cover = pick_image_url(initial.get("coverUrl")) or pick_image_url(initial.get("poster"))
    user = initial.get("userInfo") or {}
    return {
        "post_id": post_id,
        "post_url": str(initial.get("detailUrl") or (build_post_url(POST_TYPE_VIDEO, post_id) if post_id else "")),
        "post_type": POST_TYPE_VIDEO,
        "title": str(initial.get("title") or "").strip(),
        "desc": "",
        "body_text": "",
        "body_images": [cover] if cover else [],
        "cover_url": cover,
        "video_url": main_url,
        "video_url_expire": to_int(play.get("url_expire")),
        "duration": to_int(initial.get("duration") or play.get("video_duration")),
        "created_at": to_int(initial.get("publishTime")),
        "liked_count": to_int(initial.get("diggCount")),
        "comment_count": to_int(initial.get("commentCount")),
        "tags": "",
        "author": str(user.get("name") or "").strip(),
        "author_id": str(user.get("userId") or "").strip(),
    }


def parse_micro_detail(payload: Optional[Dict]) -> Dict:
    """把微头条 m 站分享页的 RENDER_DATA 转成统一作品字段。

    数据在 ``articleInfo.thread.threadBase``（全文、配图、时间、作者），
    页面不带回赞与评论数，这两项留给评论接口与入库兜底。
    """
    data = payload or {}
    session = data.get("sessionConfig") or {}
    article = data.get("articleInfo") or {}
    thread = article.get("thread") or {}
    base = thread.get("threadBase") or {}

    post_id = str(
        article.get("gid") or session.get("groupId") or base.get("threadId") or ""
    ).strip()
    content = clean_text(str(base.get("content") or ""))

    images: List[str] = []
    for item in base.get("largeImageList") or []:
        if isinstance(item, dict):
            url_value = pick_image_url(item.get("url") or item.get("urlList"))
            if url_value and url_value not in images:
                images.append(url_value)

    user = (base.get("user") or {}).get("info") or {}
    video_url = ""
    duration = 0
    play_list = article.get("playUrlList")
    if isinstance(play_list, list):
        # 微头条嵌视频时与 PC 视频流同构：main_url 带直链
        for entry in play_list:
            if isinstance(entry, dict) and entry.get("main_url"):
                video_url = str(entry["main_url"])
                duration = to_int(entry.get("duration"))
                break

    return {
        "post_id": post_id,
        "post_url": build_post_url(POST_TYPE_MICRO, post_id) if post_id else "",
        "post_type": POST_TYPE_MICRO,
        "title": "",
        "desc": content[:500],
        "body_text": content,
        "body_images": images,
        "cover_url": images[0] if images else "",
        "video_url": video_url,
        "duration": duration,
        "created_at": to_int(base.get("createTime")),
        "liked_count": 0,
        "comment_count": 0,
        "tags": "",
        "author": str(user.get("name") or "").strip(),
        "author_id": str(user.get("userId") or "").strip(),
    }


def _parse_comment_node(comment: Dict, parent_id: str = "0") -> Optional[Dict]:
    comment_id = str(comment.get("id_str") or comment.get("id") or "").strip()
    if not comment_id:
        return None
    user = comment.get("user") if isinstance(comment.get("user"), dict) else {}
    author = str(comment.get("user_name") or user.get("name") or user.get("screen_name") or "").strip()
    author_id = str(comment.get("user_id") or user.get("user_id") or "").strip()
    content = comment.get("text")
    if content is None:
        content = comment.get("content")
    replies = comment.get("reply_list") or []
    return {
        "id": comment_id,
        "parent_comment_id": parent_id,
        "content": clean_text(str(content or "")),
        "author": author,
        "author_id": author_id,
        "like_count": to_int(comment.get("digg_count")),
        "sub_comment_count": to_int(comment.get("reply_count")),
        "create_time": to_int(comment.get("create_time")),
        "reply_list": [reply for reply in (_parse_comment_node(item, comment_id) for item in replies) if reply],
    }


def parse_comment_page(body: Dict) -> Tuple[List[Dict], int, bool]:
    """解析一级评论页，返回 (评论列表, 下一页 offset, 是否还有)。"""
    comments: List[Dict] = []
    for cell in body.get("data") or []:
        node = cell.get("comment") if isinstance(cell, dict) else None
        parsed = _parse_comment_node(node or {})
        if parsed:
            comments.append(parsed)
    return comments, to_int(body.get("offset")), has_more(body)


def parse_reply_page(body: Dict, parent_comment_id: str) -> Tuple[List[Dict], int, bool]:
    """解析二级回复页，返回 (回复列表, 下一页 offset, 是否还有)。"""
    inner = body.get("data")
    if not isinstance(inner, dict):
        inner = {}
    replies: List[Dict] = []
    for item in inner.get("data") or []:
        node = item.get("comment") if isinstance(item, dict) and "comment" in item else item
        parsed = _parse_comment_node(node or {}, parent_comment_id)
        if parsed:
            parsed["reply_list"] = []
            replies.append(parsed)
    return replies, to_int(inner.get("offset")), bool(inner.get("has_more"))


def flatten_comments(comments: List[Dict]) -> List[Dict]:
    """把一级评论与其内嵌回复压平，父评论 ID 正确指向一级评论。"""
    flat: List[Dict] = []
    for comment in comments:
        replies = comment.pop("reply_list", []) or []
        flat.append(comment)
        flat.extend(replies)
    return flat
