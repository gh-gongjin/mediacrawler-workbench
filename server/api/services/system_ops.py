# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""系统健康、存储运维、配置备份迁移与全局检索服务。"""

from __future__ import annotations

import io
import json
import os
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import paths

BACKUP_FILES = (
    "creator_favorites.json",
    "auto_tracking.json",
    "keyword_radar.json",
    "library_collections.json",
    "library_tags.json",
    "library_local_imports.json",
    "workflows.json",
    "video_site_watchlist.json",
    "live_patrol.json",
    "hidden_materials.json",
    "content_favorites.json",
)

_CLEANABLE_PATTERNS = (
    "search_preview_*.json",
    "homefeed_preview_*.json",
    "creator_skip_*.json",
    "*.tmp",
)


def _dir_size(root: Path, max_files: int = 10000) -> Tuple[int, int]:
    total = 0
    count = 0
    if not root.exists():
        return 0, 0
    for dirpath, _, filenames in os.walk(root):
        for fname in filenames:
            count += 1
            if count > max_files:
                return total, count
            try:
                total += (Path(dirpath) / fname).stat().st_size
            except OSError:
                pass
    return total, count


def _cleanable_files() -> List[Path]:
    rt = paths.RUNTIME_DIR
    if not rt.exists():
        return []
    found: List[Path] = []
    seen: set[Path] = set()
    for pattern in _CLEANABLE_PATTERNS:
        for p in rt.glob(pattern):
            if p.is_file() and p not in seen:
                seen.add(p)
                found.append(p)
    return found


def get_system_health() -> Dict[str, Any]:
    from .cdp_browser_detector import detect_sidecar_binaries

    tools = detect_sidecar_binaries()
    data_bytes, data_files = _dir_size(paths.DATA_DIR)
    runtime_bytes, runtime_files = _dir_size(paths.RUNTIME_DIR)
    temp_files = _cleanable_files()
    temp_bytes = 0
    for p in temp_files:
        try:
            temp_bytes += p.stat().st_size
        except OSError:
            pass

    backup_present = [name for name in BACKUP_FILES if (paths.RUNTIME_DIR / name).is_file()]
    return {
        "tools": tools,
        "storage": {
            "data_dir": str(paths.DATA_DIR),
            "data_bytes": data_bytes,
            "data_files": data_files,
            "runtime_dir": str(paths.RUNTIME_DIR),
            "runtime_bytes": runtime_bytes,
            "runtime_files": runtime_files,
            "cleanable_files": len(temp_files),
            "cleanable_bytes": temp_bytes,
        },
        "backup_files": backup_present,
    }


def cleanup_temp_files() -> Dict[str, int]:
    removed = 0
    freed = 0
    for p in _cleanable_files():
        try:
            size = p.stat().st_size
            p.unlink()
            removed += 1
            freed += size
        except OSError:
            pass
    return {"removed_files": removed, "freed_bytes": freed}


def export_backup_zip() -> Tuple[str, bytes]:
    buf = io.BytesIO()
    included: List[str] = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in BACKUP_FILES:
            src = paths.RUNTIME_DIR / name
            if src.is_file():
                zf.write(src, arcname=name)
                included.append(name)
        manifest = {
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "files": included,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    filename = f"shiliu_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    return filename, buf.getvalue()


def restore_backup_zip(raw_bytes: bytes) -> Dict[str, Any]:
    allowed = set(BACKUP_FILES)
    restored: List[str] = []
    skipped: List[str] = []
    paths.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        for info in zf.infolist():
            name = Path(info.filename).name
            if info.is_dir() or info.filename != name or name not in allowed:
                if info.filename != "manifest.json":
                    skipped.append(info.filename)
                continue
            data = zf.read(info.filename)
            json.loads(data.decode("utf-8"))  # 校验 JSON 合法性
            dest = paths.RUNTIME_DIR / name
            tmp = dest.with_name(name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, dest)
            restored.append(name)
    return {"restored": restored, "skipped": skipped}


def global_search(query: str, limit: int = 30) -> Dict[str, Any]:
    q = (query or "").strip().lower()
    if not q:
        return {"query": "", "total": 0, "items": []}

    words = [w for w in q.split() if w]
    hits: List[Dict[str, Any]] = []

    def _hit(text: str) -> bool:
        low = text.lower()
        return all(w in low for w in words)

    # 1. 素材库
    try:
        from ..routers.library import collect_materials

        for m in collect_materials():
            hay = " ".join(
                str(m.get(k) or "")
                for k in ("title", "author", "desc", "excerpt", "summary", "subtitle_text", "platform_label")
            )
            if _hit(hay):
                hits.append(
                    {
                        "id": str(m.get("id") or ""),
                        "kind": "material",
                        "tab": "library",
                        "title": str(m.get("title") or "未命名素材"),
                        "subtitle": f"{m.get('platform_label') or m.get('source')} · {m.get('author') or ''}".strip(" ·"),
                        "url": str(m.get("url") or ""),
                    }
                )
    except Exception:
        pass

    # 2. 网页文章
    try:
        from . import content_extract

        for art in content_extract.list_saved(limit=100).get("items") or []:
            hay = f"{art.get('title') or ''} {art.get('author') or ''} {art.get('host') or ''}"
            if _hit(hay):
                hits.append(
                    {
                        "id": str(art.get("article_id") or ""),
                        "kind": "article",
                        "tab": "web",
                        "title": str(art.get("title") or ""),
                        "subtitle": f"网页文章 · {art.get('host') or ''}",
                        "url": str(art.get("url") or ""),
                    }
                )
    except Exception:
        pass

    # 3. 收藏创作者
    try:
        from . import creator_favorites

        for fav in creator_favorites.load_favorites():
            hay = f"{fav.get('nickname') or ''} {fav.get('creator_id') or ''} {' '.join(fav.get('tags') or [])}"
            if _hit(hay):
                hits.append(
                    {
                        "id": f"{fav.get('platform')}:{fav.get('creator_id')}",
                        "kind": "creator",
                        "tab": "crawl",
                        "title": str(fav.get("nickname") or fav.get("creator_id") or ""),
                        "subtitle": f"收藏创作者 · {fav.get('platform') or ''}",
                        "url": str(fav.get("source") or ""),
                    }
                )
    except Exception:
        pass

    # 4. 知识库选题池
    try:
        from . import knowledge_store

        for kp in knowledge_store.list_pool():
            hay = f"{kp.get('title') or ''} {kp.get('hook') or ''} {kp.get('creator') or ''}"
            if _hit(hay):
                hits.append(
                    {
                        "id": str(kp.get("id") or ""),
                        "kind": "knowledge",
                        "tab": "knowledge",
                        "title": str(kp.get("title") or ""),
                        "subtitle": f"知识库选题 · {kp.get('creator') or ''}".strip(" ·"),
                        "url": "",
                    }
                )
    except Exception:
        pass

    # 5. 电子书
    try:
        from . import ebook_store

        for bk in ebook_store.list_books(page=1, page_size=200).get("items") or []:
            hay = f"{bk.get('title') or ''} {bk.get('author') or ''} {bk.get('summary') or ''}"
            if _hit(hay):
                hits.append(
                    {
                        "id": str(bk.get("id") or ""),
                        "kind": "ebook",
                        "tab": "ebooks",
                        "title": str(bk.get("title") or ""),
                        "subtitle": f"电子书 · {bk.get('author') or ''}".strip(" ·"),
                        "url": "",
                    }
                )
    except Exception:
        pass

    return {"query": query, "total": len(hits), "items": hits[:limit]}


def generate_recreate_script(material: Dict[str, Any], style: str = "spoken") -> Dict[str, Any]:
    """根据素材标题/正文/字幕生成可直接用于口播配音的二创脚本。"""
    title = str(material.get("title") or "").strip() or "未命名主题"
    raw_body = " ".join(
        str(material.get(k) or "").strip()
        for k in ("subtitle_text", "summary", "excerpt", "desc")
        if str(material.get(k) or "").strip()
    )
    if not raw_body:
        raw_body = title

    # 尝试调用已配置的 LLM；未配置时优雅退回本地结构化口播模板
    script_text = ""
    used_llm = False
    try:
        from . import model_settings

        cfg = model_settings.resolve_settings()
        if cfg and cfg.get("api_key") and cfg.get("base_url") and cfg.get("model"):
            import requests

            style_hint = {
                "spoken": "60秒短视频口播脚本（包含：开头3秒强钩子、3个核心干货要点、结尾互动引导，口语化自然断句）",
                "summary": "结构化知识拆解（包含：核心结论、关键论据、实操建议）",
                "thread": "社交媒体图文短文案（包含：吸睛标题、分段要点、话题标签）",
            }.get(style, "短视频口播脚本")
            resp = requests.post(
                f"{str(cfg['base_url']).rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {cfg['api_key']}"},
                json={
                    "model": cfg["model"],
                    "messages": [
                        {
                            "role": "system",
                            "content": f"你是资深新媒体内容编导，请把给定素材改写为{style_hint}，直接输出可用正文。",
                        },
                        {
                            "role": "user",
                            "content": f"标题：{title}\n\n素材内容：\n{raw_body[:3000]}",
                        },
                    ],
                    "temperature": 0.7,
                },
                timeout=30,
            )
            if resp.status_code == 200:
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                content = str((choice.get("message") or {}).get("content") or "").strip()
                if content:
                    script_text = content
                    used_llm = True
    except Exception:
        pass

    if not script_text:
        snippet = raw_body[:400].strip()
        if style == "thread":
            script_text = f"【{title}】\n\n核心亮点整理：\n{snippet}\n\n你对这个话题怎么看？欢迎在评论区聊聊。"
        else:
            script_text = (
                f"你是不是也关注过「{title}」？今天用一分钟带你理清重点。\n\n"
                f"{snippet}\n\n"
                f"如果觉得这条分享对你有帮助，记得点赞收藏，我们下期接着聊。"
            )

    return {
        "id": str(material.get("id") or ""),
        "title": title,
        "style": style,
        "used_llm": used_llm,
        "script": script_text,
        "char_count": len(script_text),
    }
