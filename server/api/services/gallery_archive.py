# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Gallery reading progress persistence and CBZ/PDF archive export."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import shutil
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote, urlsplit

from PIL import Image

import paths
from media_downloader.ffmpeg import ffmpeg_path
from . import net_guard

_ALLOWED_MODES = {"single", "double", "webtoon"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
_JSON_LOCK = threading.RLock()


def _progress_path() -> Path:
    return paths.RUNTIME_DIR / "reading_progress.json"


def _read_all_progress() -> dict[str, dict[str, Any]]:
    try:
        with open(_progress_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _write_all_progress(data: dict[str, dict[str, Any]]) -> None:
    with _JSON_LOCK:
        target = _progress_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)


def list_all_progress() -> dict[str, dict[str, Any]]:
    return _read_all_progress()


def get_progress(item_key: str) -> dict[str, Any]:
    key = str(item_key or "").strip()
    all_prog = _read_all_progress()
    return all_prog.get(
        key,
        {
            "page": 0,
            "total_pages": 0,
            "mode": "single",
            "chapter_index": 0,
            "scroll_ratio": 0.0,
            "updated_at": "",
        },
    )


def save_progress(
    item_key: str,
    page: int,
    total_pages: int = 0,
    mode: str = "single",
    chapter_index: Optional[int] = None,
    scroll_ratio: Optional[float] = None,
) -> dict[str, Any]:
    key = str(item_key or "").strip()
    if not key:
        raise ValueError("item_key is required")
    safe_mode = mode if mode in _ALLOWED_MODES else "single"
    entry: dict[str, Any] = {
        "page": max(0, int(page)),
        "total_pages": max(0, int(total_pages)),
        "mode": safe_mode,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
    }
    if chapter_index is not None:
        entry["chapter_index"] = max(0, int(chapter_index))
    if scroll_ratio is not None:
        entry["scroll_ratio"] = min(1.0, max(0.0, float(scroll_ratio)))
    with _JSON_LOCK:
        all_prog = _read_all_progress()
        all_prog[key] = entry
        _write_all_progress(all_prog)
    return entry


def resolve_safe_image_paths(raw_paths: list[str]) -> list[Path]:
    """Resolve image paths, restricting access to DATA_DIR or RUNTIME_DIR."""
    allowed_roots = [paths.DATA_DIR.resolve(), paths.RUNTIME_DIR.resolve()]
    resolved: list[Path] = []
    for raw in raw_paths:
        text = str(raw or "").strip()
        if not text:
            continue
        candidate = Path(text)
        if not candidate.is_absolute():
            candidate = paths.DATA_DIR / candidate
        try:
            full = candidate.resolve()
        except OSError:
            continue
        if not full.is_file() or full.suffix.lower() not in _IMAGE_EXTS:
            continue
        if any(full == root or root in full.parents for root in allowed_roots):
            resolved.append(full)
    return resolved


def export_cbz_bytes(image_paths: list[Path]) -> bytes:
    if not image_paths:
        raise ValueError("没有可导出的有效图片文件")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, img_path in enumerate(image_paths, start=1):
            arcname = f"{idx:04d}{img_path.suffix.lower()}"
            zf.write(img_path, arcname=arcname)
    return buf.getvalue()


def export_pdf_bytes(image_paths: list[Path]) -> bytes:
    if not image_paths:
        raise ValueError("没有可导出的有效图片文件")
    rgb_images: list[Image.Image] = []
    try:
        for img_path in image_paths:
            with Image.open(img_path) as im:
                rgb_images.append(im.convert("RGB"))
        buf = io.BytesIO()
        first, rest = rgb_images[0], rgb_images[1:]
        first.save(buf, format="PDF", save_all=True, append_images=rest)
        return buf.getvalue()
    finally:
        for im in rgb_images:
            im.close()


# --- Offline galleries (download + CBZ import) ---

def _offline_index_path() -> Path:
    return paths.RUNTIME_DIR / "private_offline.json"


def _private_galleries_dir() -> Path:
    return paths.DATA_DIR / "private_galleries"


def _safe_folder_name(raw: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(raw or "").strip())
    return (cleaned[:48] or "gallery") + "_" + uuid.uuid4().hex[:8]


def _stable_media_stem(title: str, item_key: str, media_kind: str) -> str:
    """Deterministic media filename so a retry resumes the same ``.part`` file."""
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(title or "").strip())[:48] or "media"
    key = str(item_key or "").strip() or cleaned
    digest = hashlib.sha1(f"{key}|{media_kind}".encode("utf-8")).hexdigest()[:8]
    return f"{cleaned}_{digest}"


def _read_list_json(path: Path) -> list[dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return [it for it in data if isinstance(it, dict)]
    except (OSError, json.JSONDecodeError):
        pass
    return []


def _write_list_json(path: Path, items: list[dict[str, Any]]) -> None:
    with _JSON_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def list_offline_galleries() -> list[dict[str, Any]]:
    items = _read_list_json(_offline_index_path())
    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return items


def _remove_offline_assets(entry: Optional[dict[str, Any]], *, keep_paths: Optional[set[str]] = None) -> None:
    """Delete files/directories owned by an offline index entry.

    ``keep_paths`` protects relative paths referenced by the replacement entry
    so re-registering identical files never deletes the new content.
    """
    if not isinstance(entry, dict):
        return
    keep = keep_paths or set()
    data_root = paths.DATA_DIR.resolve()
    galleries_root = _private_galleries_dir().resolve()
    media_root = _private_media_dir().resolve()
    candidate_dirs: set[Path] = set()

    media_rel = str(entry.get("media_path") or "").strip()
    if media_rel and media_rel not in keep:
        try:
            target = (data_root / media_rel).resolve()
            if media_root in target.parents and target.is_file():
                target.unlink(missing_ok=True)
        except OSError:
            pass

    for rel in entry.get("image_paths") or []:
        rel_str = str(rel or "").strip()
        if not rel_str or rel_str in keep:
            continue
        try:
            target = (data_root / rel_str).resolve()
            if galleries_root in target.parents and target.is_file():
                target.unlink(missing_ok=True)
                if target.parent.parent == galleries_root:
                    candidate_dirs.add(target.parent)
        except OSError:
            pass

    for folder in candidate_dirs:
        try:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass


def _reset_offline_progress_if_changed(prev: Optional[dict[str, Any]], entry: dict[str, Any]) -> None:
    if prev is None:
        return
    if (
        prev.get("char_count") != entry.get("char_count")
        or prev.get("page_count") != entry.get("page_count")
    ):
        prog_key = f"offline:{entry.get('id')}"
        all_prog = _read_all_progress()
        if prog_key in all_prog:
            all_prog.pop(prog_key, None)
            _write_all_progress(all_prog)


def _upsert_offline_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Insert/replace an offline entry, cleaning up superseded files and progress."""
    entry_id = str(entry.get("id") or "")
    keep_paths = {str(p) for p in (entry.get("image_paths") or []) if p}
    if entry.get("media_path"):
        keep_paths.add(str(entry.get("media_path")))
    with _JSON_LOCK:
        existing_items = _read_list_json(_offline_index_path())
        prev = next((x for x in existing_items if x.get("id") == entry_id), None)
        if prev is not None:
            _remove_offline_assets(prev, keep_paths=keep_paths)
        items = [x for x in existing_items if x.get("id") != entry_id]
        items.insert(0, entry)
        _write_list_json(_offline_index_path(), items)
        _reset_offline_progress_if_changed(prev, entry)
    return entry


def _register_offline_gallery(entry_id: str, title: str, saved_paths: list[Path]) -> dict[str, Any]:
    rel_paths = [str(p.relative_to(paths.DATA_DIR)).replace("\\", "/") for p in saved_paths]
    preview_urls = [f"/api/gallery/file?path={quote(rp)}" for rp in rel_paths]
    entry = {
        "id": entry_id,
        "title": title,
        "image_paths": rel_paths,
        "preview_urls": preview_urls,
        "page_count": len(saved_paths),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return _upsert_offline_entry(entry)


def delete_offline_gallery(item_id: str) -> bool:
    key = str(item_id or "").strip()
    if not key:
        return False
    with _JSON_LOCK:
        items = _read_list_json(_offline_index_path())
        removed: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        for it in items:
            if str(it.get("id") or "") == key:
                removed.append(it)
            else:
                kept.append(it)
        if not removed:
            return False

        _write_list_json(_offline_index_path(), kept)

    for entry in removed:
        _remove_offline_assets(entry)
    return True


_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_SENSITIVE_HEADERS = {"cookie", "authorization", "proxy-authorization"}


def _host_in_domains(url: str, allowed_domains: Optional[list[str]]) -> bool:
    host = (urlsplit(str(url or "")).hostname or "").lower()
    if not host:
        return False
    for raw in allowed_domains or []:
        domain = str(raw or "").strip().lower().lstrip(".")
        if not domain:
            continue
        if host == domain or host.endswith(f".{domain}"):
            return True
    return False


def scope_headers_for_url(
    url: str,
    headers: Optional[dict[str, str]],
    allowed_domains: Optional[list[str]],
) -> dict[str, str]:
    """Attach plugin secrets only when the URL host is in the plugin allowlist."""
    base = dict(headers or {})
    if allowed_domains and _host_in_domains(url, allowed_domains):
        return base
    # Not allowlisted (or no allowlist known): strip credentials, keep generic UA.
    scoped = {k: v for k, v in base.items() if k.lower() not in _SENSITIVE_HEADERS}
    if not any(k.lower() == "user-agent" for k in scoped):
        scoped["User-Agent"] = _DEFAULT_UA
    return scoped


def _detect_image_ext(data: bytes, content_type: str, url: str) -> Optional[str]:
    """Validate downloaded bytes look like an image; return the file extension."""
    if not data:
        return None
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:2] == b"BM":
        return ".bmp"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"avif", b"avis"):
            return ".avif"
        if brand in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
            return ".heic"
    head = data[:256].lstrip().lower()
    if head.startswith((b"<!doctype", b"<html", b"<head", b"<?xml")):
        return None
    ctype = str(content_type or "").lower()
    if ctype.startswith("image/"):
        ext = Path(urlsplit(url).path).suffix.lower()
        if ext in _IMAGE_EXTS:
            return ext
        if "png" in ctype:
            return ".png"
        if "webp" in ctype:
            return ".webp"
        if "gif" in ctype:
            return ".gif"
        return ".jpg"
    return None


async def download_gallery_to_local(
    item_key: str,
    title: str,
    urls: list[str],
    headers: Optional[dict[str, str]] = None,
    proxy_url: Optional[str] = None,
    on_progress: Optional[Any] = None,
    allowed_domains: Optional[list[str]] = None,
    stats: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    clean_urls = [str(u or "").strip() for u in urls if str(u or "").strip()]
    if not clean_urls:
        raise ValueError("没有可下载的图片链接")

    folder = _private_galleries_dir() / _safe_folder_name(title)
    folder.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(6)
    saved: dict[int, Path] = {}
    total_count = len(clean_urls)
    done_count = 0
    failed_urls: list[str] = []

    async def _fetch_one(idx: int, url: str) -> None:
        nonlocal done_count
        async with sem:
            req_headers = scope_headers_for_url(url, headers, allowed_domains)
            saved_path: Optional[Path] = None
            for _attempt in range(2):
                try:
                    data, status, resp_headers = await net_guard.fetch_bytes_resilient(
                        url,
                        headers=req_headers,
                        idle_timeout=15.0,
                        max_retries=1,
                        validate_ssrf=True,
                        proxy_url=proxy_url,
                    )
                    if status < 200 or status >= 300 or not data:
                        continue
                    ext = _detect_image_ext(data, str(resp_headers.get("content-type") or ""), url)
                    if not ext:
                        # e.g. HTML anti-bot page returned with 200
                        continue
                    dest = folder / f"{idx:04d}{ext}"
                    dest.write_bytes(data)
                    saved_path = dest
                    break
                except asyncio.CancelledError:
                    raise
                except Exception:
                    continue
            if saved_path is not None:
                saved[idx] = saved_path
            else:
                failed_urls.append(url)
            done_count += 1
            if callable(on_progress):
                try:
                    on_progress(done_count, total_count)
                except Exception:
                    pass

    await asyncio.gather(*(_fetch_one(i, u) for i, u in enumerate(clean_urls, start=1)), return_exceptions=True)
    ordered = [saved[i] for i in sorted(saved.keys())]
    if isinstance(stats, dict):
        stats["downloaded"] = len(ordered)
        stats["failed"] = len(failed_urls)
        stats["total"] = total_count
        stats["failed_urls"] = list(failed_urls)
    if not ordered:
        try:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
        raise ValueError("图片下载全部失败或被目标站拦截（返回内容不是有效图片）")
    return _register_offline_gallery(item_key or folder.name, title or folder.name, ordered)


def import_cbz_bytes(title: str, cbz_bytes: bytes) -> dict[str, Any]:
    if not cbz_bytes:
        raise ValueError("CBZ 文件为空")
    folder = _private_galleries_dir() / _safe_folder_name(title or "cbz_import")
    folder.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    try:
        with zipfile.ZipFile(io.BytesIO(cbz_bytes), "r") as zf:
            members = sorted(
                (m for m in zf.infolist() if not m.is_dir() and Path(m.filename).suffix.lower() in _IMAGE_EXTS),
                key=lambda m: m.filename,
            )
            for idx, member in enumerate(members, start=1):
                ext = Path(member.filename).suffix.lower()
                dest = folder / f"{idx:04d}{ext}"
                dest.write_bytes(zf.read(member))
                saved.append(dest)
    except zipfile.BadZipFile as exc:
        raise ValueError("无效的 CBZ/ZIP 文件") from exc
    if not saved:
        raise ValueError("CBZ 中未找到有效图片")
    return _register_offline_gallery(folder.name, title or folder.name, saved)


# --- Private content isolated favorites ---

def _private_favorites_path() -> Path:
    return paths.RUNTIME_DIR / "private_favorites.json"


def load_private_favorites() -> list[dict[str, Any]]:
    items = _read_list_json(_private_favorites_path())
    items.sort(key=lambda x: str(x.get("saved_at") or ""), reverse=True)
    return items


def save_private_favorite(entry: dict[str, Any]) -> dict[str, Any]:
    source_id = str(entry.get("source_id") or "").strip()
    item_id = str(entry.get("item_id") or "").strip()
    if not source_id or not item_id:
        raise ValueError("source_id and item_id are required")
    pages = list(entry.get("pages") or [])
    record = {
        "source_id": source_id,
        "source_name": str(entry.get("source_name") or source_id),
        "item_id": item_id,
        "title": str(entry.get("title") or "未命名"),
        "author": str(entry.get("author") or ""),
        "cover": str(entry.get("cover") or ""),
        "kind": str(entry.get("kind") or "gallery"),
        "tags": list(entry.get("tags") or []),
        "pages": pages,
        "group": str(entry.get("group") or "默认"),
        "last_chapter_count": int(entry.get("last_chapter_count") if entry.get("last_chapter_count") is not None else len(pages)),
        "latest_chapter_title": str(entry.get("latest_chapter_title") or ""),
        "unread_updates": int(entry.get("unread_updates") or 0),
        "last_checked_at": str(entry.get("last_checked_at") or ""),
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
    }
    with _JSON_LOCK:
        items = [
            x
            for x in _read_list_json(_private_favorites_path())
            if not (x.get("source_id") == source_id and x.get("item_id") == item_id)
        ]
        items.insert(0, record)
        _write_list_json(_private_favorites_path(), items)
    return record


def delete_private_favorite(source_id: str, item_id: str) -> bool:
    with _JSON_LOCK:
        items = _read_list_json(_private_favorites_path())
        kept = [x for x in items if not (x.get("source_id") == source_id and x.get("item_id") == item_id)]
        if len(kept) == len(items):
            return False
        _write_list_json(_private_favorites_path(), kept)
        return True


def mark_private_favorite_read(source_id: str, item_id: str) -> bool:
    with _JSON_LOCK:
        items = _read_list_json(_private_favorites_path())
        found = False
        for item in items:
            if item.get("source_id") == source_id and item.get("item_id") == item_id:
                item["unread_updates"] = 0
                found = True
        if found:
            _write_list_json(_private_favorites_path(), items)
        return found


async def check_private_favorites_updates(invoke_fn: Any) -> dict[str, Any]:
    items = load_private_favorites()
    if not items:
        return {"checked": 0, "updated_count": 0, "items": []}

    sem = asyncio.Semaphore(4)
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated_count = 0

    async def _check_one(fav: dict[str, Any]) -> None:
        nonlocal updated_count
        async with sem:
            try:
                res = await asyncio.wait_for(
                    invoke_fn(str(fav.get("source_id") or ""), str(fav.get("item_id") or "")),
                    timeout=10.0,
                )
            except Exception:
                fav["last_checked_at"] = now_iso
                return

            if not isinstance(res, dict):
                fav["last_checked_at"] = now_iso
                return

            seq = res.get("episodes") or res.get("chapters") or res.get("pages") or []
            new_count = len(seq) if isinstance(seq, list) else 0
            old_count = int(fav.get("last_chapter_count") or 0)
            if old_count > 0 and new_count > old_count:
                diff = new_count - old_count
                fav["unread_updates"] = int(fav.get("unread_updates") or 0) + diff
                fav["last_chapter_count"] = new_count
                if isinstance(seq, list) and seq:
                    last_ep = seq[-1]
                    if isinstance(last_ep, dict) and last_ep.get("title"):
                        fav["latest_chapter_title"] = str(last_ep["title"])
                updated_count += 1
            elif old_count == 0 and new_count > 0:
                fav["last_chapter_count"] = new_count
            fav["last_checked_at"] = now_iso

    await asyncio.gather(*(_check_one(fav) for fav in items))
    updates_by_key = {
        (str(f.get("source_id") or ""), str(f.get("item_id") or "")): f
        for f in items
    }
    with _JSON_LOCK:
        latest = _read_list_json(_private_favorites_path())
        for cur in latest:
            k = (str(cur.get("source_id") or ""), str(cur.get("item_id") or ""))
            upd = updates_by_key.get(k)
            if upd is not None:
                cur["last_chapter_count"] = upd.get("last_chapter_count", cur.get("last_chapter_count", 0))
                cur["latest_chapter_title"] = upd.get("latest_chapter_title", cur.get("latest_chapter_title", ""))
                cur["unread_updates"] = upd.get("unread_updates", cur.get("unread_updates", 0))
                cur["last_checked_at"] = upd.get("last_checked_at", cur.get("last_checked_at", ""))
        _write_list_json(_private_favorites_path(), latest)
        latest.sort(key=lambda x: str(x.get("saved_at") or ""), reverse=True)
    return {"checked": len(items), "updated_count": updated_count, "items": latest}


def update_private_favorite_group(source_id: str, item_id: str, group: str) -> bool:
    with _JSON_LOCK:
        items = _read_list_json(_private_favorites_path())
        found = False
        clean_group = str(group or "").strip() or "默认"
        for item in items:
            if item.get("source_id") == source_id and item.get("item_id") == item_id:
                item["group"] = clean_group
                found = True
        if found:
            _write_list_json(_private_favorites_path(), items)
        return found


# --- Offline video / audio download ---

def _private_media_dir() -> Path:
    return paths.DATA_DIR / "private_media"


async def download_media_to_local(
    item_key: str,
    title: str,
    url: str,
    media_kind: str = "video",
    headers: Optional[dict[str, str]] = None,
    proxy_url: Optional[str] = None,
    allowed_domains: Optional[list[str]] = None,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> dict[str, Any]:
    clean_url = str(url or "").strip()
    net_guard.validate_external_url(clean_url)
    scoped_headers = scope_headers_for_url(clean_url, headers, allowed_domains)

    folder = _private_media_dir()
    folder.mkdir(parents=True, exist_ok=True)
    safe_stem = _stable_media_stem(title, item_key, media_kind)

    if ".m3u8" in clean_url.lower():
        ffmpeg_bin = ffmpeg_path() or shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise ValueError("离线下载 HLS (.m3u8) 需要本机安装 ffmpeg")
        dest = folder / f"{safe_stem}.mp4"
        cmd = [ffmpeg_bin, "-y"]
        if proxy_url:
            cmd.extend(["-http_proxy", proxy_url])
        if scoped_headers:
            header_lines = []
            for k, v in scoped_headers.items():
                hk = str(k or "").replace("\r", "").replace("\n", "").strip()
                hv = str(v or "").replace("\r", "").replace("\n", "").strip()
                if hk and hv:
                    header_lines.append(f"{hk}: {hv}\r\n")
            if header_lines:
                cmd.extend(["-headers", "".join(header_lines)])
        cmd.extend(["-i", clean_url, "-c", "copy", "-bsf:a", "aac_adtstoasc", str(dest)])
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=180.0)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise ValueError("HLS 视频下载超时") from exc
        if proc.returncode != 0 or not dest.is_file():
            err_tail = stderr_bytes.decode("utf-8", errors="replace")[-200:]
            raise ValueError(f"ffmpeg 下载失败: {err_tail}")
    else:
        known_exts = {".mp4", ".webm", ".mov", ".m4v", ".mp3", ".m4a", ".aac", ".ogg", ".wav", ".flac"}
        ext = Path(urlsplit(clean_url).path).suffix.lower()
        provisional = ext in known_exts
        dest = folder / f"{safe_stem}{ext if provisional else '.download'}"
        _size, resp_headers = await net_guard.download_file_resilient(
            clean_url,
            dest,
            headers=scoped_headers,
            idle_timeout=20.0,
            max_retries=4,
            validate_ssrf=True,
            proxy_url=proxy_url,
            max_bytes=512 * 1024 * 1024,
            progress_callback=progress_callback,
        )
        if not provisional:
            ctype = str(resp_headers.get("content-type") or "").lower()
            if "mpeg" in ctype or "mp3" in ctype:
                ext = ".mp3"
            elif "audio" in ctype or media_kind == "audio":
                ext = ".m4a"
            else:
                ext = ".mp4"
            final_dest = folder / f"{safe_stem}{ext}"
            dest.replace(final_dest)
            dest = final_dest

    rel_path = str(dest.relative_to(paths.DATA_DIR)).replace("\\", "/")
    media_url = f"/api/gallery/file?path={quote(rel_path)}"
    entry_id = item_key or safe_stem
    entry = {
        "id": entry_id,
        "title": title or safe_stem,
        "media_kind": "audio" if media_kind == "audio" else "video",
        "media_path": rel_path,
        "media_url": media_url,
        "image_paths": [],
        "preview_urls": [],
        "page_count": 0,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return _upsert_offline_entry(entry)


def save_offline_novel(
    item_key: str,
    title: str,
    content: str,
    author: str = "",
    chapter_count: int = 1,
) -> dict[str, Any]:
    clean_text = str(content or "").strip()
    if not clean_text:
        raise ValueError("小说正文内容为空，无法离线保存")

    folder = _private_media_dir()
    folder.mkdir(parents=True, exist_ok=True)
    safe_stem = _safe_folder_name(title or "novel")
    dest = folder / f"{safe_stem}.txt"

    header_lines = [title or safe_stem]
    if author:
        header_lines.append(f"作者：{author}")
    full_text = "\n".join(header_lines) + "\n\n" + clean_text + "\n"
    dest.write_text(full_text, encoding="utf-8")

    rel_path = str(dest.relative_to(paths.DATA_DIR)).replace("\\", "/")
    media_url = f"/api/gallery/file?path={quote(rel_path)}"
    entry_id = item_key or safe_stem
    entry = {
        "id": entry_id,
        "title": title or safe_stem,
        "media_kind": "novel",
        "media_path": rel_path,
        "media_url": media_url,
        "image_paths": [],
        "preview_urls": [],
        "page_count": max(1, int(chapter_count or 1)),
        "char_count": len(clean_text),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return _upsert_offline_entry(entry)


# --- Browsing history ---

def _private_history_path() -> Path:
    return paths.RUNTIME_DIR / "private_history.json"


def load_private_history() -> list[dict[str, Any]]:
    return _read_list_json(_private_history_path())


def record_private_history(entry: dict[str, Any]) -> dict[str, Any]:
    source_id = str(entry.get("source_id") or "").strip()
    item_id = str(entry.get("item_id") or "").strip()
    if not source_id or not item_id:
        raise ValueError("source_id and item_id are required")
    record = {
        "source_id": source_id,
        "source_name": str(entry.get("source_name") or source_id),
        "item_id": item_id,
        "title": str(entry.get("title") or "未命名"),
        "author": str(entry.get("author") or ""),
        "cover": str(entry.get("cover") or ""),
        "kind": str(entry.get("kind") or "gallery"),
        "tags": list(entry.get("tags") or []),
        "pages": list(entry.get("pages") or []),
        "viewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with _JSON_LOCK:
        items = [
            x
            for x in _read_list_json(_private_history_path())
            if not (x.get("source_id") == source_id and x.get("item_id") == item_id)
        ]
        items.insert(0, record)
        _write_list_json(_private_history_path(), items[:100])
    return record


def clear_private_history() -> None:
    _write_list_json(_private_history_path(), [])
