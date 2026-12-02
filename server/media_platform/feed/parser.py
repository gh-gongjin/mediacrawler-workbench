# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""订阅源解析：只用标准库把 RSS 2.0 / RSS 1.0 / Atom 的 XML 拆成条目。

三种订阅格式的字段名不一样（``item``/``entry``、``pubDate``/``published``），
这里统一按"本地名"匹配，所以同一个解析器能吃下三种格式。
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree

from .helpers import clean_author, first_line, parse_datetime, strip_html

MEDIA_NS = "http://search.yahoo.com/mrss/"
DC_NS = "http://purl.org/dc/elements/1.1/"
CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"

IMAGE_SUFFIXES = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif"}
VIDEO_SUFFIXES = {"mp4", "webm", "mov", "m4v", "mkv"}
AUDIO_SUFFIXES = {"mp3", "m4a", "aac", "ogg", "opus", "wav", "flac"}


class FeedParseError(ValueError):
    """订阅源内容不是可识别的 XML"""


def _local(tag: str) -> str:
    """取标签的本地名（去掉命名空间），并统一成小写。"""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _children(node: Optional[ElementTree.Element], name: str):
    if node is None:
        return
    for child in list(node):
        if _local(child.tag) == name:
            yield child


def _first(node: Optional[ElementTree.Element], *names: str) -> Optional[ElementTree.Element]:
    if node is None:
        return None
    wanted = {name.lower() for name in names}
    for child in list(node):
        if _local(child.tag) in wanted:
            return child
    return None


def _first_ns(
    node: Optional[ElementTree.Element], namespace: str, name: str
) -> Optional[ElementTree.Element]:
    """按命名空间 + 本地名找子节点（content:encoded、dc:creator 这类）。"""
    if node is None:
        return None
    prefix = f"{{{namespace}}}"
    for child in list(node):
        if isinstance(child.tag, str) and child.tag.startswith(prefix) and _local(child.tag) == name.lower():
            return child
    return None


def _node_text(node: Optional[ElementTree.Element]) -> str:
    if node is None:
        return ""
    return "".join(node.itertext()).strip()


def _text(node: Optional[ElementTree.Element], *names: str) -> str:
    return _node_text(_first(node, *names))


def _entry_link(node: ElementTree.Element) -> str:
    """取条目地址：RSS 的 link 文本，Atom 的 link[rel=alternate] 的 href。"""
    alternate = ""
    fallback = ""
    for child in _children(node, "link"):
        href = (child.get("href") or "").strip()
        if not href:
            continue
        rel = (child.get("rel") or "alternate").strip().lower()
        if rel == "alternate" and not alternate:
            alternate = href
        elif not fallback:
            fallback = href
    if alternate:
        return alternate
    text = _text(node, "link")
    if text:
        return text
    return fallback


def _entry_author(node: ElementTree.Element) -> str:
    """取条目作者：Atom 的 author/name，RSS 的 dc:creator 或 author。"""
    author_node = _first(node, "author")
    if author_node is not None:
        name = _text(author_node, "name")
        if name:
            return name
        inline = _node_text(author_node)
        if inline:
            return clean_author(inline)
    creator = _first_ns(node, DC_NS, "creator")
    if creator is not None:
        text = _node_text(creator)
        if text:
            return text
    return clean_author(_text(node, "creator", "managingeditor"))


def _entry_categories(node: ElementTree.Element) -> List[str]:
    categories: List[str] = []
    for child in _children(node, "category"):
        term = (child.get("term") or child.get("label") or "").strip()
        if not term:
            term = _node_text(child)
        if term:
            categories.append(term)
    # RSS 1.0 用 dc:subject 表示分类
    for child in _children(node, "subject"):
        term = _node_text(child)
        if term:
            categories.append(term)
    return categories


def _media_kind(content_type: str, url: str) -> str:
    """按 Content-Type 与后缀判断媒体类型，认不出来就返回空。"""
    ctype = (content_type or "").strip().lower()
    if ctype.startswith("image/"):
        return "image"
    if ctype.startswith("video/"):
        return "video"
    if ctype.startswith("audio/"):
        return "audio"
    suffix = url.rsplit(".", 1)[-1].lower() if "." in url else ""
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    if suffix in AUDIO_SUFFIXES:
        return "audio"
    return ""


def _entry_media(node: ElementTree.Element) -> List[Tuple[str, str]]:
    """取条目里的媒体，返回 [(地址, 类型)]。"""
    medias: List[Tuple[str, str]] = []

    def add(url: str, content_type: str, forced: str = "") -> None:
        url = (url or "").strip()
        if not url:
            return
        kind = forced or _media_kind(content_type, url)
        if not kind:
            return
        for existing_url, _ in medias:
            if existing_url == url:
                return
        medias.append((url, kind))

    for child in _children(node, "enclosure"):
        add(child.get("url") or "", child.get("type") or "")
    for child in _children(node, "link"):
        if (child.get("rel") or "").strip().lower() != "enclosure":
            continue
        add(child.get("href") or "", child.get("type") or "")
    for child in _children(node, "content"):
        if not isinstance(child.tag, str) or not child.tag.startswith(f"{{{MEDIA_NS}}}"):
            continue
        add(child.get("url") or "", child.get("type") or "")
    for child in _children(node, "thumbnail"):
        if not isinstance(child.tag, str) or not child.tag.startswith(f"{{{MEDIA_NS}}}"):
            continue
        add(child.get("url") or "", child.get("type") or "", "image")
    return medias


def _entry_key(node: ElementTree.Element, link: str, title: str, published_at: int) -> str:
    """条目的稳定标识：优先用 guid/id，其次地址，最后退回标题与时间。"""
    guid = _text(node, "guid", "id")
    if guid:
        return guid
    if link:
        return link
    return f"{title}|{published_at}"


def _entry_id(key: str) -> str:
    """把条目标识压成 40 位十六进制，保证能当数据库主键用。"""
    return hashlib.sha1(key.encode("utf-8", errors="ignore")).hexdigest()


def _parse_entry(node: ElementTree.Element) -> Dict[str, Any]:
    title = _text(node, "title")
    link = _entry_link(node)
    summary_html = _text(node, "description", "summary")
    content_node = _first(node, "content")
    content_html = _node_text(content_node)
    encoded = _first_ns(node, CONTENT_NS, "encoded")
    if encoded is not None:
        content_html = _node_text(encoded) or content_html
    summary = strip_html(summary_html)
    content = strip_html(content_html) or summary
    published_at = parse_datetime(_text(node, "pubdate", "published", "date", "updated"))
    key = _entry_key(node, link, title, published_at)
    return {
        "id": _entry_id(key),
        "guid": key,
        "title": title,
        "link": link,
        "summary": summary,
        "content": content,
        "author": _entry_author(node),
        "published_at": published_at,
        "categories": _entry_categories(node),
        "media": _entry_media(node),
    }


def _channel_image(channel: Optional[ElementTree.Element]) -> str:
    """RSS 频道图标（channel/image/url）。"""
    image = _first(channel, "image")
    if image is None:
        return ""
    return _text(image, "url")


def parse_feed_document(xml_text, source_url: str = "") -> Dict[str, Any]:
    """把订阅源 XML 拆成 ``{title, link, description, cover_url, entries}``。

    支持 RSS 2.0（``<rss><channel><item>``）、RSS 1.0（``<rdf:RDF><item>``）
    与 Atom（``<feed><entry>``）。
    """
    if isinstance(xml_text, str):
        payload = xml_text.encode("utf-8")
    else:
        payload = bytes(xml_text or b"")
    if not payload.strip():
        raise FeedParseError("订阅源返回了空内容")
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError as exc:
        raise FeedParseError(f"订阅源返回的不是合法 XML: {exc}") from exc

    tag = _local(root.tag)
    if tag == "rss":
        channel = _first(root, "channel")
        item_nodes = list(_children(channel, "item"))
    elif tag == "feed":
        channel = root
        item_nodes = list(_children(root, "entry"))
    elif tag == "rdf":
        channel = _first(root, "channel")
        item_nodes = list(_children(root, "item"))
    else:
        raise FeedParseError(f"不是可识别的订阅源格式（根节点 {tag or '空'}）")

    entries = [_parse_entry(node) for node in item_nodes]
    title = _text(channel, "title")
    description = strip_html(_text(channel, "description", "subtitle"))
    return {
        "url": source_url,
        "title": title,
        "link": _entry_link(channel) if channel is not None else "",
        "description": description,
        "cover_url": _channel_image(channel),
        "entries": entries,
    }


def entry_display_title(entry: Dict[str, Any], feed_title: str = "") -> str:
    """条目没标题时，用正文首行或频道名兜底。"""
    title = str(entry.get("title") or "").strip()
    if title:
        return title
    body = first_line(str(entry.get("content") or entry.get("summary") or ""))
    return body or feed_title
