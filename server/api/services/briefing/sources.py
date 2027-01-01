# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""零新增依赖的多源采集适配器（国内社媒优先 + 海外源）。

支持：
- ``shiliu_hot``：复用 ``discover.hot.get_hot``（微博/抖音/知乎/B站/头条/贴吧/Reddit）
- ``shiliu_kb``：复用 ``knowledge_store`` 订阅博主最新作品
- ``rss``：标准库 ``xml.etree.ElementTree`` 解析 RSS 2.0 / Atom，含 OPML 导入
- ``hackernews``：HN Firebase Top Stories
- ``github``：GitHub Releases API
- ``enrich_article``：复用项目已有 ``trafilatura`` 抽取网页正文
"""

from __future__ import annotations

import asyncio
import html
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Tuple

from api.services.net_guard import validate_external_url
from tools.httpx_util import make_async_client

_ENRICH_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_ENRICH_CACHE_TTL = 6 * 3600
_ENRICH_CACHE_MAX = 256


def clear_enrich_cache() -> None:
    _ENRICH_CACHE.clear()

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}


def _strip_html(text: str, limit: int = 400) -> str:
    if not text:
        return ""
    cleaned = html.unescape(str(text))
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = _SPACE_RE.sub(" ", cleaned).strip()
    return cleaned[:limit]


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _child_text(elem: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _local_tag(child.tag) in wanted:
            if child.text and child.text.strip():
                return child.text.strip()
            # Atom <link href="..."/>
            href = child.attrib.get("href")
            if href:
                return href.strip()
    return ""


_ILLEGAL_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_UNESCAPED_AMP_RE = re.compile(r"&(?!#?\w+;)")
_RSS_BLOCK_RE = re.compile(r"<(?:item|entry)\b[^>]*>(.*?)</(?:item|entry)>", re.IGNORECASE | re.DOTALL)
_RSS_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)
_RSS_ATOM_LINK_RE = re.compile(r'<link[^>]+href=["\']([^"\']+)["\']', re.IGNORECASE)


def _sanitize_xml(xml_text: str) -> str:
    text = (xml_text or "").lstrip("\ufeff \t\r\n")
    idx = text.find("<")
    if idx > 0:
        text = text[idx:]
    text = _ILLEGAL_XML_CHARS_RE.sub("", text)
    # 保护 CDATA 段，只转义段外裸露的 &
    parts = re.split(r"(<!\[CDATA\[.*?\]\]>)", text, flags=re.DOTALL)
    for i in range(0, len(parts), 2):
        parts[i] = _UNESCAPED_AMP_RE.sub("&amp;", parts[i])
    return "".join(parts)


def _extract_tag_value(block: str, *tag_names: str) -> str:
    for tag in tag_names:
        m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", block, re.IGNORECASE | re.DOTALL)
        if m:
            raw = _RSS_CDATA_RE.sub(r"\1", m.group(1)).strip()
            if raw:
                return raw
    return ""


def _regex_fallback_rss(xml_text: str, source: Dict[str, Any], limit: int) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for block in _RSS_BLOCK_RE.findall(xml_text or "")[:limit]:
        title = _strip_html(_extract_tag_value(block, "title"), limit=200)
        if not title:
            continue
        link = _extract_tag_value(block, "link")
        if not link:
            lm = _RSS_ATOM_LINK_RE.search(block)
            if lm:
                link = lm.group(1).strip()
        if not link:
            guid = _extract_tag_value(block, "guid", "id")
            if guid.startswith(("http://", "https://")):
                link = guid
        summary_raw = _extract_tag_value(block, "description", "summary", "content:encoded", "content")
        author = _strip_html(_extract_tag_value(block, "dc:creator", "author", "name"), limit=60)
        published_at = _extract_tag_value(block, "pubDate", "published", "updated")
        items.append(
            {
                "source_id": source.get("id", ""),
                "source_name": source.get("name", ""),
                "source_type": "rss",
                "region": source.get("region", "domestic"),
                "title": title,
                "url": link,
                "summary": _strip_html(summary_raw, limit=400),
                "author": author,
                "published_at": published_at,
                "metrics": {},
            }
        )
    return items


def parse_rss_xml(xml_text: str, source: Dict[str, Any], limit: int = 20) -> List[Dict[str, Any]]:
    """解析 RSS 2.0 与 Atom XML 为统一条目列表（含 XML 容错清洗与正则兜底）。"""
    text = (xml_text or "").strip()
    if not text:
        return []
    root: Optional[ET.Element] = None
    first_exc: Optional[Exception] = None
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        first_exc = exc
        sanitized = _sanitize_xml(text)
        try:
            root = ET.fromstring(sanitized)
        except ET.ParseError:
            fallback_items = _regex_fallback_rss(sanitized, source, limit)
            if fallback_items:
                return fallback_items
            raise ValueError(f"RSS/Atom XML 解析失败：{first_exc}") from exc

    root_tag = _local_tag(root.tag)
    entries: List[ET.Element] = []
    if root_tag == "feed":
        entries = [el for el in root if _local_tag(el.tag) == "entry"]
    else:
        for child in root.iter():
            if _local_tag(child.tag) in ("item", "entry"):
                entries.append(child)

    items: List[Dict[str, Any]] = []
    for el in entries[:limit]:
        title = _strip_html(_child_text(el, "title"), limit=200)
        if not title:
            continue
        link = _child_text(el, "link")
        if not link:
            guid = _child_text(el, "guid", "id")
            if guid.startswith(("http://", "https://")):
                link = guid
        summary_raw = _child_text(el, "description", "summary", "content", "encoded")
        author = _strip_html(_child_text(el, "author", "creator", "name"), limit=60)
        published_at = _child_text(el, "pubDate", "published", "updated")
        items.append(
            {
                "source_id": source.get("id", ""),
                "source_name": source.get("name", ""),
                "source_type": "rss",
                "region": source.get("region", "domestic"),
                "title": title,
                "url": link,
                "summary": _strip_html(summary_raw, limit=400),
                "author": author,
                "published_at": published_at,
                "metrics": {},
            }
        )
    return items


def parse_opml(opml_text: str) -> List[Dict[str, Any]]:
    """解析 OPML 文本，提取全部 RSS/Atom 订阅源。"""
    text = (opml_text or "").strip()
    if not text:
        return []
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"OPML 解析失败：{exc}") from exc

    results: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()
    for el in root.iter():
        if _local_tag(el.tag) != "outline":
            continue
        xml_url = (el.attrib.get("xmlUrl") or el.attrib.get("xmlurl") or "").strip()
        if not xml_url or not xml_url.startswith(("http://", "https://")):
            continue
        if xml_url in seen_urls:
            continue
        seen_urls.add(xml_url)
        title = (
            el.attrib.get("title")
            or el.attrib.get("text")
            or xml_url.split("/")[2]
        ).strip()
        results.append(
            {
                "name": title[:80],
                "type": "rss",
                "region": "domestic" if any(k in xml_url for k in (".cn", "36kr", "sspai", "ifanr", "ithome", "huxiu", "zhihu", "weibo")) else "overseas",
                "enabled": True,
                "config": {"url": xml_url, "limit": 15},
            }
        )
    return results


async def fetch_shiliu_hot(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    from api.services.discover import hot as hot_service

    cfg = source.get("config") or {}
    platform = str(cfg.get("platform") or "").strip().lower()
    limit = max(1, min(50, int(cfg.get("limit") or 25)))
    if not platform:
        return [], "未配置热榜平台代码"

    resp = await hot_service.get_hot(platform, limit=limit)
    err = ""
    if resp.sources:
        first_src = resp.sources[0]
        if str(first_src.status.value if hasattr(first_src.status, "value") else first_src.status) != "ok":
            err = str(first_src.error or f"平台 {platform} 热榜获取失败")

    items: List[Dict[str, Any]] = []
    for it in resp.items[:limit]:
        title = str(getattr(it, "title", "") or "").strip()
        if not title:
            continue
        hot_value = getattr(it, "heat_label", "") or getattr(it, "heat", None) or getattr(it, "hot_value", None)
        rank = getattr(it, "rank", None)
        trend = getattr(it, "trend", "") or ""
        parts = []
        if rank:
            parts.append(f"榜单第 {rank} 位")
        if hot_value:
            parts.append(f"热度 {hot_value}")
        if trend == "new":
            parts.append("新上榜")
        elif trend == "up":
            parts.append("上升")
        items.append(
            {
                "source_id": source.get("id", ""),
                "source_name": source.get("name", ""),
                "source_type": "shiliu_hot",
                "region": source.get("region", "domestic"),
                "title": title,
                "url": str(getattr(it, "url", "") or ""),
                "summary": " · ".join(parts),
                "author": str(getattr(it, "author", "") or ""),
                "published_at": "",
                "metrics": {
                    "rank": rank,
                    "hot_value": hot_value,
                    "trend": trend,
                    "platform": platform,
                },
            }
        )
    return items, err if not items else ""


async def fetch_shiliu_kb(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    from api.services import knowledge_store

    cfg = source.get("config") or {}
    limit = max(1, min(60, int(cfg.get("limit") or 30)))
    creators = knowledge_store.list_creators()
    collected: List[Dict[str, Any]] = []

    for creator in creators:
        platform = str(creator.get("platform") or "")
        creator_id = str(creator.get("creator_id") or "")
        nickname = str(creator.get("nickname") or creator_id)
        if not platform or not creator_id:
            continue
        works_map = knowledge_store.load_works(platform, creator_id)
        if not isinstance(works_map, dict):
            continue
        for work in works_map.values():
            if not isinstance(work, dict):
                continue
            title = str(work.get("title") or work.get("desc") or "").strip()
            if not title:
                continue
            pub_time = str(work.get("publish_time") or work.get("created_at") or "")
            collected.append(
                {
                    "source_id": source.get("id", ""),
                    "source_name": source.get("name", ""),
                    "source_type": "shiliu_kb",
                    "region": source.get("region", "domestic"),
                    "title": title[:160],
                    "url": str(work.get("url") or ""),
                    "summary": _strip_html(str(work.get("desc") or ""), limit=260),
                    "author": nickname,
                    "published_at": pub_time,
                    "metrics": {
                        "likes": work.get("liked_count") or work.get("likes") or 0,
                        "comments": work.get("comment_count") or work.get("comments") or 0,
                        "platform": platform,
                    },
                }
            )

    collected.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)
    return collected[:limit], ""


async def fetch_rss(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    cfg = source.get("config") or {}
    url = str(cfg.get("url") or "").strip()
    limit = max(1, min(50, int(cfg.get("limit") or 20)))
    if not url:
        return [], "RSS 地址为空"
    try:
        validate_external_url(url)
    except ValueError as exc:
        return [], f"URL 安全校验失败：{exc}"

    async with make_async_client(timeout=20) as client:
        resp = await client.get(url, headers=_HEADERS, follow_redirects=True)
        resp.raise_for_status()
        items = parse_rss_xml(resp.text, source, limit=limit)
    return items, ""


async def fetch_hackernews(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    cfg = source.get("config") or {}
    limit = max(1, min(40, int(cfg.get("limit") or 20)))
    sem = asyncio.Semaphore(8)

    async with make_async_client(timeout=15) as client:
        top_resp = await client.get("https://hacker-news.firebaseio.com/v0/topstories.json")
        top_resp.raise_for_status()
        story_ids = (top_resp.json() or [])[:limit]

        async def _load_one(sid: int) -> Dict[str, Any] | None:
            async with sem:
                try:
                    r = await client.get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json")
                    if r.status_code != 200:
                        return None
                    data = r.json()
                    if not isinstance(data, dict) or not data.get("title"):
                        return None
                    hn_url = data.get("url") or f"https://news.ycombinator.com/item?id={sid}"
                    score = int(data.get("score") or 0)
                    comments = int(data.get("descendants") or 0)
                    return {
                        "source_id": source.get("id", ""),
                        "source_name": source.get("name", ""),
                        "source_type": "hackernews",
                        "region": "overseas",
                        "title": str(data.get("title") or "").strip(),
                        "url": str(hn_url),
                        "summary": f"HN 热度 {score} 赞 · {comments} 评论",
                        "author": str(data.get("by") or ""),
                        "published_at": str(data.get("time") or ""),
                        "metrics": {"score": score, "comments": comments, "hn_id": sid},
                    }
                except Exception:  # noqa: BLE001
                    return None

        results = await asyncio.gather(*[_load_one(sid) for sid in story_ids])
    items = [r for r in results if r is not None]
    return items, ""


async def fetch_github(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    cfg = source.get("config") or {}
    repo = str(cfg.get("repo") or "").strip().strip("/")
    limit = max(1, min(20, int(cfg.get("limit") or 5)))
    if not repo or "/" not in repo:
        return [], "GitHub 仓库格式应为 owner/repo"

    headers = {
        **_HEADERS,
        "Accept": "application/vnd.github+json",
    }
    token = str(cfg.get("token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    async with make_async_client(timeout=15) as client:
        resp = await client.get(
            f"https://api.github.com/repos/{repo}/releases?per_page={limit}",
            headers=headers,
        )
        resp.raise_for_status()
        releases = resp.json() or []

    items: List[Dict[str, Any]] = []
    for rel in releases[:limit]:
        if not isinstance(rel, dict):
            continue
        tag = str(rel.get("tag_name") or "").strip()
        name = str(rel.get("name") or tag).strip()
        title = f"{repo} {name}" if name and name not in repo else f"{repo} Release {tag}"
        items.append(
            {
                "source_id": source.get("id", ""),
                "source_name": source.get("name", ""),
                "source_type": "github",
                "region": "overseas",
                "title": title,
                "url": str(rel.get("html_url") or ""),
                "summary": _strip_html(str(rel.get("body") or ""), limit=400),
                "author": str((rel.get("author") or {}).get("login") or ""),
                "published_at": str(rel.get("published_at") or ""),
                "metrics": {"tag": tag, "repo": repo},
            }
        )
    return items, ""


async def fetch_shiliu_radar(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    """桥接拾流关键词雷达规则与 content_index.sqlite3 中的已采集命中记录。"""
    import sqlite3
    import paths
    from api.services import keyword_radar

    cfg = source.get("config") or {}
    limit = max(1, min(60, int(cfg.get("limit") or 30)))
    rules = [r for r in keyword_radar.list_rules() if r.get("enabled", True)]
    if not rules:
        return [], ""

    db_file = paths.RUNTIME_DIR / "content_index.sqlite3"
    if not db_file.is_file():
        return [], ""

    collected: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    conn = sqlite3.connect(str(db_file), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        for rule in rules:
            kw = str(rule.get("keyword") or "").strip()
            if not kw:
                continue
            plats = [str(p).strip().lower() for p in (rule.get("platforms") or []) if str(p).strip()]
            if plats:
                placeholders = ",".join("?" for _ in plats)
                rows = conn.execute(
                    f"SELECT platform, note_id, author_lc, title, url, likes, comments, published_at, sort_ts "
                    f"FROM notes WHERE title LIKE ? AND lower(platform) IN ({placeholders}) "
                    f"ORDER BY sort_ts DESC LIMIT ?",
                    (f"%{kw}%", *plats, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT platform, note_id, author_lc, title, url, likes, comments, published_at, sort_ts "
                    "FROM notes WHERE title LIKE ? ORDER BY sort_ts DESC LIMIT ?",
                    (f"%{kw}%", limit),
                ).fetchall()
            for r in rows:
                uniq = f"{r['platform']}:{r['note_id']}"
                if uniq in seen_keys:
                    continue
                seen_keys.add(uniq)
                title = str(r["title"] or "").strip()
                if not title:
                    continue
                collected.append(
                    {
                        "source_id": source.get("id", ""),
                        "source_name": source.get("name", ""),
                        "source_type": "shiliu_radar",
                        "region": source.get("region", "domestic"),
                        "title": title[:160],
                        "url": str(r["url"] or ""),
                        "summary": f"命中雷达关键词「{kw}」 · 平台 {r['platform']} · {int(r['likes'] or 0)} 赞 / {int(r['comments'] or 0)} 评",
                        "author": str(r["author_lc"] or ""),
                        "published_at": str(r["published_at"] or ""),
                        "metrics": {
                            "keyword": kw,
                            "platform": r["platform"],
                            "likes": int(r["likes"] or 0),
                            "comments": int(r["comments"] or 0),
                            "sort_ts": int(r["sort_ts"] or 0),
                        },
                    }
                )
    finally:
        conn.close()

    collected.sort(key=lambda x: int((x.get("metrics") or {}).get("sort_ts") or 0), reverse=True)
    return collected[:limit], ""


def parse_telegram_html(html_text: str, source: Dict[str, Any], limit: int = 15) -> List[Dict[str, Any]]:
    from parsel import Selector

    sel = Selector(text=html_text or "")
    items: List[Dict[str, Any]] = []
    nodes = sel.css(".tgme_widget_message_wrap")
    for node in reversed(nodes):
        text_parts = node.css(".tgme_widget_message_text ::text").getall()
        full_text = _SPACE_RE.sub(" ", " ".join(p.strip() for p in text_parts if p.strip())).strip()
        if not full_text:
            continue
        link = str(node.css("a.tgme_widget_message_date::attr(href)").get() or "").strip()
        pub_time = str(node.css("time::attr(datetime)").get() or "").strip()
        views = str(node.css(".tgme_widget_message_views::text").get() or "").strip()
        title = full_text[:90] + ("…" if len(full_text) > 90 else "")
        items.append(
            {
                "source_id": source.get("id", ""),
                "source_name": source.get("name", ""),
                "source_type": "telegram",
                "region": source.get("region", "overseas"),
                "title": title,
                "url": link,
                "summary": full_text[:360],
                "author": str((source.get("config") or {}).get("channel") or ""),
                "published_at": pub_time,
                "metrics": {"views": views},
            }
        )
        if len(items) >= limit:
            break
    return items


async def fetch_telegram(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    cfg = source.get("config") or {}
    channel = str(cfg.get("channel") or "").strip().lstrip("@").strip("/")
    limit = max(1, min(30, int(cfg.get("limit") or 15)))
    if not channel:
        return [], "Telegram 频道名为空"

    async with make_async_client(timeout=15) as client:
        resp = await client.get(f"https://t.me/s/{channel}", headers=_HEADERS, follow_redirects=True)
        resp.raise_for_status()
        items = parse_telegram_html(resp.text, source, limit=limit)
    return items, ""


def parse_reddit_json(payload: Dict[str, Any], source: Dict[str, Any], limit: int = 15) -> List[Dict[str, Any]]:
    children = ((payload or {}).get("data") or {}).get("children") or []
    items: List[Dict[str, Any]] = []
    for child in children:
        data = child.get("data") if isinstance(child, dict) else None
        if not isinstance(data, dict):
            continue
        title = str(data.get("title") or "").strip()
        if not title:
            continue
        permalink = str(data.get("permalink") or "").strip()
        post_url = str(data.get("url") or "").strip()
        if permalink and (not post_url or post_url.startswith("/r/")):
            post_url = f"https://www.reddit.com{permalink}"
        score = int(data.get("score") or 0)
        comments = int(data.get("num_comments") or 0)
        selftext = _strip_html(str(data.get("selftext") or ""), limit=320)
        meta = f"Reddit {score} 赞 · {comments} 评论"
        summary = f"{meta}。{selftext}" if selftext else meta
        items.append(
            {
                "source_id": source.get("id", ""),
                "source_name": source.get("name", ""),
                "source_type": "reddit",
                "region": source.get("region", "overseas"),
                "title": title[:180],
                "url": post_url,
                "summary": summary[:400],
                "author": str(data.get("author") or ""),
                "published_at": str(data.get("created_utc") or ""),
                "metrics": {"score": score, "comments": comments, "subreddit": data.get("subreddit", "")},
            }
        )
        if len(items) >= limit:
            break
    return items


async def fetch_reddit(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    cfg = source.get("config") or {}
    sub = str(cfg.get("subreddit") or "").strip().removeprefix("r/").strip("/")
    limit = max(1, min(30, int(cfg.get("limit") or 15)))
    if not sub:
        return [], "Reddit subreddit 名称为空"

    headers = {"User-Agent": "MediaWorkbenchBriefing/2.0 (self-hosted radar)"}
    async with make_async_client(timeout=15) as client:
        resp = await client.get(
            f"https://www.reddit.com/r/{sub}/hot.json?limit={limit}",
            headers=headers,
            follow_redirects=True,
        )
        resp.raise_for_status()
        items = parse_reddit_json(resp.json(), source, limit=limit)
    return items, ""


async def fetch_source(source: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    stype = str(source.get("type") or "").strip().lower()
    try:
        if stype == "shiliu_hot":
            return await fetch_shiliu_hot(source)
        if stype == "shiliu_kb":
            return await fetch_shiliu_kb(source)
        if stype == "shiliu_radar":
            return await fetch_shiliu_radar(source)
        if stype == "rss":
            return await fetch_rss(source)
        if stype == "hackernews":
            return await fetch_hackernews(source)
        if stype == "github":
            return await fetch_github(source)
        if stype == "telegram":
            return await fetch_telegram(source)
        if stype == "reddit":
            return await fetch_reddit(source)
        return [], f"未知信源类型：{stype}"
    except Exception as exc:  # noqa: BLE001 - 单源失败不能拖垮整条流水线
        return [], f"{type(exc).__name__}: {str(exc)[:200]}"


_SEARCH_SKIP_HOSTS = (
    "s.weibo.com",
    "weibo.com/search",
    "douyin.com/hot",
    "douyin.com/search",
    "toutiao.com/search",
    "tieba.baidu.com/hottopic",
)


def _is_direct_article_url(url: str) -> bool:
    target = str(url or "").strip().lower()
    if not target.startswith(("http://", "https://")):
        return False
    return not any(host in target for host in _SEARCH_SKIP_HOSTS)


async def search_web_context(query: str, max_results: int = 3) -> List[Dict[str, str]]:
    """零新增依赖联网搜索事件背景（Bing CN 优先，DuckDuckGo HTML 回退）。"""
    q = str(query or "").strip()
    if not q:
        return []
    encoded = urllib.parse.quote_plus(q)
    try:
        from parsel import Selector
    except Exception:  # noqa: BLE001
        return []

    results: List[Dict[str, str]] = []
    # 1. Bing CN
    try:
        async with make_async_client(timeout=8) as client:
            resp = await client.get(
                f"https://cn.bing.com/search?q={encoded}&mkt=zh-CN",
                headers={**_HEADERS, "Accept-Language": "zh-CN,zh;q=0.9"},
                follow_redirects=True,
            )
            if resp.status_code == 200:
                sel = Selector(text=resp.text)
                for node in sel.css("li.b_algo"):
                    title = " ".join(t.strip() for t in node.css("h2 a ::text").getall() if t.strip())
                    href = str(node.css("h2 a::attr(href)").get() or "").strip()
                    snippet = " ".join(
                        t.strip()
                        for t in node.css(".b_caption p ::text, .b_algoSlug ::text").getall()
                        if t.strip()
                    )
                    if not title or not href.startswith(("http://", "https://")):
                        continue
                    results.append(
                        {
                            "title": _strip_html(title, limit=120),
                            "url": href,
                            "snippet": _strip_html(snippet, limit=260),
                        }
                    )
                    if len(results) >= max_results:
                        return results
    except Exception:  # noqa: BLE001
        pass

    # 2. DuckDuckGo HTML fallback
    try:
        async with make_async_client(timeout=8) as client:
            resp = await client.get(
                f"https://html.duckduckgo.com/html/?q={encoded}",
                headers=_HEADERS,
                follow_redirects=True,
            )
            if resp.status_code == 200:
                sel = Selector(text=resp.text)
                for node in sel.css(".result"):
                    title = " ".join(t.strip() for t in node.css(".result__a ::text").getall() if t.strip())
                    href = str(node.css(".result__a::attr(href)").get() or "").strip()
                    snippet = " ".join(t.strip() for t in node.css(".result__snippet ::text").getall() if t.strip())
                    if href.startswith("//"):
                        href = "https:" + href
                    if not title or not href.startswith(("http://", "https://")):
                        continue
                    results.append(
                        {
                            "title": _strip_html(title, limit=120),
                            "url": href,
                            "snippet": _strip_html(snippet, limit=260),
                        }
                    )
                    if len(results) >= max_results:
                        break
    except Exception:  # noqa: BLE001
        pass
    return results


_BV_RE = re.compile(r"(BV[0-9A-Za-z]{8,14})")


def _is_video_url(url: str) -> bool:
    target = str(url or "").strip().lower()
    return any(h in target for h in ("bilibili.com/video/", "b23.tv/", "youtube.com/watch", "youtu.be/"))


async def enrich_video_url(url: str) -> str:
    """抽取 B站 / YouTube 视频简介与互动数据，无需额外依赖。"""
    target = str(url or "").strip()
    if not target:
        return ""
    lower = target.lower()

    # 1. B站公开 View API
    if "bilibili.com/video/" in lower:
        m = _BV_RE.search(target)
        if m:
            bvid = m.group(1)
            try:
                async with make_async_client(timeout=8) as client:
                    resp = await client.get(
                        f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}",
                        headers={**_HEADERS, "Referer": "https://www.bilibili.com/"},
                    )
                    if resp.status_code == 200:
                        data = (resp.json() or {}).get("data") or {}
                        if data:
                            stat = data.get("stat") or {}
                            owner = (data.get("owner") or {}).get("name") or ""
                            desc = _strip_html(str(data.get("desc") or ""), limit=600)
                            tname = str(data.get("tname") or "")
                            return (
                                f"【B站视频详情】\n"
                                f"UP主：{owner} · 分区：{tname} · 播放 {stat.get('view', 0)} · 点赞 {stat.get('like', 0)} · 评论 {stat.get('reply', 0)}\n"
                                f"简介：{desc}"
                            ).strip()
            except Exception:  # noqa: BLE001
                return ""

    # 2. YouTube meta / og:description
    if "youtube.com/watch" in lower or "youtu.be/" in lower:
        try:
            from parsel import Selector

            async with make_async_client(timeout=8) as client:
                resp = await client.get(target, headers=_HEADERS, follow_redirects=True)
                if resp.status_code == 200:
                    sel = Selector(text=resp.text)
                    desc = (
                        sel.css('meta[property="og:description"]::attr(content)').get()
                        or sel.css('meta[name="description"]::attr(content)').get()
                        or ""
                    ).strip()
                    author = (sel.css('link[itemprop="name"]::attr(content)').get() or "").strip()
                    if desc:
                        prefix = f"频道：{author}\n" if author else ""
                        return f"【YouTube视频简介】\n{prefix}{_strip_html(desc, limit=700)}".strip()
        except Exception:  # noqa: BLE001
            return ""
    return ""


async def enrich_item(item: Dict[str, Any], max_chars: int = 2200) -> Dict[str, Any]:
    """为入选条目补全事件背景正文与参考来源（含 6 小时本地内存缓存）。

    1. 若原链接为 B站/YouTube 视频页，先抽取视频简介与互动数据；
    2. 若原链接为真实文章页，直接用 ``trafilatura`` 抽取正文；
    3. 若正文仍过短（热搜/热点榜单通常只有标题），自动联网搜索前 3 条摘要，
       并顺带抓取第 1 篇可读新闻正文。
    """
    raw_url = str(item.get("url") or "").strip()
    title_key = _SPACE_RE.sub(" ", str(item.get("title") or "").strip().lower())
    norm_url = raw_url.split("#", 1)[0].rstrip("/").lower()
    cache_key = (
        f"url:{norm_url}"
        if (_is_video_url(raw_url) or _is_direct_article_url(raw_url))
        else f"title:{title_key}"
    )
    now_ts = time.monotonic()
    cached_entry = _ENRICH_CACHE.get(cache_key)
    if cached_entry and (now_ts - cached_entry[0]) < _ENRICH_CACHE_TTL:
        payload = cached_entry[1]
        return {
            "enriched_text": str(payload.get("enriched_text") or "")[:max_chars],
            "references": list(payload.get("references") or []),
            "cached": True,
        }

    parts: List[str] = []
    references: List[Dict[str, str]] = []
    existing_summary = str(item.get("summary") or "").strip()

    if _is_video_url(raw_url):
        video_ctx = await enrich_video_url(raw_url)
        if video_ctx:
            parts.append(video_ctx)
    elif _is_direct_article_url(raw_url):
        body = await enrich_article(raw_url, max_chars=1800)
        if body:
            parts.append(f"【原文摘要】\n{body}")

    if len("".join(parts)) + len(existing_summary) < 200:
        title = str(item.get("title") or "").strip()
        refs = await search_web_context(title, max_results=3)
        if refs:
            snippet_lines = []
            for idx, ref in enumerate(refs, start=1):
                references.append({"title": ref["title"], "url": ref["url"]})
                if ref.get("snippet"):
                    snippet_lines.append(f"{idx}. {ref['title']}：{ref['snippet']}")
            if snippet_lines:
                parts.append("【联网搜索背景】\n" + "\n".join(snippet_lines))
            top_url = refs[0].get("url", "")
            if _is_direct_article_url(top_url) and top_url != raw_url:
                ext_body = await enrich_article(top_url, max_chars=1200)
                if ext_body:
                    parts.append(f"【相关报道正文】\n{ext_body}")

    enriched_text = "\n\n".join(parts).strip()[:max_chars]
    result = {"enriched_text": enriched_text, "references": references[:3]}
    if enriched_text:
        if len(_ENRICH_CACHE) >= _ENRICH_CACHE_MAX:
            oldest_key = next(iter(_ENRICH_CACHE))
            _ENRICH_CACHE.pop(oldest_key, None)
        _ENRICH_CACHE[cache_key] = (now_ts, result)
    return {**result, "cached": False}


async def enrich_article(url: str, max_chars: int = 1200) -> str:
    """使用项目已有 trafilatura 抽取网页正文作为补充上下文，失败静默返回空串。"""
    target = str(url or "").strip()
    if not target.startswith(("http://", "https://")):
        return ""
    try:
        validate_external_url(target)
        import trafilatura

        async with make_async_client(timeout=8) as client:
            resp = await client.get(target, headers=_HEADERS, follow_redirects=True)
            if resp.status_code >= 400:
                return ""
            raw_html = resp.text
        text = trafilatura.extract(raw_html, include_comments=False, include_tables=False) or ""
        cleaned = _SPACE_RE.sub(" ", text).strip()
        return cleaned[:max_chars]
    except Exception:  # noqa: BLE001
        return ""
