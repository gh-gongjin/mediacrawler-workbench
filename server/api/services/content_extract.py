# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网页内容提取：Scrapling 拉页面、trafilatura 抽正文，正文里的图片视频一并本地化。

与媒体下载（link_download）互不干涉：这里只处理"文字内容 + 正文媒体"，
产物写进 data/web/，走通用记录扫描链进素材库。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import ipaddress
import json
import re
import shutil
import socket
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urljoin, urlsplit

import lxml.html
import trafilatura
from curl_cffi import requests as curl_requests
from parsel import Selector
from scrapling.fetchers import Fetcher

from paths import DATA_DIR

FETCH_TIMEOUT = 30
BROWSER_FETCH_TIMEOUT = 30
IMAGE_TIMEOUT = 60
VIDEO_TIMEOUT = 600
MAX_IMAGE_BYTES = 30 * 1024 * 1024
MAX_VIDEO_BYTES = 800 * 1024 * 1024
MAX_IMAGES = 30
MAX_VIDEOS = 10
EXTRACT_CACHE_TTL = 600  # 预览后保存复用同一次抓取，过期重新抓

_STATIC_ASSET_EXT = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".svg", ".ico",
    ".css", ".js", ".mjs", ".woff", ".woff2", ".ttf", ".eot",
    ".pdf", ".zip", ".rar", ".7z", ".mp3", ".mp4", ".webm", ".mov",
}

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif", ".svg"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v", ".mkv"}

_CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-m4v": ".m4v",
    "video/x-matroska": ".mkv",
}

_MD_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)")
# 站点常用懒加载属性，src 之外一并兜住
_LAZY_ATTRS = ("data-src", "data-original", "data-video", "data-mp4", "data-url")

# trafilatura 只认带图片扩展名的地址，腾讯等站点的 CDN 用 /641 这类无后缀地址，
# 正文图会被整批丢掉。抽取前先挂一个可还原的标记骗过扩展名校验，输出后再摘掉，
# 这样图片能留在 trafilatura 排好的原始位置。
_EXTENSIONLESS_IMAGE_MARK = "__imgext=.jpg"
_IMAGE_MARK_CLEANUP = re.compile(r"[?&](?:amp;)?__imgext=\.jpg")
_IMAGE_URL_EXT = re.compile(r"\.(?:avif|bmp|gif|heic|heif|jpe?g|png|webp)(?:\b|$)", re.I)

# 正文页常见的尾部噪声容器（评论、推荐位、侧栏、广告、版权声明），
# 抽取前整块摘掉，避免 trafilatura 把它们并进正文
_NOISE_TOKENS = {
    "ad", "ads", "adv", "advert", "advertisement", "advertising",
    "comment", "comments", "pinglun", "reply", "replies", "discuss",
    "related", "relate", "recommend", "recommendation", "tuijian",
    "xiangguan", "guess", "aside", "sidebar", "side", "nav", "menu",
    "footer", "copyright", "copy-right", "share", "social", "promo",
    "promotion", "sponsor", "sponsored", "jubao", "qrcode", "erweima",
    "hotlist", "hot-list", "hotnews", "guanggao", "tuiguang",
}
_NOISE_PREFIXES = (
    "comment-", "comment_", "comments-", "comments_", "pinglun",
    "reply-", "reply_", "related", "relate-", "recommend",
    "tuijian", "xiangguan", "sidebar", "side-bar", "right-side",
    "ad-", "ad_", "ads-", "adv-", "advert", "promo", "sponsor",
    "share-", "bdshare", "footer", "copyright", "copy-right",
    "report-infor", "report-info", "jubao", "qrcode", "erweima",
    "hotlist", "hot-list", "hotnews", "hot-news", "fengniao",
    "new-media-lab", "nav-link", "article-editer", "article-editor",
    "article-actions", "article-copyright", "read-comment",
    "guanggao", "tuiguang", "app-download", "download-app",
)
_NOISE_SUFFIXES = ("-footer", "-comment", "-comments", "-related", "-recommend", "-ad", "-ads")

# 正文识别门槛：单个文本块至少这么多字才算内容；整页至少这么多字才认为找到了正文根。
# 有些站点（百家号等）正文是一段没有 <p> 的 div/span，所以文本块也按独立文本节点算。
_CONTENT_BLOCK_CHARS = 20
_CONTENT_MIN_CHARS = 100
# 兄弟区块保留门槛比内容块略高：备案号、版权行常恰好 20 字，那不算正文
_CONTENT_KEEP_CHARS = 21
# 链接文本属于导航/推荐卡片，脚本样式等不可见文本更不能算正文；
# 正文是段落或独立文本块（有些站点用 span/div 排正文，没有 <p>）
_TEXT_NODES_XPATH = (
    ".//text()[not(ancestor::p) and not(ancestor::a)"
    " and not(ancestor::script) and not(ancestor::style) and not(ancestor::noscript)"
    " and not(ancestor::template) and not(ancestor::svg) and not(ancestor::textarea)"
    " and not(ancestor::select) and not(ancestor::button)]"
)

# 正文末尾的版尾字样，DOM 结构没标出噪声时兜底截断
_TRAILING_NOISE = re.compile(
    r"^(?:"
    r"责任编辑|责编|编辑\s*[:：]|本期编辑|校对\s*[:：]|"
    r"举报(?:邮箱|电话)?\s*[:：]|版权(?:声明|所有)|Copyright|©|"
    r"未经授权|转载请注明|转载请联系|免责声明|侵权|"
    r"扫码|扫描二维码|关注(?:公众号|我们|微信)|下载[^\n]{0,10}客户端|更多精彩|"
    r"相关阅读|相关推荐|相关链接|推荐阅读|热门推荐|热门文章|猜你喜欢|"
    r"你可能(?:还)?(?:会)?喜欢|网友评论|全部评论|最新评论|热门评论|发表评论|"
    r"分享到|阅读原文"
    r")",
    re.I,
)
_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?\s*([a-zA-Z0-9_-]+)""", re.I)
# 视频新闻的播放器时长（01:27）会单独成行混进正文，它不是内容
_DURATION_LINE = re.compile(r"^[ \t]*\d{1,2}:\d{2}(?::\d{2})?[ \t]*$", re.M)
# 正文里的视频用占位文本过一遍抽取，事后再还原成链接，保证播放器留在原位
_VIDEO_SLOT_TOKEN = re.compile(r"MWVIDEOSLOT\d+")
_MEDIA_LINK = re.compile(r"\[(?:视频|嵌入视频)(?:\s*\d+)?\]\([^)]*\)")


class ContentExtractError(Exception):
    """给前端看的中文错误，路由层直接转 detail。"""


@dataclass
class ExtractResult:
    url: str
    title: str
    author: str
    published_at: int
    markdown: str
    excerpt: str
    images: list[str] = field(default_factory=list)
    videos: list[str] = field(default_factory=list)
    embeds: list[str] = field(default_factory=list)
    word_count: int = 0
    elapsed: float = 0.0
    notice: str = ""
    images_saved: int = 0
    videos_saved: int = 0
    media_failed: int = 0
    rendered_by: str = "static"


def assert_public_url(url: str) -> str:
    """只放行公网 http(s) 地址，拦内网/回环目标。"""
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ContentExtractError("请输入有效的 http(s) 网页链接")
    host = parts.hostname
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise ContentExtractError(f"无法解析域名：{host}")
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
            raise ContentExtractError("不支持整理内网或本机地址")
    return url


def _fetch_html_static(url: str) -> str:
    try:
        resp = Fetcher.get(url, timeout=FETCH_TIMEOUT)
    except Exception as exc:  # curl_cffi 网络层异常种类多，统一翻成中文
        raise ContentExtractError(f"页面抓取失败：{_short_error(exc)}") from exc
    if resp.status >= 400:
        raise ContentExtractError(f"页面返回 HTTP {resp.status}，站点可能限制整理")
    html = _decode_html(resp)
    if not html.strip():
        raise ContentExtractError("页面内容为空")
    return html


def _fetch_html_browser(url: str) -> str:
    """用有头离屏浏览器渲染动态网页（遵守 AGENTS.md 第 4 条：禁止 headless=True）。"""
    from playwright.async_api import async_playwright
    from media_platform.douyin.human_verify import HEADFUL_OFFSCREEN_ARGS

    async def _run() -> str:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=False,
                args=list(HEADFUL_OFFSCREEN_ARGS),
            )
            try:
                context = await browser.new_context(no_viewport=True)
                page = await context.new_page()
                await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=BROWSER_FETCH_TIMEOUT * 1000,
                )
                with contextlib.suppress(Exception):
                    await page.wait_for_load_state("networkidle", timeout=5000)
                return await page.content()
            finally:
                await browser.close()

    try:
        asyncio.get_running_loop()
        in_loop = True
    except RuntimeError:
        in_loop = False

    try:
        if not in_loop:
            html = asyncio.run(_run())
        else:
            box: dict[str, object] = {}

            def _worker() -> None:
                try:
                    box["html"] = asyncio.run(_run())
                except Exception as exc:  # noqa: BLE001
                    box["exc"] = exc

            t = threading.Thread(target=_worker, daemon=True)
            t.start()
            t.join(timeout=BROWSER_FETCH_TIMEOUT + 15)
            if "exc" in box:
                raise box["exc"]  # type: ignore[misc]
            html = str(box.get("html") or "")
    except ContentExtractError:
        raise
    except Exception as exc:
        raise ContentExtractError(f"浏览器渲染失败：{_short_error(exc)}") from exc

    if not html or not html.strip():
        raise ContentExtractError("浏览器渲染后页面内容为空")
    return html


def _extract_from_html(url: str, html: str, *, rendered_by: str = "static") -> ExtractResult:
    article_html = _strip_page_noise(html)
    article_html = _open_extensionless_images(article_html, url)
    article_html, video_slots = _mark_video_slots(article_html, url)

    markdown = trafilatura.extract(
        article_html,
        output_format="markdown",
        include_images=True,
        include_tables=True,
        include_formatting=True,
        favor_recall=True,
        url=url,
        with_metadata=False,
    )
    if not markdown or not markdown.strip():
        raise ContentExtractError("未能识别出正文：页面可能是列表页或需要浏览器渲染")
    markdown = _IMAGE_MARK_CLEANUP.sub("", markdown)
    markdown = _strip_duration_lines(markdown)
    markdown = _trim_trailing_noise(markdown)
    markdown = _restore_video_slots(markdown, video_slots)
    visible_markdown = _strip_media_markup(markdown)

    meta = trafilatura.extract_metadata(html, default_url=url)
    title = ((meta.title if meta else "") or _meta_content(html, "og:title") or "").strip()
    if not title:
        match = re.search(r"<title[^>]*>([^<]{1,200})", html, re.I)
        title = match.group(1).strip() if match else urlsplit(url).netloc
    # metadata 字段可能整段缺失（网易等站点 author/date 返回 None），先兜成空串
    author = ((meta.author if meta else "") or "").strip()
    # 很多站点的 byline 自带前缀，进素材库作者栏前清掉
    author = re.sub(r"^(作者|文|撰文)[:：\s]+", "", author).strip()
    published_at = _parse_date((meta.date if meta else "") or "")

    images: list[str] = []
    for match in _MD_IMAGE.finditer(markdown):
        _push_unique(images, _absolutize(match.group(1), url))
    if not images:
        og_image = _meta_content(html, "og:image")
        if og_image:
            _push_unique(images, _absolutize(og_image, url))

    # 原位视频已在 _mark_video_slots 时收齐，抽不出任何视频的站点再走新浪兜底
    videos = [video_url for _, video_url in video_slots]
    if not videos:
        videos = _extract_sina_videos(html, url)
    embeds = _collect_embeds(article_html, url)

    images = images[:MAX_IMAGES]
    videos = videos[:MAX_VIDEOS]
    notice = ""
    if len(images) >= MAX_IMAGES:
        notice = f"图片较多，仅保留前 {MAX_IMAGES} 张"
    if len(videos) >= MAX_VIDEOS:
        notice = (notice + "；" if notice else "") + f"视频较多，仅保留前 {MAX_VIDEOS} 个"

    return ExtractResult(
        url=url,
        title=title[:200],
        author=author[:100],
        published_at=published_at,
        markdown=markdown,
        excerpt=_plain_excerpt(visible_markdown, 300),
        images=images,
        videos=videos,
        embeds=embeds,
        word_count=len(re.sub(r"\s", "", visible_markdown)),
        notice=notice,
        rendered_by=rendered_by,
    )


def extract_page(url: str, *, render_js: str = "auto", force: bool = False) -> ExtractResult:
    """抓页面并抽正文（预览阶段不提前下载媒体，点保存时再本地化）。"""
    if render_js not in ("auto", "always", "never"):
        render_js = "auto"

    cache_key = uri_cache_key(url)
    if not force:
        cached = _EXTRACT_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] <= EXTRACT_CACHE_TTL:
            if render_js != "always" or cached[1].rendered_by == "browser":
                return cached[1]

    started = time.monotonic()
    if render_js == "always":
        html = _fetch_html_browser(url)
        result = _extract_from_html(url, html, rendered_by="browser")
    else:
        try:
            html = _fetch_html_static(url)
            result = _extract_from_html(url, html, rendered_by="static")
        except ContentExtractError:
            if render_js != "auto":
                raise
            html = _fetch_html_browser(url)
            result = _extract_from_html(url, html, rendered_by="browser")
            result.notice = (
                (result.notice + "；" if result.notice else "") + "已自动使用浏览器渲染"
            )

    result.elapsed = round(time.monotonic() - started, 2)
    _EXTRACT_CACHE[cache_key] = (time.monotonic(), result)
    return result


def save_article(url: str, *, render_js: str = "auto", force: bool = False) -> dict:
    """保存进 data/web：此时才把正文图片/视频下载到本地并改写链接。"""
    cached = None if force else _EXTRACT_CACHE.get(uri_cache_key(url))
    if cached and time.monotonic() - cached[0] <= EXTRACT_CACHE_TTL and (
        render_js != "always" or cached[1].rendered_by == "browser"
    ):
        base_result = cached[1]
    else:
        base_result = extract_page(url, render_js=render_js, force=force)

    result = replace(
        base_result,
        images=list(base_result.images),
        videos=list(base_result.videos),
        embeds=list(base_result.embeds),
    )
    _localize_media(result)

    article_id = _article_id(url)
    record = {
        "article_id": article_id,
        "title": result.title,
        "author": result.author,
        "url": result.url,
        "post_type": "article",
        "content_markdown": result.markdown,
        "content_excerpt": result.excerpt,
        "image_list": list(result.images),
        "publish_time": result.published_at,
        "last_modify_ts": int(time.time() * 1000),
        "source_keyword": "",
    }
    if result.notice:
        record["extract_notice"] = result.notice

    record_path = _record_path()
    record_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if record_path.exists():
        for line in record_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                if json.loads(line).get("article_id") == article_id:
                    continue
            except json.JSONDecodeError:
                pass
            lines.append(line)
    lines.append(json.dumps(record, ensure_ascii=False))
    record_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "article_id": article_id,
        "title": result.title,
        "images_saved": result.images_saved,
        "videos_saved": result.videos_saved,
        "media_failed": result.media_failed,
        "notice": result.notice,
        "record_path": record_path.relative_to(DATA_DIR).as_posix(),
    }


def _record_path() -> Path:
    return DATA_DIR / "web" / "web_content.jsonl"


_VIDEO_LINK = re.compile(r"\]\(([^)\s]+\.(?:mp4|webm|mov|m4v|mkv))\)", re.IGNORECASE)
_MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")


def _read_records() -> list[dict]:
    path = _record_path()
    if not path.exists():
        return []
    records: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and str(item.get("article_id") or "").strip():
            records.append(item)
    return records


def _saved_at(record: dict) -> int:
    try:
        stamp = int(record.get("last_modify_ts") or 0)
    except (TypeError, ValueError):
        return 0
    return stamp // 1000 if stamp > 1_000_000_000_000 else stamp


def _saved_summary(record: dict) -> dict:
    markdown = str(record.get("content_markdown") or "")
    images = [str(url) for url in (record.get("image_list") or []) if str(url).strip()]
    host = urlsplit(str(record.get("url") or "")).netloc.lower()
    return {
        "article_id": str(record["article_id"]),
        "title": str(record.get("title") or "").strip() or "未命名文章",
        "author": str(record.get("author") or "").strip(),
        "url": str(record.get("url") or ""),
        "host": host[4:] if host.startswith("www.") else host,
        "saved_at": _saved_at(record),
        "word_count": len(re.sub(r"\s", "", _strip_media_markup(markdown))),
        "image_count": len(images),
        "video_count": len(_VIDEO_LINK.findall(markdown)),
        "cover": images[0] if images else "",
    }


def list_saved(limit: int = 6) -> dict:
    """最近保存进素材库的网页文章：只读 web_content.jsonl，未保存的提取不会出现。"""
    summaries = [_saved_summary(record) for record in _read_records()]
    summaries.sort(key=lambda item: item["saved_at"], reverse=True)
    return {"items": summaries[:limit], "total": len(summaries)}


def get_saved(article_id: str) -> Optional[dict]:
    for record in _read_records():
        if str(record.get("article_id")) != article_id:
            continue
        summary = _saved_summary(record)
        markdown = str(record.get("content_markdown") or "")
        summary.update(
            {
                "markdown": markdown,
                "excerpt": str(record.get("content_excerpt") or ""),
                "published_at": int(record.get("publish_time") or 0),
                "notice": str(record.get("extract_notice") or ""),
                "images": _MARKDOWN_IMAGE.findall(markdown),
                "videos": _VIDEO_LINK.findall(markdown),
            }
        )
        return summary
    return None


def delete_saved(article_id: str) -> bool:
    """从 web_content.jsonl 删除指定文章记录，并清理对应本地媒体目录。"""
    path = _record_path()
    if not path.exists():
        return False
    kept: list[str] = []
    removed = False
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            item = json.loads(stripped)
        except json.JSONDecodeError:
            kept.append(stripped)
            continue
        if str(item.get("article_id") or "") == article_id:
            removed = True
            continue
        kept.append(stripped)
    if not removed:
        return False
    path.write_text(("\n".join(kept) + "\n") if kept else "", encoding="utf-8")

    if re.fullmatch(r"web-[0-9a-zA-Z_-]+", article_id):
        media_dir = DATA_DIR / "web" / "media" / article_id
        if media_dir.exists() and media_dir.is_dir():
            shutil.rmtree(media_dir, ignore_errors=True)
    return True


def _safe_filename(name: str, fallback: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "").strip()).strip(". ")
    return (cleaned[:80] if cleaned else fallback) or fallback


def export_saved_markdown(article_id: str) -> Optional[tuple[str, bytes]]:
    detail = get_saved(article_id)
    if detail is None:
        return None
    title = detail["title"]
    url = detail["url"]
    body = f"# {title}\n\n> 原文：{url}\n\n{detail['markdown']}\n"
    filename = f"{_safe_filename(title, article_id)}.md"
    return filename, body.encode("utf-8")


def export_saved_zip(article_id: str) -> Optional[tuple[str, bytes]]:
    detail = get_saved(article_id)
    if detail is None:
        return None
    title = detail["title"]
    url = detail["url"]
    markdown = detail["markdown"]
    media_dir = DATA_DIR / "web" / "media" / article_id
    prefix = f"/api/data/media/web/media/{article_id}/"

    used_files: set[str] = set()
    if prefix in markdown:
        rewritten = markdown
        for fname in re.findall(rf"{re.escape(prefix)}([^\s)\"']+)", markdown):
            used_files.add(fname)
            rewritten = rewritten.replace(f"{prefix}{fname}", f"assets/{fname}")
    else:
        rewritten = markdown

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        md_name = f"{_safe_filename(title, article_id)}.md"
        zf.writestr(md_name, f"# {title}\n\n> 原文：{url}\n\n{rewritten}\n".encode("utf-8"))
        if media_dir.exists() and media_dir.is_dir():
            for child in media_dir.iterdir():
                if not child.is_file() or child.name == "media_map.json":
                    continue
                if not used_files or child.name in used_files:
                    zf.write(child, arcname=f"assets/{child.name}")
    zip_name = f"{_safe_filename(title, article_id)}.zip"
    return zip_name, buf.getvalue()


def _parse_links_from_html(base_url: str, html: str, limit: int = 120) -> tuple[str, list[dict]]:
    base_parts = urlsplit(base_url)
    base_host = base_parts.netloc.lower()
    base_prefix = base_parts.path.rstrip("/")
    doc = lxml.html.fromstring(html)
    title_nodes = doc.xpath("//title/text()")
    page_title = (title_nodes[0].strip() if title_nodes else "") or base_host

    seen: set[str] = set()
    items: list[dict] = []
    for a in doc.xpath("//a[@href]"):
        raw_href = (a.get("href") or "").strip()
        if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(base_url, raw_href).split("#", 1)[0].strip()
        parts = urlsplit(abs_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            continue
        if abs_url == base_url.split("#", 1)[0]:
            continue
        ext = Path(parts.path.lower()).suffix
        if ext in _STATIC_ASSET_EXT:
            continue
        if abs_url in seen:
            continue
        text = re.sub(r"\s+", " ", a.text_content() or "").strip()
        if len(text) < 2:
            continue
        seen.add(abs_url)
        same_host = parts.netloc.lower() == base_host
        path_match = bool(same_host and base_prefix and parts.path.startswith(base_prefix))
        items.append(
            {
                "url": abs_url,
                "title": text[:160],
                "same_host": same_host,
                "path_match": path_match,
            }
        )

    items.sort(
        key=lambda item: (
            not item["path_match"],
            not item["same_host"],
            -min(len(item["title"]), 40),
        )
    )
    return page_title[:200], items[:limit]


def discover_links(url: str, *, render_js: str = "auto", limit: int = 120) -> dict:
    """从列表页/目录页嗅探可提取的文章链接。"""
    if render_js not in ("auto", "always", "never"):
        render_js = "auto"

    if render_js == "always":
        html = _fetch_html_browser(url)
        title, items = _parse_links_from_html(url, html, limit=limit)
    else:
        html = ""
        items = []
        title = ""
        try:
            html = _fetch_html_static(url)
            title, items = _parse_links_from_html(url, html, limit=limit)
        except ContentExtractError:
            if render_js != "auto":
                raise
        if render_js == "auto" and len(items) < 3:
            try:
                b_html = _fetch_html_browser(url)
                b_title, b_items = _parse_links_from_html(url, b_html, limit=limit)
                if len(b_items) > len(items):
                    title, items = b_title, b_items
            except ContentExtractError:
                if not html:
                    raise

    return {"url": url, "title": title, "total": len(items), "items": items}


def batch_save(urls: list[str], *, render_js: str = "auto") -> dict:
    """批量提取并保存多个公网 URL（单条失败不中断整批）。"""
    unique_urls: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = (raw or "").strip()
        if not u or u in seen:
            continue
        seen.add(u)
        unique_urls.append(u)
        if len(unique_urls) >= 30:
            break

    results: list[dict] = []
    succeeded = 0
    failed = 0
    for raw_url in unique_urls:
        try:
            pub_url = assert_public_url(raw_url)
            summary = save_article(pub_url, render_js=render_js)
            succeeded += 1
            results.append(
                {
                    "url": pub_url,
                    "ok": True,
                    "article_id": summary["article_id"],
                    "title": summary["title"],
                    "images_saved": summary["images_saved"],
                    "videos_saved": summary["videos_saved"],
                    "error": "",
                }
            )
        except ContentExtractError as exc:
            failed += 1
            results.append({"url": raw_url, "ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            failed += 1
            results.append({"url": raw_url, "ok": False, "error": _short_error(exc)})

    return {
        "total": len(unique_urls),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def _article_id(url: str) -> str:
    return "web-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def _media_dir_for(url: str) -> Path:
    media_dir = DATA_DIR / "web" / "media" / _article_id(url)
    media_dir.mkdir(parents=True, exist_ok=True)
    return media_dir


def _localize_media(result: ExtractResult) -> None:
    """把正文图片/视频下载到本地并改写 markdown，让预览与保存后看到的内容一致。"""
    if not result.images and not result.videos:
        return

    media_dir = _media_dir_for(result.url)
    # URL→文件名清单：同名文件可能属于上一次提取的不同 URL，只有清单里的
    # 对应关系才能复用，否则提取逻辑修正后旧图会错挂到新地址上
    url_map = _load_media_map(media_dir)
    image_names: dict[str, str] = {}
    video_names: dict[str, str] = {}
    image_urls: list[str] = []
    video_urls: list[str] = []
    failed: list[str] = []

    image_jobs = []
    video_jobs = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for index, remote in enumerate(result.images):
            name = "cover" if index == 0 else f"{index:02d}"
            image_jobs.append(
                (remote, pool.submit(_download_image, remote, media_dir, name, result.url, url_map))
            )
        for index, remote in enumerate(result.videos):
            name = "video" if index == 0 else f"video{index + 1}"
            video_jobs.append(
                (remote, pool.submit(_download_video, remote, media_dir, name, result.url, url_map))
            )

        for remote, job in image_jobs:
            local = job.result()
            if local:
                api_url = _media_api_url(media_dir / local)
                image_names[remote] = api_url
                url_map[remote] = local
                image_urls.append(api_url)
            else:
                failed.append(remote)
                image_urls.append(remote)
        for remote, job in video_jobs:
            local = job.result()
            if local:
                api_url = _media_api_url(media_dir / local)
                video_names[remote] = api_url
                url_map[remote] = local
                video_urls.append(api_url)
            else:
                failed.append(remote)
                video_urls.append(remote)
    _store_media_map(media_dir, url_map)

    markdown = result.markdown
    # 正文本身没有图的文章（视频新闻常见）只有 og:image 兜底，补到正文顶部让预览看得到
    covers = [
        api_url for remote, api_url in image_names.items() if remote not in markdown
    ]
    # 先长后短地替换，避免前缀相同的地址互相吃掉
    for remote, local in sorted(
        {**image_names, **video_names}.items(), key=lambda item: len(item[0]), reverse=True
    ):
        markdown = markdown.replace(remote, local)

    if covers:
        markdown = "\n\n".join(f"![封面]({api_url})" for api_url in covers) + "\n\n" + markdown.lstrip()

    lines: list[str] = []
    for index, api_url in enumerate(video_urls):
        if api_url in markdown:
            continue  # 原位视频已在正文对应位置，不再追加到末尾
        label = "视频" if len(video_urls) == 1 else f"视频 {index + 1}"
        lines.append(f"[{label}]({api_url})")
    if lines:
        markdown = markdown.rstrip() + "\n\n" + "\n\n".join(lines) + "\n"
    for index, embed in enumerate(result.embeds):
        label = "嵌入视频" if len(result.embeds) == 1 else f"嵌入视频 {index + 1}"
        markdown = markdown.rstrip() + f"\n\n[{label}]({embed})\n"

    result.markdown = markdown
    result.images = image_urls
    result.videos = video_urls
    result.images_saved = len(image_names)
    result.videos_saved = len(video_names)
    result.media_failed = len(failed)
    if failed:
        failure = _failed_notice(failed)
        result.notice = (result.notice + "；" if result.notice else "") + failure


_EXTRACT_CACHE: dict[str, tuple[float, ExtractResult]] = {}


def uri_cache_key(url: str) -> str:
    return url.strip()


# --------------------------------------------------------------------- 内部实现


def _decode_html(resp) -> str:
    """按页面声明编码解码；Scrapling 对 GBK 页面会解码失败，退回 gb18030。"""
    try:
        html = resp.html_content
        if html and html.strip():
            return html
    except Exception:
        pass
    raw = resp.body
    if isinstance(raw, str):
        return raw
    raw = raw or b""
    match = _CHARSET.search(raw[:4096])
    declared = match.group(1).decode("ascii", errors="ignore") if match else ""
    for encoding in ([declared] if declared else []) + ["utf-8", "gb18030"]:
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="ignore")


def _strip_page_noise(html: str) -> str:
    """摘掉评论、推荐位、侧栏、广告、版权声明等页面外壳，再交给正文抽取。"""
    try:
        tree = lxml.html.fromstring(html)
    except (lxml.etree.ParserError, ValueError):
        return html
    if tree is None:
        return html
    protected = _main_content_node(tree)
    protected_path = {id(node) for node in _with_ancestors(protected)}
    for node in list(tree.iter()):
        if not isinstance(node.tag, str) or node.getparent() is None:
            continue
        if id(node) in protected_path:
            continue
        if node.tag in ("aside", "footer", "nav") or _is_noise_element(node):
            node.drop_tree()
    _drop_chrome_siblings(tree)
    try:
        return lxml.html.tostring(tree, encoding="unicode")
    except Exception:
        return html


def _open_extensionless_images(html: str, base_url: str) -> str:
    """无扩展名的图片地址挂上标记，让 trafilatura 的扩展名校验放行。"""
    try:
        tree = lxml.html.fromstring(html)
    except (lxml.etree.ParserError, ValueError):
        return html
    if tree is None:
        return html
    for node in tree.iter("img"):
        for attr in ("data-src", "src"):
            value = (node.get(attr) or "").strip()
            if not value:
                continue
            absolute = _absolutize(value, base_url)
            if not absolute.startswith(("http://", "https://")):
                continue
            if _IMAGE_URL_EXT.search(absolute):
                continue
            separator = "&" if "?" in absolute else "?"
            node.set(attr, f"{absolute}{separator}{_EXTENSIONLESS_IMAGE_MARK}")
    try:
        return lxml.html.tostring(tree, encoding="unicode")
    except Exception:
        return html


def _with_ancestors(node) -> list:
    if node is None:
        return []
    return [node, *node.iterancestors()]


def _is_noise_element(node) -> bool:
    tokens: list[str] = []
    for attr in ("class", "id"):
        value = node.get(attr) or ""
        tokens.extend(value.lower().split())
    for token in tokens:
        if token in _NOISE_TOKENS:
            return True
        if token.startswith(_NOISE_PREFIXES) or token.endswith(_NOISE_SUFFIXES):
            return True
    return False


def _content_text_length(node) -> int:
    """正文文字量：段落按整段计，其余按独立文本块计（兼容 span/div 排版）。"""
    total = 0
    for paragraph in node.iter("p"):
        text = "".join(paragraph.itertext()).strip()
        if len(text) >= _CONTENT_BLOCK_CHARS:
            total += len(text)
    for text in node.xpath(_TEXT_NODES_XPATH):
        text = (text or "").strip()
        if len(text) >= _CONTENT_BLOCK_CHARS:
            total += len(text)
    return total


def _is_chrome_container(node) -> bool:
    """噪声容器不能当正文根：否则它会被保护起来，反而躲过上面的噪声清理。"""
    for element in (node, *node.iterancestors()):
        if not isinstance(element.tag, str):
            continue
        if element.tag in ("aside", "footer", "nav") or _is_noise_element(element):
            return True
    return False


def _main_content_node(tree):
    """按文字量猜正文根节点：在接近最高分的候选里取范围最小的那个，
    避免把整页（含侧栏推荐）当成正文。"""
    candidates = []
    best_score = 0
    for node in tree.iter("div", "section", "article", "main"):
        if _is_chrome_container(node):
            continue
        score = _content_text_length(node)
        if score >= _CONTENT_MIN_CHARS:
            candidates.append((node, score))
            best_score = max(best_score, score)
    if not candidates:
        return None
    threshold = best_score * 0.6
    focused = [(node, score) for node, score in candidates if score >= threshold]
    return min(focused, key=lambda item: (len(item[0].text_content()), -item[1]))[0]


def _has_article_text(element) -> bool:
    if element.find(".//video") is not None:
        return True
    for tag in ("p", "h1", "h2", "h3", "h4"):
        for block in element.iter(tag):
            if len("".join(block.itertext()).strip()) >= _CONTENT_KEEP_CHARS:
                return True
    for text in element.xpath(_TEXT_NODES_XPATH):
        if len((text or "").strip()) >= _CONTENT_KEEP_CHARS:
            return True
    return False


def _drop_chrome_siblings(tree) -> None:
    """正文容器前后没有实质内容的兄弟区块（导航、分享栏、推荐位、页脚）整块删掉。
    沿祖先链向上逐层处理，站点用哈希类名标不出噪声时也能去掉页面外壳。"""
    node = _main_content_node(tree)
    if node is None:
        return
    for _ in range(8):
        parent = node.getparent()
        if parent is None or not isinstance(parent.tag, str):
            return
        if parent.tag in ("html", "body"):
            return
        siblings = [*node.itersiblings(), *node.itersiblings(preceding=True)]
        for sibling in siblings:
            if not _has_article_text(sibling):
                sibling.drop_tree()
        node = parent


def _strip_duration_lines(markdown: str) -> str:
    """去掉播放器时长这类单独成行的时间戳，并收敛被它撑开的空行。"""
    if not _DURATION_LINE.search(markdown):
        return markdown
    cleaned = _DURATION_LINE.sub("", markdown)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _trim_trailing_noise(markdown: str) -> str:
    """结构上没标出来的版尾字样（责任编辑、版权、评论入口）出现在末尾时截断。"""
    blocks = markdown.split("\n\n")
    if len(blocks) < 4:
        return markdown
    start = max(1, int(len(blocks) * 0.7))
    for index in range(start, len(blocks)):
        block = blocks[index].strip()
        if not block or len(block) > 120:
            continue
        first_line = block.splitlines()[0].strip().lstrip("#>*- ")
        if not _TRAILING_NOISE.match(first_line):
            continue
        trimmed = "\n\n".join(blocks[:index]).strip()
        if len(trimmed) >= 80:
            return trimmed + "\n"
    return markdown


def _video_url_of(node, base_url: str) -> str:
    for attr in ("src", *_LAZY_ATTRS):
        value = (node.attrib.get(attr) or "").strip()
        if value.startswith("http") or value.startswith("/"):
            candidate = _absolutize(value, base_url)
            if _is_downloadable_video(candidate):
                return candidate
    return ""


def _video_url_with_sources(node, base_url: str) -> str:
    """video 自身没有直链时，退到它的 <source> 子节点找。"""
    candidate = _video_url_of(node, base_url)
    if candidate:
        return candidate
    for child in node.iter("source"):
        candidate = _video_url_of(child, base_url)
        if candidate:
            return candidate
    return ""


def _collect_videos(html: str, base_url: str) -> list[str]:
    selector = Selector(html)
    urls: list[str] = []
    for node in selector.css("video, video source"):
        candidate = _video_url_of(node, base_url)
        if candidate:
            _push_unique(urls, candidate)
    return urls


def _mark_video_slots(html: str, base_url: str) -> tuple[str, list[tuple[str, str]]]:
    """把带直链的 <video> 换成占位文本，让播放器留在正文里的原位置。
    返回改写后的 HTML 和 (占位符, 视频地址) 列表，顺序与页面一致。"""
    try:
        tree = lxml.html.fromstring(html)
    except (lxml.etree.ParserError, ValueError):
        return html, []
    if tree is None:
        return html, []
    slots: list[tuple[str, str]] = []
    for node in list(tree.iter("video")):
        video_url = _video_url_with_sources(node, base_url)
        if not video_url:
            continue
        existing = next((token for token, url in slots if url == video_url), "")
        if existing:
            # 同一视频在页面上重复挂载时只保留第一处，和 _collect_videos 的去重口径一致
            node.drop_tree()
            continue
        token = f"MWVIDEOSLOT{len(slots)}"
        slots.append((token, video_url))
        placeholder = lxml.html.Element("p")
        placeholder.text = token
        node.getparent().replace(node, placeholder)
    if not slots:
        return html, []
    try:
        return lxml.html.tostring(tree, encoding="unicode"), slots
    except Exception:
        return html, []


def _restore_video_slots(markdown: str, slots: list[tuple[str, str]]) -> str:
    for token, video_url in slots:
        markdown = markdown.replace(token, f"[视频]({video_url})")
    return _VIDEO_SLOT_TOKEN.sub("", markdown)


def _strip_media_markup(markdown: str) -> str:
    """把图片语法与自动补的视频/嵌入链接摘掉，只留可见文字（摘要与字数用）。"""
    return _MEDIA_LINK.sub("", _MD_IMAGE.sub("", markdown))


def _collect_embeds(html: str, base_url: str) -> list[str]:
    selector = Selector(html)
    urls: list[str] = []
    for node in selector.css("iframe"):
        src = (node.attrib.get("src") or "").strip()
        if src.startswith("//") or src.startswith("http") or src.startswith("/"):
            candidate = _absolutize(src, base_url)
            parts = urlsplit(candidate)
            if parts.scheme in ("http", "https") and "video" not in parts.path.lower():
                _push_unique(urls, candidate)
    return urls[:MAX_VIDEOS]


# 新浪文章页的视频由 JS 读取 SINA_TEXT_PAGE_INFO['videoDatasN'] 配置后动态挂载，
# 静态 HTML 里没有任何 video 标签；配置里只有 vid，真实 mp4 地址要用 vid 换接口取。
_SINA_VIDEO_DATA_RE = re.compile(r"videoDatas\d+'\]\s*=\s*\[(.*?)\]\s*;", re.S)
_SINA_VIDEO_ID_RE = re.compile(r"video_id\s*:\s*'?(\d+)")
_SINA_VIDEO_RANK = {"fhd": 3, "hd": 2, "sd": 1}


def _extract_sina_videos(html: str, page_url: str) -> list[str]:
    vids: list[str] = []
    for block in _SINA_VIDEO_DATA_RE.finditer(html):
        vids.extend(_SINA_VIDEO_ID_RE.findall(block.group(1)))
    urls: list[str] = []
    for vid in dict.fromkeys(vids):
        api = (
            "https://api.ivideo.sina.com.cn/public/video/play"
            "?appver=1.1&appname=h5VideoLog&applt=mobile&tags=video&player=all"
            f"&video_id={vid}&pageUrl={quote(page_url, safe='')}"
        )
        try:
            resp = curl_requests.get(
                api, impersonate="chrome", timeout=FETCH_TIMEOUT, headers={"Referer": page_url}
            )
            data = json.loads(resp.text).get("data") or {}
        except Exception:
            continue
        best: tuple[int, str] | None = None
        for item in data.get("videos") or []:
            if item.get("type") != "mp4":
                continue
            dispatch = item.get("dispatch_result") or {}
            if dispatch.get("result") != "ok" or not dispatch.get("url"):
                continue
            rank = _SINA_VIDEO_RANK.get(item.get("definition"), 0)
            if best is None or rank > best[0]:
                best = (rank, dispatch["url"])
        if best:
            _push_unique(urls, best[1])
    return urls


def _collect_embeds(html: str, base_url: str) -> list[str]:
    selector = Selector(html)
    urls: list[str] = []
    for node in selector.css("iframe"):
        src = (node.attrib.get("src") or "").strip()
        if src.startswith("//") or src.startswith("http") or src.startswith("/"):
            candidate = _absolutize(src, base_url)
            parts = urlsplit(candidate)
            if parts.scheme in ("http", "https") and "video" not in parts.path.lower():
                _push_unique(urls, candidate)
    return urls[:MAX_VIDEOS]


def _is_downloadable_video(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    ext = Path(parts.path).suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        return True
    # 无后缀的直链交给下载时的 content-type 判断，HLS 流明确排除
    return not ext and ".m3u8" not in url


def _media_map_path(media_dir: Path) -> Path:
    return media_dir / "media_map.json"


def _load_media_map(media_dir: Path) -> dict[str, str]:
    """读 URL→文件名清单；缺失或损坏时按空清单处理（重新下载并覆盖旧文件）。"""
    path = _media_map_path(media_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if k and v}


def _store_media_map(media_dir: Path, mapping: dict[str, str]) -> None:
    if not mapping:
        return
    media_dir.mkdir(parents=True, exist_ok=True)
    _media_map_path(media_dir).write_text(
        json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def _download_image(
    url: str, media_dir: Path, name: str, referer: str, url_map: dict[str, str]
) -> Optional[str]:
    """下载单张图，返回文件名；失败返回 None。只复用清单里登记过的 URL→文件对应。"""
    mapped = url_map.get(url)
    if mapped:
        existing = media_dir / mapped
        if existing.exists() and existing.stat().st_size > 0:
            return existing.name
    try:
        resp = curl_requests.get(
            url,
            impersonate="chrome",
            timeout=IMAGE_TIMEOUT,
            headers={"Referer": referer},
        )
    except Exception:
        return None
    if resp.status_code >= 400 or not resp.content:
        return None
    if len(resp.content) > MAX_IMAGE_BYTES:
        return None
    ext = _ext_for(resp, url, is_video=False)
    if ext not in IMAGE_EXTENSIONS:
        return None
    dest = media_dir / f"{name}{ext}"
    dest.write_bytes(resp.content)
    return dest.name


def _download_video(
    url: str, media_dir: Path, name: str, referer: str, url_map: dict[str, str]
) -> Optional[str]:
    mapped = url_map.get(url)
    if mapped:
        existing = media_dir / mapped
        if existing.exists() and existing.stat().st_size > 1024:
            return existing.name
    try:
        resp = curl_requests.get(
            url,
            impersonate="chrome",
            timeout=VIDEO_TIMEOUT,
            stream=True,
            headers={"Referer": referer},
        )
    except Exception:
        return None
    if resp.status_code >= 400:
        return None
    ext = _ext_for(resp, url, is_video=True)
    if ext not in VIDEO_EXTENSIONS:
        return None
    dest = media_dir / f"{name}{ext}"
    try:
        total = 0
        with open(dest, "wb") as handle:
            for chunk in resp.iter_content(256 * 1024):
                total += len(chunk)
                if total > MAX_VIDEO_BYTES:
                    dest.unlink(missing_ok=True)
                    return None
                handle.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        return None
    if total < 1024:  # 防呆：真视频不可能只有几百字节
        dest.unlink(missing_ok=True)
        return None
    return dest.name


def _ext_for(resp, url: str, is_video: bool) -> str:
    path_ext = Path(urlsplit(url).path).suffix.lower()
    if is_video and path_ext in VIDEO_EXTENSIONS:
        return path_ext
    if not is_video and path_ext in IMAGE_EXTENSIONS:
        return path_ext
    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    return _CONTENT_TYPE_EXT.get(ctype, "")


def _media_api_url(file_path: Path) -> str:
    relative = file_path.relative_to(DATA_DIR).as_posix()
    return f"/api/data/media/{relative}"


def _absolutize(url: str, base_url: str) -> str:
    url = url.strip().replace("&amp;", "&")
    if url.startswith("//"):
        return f"{urlsplit(base_url).scheme}:{url}"
    return urljoin(base_url, url)


def _push_unique(target: list[str], value: str) -> None:
    if value and value not in target:
        target.append(value)


def _meta_content(html: str, name: str) -> str:
    match = re.search(
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(name)}["\'][^>]+content=["\']([^"\']*)["\']',
        html,
        re.I,
    )
    if match:
        return match.group(1).strip()
    match = re.search(
        rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']{re.escape(name)}["\']',
        html,
        re.I,
    )
    return match.group(1).strip() if match else ""


def _parse_date(value: str) -> int:
    value = (value or "").strip()
    if not value:
        return 0
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        pass
    match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", value)
    if match:
        try:
            return int(
                datetime(
                    int(match.group(1)), int(match.group(2)), int(match.group(3))
                ).timestamp()
            )
        except ValueError:
            return 0
    return 0


def _plain_excerpt(markdown: str, limit: int) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[#>*`\-\n\s]+", " ", text)
    return text.strip()[:limit]


def _short_error(exc: Exception) -> str:
    text = str(exc)
    lowered = text.lower()
    if "timeout" in lowered or "timed out" in lowered:
        return "请求超时，站点响应过慢"
    if "reset" in lowered or "connection" in lowered:
        return "网络连接被重置，站点可能不可达"
    if "certificate" in lowered or "ssl" in lowered:
        return "HTTPS 证书校验失败"
    return text[:120]


def _failed_notice(failed: list[str]) -> str:
    return f"{len(failed)} 个媒体文件下载失败（已保留原始链接）"
