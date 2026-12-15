# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""整本电子书翻译并导出为双语 EPUB 的后台任务服务。"""

from __future__ import annotations

import asyncio
import html
import logging
import posixpath
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup, Tag

from . import ebook_store, ebook_translate

logger = logging.getLogger(__name__)

_ACTIVE_TASKS: Dict[str, asyncio.Task[Any]] = {}
_CANCELLED_JOBS: set[str] = set()

_BLOCK_TAGS = ("p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "li")
_NESTED_BLOCK_SET = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "li", "table"}

_BILINGUAL_CSS = (
    ".mw-bilingual-tr {"
    "margin: 0.35em 0 0.9em 0;"
    "padding-left: 0.75em;"
    "border-left: 2px solid #9ca3af;"
    "color: #4b5563;"
    "font-size: 0.94em;"
    "line-height: 1.65;"
    "}"
)


class _JobCancelled(Exception):
    pass


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _is_translatable_text(text: str) -> bool:
    if len(text) < 2:
        return False
    return bool(re.search(r"[A-Za-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]", text))


def _extract_epub_spine_paths(zf: zipfile.ZipFile) -> List[str]:
    names = set(zf.namelist())
    opf_path: Optional[str] = None
    if "META-INF/container.xml" in names:
        try:
            c_root = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in c_root.iter():
                if _local_name(elem.tag) == "rootfile" and elem.attrib.get("full-path"):
                    opf_path = elem.attrib["full-path"]
                    break
        except Exception:
            opf_path = None

    if opf_path and opf_path in names:
        try:
            opf_root = ET.fromstring(zf.read(opf_path))
            opf_dir = posixpath.dirname(opf_path)
            manifest: Dict[str, Tuple[str, str]] = {}
            spine_ids: List[str] = []
            for elem in opf_root.iter():
                lname = _local_name(elem.tag)
                if lname == "item":
                    item_id = elem.attrib.get("id", "")
                    href = unquote(elem.attrib.get("href", ""))
                    mtype = elem.attrib.get("media-type", "").lower()
                    if item_id and href:
                        resolved = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
                        manifest[item_id] = (resolved, mtype)
                elif lname == "itemref":
                    idref = elem.attrib.get("idref", "")
                    if idref:
                        spine_ids.append(idref)
            result: List[str] = []
            for idref in spine_ids:
                if idref in manifest:
                    path_str, mtype = manifest[idref]
                    if path_str in names and (
                        "html" in mtype or path_str.lower().endswith((".xhtml", ".html", ".htm"))
                    ):
                        result.append(path_str)
            if result:
                return result
        except Exception:
            pass

    fallback = [
        n
        for n in sorted(names)
        if not n.startswith("__MACOSX/") and n.lower().endswith((".xhtml", ".html", ".htm"))
    ]
    return fallback


def _collect_translatable_elements(soup: BeautifulSoup) -> List[Tuple[Tag, str]]:
    items: List[Tuple[Tag, str]] = []
    body = soup.body or soup
    for el in body.find_all(_BLOCK_TAGS):
        if el.get("data-mw-tr"):
            continue
        if el.find(_NESTED_BLOCK_SET):
            continue
        text = " ".join(el.get_text(" ", strip=True).split())
        if not _is_translatable_text(text):
            continue
        items.append((el, text))
    return items


def _inject_bilingual_into_soup(
    soup: BeautifulSoup,
    elements: List[Tag],
    translations: List[str],
) -> None:
    head = soup.head
    if head is None:
        html_tag = soup.find("html")
        if html_tag is not None:
            head = soup.new_tag("head")
            html_tag.insert(0, head)
    if head is not None and not head.find("style", attrs={"id": "mw-bilingual-style"}):
        style_tag = soup.new_tag("style", id="mw-bilingual-style", type="text/css")
        style_tag.string = _BILINGUAL_CSS
        head.append(style_tag)

    for el, tr_text in zip(elements, translations):
        clean_tr = (tr_text or "").strip()
        if not clean_tr:
            continue
        if el.name == "li":
            tr_node = soup.new_tag("div")
            tr_node["class"] = "mw-bilingual-tr"
            tr_node["data-mw-tr"] = "1"
            tr_node.string = clean_tr
            el.append(tr_node)
        else:
            tr_node = soup.new_tag("p")
            tr_node["class"] = "mw-bilingual-tr"
            tr_node["data-mw-tr"] = "1"
            tr_node.string = clean_tr
            el.insert_after(tr_node)


def _check_cancelled(job_id: str) -> None:
    if job_id in _CANCELLED_JOBS:
        raise _JobCancelled()


async def _translate_segments_in_batches(
    job_id: str,
    texts: List[str],
    *,
    source_lang: str,
    target_lang: str,
    engine: str,
    done_before: int,
    total_segments: int,
    done_chapters: int,
    total_chapters: int,
    glossary: Optional[Dict[str, str]] = None,
    batch_size: int = 25,
) -> List[str]:
    if not texts:
        return []
    out: List[str] = []
    for start in range(0, len(texts), batch_size):
        _check_cancelled(job_id)
        chunk = texts[start : start + batch_size]
        res = await ebook_translate.translate_texts(
            chunk,
            source_lang=source_lang,
            target_lang=target_lang,
            engine=engine,
            glossary=glossary,
        )
        out.extend(res["translations"])
        done_now = done_before + len(out)
        pct = round(min(99.0, (done_now / max(1, total_segments)) * 100.0), 1)
        ebook_store.update_bilingual_export_job(
            job_id,
            done_segments=done_now,
            done_chapters=done_chapters,
            progress=pct,
        )
    return out


async def _build_bilingual_epub_from_epub(
    job_id: str,
    src_path: Path,
    out_path: Path,
    *,
    source_lang: str,
    target_lang: str,
    engine: str,
    glossary: Optional[Dict[str, str]] = None,
) -> None:
    def _scan_chapters() -> Tuple[List[str], Dict[str, Tuple[BeautifulSoup, List[Tuple[Tag, str]], bytes]]]:
        with zipfile.ZipFile(src_path, "r") as zf:
            spine = _extract_epub_spine_paths(zf)
            parsed: Dict[str, Tuple[BeautifulSoup, List[Tuple[Tag, str]], bytes]] = {}
            for sp in spine:
                raw = zf.read(sp)
                soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
                items = _collect_translatable_elements(soup)
                parsed[sp] = (soup, items, raw)
            return spine, parsed

    spine, parsed = await asyncio.to_thread(_scan_chapters)
    total_chapters = len(spine)
    total_segments = sum(len(parsed[sp][1]) for sp in spine)
    ebook_store.update_bilingual_export_job(
        job_id,
        status="running",
        total_chapters=total_chapters,
        total_segments=total_segments,
        done_chapters=0,
        done_segments=0,
        progress=0.0,
    )

    modified_bytes: Dict[str, bytes] = {}
    done_segments = 0
    for idx, sp in enumerate(spine):
        _check_cancelled(job_id)
        soup, items, raw = parsed[sp]
        if items:
            elements = [el for el, _ in items]
            texts = [txt for _, txt in items]
            translations = await _translate_segments_in_batches(
                job_id,
                texts,
                source_lang=source_lang,
                target_lang=target_lang,
                engine=engine,
                done_before=done_segments,
                total_segments=total_segments,
                done_chapters=idx,
                total_chapters=total_chapters,
                glossary=glossary,
            )
            done_segments += len(texts)
            _inject_bilingual_into_soup(soup, elements, translations)
            # 保留原有 XML 声明（若存在）
            raw_prefix = ""
            head_str = raw[:160].decode("utf-8", errors="ignore").lstrip()
            if head_str.startswith("<?xml"):
                end_decl = head_str.find("?>")
                if end_decl != -1:
                    raw_prefix = head_str[: end_decl + 2] + "\n"
            rendered = str(soup)
            if raw_prefix and not rendered.lstrip().startswith("<?xml"):
                rendered = raw_prefix + rendered
            modified_bytes[sp] = rendered.encode("utf-8")

        ebook_store.update_bilingual_export_job(
            job_id,
            done_chapters=idx + 1,
            done_segments=done_segments,
            progress=round(min(99.0, ((idx + 1) / max(1, total_chapters)) * 100.0), 1)
            if total_segments == 0
            else round(min(99.0, (done_segments / max(1, total_segments)) * 100.0), 1),
        )

    def _write_zip() -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(src_path, "r") as zin, zipfile.ZipFile(out_path, "w") as zout:
            infos = zin.infolist()
            # EPUB 规范要求 mimetype 必须第一个写入且不压缩
            mimetype_infos = [i for i in infos if i.filename == "mimetype"]
            other_infos = [i for i in infos if i.filename != "mimetype"]
            for info in mimetype_infos:
                zout.writestr("mimetype", zin.read("mimetype"), compress_type=zipfile.ZIP_STORED)
            for info in other_infos:
                data = modified_bytes.get(info.filename)
                if data is None:
                    data = zin.read(info.filename)
                zout.writestr(info.filename, data, compress_type=zipfile.ZIP_DEFLATED)

    await asyncio.to_thread(_write_zip)


async def _build_bilingual_epub_from_text(
    job_id: str,
    src_path: Path,
    out_path: Path,
    *,
    book_id: str,
    title: str,
    author: str,
    source_lang: str,
    target_lang: str,
    engine: str,
    glossary: Optional[Dict[str, str]] = None,
) -> None:
    def _read_paragraphs() -> List[str]:
        raw = src_path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        if "\ufffd" in text:
            try:
                text = raw.decode("gb18030")
            except Exception:
                pass
        blocks = [b.strip() for b in re.split(r"\r?\n\s*\r?\n", text) if b.strip()]
        if len(blocks) <= 1:
            blocks = [line.strip() for line in text.splitlines() if line.strip()]
        return [b for b in blocks if _is_translatable_text(b)]

    paragraphs = await asyncio.to_thread(_read_paragraphs)
    chunk_size = 60
    chapter_slices = [paragraphs[i : i + chunk_size] for i in range(0, len(paragraphs), chunk_size)] or [[]]
    total_chapters = len(chapter_slices)
    total_segments = len(paragraphs)

    ebook_store.update_bilingual_export_job(
        job_id,
        status="running",
        total_chapters=total_chapters,
        total_segments=total_segments,
        done_chapters=0,
        done_segments=0,
        progress=0.0,
    )

    chapter_files: List[Tuple[str, str, bytes]] = []
    done_segments = 0
    for idx, segs in enumerate(chapter_slices):
        _check_cancelled(job_id)
        if segs:
            translations = await _translate_segments_in_batches(
                job_id,
                segs,
                source_lang=source_lang,
                target_lang=target_lang,
                engine=engine,
                done_before=done_segments,
                total_segments=total_segments,
                done_chapters=idx,
                total_chapters=total_chapters,
                glossary=glossary,
            )
            done_segments += len(segs)
        else:
            translations = []

        body_parts: List[str] = [f"<h2>第 {idx + 1} 节</h2>"]
        for src_p, tr_p in zip(segs, translations):
            body_parts.append(f"<p>{html.escape(src_p)}</p>")
            if tr_p.strip():
                body_parts.append(f'<p class="mw-bilingual-tr" data-mw-tr="1">{html.escape(tr_p.strip())}</p>')

        xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml">\n'
            f"<head><title>{html.escape(title)} - 第 {idx + 1} 节</title>"
            f'<style id="mw-bilingual-style" type="text/css">{_BILINGUAL_CSS}</style></head>\n'
            f"<body>{''.join(body_parts)}</body>\n</html>"
        ).encode("utf-8")
        fname = f"chapter_{idx + 1:03d}.xhtml"
        chapter_files.append((fname, f"第 {idx + 1} 节", xhtml))
        ebook_store.update_bilingual_export_job(
            job_id,
            done_chapters=idx + 1,
            done_segments=done_segments,
            progress=round(min(99.0, ((idx + 1) / max(1, total_chapters)) * 100.0), 1),
        )

    def _write_new_epub() -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_items = "\n    ".join(
            f'<item id="chap{i}" href="{fn}" media-type="application/xhtml+xml"/>'
            for i, (fn, _, _) in enumerate(chapter_files, start=1)
        )
        spine_items = "\n    ".join(f'<itemref idref="chap{i}"/>' for i in range(1, len(chapter_files) + 1))
        nav_lis = "\n        ".join(
            f'<li><a href="{fn}">{html.escape(label)}</a></li>'
            for fn, label, _ in chapter_files
        )
        container_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            "<rootfiles>"
            '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>"
        ).encode("utf-8")
        opf_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">\n'
            '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
            f"    <dc:identifier id=\"bookid\">{html.escape(book_id)}</dc:identifier>\n"
            f"    <dc:title>{html.escape(title)} (双语)</dc:title>\n"
            f"    <dc:creator>{html.escape(author or 'Unknown')}</dc:creator>\n"
            f"    <dc:language>{html.escape(target_lang)}</dc:language>\n"
            "  </metadata>\n"
            "  <manifest>\n"
            '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
            f"    {manifest_items}\n"
            "  </manifest>\n"
            "  <spine>\n"
            f"    {spine_items}\n"
            "  </spine>\n"
            "</package>"
        ).encode("utf-8")
        nav_xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">\n'
            f"<head><title>{html.escape(title)}</title></head>\n"
            f'<body><nav epub:type="toc"><h1>目录</h1><ol>\n        {nav_lis}\n      </ol></nav></body>\n</html>'
        ).encode("utf-8")

        with zipfile.ZipFile(out_path, "w") as zout:
            zout.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
            zout.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
            zout.writestr("OEBPS/content.opf", opf_xml, compress_type=zipfile.ZIP_DEFLATED)
            zout.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
            for fn, _, data in chapter_files:
                zout.writestr(f"OEBPS/{fn}", data, compress_type=zipfile.ZIP_DEFLATED)

    await asyncio.to_thread(_write_new_epub)


async def _run_export_job(job_id: str) -> None:
    try:
        job = ebook_store.get_bilingual_export_job(job_id)
        if not job:
            return
        resolved = ebook_store.resolve_book_file(job["book_id"])
        if not resolved:
            ebook_store.update_bilingual_export_job(job_id, status="failed", error="本地电子书文件不存在")
            return
        src_path, book = resolved

        out_path = ebook_store.bilingual_exports_dir() / f"{job_id}.epub"
        fmt = (book.get("format") or "").lower()
        glossary = job.get("glossary") or None
        if fmt == "epub":
            await _build_bilingual_epub_from_epub(
                job_id,
                src_path,
                out_path,
                source_lang=job["source_lang"],
                target_lang=job["target_lang"],
                engine=job["engine"],
                glossary=glossary,
            )
        elif fmt in ("txt", "md"):
            await _build_bilingual_epub_from_text(
                job_id,
                src_path,
                out_path,
                book_id=book["id"],
                title=book["title"],
                author=book.get("author", ""),
                source_lang=job["source_lang"],
                target_lang=job["target_lang"],
                engine=job["engine"],
                glossary=glossary,
            )
        else:
            ebook_store.update_bilingual_export_job(
                job_id,
                status="failed",
                error=f"暂不支持将 {fmt.upper()} 格式整本导出为双语 EPUB",
            )
            return

        _check_cancelled(job_id)
        output_book_id = ""
        if job.get("auto_ingest", True):
            try:
                ingested, _created = await asyncio.to_thread(
                    ebook_store.ingest_file,
                    out_path,
                    original_filename=job.get("output_filename") or out_path.name,
                    source_type="local",
                    title_override=f"{book['title']} ({job['target_lang']}双语)",
                    author_override=book.get("author", ""),
                    copy_mode=True,
                )
                output_book_id = str(ingested["id"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("双语 EPUB 自动入库失败: %s", exc)

        ebook_store.update_bilingual_export_job(
            job_id,
            status="completed",
            progress=100.0,
            output_path=str(out_path),
            output_book_id=output_book_id,
        )
    except (_JobCancelled, asyncio.CancelledError):
        ebook_store.update_bilingual_export_job(job_id, status="cancelled", error="用户已取消导出")
    except ebook_translate.EbookTranslateError as exc:
        ebook_store.update_bilingual_export_job(job_id, status="failed", error=exc.message)
    except Exception as exc:  # noqa: BLE001
        logger.exception("整本双语 EPUB 导出失败: %s", exc)
        ebook_store.update_bilingual_export_job(job_id, status="failed", error=str(exc))
    finally:
        _ACTIVE_TASKS.pop(job_id, None)
        _CANCELLED_JOBS.discard(job_id)


def start_bilingual_export(
    book_id: str,
    *,
    source_lang: str = "auto",
    target_lang: str = "zh",
    engine: str = "auto",
    auto_ingest: bool = True,
    glossary: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    resolved = ebook_store.resolve_book_file(book_id)
    if not resolved:
        book = ebook_store.get_book(book_id)
        if not book:
            raise ebook_translate.EbookTranslateError("电子书不存在", status_code=404)
        raise ebook_translate.EbookTranslateError("电子书源文件不存在", status_code=404)
    src_path, book = resolved
    fmt = (book.get("format") or "").lower()
    if fmt not in ("epub", "txt", "md"):
        raise ebook_translate.EbookTranslateError(
            f"暂不支持将 {fmt.upper()} 格式整本导出为双语 EPUB（当前支持 EPUB / TXT / MD）",
            status_code=400,
        )
    if not src_path.is_file():
        raise ebook_translate.EbookTranslateError("电子书源文件不存在", status_code=404)

    # 预先校验翻译引擎是否可用，避免入队后立刻失败
    ebook_translate._resolve_engine(engine)

    safe_title = re.sub(r'[\\/:*?"<>|]+', "_", book["title"]).strip() or "book"
    out_filename = f"{safe_title} ({target_lang}双语).epub"
    job = ebook_store.create_bilingual_export_job(
        book_id,
        book["title"],
        source_lang=source_lang,
        target_lang=target_lang,
        engine=engine,
        output_filename=out_filename,
        auto_ingest=auto_ingest,
        glossary=glossary,
    )
    task = asyncio.create_task(_run_export_job(job["id"]))
    _ACTIVE_TASKS[job["id"]] = task
    return job


def cancel_bilingual_export(job_id: str) -> Optional[Dict[str, Any]]:
    job = ebook_store.get_bilingual_export_job(job_id)
    if not job:
        return None
    _CANCELLED_JOBS.add(job_id)
    task = _ACTIVE_TASKS.get(job_id)
    if task and not task.done():
        task.cancel()
    return ebook_store.update_bilingual_export_job(
        job_id,
        status="cancelled",
        error="用户已取消导出",
    )
