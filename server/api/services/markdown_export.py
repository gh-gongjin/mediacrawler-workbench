# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Markdown 文档转换与 Obsidian 友好导出（基于 microsoft/markitdown）。

- 懒加载 ``MarkItDown``，缺失或遇不支持格式时平滑回退到 ``trafilatura`` / 纯文本读取。
- 提供 ``allowed_roots`` 路径白名单校验，防止通过 HTTP 接口触发目录穿越读取任意本地文件。
- 支持单条素材渲染为带 YAML frontmatter 的 Markdown，以及多条素材打包为内存 ZIP。
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

_MARKITDOWN_INSTANCE: Any = None
_MARKITDOWN_FAILED = False
_SAFE_NAME_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff._-]+")
_DOC_SUFFIXES = frozenset({".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".html", ".htm", ".csv", ".txt", ".md"})


def markitdown_available() -> bool:
    try:
        import markitdown  # noqa: F401

        return True
    except Exception:
        return False


def _get_markitdown() -> Any:
    global _MARKITDOWN_INSTANCE, _MARKITDOWN_FAILED
    if _MARKITDOWN_INSTANCE is not None:
        return _MARKITDOWN_INSTANCE
    if _MARKITDOWN_FAILED:
        return None
    try:
        from markitdown import MarkItDown  # type: ignore[import-untyped]

        _MARKITDOWN_INSTANCE = MarkItDown()
        return _MARKITDOWN_INSTANCE
    except Exception:  # noqa: BLE001
        _MARKITDOWN_FAILED = True
        return None


def _ensure_within_roots(target: Path, allowed_roots: Tuple[Path, ...]) -> Path:
    resolved = target.expanduser().resolve(strict=False)
    for root in allowed_roots:
        root_resolved = root.expanduser().resolve(strict=False)
        try:
            resolved.relative_to(root_resolved)
            return resolved
        except ValueError:
            continue
    raise PermissionError(f"路径超出允许范围: {target}")


def convert_file_to_markdown(
    file_path: Path | str,
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> str:
    """将本地文件转换为 Markdown 文本。"""
    path = Path(file_path)
    if allowed_roots is not None:
        path = _ensure_within_roots(path, allowed_roots)
    if not path.is_file():
        raise FileNotFoundError(f"文件不存在: {path}")

    md_converter = _get_markitdown()
    if md_converter is not None:
        try:
            result = md_converter.convert(str(path))
            text = getattr(result, "text_content", None) or getattr(result, "markdown", None) or ""
            if str(text).strip():
                return str(text).strip()
        except Exception:  # noqa: BLE001 - 单格式失败走回退解析
            pass

    suffix = path.suffix.lower()
    raw_text = path.read_text(encoding="utf-8", errors="ignore")
    if suffix in (".html", ".htm"):
        try:
            import trafilatura  # type: ignore[import-untyped]

            extracted = trafilatura.extract(raw_text, output_format="markdown")
            if extracted:
                return extracted.strip()
        except Exception:
            pass
    return raw_text.strip()


def _yaml_escape(value: Any) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return '""'
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _read_adjacent_text(file_path_str: str) -> str:
    if not file_path_str:
        return ""
    path = Path(file_path_str)
    for cand in (path.with_suffix(".txt"), path.with_name(f"{path.stem}.zh.srt"), path.with_suffix(".srt")):
        try:
            if cand.is_file():
                content = cand.read_text(encoding="utf-8", errors="ignore").strip()
                if content:
                    return content
        except OSError:
            continue
    return ""


def render_material_markdown(item: Dict[str, Any], *, include_frontmatter: bool = True) -> str:
    """将单条素材渲染为 Obsidian 兼容的 Markdown 文档。"""
    title = str(item.get("title") or item.get("id") or "Untitled").strip()
    platform = str(item.get("platform") or "").strip()
    source = str(item.get("source") or "").strip()
    author = str(item.get("author") or item.get("nickname") or "").strip()
    url = str(item.get("url") or "").strip()
    published_at = str(item.get("published_at") or "").strip()
    raw_tags = item.get("tags") or []
    if isinstance(raw_tags, str):
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    elif isinstance(raw_tags, Iterable):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tags = []

    blocks: List[str] = []
    if include_frontmatter:
        fm = [
            "---",
            f"title: {_yaml_escape(title)}",
            f"platform: {_yaml_escape(platform)}",
            f"source: {_yaml_escape(source)}",
            f"author: {_yaml_escape(author)}",
            f"url: {_yaml_escape(url)}",
            f"published_at: {_yaml_escape(published_at)}",
        ]
        if tags:
            fm.append("tags:")
            for tag in tags:
                fm.append(f"  - {_yaml_escape(tag)}")
        else:
            fm.append("tags: []")
        fm.append("---")
        blocks.append("\n".join(fm))

    blocks.append(f"# {title}")
    meta_parts = [p for p in [f"平台: {platform}" if platform else "", f"作者: {author}" if author else "", f"来源: {source}" if source else ""] if p]
    if meta_parts:
        blocks.append("> " + " | ".join(meta_parts))
    if url:
        blocks.append(f"[原始链接]({url})")

    body_text = str(item.get("desc") or item.get("content") or item.get("text_content") or "").strip()
    if body_text:
        blocks.append("## 正文\n\n" + body_text)

    transcript = str(item.get("transcript") or "").strip()
    file_path = str(item.get("file_path") or item.get("local_path") or "").strip()
    if not transcript and file_path:
        transcript = _read_adjacent_text(file_path)
    if transcript:
        blocks.append("## 逐字稿 / 字幕\n\n" + transcript)

    if file_path:
        p = Path(file_path)
        if p.suffix.lower() in _DOC_SUFFIXES and p.is_file():
            try:
                converted = convert_file_to_markdown(p)
                if converted and converted != body_text:
                    blocks.append("## 文档内容\n\n" + converted)
            except Exception:
                pass

    return "\n\n".join(blocks).strip() + "\n"


def _safe_filename(item: Dict[str, Any], index: int) -> str:
    platform = _SAFE_NAME_RE.sub("_", str(item.get("platform") or "note")).strip("_") or "note"
    title = _SAFE_NAME_RE.sub("_", str(item.get("title") or "untitled")).strip("_")[:48] or "untitled"
    item_id = _SAFE_NAME_RE.sub("_", str(item.get("id") or item.get("doc_id") or index)).strip("_")[:24] or str(index)
    return f"{platform}_{title}_{item_id}.md"


def export_materials_zip(items: List[Dict[str, Any]]) -> bytes:
    """将多条素材导出为内存 ZIP 包（Obsidian 可直接解压导入）。"""
    buf = io.BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                continue
            name = _safe_filename(item, idx)
            if name in used_names:
                stem = name[:-3]
                name = f"{stem}_{idx}.md"
            used_names.add(name)
            zf.writestr(name, render_material_markdown(item))
    return buf.getvalue()
