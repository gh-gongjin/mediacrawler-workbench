# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""电子书格式识别、元数据解析与封面提取（零重型原生依赖）。"""

from __future__ import annotations

import hashlib
import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple
from xml.etree import ElementTree as ET


SUPPORTED_EBOOK_EXTS = {".epub", ".pdf", ".txt", ".md", ".markdown"}

_EXT_TO_FORMAT = {
    ".epub": "epub",
    ".pdf": "pdf",
    ".txt": "txt",
    ".md": "md",
    ".markdown": "md",
}

_CONTENT_TYPE_TO_FORMAT = {
    "application/epub+zip": "epub",
    "application/pdf": "pdf",
    "text/plain": "txt",
    "text/markdown": "md",
}

_MAX_COVER_BYTES = 8 * 1024 * 1024


@dataclass
class ParsedEbookMeta:
    format: str
    title: str
    author: str = ""
    publisher: str = ""
    description: str = ""
    language: str = ""
    cover_bytes: Optional[bytes] = None
    cover_ext: str = ".jpg"


def detect_format(filename: str, content_type: Optional[str] = None) -> Optional[str]:
    ext = Path(filename or "").suffix.lower()
    if ext in _EXT_TO_FORMAT:
        return _EXT_TO_FORMAT[ext]
    if content_type:
        ct = content_type.split(";", 1)[0].strip().lower()
        return _CONTENT_TYPE_TO_FORMAT.get(ct)
    return None


def validate_magic_bytes(file_path: Path, fmt: str) -> bool:
    """校验电子书文件头，防止伪造后缀文件入库。"""
    try:
        with file_path.open("rb") as fh:
            head = fh.read(16)
    except OSError:
        return False
    if fmt == "epub":
        return head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06")
    if fmt == "pdf":
        return b"%PDF-" in head or head.lstrip().startswith(b"%PDF-")
    if fmt in ("txt", "md"):
        return b"\x00" not in head
    return False


def sha256_file(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _first_text(root: ET.Element, name: str) -> str:
    for elem in root.iter():
        if _local_name(elem.tag) == name and elem.text:
            val = elem.text.strip()
            if val:
                return val
    return ""


def _guess_image_ext(href: str, data: bytes) -> str:
    lower = href.lower()
    for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        if lower.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"RIFF") and b"WEBP" in data[:16]:
        return ".webp"
    if data.startswith(b"GIF8"):
        return ".gif"
    return ".jpg"


def _parse_epub(file_path: Path, fallback_title: str) -> ParsedEbookMeta:
    meta = ParsedEbookMeta(format="epub", title=fallback_title)
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = set(zf.namelist())
            opf_path = ""
            if "META-INF/container.xml" in names:
                c_xml = ET.fromstring(zf.read("META-INF/container.xml"))
                for elem in c_xml.iter():
                    if _local_name(elem.tag) == "rootfile":
                        full_path = elem.attrib.get("full-path", "").strip()
                        if full_path and full_path in names:
                            opf_path = full_path
                            break
            if not opf_path:
                for n in sorted(names):
                    if n.lower().endswith(".opf"):
                        opf_path = n
                        break
            if not opf_path:
                return meta

            opf_dir = posixpath.dirname(opf_path)
            opf_root = ET.fromstring(zf.read(opf_path))

            title = _first_text(opf_root, "title")
            if title:
                meta.title = title
            meta.author = _first_text(opf_root, "creator")
            meta.publisher = _first_text(opf_root, "publisher")
            meta.description = re.sub(r"<[^>]+>", "", _first_text(opf_root, "description")).strip()
            meta.language = _first_text(opf_root, "language")

            # 查找封面：1) <meta name="cover" content="id"/> 2) manifest item properties="cover-image" 3) id/href 含 cover 的图片
            cover_id = ""
            for elem in opf_root.iter():
                if _local_name(elem.tag) == "meta" and elem.attrib.get("name", "").lower() == "cover":
                    cover_id = elem.attrib.get("content", "").strip()
                    if cover_id:
                        break

            manifest_items = []
            for elem in opf_root.iter():
                if _local_name(elem.tag) == "item":
                    manifest_items.append(elem.attrib)

            cover_href = ""
            for item in manifest_items:
                props = item.get("properties", "")
                if "cover-image" in props.split():
                    cover_href = item.get("href", "")
                    break
            if not cover_href and cover_id:
                for item in manifest_items:
                    if item.get("id") == cover_id and item.get("media-type", "").startswith("image/"):
                        cover_href = item.get("href", "")
                        break
            if not cover_href:
                for item in manifest_items:
                    mt = item.get("media-type", "")
                    iid = item.get("id", "").lower()
                    href = item.get("href", "").lower()
                    if mt.startswith("image/") and ("cover" in iid or "cover" in href):
                        cover_href = item.get("href", "")
                        break

            if cover_href:
                resolved = posixpath.normpath(posixpath.join(opf_dir, cover_href)) if opf_dir else cover_href
                if resolved in names:
                    raw = zf.read(resolved)
                    if 0 < len(raw) <= _MAX_COVER_BYTES:
                        meta.cover_bytes = raw
                        meta.cover_ext = _guess_image_ext(resolved, raw)
    except Exception:
        pass
    return meta


def _decode_pdf_literal(raw: bytes) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="ignore").strip()
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="ignore").strip()
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return ""


def _parse_pdf(file_path: Path, fallback_title: str) -> ParsedEbookMeta:
    meta = ParsedEbookMeta(format="pdf", title=fallback_title)
    try:
        # 仅读取前 64KB 与末尾 64KB 寻找常见的 /Title /Author 字典字段
        size = file_path.stat().st_size
        with file_path.open("rb") as fh:
            head = fh.read(min(size, 65536))
            tail = b""
            if size > 65536:
                fh.seek(max(0, size - 65536))
                tail = fh.read(65536)
        blob = head + b"\n" + tail
        for key, attr in ((b"/Title", "title"), (b"/Author", "author")):
            m = re.search(key + rb"\s*\(([^)]{1,400})\)", blob)
            if m:
                val = _decode_pdf_literal(m.group(1))
                if val and len(val) >= 2:
                    setattr(meta, attr, val)
    except Exception:
        pass
    return meta


def _parse_text(file_path: Path, fmt: str, fallback_title: str) -> ParsedEbookMeta:
    meta = ParsedEbookMeta(format=fmt, title=fallback_title)
    try:
        raw = file_path.read_bytes()[:4096]
        text = ""
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            text = raw.decode("utf-8", errors="ignore")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if fmt == "md" and lines and lines[0].startswith("#"):
            heading = lines[0].lstrip("#").strip()
            if heading:
                meta.title = heading[:200]
        if lines:
            preview = " ".join(lines[:5])[:240]
            meta.description = preview
    except Exception:
        pass
    return meta


def parse_ebook_metadata(file_path: Path, fmt: str, original_filename: str = "") -> ParsedEbookMeta:
    fallback_title = Path(original_filename or file_path.name).stem or "未命名电子书"
    if fmt == "epub":
        return _parse_epub(file_path, fallback_title)
    if fmt == "pdf":
        return _parse_pdf(file_path, fallback_title)
    return _parse_text(file_path, fmt, fallback_title)
