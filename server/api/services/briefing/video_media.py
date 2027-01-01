# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报短视频 V2 动态素材与洁净配图管线。

优先级：
1. Pexels / Pixabay 免费高清竖屏 B-roll 视频（含本地 LRU 缓存）
2. B站官方高清封面 / 原文 og:image
3. Pexels / Pixabay 高清静态摄影图
4. Bing 安全搜图兜底（附加去水印/去截屏过滤与 ``is_clean_photo`` 质检）
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import shutil
import socket
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse

import httpx
from PIL import Image, ImageStat

from . import video_studio_config

_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
_BVID_RE = re.compile(r"\b(BV[0-9A-Za-z]{10})\b")
_BING_MURL_RE = re.compile(r"murl&quot;:&quot;(https?://[^&]+?)&quot;")
_OG_IMAGE_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_OG_IMAGE_REV_RE = re.compile(
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    re.IGNORECASE,
)
_CLEAN_QUERY_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9\s]+")
_SPACE_RE = re.compile(r"\s+")

_MAX_BROLL_BYTES = 25 * 1024 * 1024
_MAX_CACHE_FILES = 40

_BLOCKED_IMG_TOKENS = (
    "douyinpic",
    "watermark",
    "screenshot",
    "screen_shot",
    "wx_fmt=gif",
    "avatar",
    "logo",
    "favicon",
    "sinaimg.cn/thumb",
    "weibo.com",
    "piyao",
)

_VISUAL_KEYWORD_MAP: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("ai", "人工智能", "大模型", "gpt", "claude", "deepseek", "芯片", "显卡", "算力", "gpu", "半导体"), "futuristic technology server"),
    (("外交", "安理会", "联合国", "美国", "俄罗斯", "俄美", "俄乌", "古巴", "谈判", "制裁", "地缘"), "world map diplomacy meeting"),
    (("小米", "su7", "汽车", "新能源", "电动车", "比亚迪", "特斯拉", "智驾", "自动驾驶"), "electric car city night"),
    (("金融", "股市", "a股", "美联储", "利率", "经济", "补贴", "以旧换新", "消费", "央行", "回购"), "finance city skyline"),
    (("供水", "水", "水质", "医疗", "医院", "健康", "安全", "谣言", "辟谣", "处罚", "警方"), "city street news broadcast"),
    (("手机", "苹果", "华为", "iphone", "软件", "app", "互联网", "黑客", "隐私", "数据"), "smartphone digital neon"),
    (("航天", "火箭", "太空", "卫星", "月球", "火星"), "space rocket launch"),
    (("能源", "石油", "原油", "光伏", "电池", "核电", "电力"), "solar energy industrial"),
)

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def _ip_is_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv4Address) and ip in _FAKE_IP_NET:
        return False
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def is_safe_public_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        host = parsed.hostname.lower()
        if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
            return False
        try:
            ip = ipaddress.ip_address(host)
            return not _ip_is_blocked(ip)
        except ValueError:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            for info in infos[:3]:
                ip = ipaddress.ip_address(info[4][0])
                if _ip_is_blocked(ip):
                    return False
        return True
    except Exception:
        return False


def infer_visual_query(scene: Dict[str, Any]) -> str:
    """优先使用脚本产出的英文 visual_query，否则按中文关键词映射为干净英文镜头词。"""
    explicit = str(scene.get("visual_query") or "").strip()
    if explicit:
        cleaned = _SPACE_RE.sub(" ", re.sub(r"[^A-Za-z0-9\s]", " ", explicit)).strip()
        if len(cleaned) >= 3:
            return " ".join(cleaned.split()[:4])

    blob = " ".join(
        [
            str(scene.get("headline") or ""),
            str(scene.get("badge") or ""),
            str(scene.get("narration") or "")[:80],
        ]
    ).lower()
    for keys, query in _VISUAL_KEYWORD_MAP:
        if any(k in blob for k in keys):
            return query
    return "modern city skyline news"


def is_clean_photo(img: Image.Image, url: str = "") -> bool:
    """拦截明显低清、比例畸形、带手机截屏黑边或低质图源域名。"""
    low_url = str(url or "").lower()
    if any(tok in low_url for tok in _BLOCKED_IMG_TOKENS):
        return False
    w, h = img.size
    if w < 500 or h < 320:
        return False
    ratio = w / max(1, h)
    if ratio < 0.42 or ratio > 2.25:
        return False
    try:
        gray = img.convert("L").resize((64, 64))
        # 检测极端单色纯黑/纯白边框（常见于手机截屏或水印图）
        top_strip = gray.crop((0, 0, 64, 6))
        bot_strip = gray.crop((0, 58, 64, 64))
        top_std = ImageStat.Stat(top_strip).stddev[0]
        bot_std = ImageStat.Stat(bot_strip).stddev[0]
        top_mean = ImageStat.Stat(top_strip).mean[0]
        bot_mean = ImageStat.Stat(bot_strip).mean[0]
        if (top_std < 3.5 and (top_mean < 18 or top_mean > 240)) and (
            bot_std < 3.5 and (bot_mean < 18 or bot_mean > 240)
        ):
            return False
    except Exception:
        pass
    return True


def _prune_broll_cache() -> None:
    cache_dir = video_studio_config.broll_cache_dir()
    if not cache_dir.is_dir():
        return
    files = [p for p in cache_dir.glob("*.mp4") if p.is_file()]
    if len(files) <= _MAX_CACHE_FILES:
        return
    files.sort(key=lambda p: p.stat().st_mtime)
    for old in files[: len(files) - _MAX_CACHE_FILES]:
        old.unlink(missing_ok=True)


def _query_hash(query: str) -> str:
    norm = _SPACE_RE.sub(" ", str(query or "").strip().lower())
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


async def _stream_download_mp4(client: httpx.AsyncClient, url: str, target: Path) -> Optional[Path]:
    if not url or not is_safe_public_url(url):
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    total = 0
    try:
        async with client.stream("GET", url, headers=_DEFAULT_HEADERS) as resp:
            if resp.status_code >= 400:
                return None
            with open(tmp, "wb") as fh:
                async for chunk in resp.aiter_bytes(chunk_size=65536):
                    total += len(chunk)
                    if total > _MAX_BROLL_BYTES:
                        tmp.unlink(missing_ok=True)
                        return None
                    fh.write(chunk)
        if total < 50 * 1024:
            tmp.unlink(missing_ok=True)
            return None
        os.replace(tmp, target)
        return target
    except Exception:
        tmp.unlink(missing_ok=True)
        return None


async def fetch_scene_broll_videos(
    query: str,
    out_dir: Path,
    *,
    max_clips: int = 2,
    studio_cfg: Optional[Dict[str, Any]] = None,
) -> List[Path]:
    """从 Pexels / Pixabay 拉取真实竖屏高清 B-roll 视频片段（带本地缓存）。"""
    cfg = studio_cfg if studio_cfg is not None else video_studio_config.load_config()
    pexels_key = str(cfg.get("pexels_api_key") or "").strip()
    pixabay_key = str(cfg.get("pixabay_api_key") or "").strip()
    if not query:
        return []

    cache_dir = video_studio_config.broll_cache_dir()
    qh = _query_hash(query)
    results: List[Path] = []

    if cache_dir.is_dir():
        cached = sorted(cache_dir.glob(f"{qh}_*.mp4"))
        for cp in cached:
            if cp.stat().st_size > 50 * 1024:
                dest = out_dir / f"broll_{cp.name}"
                try:
                    shutil.copy2(cp, dest)
                    results.append(dest)
                except OSError:
                    results.append(cp)
            if len(results) >= max_clips:
                return results

    if not pexels_key and not pixabay_key:
        return results

    candidate_urls: List[Tuple[str, str]] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, read=25.0), follow_redirects=True) as client:
        if pexels_key and len(results) < max_clips:
            try:
                pr = await client.get(
                    f"https://api.pexels.com/videos/search?query={quote(query)}&orientation=portrait&per_page=6&size=medium",
                    headers={"Authorization": pexels_key, "Accept": "application/json"},
                )
                if pr.status_code == 200:
                    for vid in (pr.json().get("videos") or []):
                        files = vid.get("video_files") or []
                        portrait_files = [
                            f for f in files
                            if str(f.get("file_type") or "") == "video/mp4"
                            and int(f.get("width") or 0) >= 540
                            and int(f.get("height") or 0) >= int(f.get("width") or 1)
                        ]
                        portrait_files.sort(key=lambda f: abs(int(f.get("width") or 0) - 1080))
                        if portrait_files:
                            link = str(portrait_files[0].get("link") or "").strip()
                            if link:
                                candidate_urls.append((f"px_{vid.get('id', '0')}", link))
            except Exception:
                pass

        if pixabay_key and len(results) + len(candidate_urls) < max_clips:
            try:
                xr = await client.get(
                    f"https://pixabay.com/api/videos/?key={quote(pixabay_key)}&q={quote(query)}&per_page=6",
                    headers={"Accept": "application/json"},
                )
                if xr.status_code == 200:
                    for hit in (xr.json().get("hits") or []):
                        vids = hit.get("videos") or {}
                        picked = vids.get("medium") or vids.get("large") or vids.get("small") or {}
                        link = str(picked.get("url") or "").strip()
                        if link:
                            candidate_urls.append((f"pb_{hit.get('id', '0')}", link))
            except Exception:
                pass

        for tag, link in candidate_urls:
            if len(results) >= max_clips:
                break
            cache_file = cache_dir / f"{qh}_{tag}.mp4"
            dl = cache_file if (cache_file.is_file() and cache_file.stat().st_size > 50 * 1024) else await _stream_download_mp4(client, link, cache_file)
            if dl is not None:
                dest = out_dir / f"broll_{cache_file.name}"
                try:
                    shutil.copy2(dl, dest)
                    results.append(dest)
                except OSError:
                    results.append(dl)

    _prune_broll_cache()
    return results


async def _download_clean_image(
    client: httpx.AsyncClient,
    img_url: str,
    out_path: Path,
    headers: Dict[str, str],
) -> Optional[Path]:
    if not img_url or not is_safe_public_url(img_url):
        return None
    low_url = img_url.lower()
    if any(tok in low_url for tok in _BLOCKED_IMG_TOKENS):
        return None
    try:
        resp = await client.get(img_url, headers=headers)
        if resp.status_code >= 400:
            return None
        raw = resp.content
        if len(raw) < 6144 or len(raw) > 5 * 1024 * 1024:
            return None
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(raw)
        with Image.open(out_path) as check:
            if not is_clean_photo(check, img_url):
                out_path.unlink(missing_ok=True)
                return None
            check.convert("RGB").save(str(out_path), format="JPEG", quality=92)
        return out_path
    except Exception:
        out_path.unlink(missing_ok=True)
        return None


async def fetch_scene_visual_assets(
    scene: Dict[str, Any],
    out_dir: Path,
    idx: int,
    *,
    max_assets: int = 2,
    studio_cfg: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """多源抓取分镜视觉素材，返回 ``[{"kind": "video"|"image", "path": Path}, ...]``。"""
    cfg = studio_cfg if studio_cfg is not None else video_studio_config.load_config()
    visual_q = infer_visual_query(scene)

    # 1. 优先尝试真实竖屏动态 B-roll 视频
    broll_paths = await fetch_scene_broll_videos(visual_q, out_dir, max_clips=max_assets, studio_cfg=cfg)
    if broll_paths:
        return [{"kind": "video", "path": p} for p in broll_paths[:max_assets]]

    # 2. 降级为洁净静态高清摄影图
    candidate_urls: List[str] = []
    seen: set[str] = set()

    def _add(u: str) -> None:
        url = str(u or "").strip()
        if url.startswith("//"):
            url = "https:" + url
        if url.startswith(("http://", "https://")) and url not in seen:
            seen.add(url)
            candidate_urls.append(url)

    _add(str(scene.get("image_url") or ""))
    article_url = str(scene.get("article_url") or "").strip()

    saved: List[Path] = []
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            # 2a. B站视频官方高清封面
            bm = _BVID_RE.search(article_url)
            if bm:
                try:
                    br = await client.get(
                        f"https://api.bilibili.com/x/web-interface/view?bvid={bm.group(1)}",
                        headers={**_DEFAULT_HEADERS, "Referer": "https://www.bilibili.com/"},
                    )
                    if br.status_code == 200:
                        _add(str(((br.json().get("data") or {}).get("pic")) or ""))
                except Exception:
                    pass

            # 2b. 文章 og:image
            if len(candidate_urls) < max_assets and article_url and is_safe_public_url(article_url):
                if not any(d in article_url.lower() for d in ("douyin.com/hot", "toutiao.com/trending", "s.weibo.com")):
                    try:
                        async with client.stream(
                            "GET", article_url, headers={**_DEFAULT_HEADERS, "Accept": "text/html,*/*;q=0.8"}
                        ) as resp:
                            if resp.status_code < 400:
                                chunks: List[bytes] = []
                                read_n = 0
                                async for ch in resp.aiter_bytes(chunk_size=8192):
                                    chunks.append(ch)
                                    read_n += len(ch)
                                    if read_n >= 65536:
                                        break
                                html_head = b"".join(chunks).decode("utf-8", errors="ignore")
                                m = _OG_IMAGE_RE.search(html_head) or _OG_IMAGE_REV_RE.search(html_head)
                                if m:
                                    _add(urljoin(article_url, m.group(1).strip()))
                    except Exception:
                        pass

            # 2c. Pexels / Pixabay 静态高清摄影图
            pexels_key = str(cfg.get("pexels_api_key") or "").strip()
            if pexels_key and len(candidate_urls) < max_assets + 2:
                try:
                    pr = await client.get(
                        f"https://api.pexels.com/v1/search?query={quote(visual_q)}&orientation=portrait&per_page=4",
                        headers={"Authorization": pexels_key, "Accept": "application/json"},
                    )
                    if pr.status_code == 200:
                        for photo in (pr.json().get("photos") or []):
                            src = photo.get("src") or {}
                            _add(str(src.get("large2x") or src.get("large") or ""))
                except Exception:
                    pass

            pixabay_key = str(cfg.get("pixabay_api_key") or "").strip()
            if pixabay_key and len(candidate_urls) < max_assets + 2:
                try:
                    xr = await client.get(
                        f"https://pixabay.com/api/?key={quote(pixabay_key)}&q={quote(visual_q)}&image_type=photo&safesearch=true&per_page=4",
                        headers={"Accept": "application/json"},
                    )
                    if xr.status_code == 200:
                        for hit in (xr.json().get("hits") or []):
                            _add(str(hit.get("largeImageURL") or hit.get("webformatURL") or ""))
                except Exception:
                    pass

            # 2d. Bing 安全搜图兜底（附加去截屏/去水印词）
            if len(candidate_urls) < max_assets + 2:
                raw_hl = str(scene.get("headline") or "").strip()
                cleaned_hl = _SPACE_RE.sub(" ", _CLEAN_QUERY_RE.sub(" ", raw_hl)).strip()[:18]
                if cleaned_hl:
                    q = f"{cleaned_hl} 新闻 摄影 -抖音 -截屏 -水印 -谣言"
                    try:
                        sr = await client.get(
                            f"https://cn.bing.com/images/async?q={quote(q)}&first=1&count=12&adlt=strict",
                            headers={**_DEFAULT_HEADERS, "Accept": "text/html,*/*;q=0.8"},
                        )
                        if sr.status_code == 200:
                            for murl in _BING_MURL_RE.findall(sr.text or ""):
                                _add(murl)
                                if len(candidate_urls) >= max_assets + 8:
                                    break
                    except Exception:
                        pass

            for url in candidate_urls:
                if len(saved) >= max_assets:
                    break
                out_p = out_dir / f"bg_{idx}_{len(saved)}.jpg"
                dl = await _download_clean_image(client, url, out_p, _DEFAULT_HEADERS)
                if dl is not None:
                    saved.append(dl)
    except Exception:
        pass
    return [{"kind": "image", "path": p} for p in saved]
