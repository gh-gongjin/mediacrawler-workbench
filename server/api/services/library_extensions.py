# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""素材库 5 项扩展能力：重复检测与空间分析、本地文件夹纳管、自定义合集、智能打标、批量导出与入知识库。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from paths import RUNTIME_DIR

from . import knowledge_store

_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
_AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
_SUPPORTED_EXTS = _VIDEO_EXTS | _AUDIO_EXTS | _IMAGE_EXTS

_TOPIC_KEYWORDS = {
    "AI": ("ai", "gpt", "llm", "大模型", "人工智能", "aigc", "sora", "deepseek", "claude"),
    "教程": ("教程", "指南", "入门", "实战", "教学", "手把手", "保姆级", "怎么"),
    "剪辑": ("剪辑", "特效", "转场", "调色", "配音", "字幕", "混剪", "pr", "剪映"),
    "测评": ("测评", "评测", "对比", "开箱", "体验", "横评", "值不值得"),
    "带货": ("种草", "好物", "同款", "推荐", "必买", "清单", "性价比"),
    "财经": ("财经", "股市", "基金", "宏观", "商业", "副业", "变现", "赚钱"),
}
_HASHTAG_RE = re.compile(r"#([\w\u4e00-\u9fff-]{2,20})")


def _local_imports_path() -> Path:
    return RUNTIME_DIR / "library_local_imports.json"


def _collections_path() -> Path:
    return RUNTIME_DIR / "library_collections.json"


def _tags_path() -> Path:
    return RUNTIME_DIR / "library_tags.json"


def _read_json(path: Path, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ------------------------------------------------------------------ 1. 重复检测与空间分析


def scan_duplicates_and_space(materials: List[Dict[str, Any]]) -> Dict[str, Any]:
    space_by_source: Dict[str, Dict[str, int]] = {}
    by_url: Dict[str, List[Dict[str, Any]]] = {}
    by_title: Dict[tuple, List[Dict[str, Any]]] = {}

    for item in materials:
        src = str(item.get("source") or "other")
        fsize = int(item.get("size") or 0) if isinstance(item.get("size"), int) else 0
        bucket = space_by_source.setdefault(src, {"count": 0, "bytes": 0})
        bucket["count"] += 1
        if item.get("local") and fsize > 0:
            bucket["bytes"] += fsize

        url = str(item.get("url") or "").strip().split("#", 1)[0]
        if url:
            by_url.setdefault(url, []).append(item)

        title = re.sub(r"\s+", " ", str(item.get("title") or "").strip().lower())
        if title and len(title) >= 4:
            mtype = str(item.get("type") or "")
            by_title.setdefault((title, mtype, fsize // 10240 if fsize > 0 else 0), []).append(item)

    groups: List[Dict[str, Any]] = []
    seen_group_ids: set[tuple[str, ...]] = set()
    reclaimable_bytes = 0

    def _add_group(key: str, reason: str, items: List[Dict[str, Any]]) -> None:
        nonlocal reclaimable_bytes
        if len(items) < 2:
            return
        ordered = sorted(
            items,
            key=lambda x: (
                bool(x.get("local")),
                int(x.get("collected_at") or 0),
                int(x.get("size") or 0),
            ),
            reverse=True,
        )
        sig = tuple(sorted(str(x.get("id") or "") for x in ordered))
        if sig in seen_group_ids:
            return
        seen_group_ids.add(sig)
        dup_bytes = sum(
            int(x.get("size") or 0)
            for x in ordered[1:]
            if isinstance(x.get("size"), int) and x.get("local")
        )
        reclaimable_bytes += dup_bytes
        groups.append(
            {
                "key": key,
                "reason": reason,
                "reclaimable_bytes": dup_bytes,
                "items": [
                    {
                        "id": str(x.get("id") or ""),
                        "title": str(x.get("title") or ""),
                        "source": str(x.get("source") or ""),
                        "platform_label": str(x.get("platform_label") or ""),
                        "local": bool(x.get("local")),
                        "size": int(x.get("size") or 0) if isinstance(x.get("size"), int) else 0,
                        "collected_at": int(x.get("collected_at") or 0),
                    }
                    for x in ordered
                ],
            }
        )

    for url, items in by_url.items():
        _add_group(f"url:{url}", "相同源链接", items)
    for (title, mtype, _), items in by_title.items():
        _add_group(f"title:{title}:{mtype}", "相同标题与体积", items)

    groups.sort(key=lambda g: (g["reclaimable_bytes"], len(g["items"])), reverse=True)
    return {
        "groups": groups[:100],
        "total_groups": len(groups),
        "reclaimable_bytes": reclaimable_bytes,
        "space_by_source": space_by_source,
    }


# ------------------------------------------------------------------ 2. 本地媒体纳管导入


def _media_type_for_ext(ext: str) -> str:
    ext = ext.lower()
    if ext in _VIDEO_EXTS:
        return "video"
    if ext in _AUDIO_EXTS:
        return "audio"
    return "gallery"


def load_local_import_records() -> List[Dict[str, Any]]:
    raw = _read_json(_local_imports_path(), [])
    return [item for item in raw if isinstance(item, dict) and item.get("id")]


def get_local_import_materials() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for rec in load_local_import_records():
        p = Path(str(rec.get("abs_path") or ""))
        exists = p.is_file()
        size = p.stat().st_size if exists else int(rec.get("size") or 0)
        out.append(
            {
                "id": str(rec["id"]),
                "source": "local",
                "platform": "local",
                "platform_label": "本地导入",
                "type": str(rec.get("type") or "video"),
                "title": str(rec.get("title") or p.stem),
                "author": "本地文件",
                "creator_hash": "",
                "cover": "",
                "url": "",
                "local": exists,
                "local_path": str(p),
                "batch_id": "local_import",
                "batch_label": "本地纳管",
                "size": size,
                "published_at": int(rec.get("collected_at") or 0),
                "collected_at": int(rec.get("collected_at") or 0),
                "stats": {"likes": 0, "comments": 0, "shares": 0},
                "ref": {"kind": "local_import", "id": str(rec["id"])},
            }
        )
    return out


def import_local_paths(paths: List[str], tags: Optional[List[str]] = None) -> Dict[str, Any]:
    existing = load_local_import_records()
    by_abs = {str(item.get("abs_path") or ""): item for item in existing}
    added = 0
    skipped = 0
    errors: List[str] = []
    imported_ids: List[str] = []

    candidates: List[Path] = []
    for raw in paths:
        p = Path(str(raw or "").strip())
        if not str(p):
            continue
        if not p.exists():
            errors.append(f"路径不存在：{raw}")
            continue
        if p.is_file():
            if p.suffix.lower() in _SUPPORTED_EXTS:
                candidates.append(p)
            else:
                skipped += 1
        elif p.is_dir():
            for child in p.rglob("*"):
                if child.is_file() and child.suffix.lower() in _SUPPORTED_EXTS:
                    candidates.append(child)
                    if len(candidates) >= 200:
                        break
        if len(candidates) >= 200:
            break

    now = int(time.time())
    for file_path in candidates:
        abs_str = str(file_path.resolve())
        if abs_str in by_abs:
            skipped += 1
            continue
        item_id = "local_imp:" + hashlib.sha1(abs_str.encode("utf-8")).hexdigest()[:12]
        stat = file_path.stat()
        rec = {
            "id": item_id,
            "title": file_path.stem[:160],
            "abs_path": abs_str,
            "type": _media_type_for_ext(file_path.suffix),
            "size": int(stat.st_size),
            "collected_at": int(stat.st_mtime or now),
        }
        existing.insert(0, rec)
        by_abs[abs_str] = rec
        imported_ids.append(item_id)
        added += 1

    if added > 0:
        _write_json(_local_imports_path(), existing[:2000])
        if tags:
            cleaned = [t.strip()[:24] for t in tags if t and t.strip()]
            if cleaned:
                tag_map = load_tags_map()
                for iid in imported_ids:
                    tag_map[iid] = list(dict.fromkeys([*(tag_map.get(iid) or []), *cleaned]))
                _write_json(_tags_path(), tag_map)

    return {"added": added, "skipped": skipped, "errors": errors, "ids": imported_ids}


def remove_local_import(item_id: str) -> bool:
    existing = load_local_import_records()
    remaining = [item for item in existing if str(item.get("id")) != item_id]
    if len(remaining) == len(existing):
        return False
    _write_json(_local_imports_path(), remaining)
    return True


# ------------------------------------------------------------------ 3. 自定义素材夹 / 项目合集


def list_collections() -> List[Dict[str, Any]]:
    raw = _read_json(_collections_path(), [])
    return [c for c in raw if isinstance(c, dict) and c.get("id")]


def create_collection(name: str) -> Dict[str, Any]:
    clean = (name or "").strip()[:60]
    if not clean:
        raise ValueError("合集名称不能为空")
    cols = list_collections()
    col = {
        "id": f"col_{uuid.uuid4().hex[:10]}",
        "name": clean,
        "item_ids": [],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    cols.insert(0, col)
    _write_json(_collections_path(), cols[:100])
    return col


def delete_collection(col_id: str) -> bool:
    cols = list_collections()
    remaining = [c for c in cols if c.get("id") != col_id]
    if len(remaining) == len(cols):
        return False
    _write_json(_collections_path(), remaining)
    return True


def update_collection_items(col_id: str, item_ids: List[str], action: str = "add") -> Optional[Dict[str, Any]]:
    cols = list_collections()
    for col in cols:
        if col.get("id") != col_id:
            continue
        cur = [str(x) for x in (col.get("item_ids") or []) if str(x)]
        if action == "remove":
            drop = set(item_ids)
            col["item_ids"] = [x for x in cur if x not in drop]
        else:
            seen = set(cur)
            for x in item_ids:
                if x and x not in seen:
                    seen.add(x)
                    cur.append(x)
            col["item_ids"] = cur
        _write_json(_collections_path(), cols)
        return col
    return None


def collection_item_id_set(col_id: str) -> set[str]:
    for col in list_collections():
        if col.get("id") == col_id:
            return {str(x) for x in (col.get("item_ids") or []) if str(x)}
    return set()


# ------------------------------------------------------------------ 4. 智能自动打标 & 手动标签


def load_tags_map() -> Dict[str, List[str]]:
    raw = _read_json(_tags_path(), {})
    if not isinstance(raw, dict):
        return {}
    return {
        str(k): [str(t) for t in v if str(t).strip()]
        for k, v in raw.items()
        if isinstance(v, list)
    }


def set_item_tags(item_ids: List[str], tags: List[str]) -> Dict[str, List[str]]:
    cleaned = list(dict.fromkeys(str(t).strip()[:24] for t in tags if str(t).strip()))[:10]
    tag_map = load_tags_map()
    for iid in item_ids:
        if cleaned:
            tag_map[iid] = cleaned
        else:
            tag_map.pop(iid, None)
    _write_json(_tags_path(), tag_map)
    return {iid: tag_map.get(iid, []) for iid in item_ids}


def auto_tag_materials(materials: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    tag_map = load_tags_map()
    updated: Dict[str, List[str]] = {}
    for item in materials:
        iid = str(item.get("id") or "")
        if not iid:
            continue
        text = " ".join(
            str(item.get(k) or "")
            for k in ("title", "desc", "excerpt", "summary")
        )
        lowered = text.lower()
        tags = list(tag_map.get(iid) or [])

        for m in _HASHTAG_RE.findall(text):
            if m not in tags:
                tags.append(m[:20])
            if len(tags) >= 8:
                break

        for topic, kws in _TOPIC_KEYWORDS.items():
            if any(kw in lowered for kw in kws) and topic not in tags:
                tags.append(topic)

        dur = item.get("duration") or (
            float(item["duration_ms"]) / 1000.0 if item.get("duration_ms") else 0
        )
        if item.get("type") == "video" and dur:
            dtag = "短视频" if float(dur) <= 90 else "长视频"
            if dtag not in tags:
                tags.append(dtag)

        tags = tags[:8]
        tag_map[iid] = tags
        updated[iid] = tags

    _write_json(_tags_path(), tag_map)
    return updated


# ------------------------------------------------------------------ 5. 批量导出 ZIP & 批量入知识库


def build_export_zip(materials: List[Dict[str, Any]], resolve_path_fn) -> tuple[str, bytes]:
    buf = io.BytesIO()
    manifest: List[Dict[str, Any]] = []
    total_bytes = 0
    max_total = 500 * 1024 * 1024

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, item in enumerate(materials[:50], start=1):
            entry_meta = {
                "id": item.get("id"),
                "title": item.get("title"),
                "source": item.get("source"),
                "platform": item.get("platform"),
                "author": item.get("author"),
                "url": item.get("url"),
                "tags": item.get("tags") or [],
            }
            local_path = str(item.get("local_path") or "").strip()
            if item.get("local") and local_path:
                abs_path = Path(local_path) if Path(local_path).is_absolute() else resolve_path_fn(local_path)
                if abs_path and abs_path.is_file():
                    fsize = abs_path.stat().st_size
                    if fsize <= 200 * 1024 * 1024 and total_bytes + fsize <= max_total:
                        arcname = f"files/{idx:02d}_{abs_path.name}"
                        zf.write(abs_path, arcname=arcname)
                        entry_meta["exported_file"] = arcname
                        total_bytes += fsize
            manifest.append(entry_meta)
        zf.writestr("metadata.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

    filename = f"materials_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    return filename, buf.getvalue()


def archive_to_knowledge_pool(materials: List[Dict[str, Any]]) -> Dict[str, Any]:
    added = 0
    for item in materials:
        title = str(item.get("title") or "").strip() or str(item.get("id") or "未命名素材")
        hook = str(item.get("excerpt") or item.get("desc") or "").strip()[:200]
        knowledge_store.upsert_pool(
            {
                "title": title[:200],
                "creator": str(item.get("author") or "")[:100],
                "platform": str(item.get("platform") or item.get("source") or ""),
                "hook": hook,
                "status": "todo",
                "refs": [
                    {
                        "material_id": str(item.get("id") or ""),
                        "url": str(item.get("url") or ""),
                        "local_path": str(item.get("local_path") or ""),
                    }
                ],
            }
        )
        added += 1
    return {"added": added}
