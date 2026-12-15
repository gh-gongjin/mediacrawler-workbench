# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""电子书书架、阅读器与下载路由（/api/ebooks）。"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
import httpx

from ..schemas.ebooks import (
    EbookAiAskRequest,
    EbookAiSummaryRequest,
    EbookBilingualExportRequest,
    EbookBookmarkCreate,
    EbookProgressUpdate,
    EbookScanRequest,
    EbookTranslateRequest,
    EbookUpdateRequest,
    EbookUrlDownloadRequest,
    OpdsSourceCreate,
)
from ..services import ebook_ai, ebook_bilingual_export, ebook_download, ebook_store, ebook_translate
from ..services.ebook_parser import detect_format

router = APIRouter(prefix="/ebooks", tags=["ebooks"])

_MIME_TYPES = {
    "epub": "application/epub+zip",
    "pdf": "application/pdf",
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
}


@router.get("")
async def list_ebooks(
    q: str = Query(default=""),
    format: str = Query(default=""),
    source_type: str = Query(default=""),
    read_status: str = Query(default=""),
    sort: str = Query(default="recent"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=40, ge=1, le=200),
):
    return await asyncio.to_thread(
        ebook_store.list_books,
        q=q,
        fmt=format,
        source_type=source_type,
        read_status=read_status,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.get("/search")
async def search_ebooks_online(
    q: str = Query(..., min_length=1, max_length=200),
    sources: str = Query(default=""),
    format: str = Query(default=""),
    lang: str = Query(default=""),
):
    source_ids = [s.strip() for s in sources.split(",") if s.strip()] if sources.strip() else None
    try:
        return await ebook_download.search_books_aggregated(
            q,
            source_ids=source_ids,
            fmt=format,
            lang=lang,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/preview")
async def preview_remote_ebook(
    request: Request,
    url: str = Query(..., min_length=1, max_length=2048),
    format: str = Query(default=""),
):
    """在线试读代理：转发远端电子书流并透传 Range 分片头，支持免下载先看内容。"""
    try:
        clean_url = ebook_download.validate_http_url(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    }
    range_header = request.headers.get("range")
    if range_header:
        req_headers["Range"] = range_header

    last_exc: Optional[Exception] = None
    for attempt in range(2):
        client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(connect=25.0, read=90.0, write=30.0, pool=10.0),
        )
        try:
            effective_url = await ebook_download.resolve_effective_url(client, clean_url, format)
            stream_ctx = client.stream("GET", effective_url, headers=req_headers)
            upstream = await stream_ctx.__aenter__()
            if upstream.status_code >= 400:
                status = upstream.status_code
                await stream_ctx.__aexit__(None, None, None)
                await client.aclose()
                raise HTTPException(status_code=502, detail=f"远端书源返回 HTTP {status}")

            media_type = _MIME_TYPES.get(
                format.strip().lower(),
                upstream.headers.get("content-type", "application/octet-stream"),
            )
            resp_headers: dict[str, str] = {}
            for h in ("content-length", "content-range", "accept-ranges"):
                val = upstream.headers.get(h)
                if val:
                    resp_headers[h] = val
            if "accept-ranges" not in resp_headers:
                resp_headers["accept-ranges"] = "bytes"

            async def body_iter(sc=stream_ctx, cl=client, up=upstream):
                try:
                    async for chunk in up.aiter_bytes(65536):
                        if chunk:
                            yield chunk
                finally:
                    await sc.__aexit__(None, None, None)
                    await cl.aclose()

            return StreamingResponse(
                body_iter(),
                status_code=upstream.status_code,
                media_type=media_type,
                headers=resp_headers,
            )
        except HTTPException:
            raise
        except Exception as exc:
            last_exc = exc
            await client.aclose()
            if attempt == 0:
                await asyncio.sleep(0.4)
                continue
    raise HTTPException(status_code=502, detail=f"试读加载失败: {last_exc}")


@router.get("/translate/capabilities")
async def get_translate_capabilities():
    return await asyncio.to_thread(ebook_translate.get_capabilities)


@router.post("/translate")
async def translate_ebook_texts(payload: EbookTranslateRequest):
    try:
        return await ebook_translate.translate_texts(
            payload.texts,
            source_lang=payload.source_lang,
            target_lang=payload.target_lang,
            engine=payload.engine,
            glossary=payload.glossary,
        )
    except ebook_translate.EbookTranslateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/downloads")
async def list_downloads(limit: int = Query(default=50, ge=1, le=200)):
    return {"items": await asyncio.to_thread(ebook_store.list_download_tasks, limit)}


@router.post("/download")
async def start_url_download(payload: EbookUrlDownloadRequest):
    try:
        task = ebook_download.enqueue_download(
            payload.url,
            title=payload.title or "",
            author=payload.author or "",
            cover_url=payload.cover_url or "",
            source_type=payload.source_type,
        )
        return {"task": task}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/downloads/{task_id}/retry")
async def retry_download(task_id: str):
    task = ebook_download.retry_download(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="下载任务不存在")
    return {"task": task}


@router.delete("/downloads/{task_id}")
async def delete_download(task_id: str):
    ok = ebook_download.cancel_download(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="下载任务不存在")
    return {"ok": True}


@router.get("/opds/sources")
async def list_opds_sources():
    return {"items": await asyncio.to_thread(ebook_store.list_opds_sources)}


@router.post("/opds/sources")
async def create_opds_source(payload: OpdsSourceCreate):
    try:
        ebook_download.validate_http_url(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    source = await asyncio.to_thread(
        ebook_store.add_opds_source,
        payload.name,
        payload.url,
        payload.username or "",
        payload.password or "",
    )
    return {"source": source}


@router.delete("/opds/sources/{source_id}")
async def remove_opds_source(source_id: str):
    ok = await asyncio.to_thread(ebook_store.delete_opds_source, source_id)
    if not ok:
        raise HTTPException(status_code=400, detail="无法删除内置书源或书源不存在")
    return {"ok": True}


@router.get("/opds/browse")
async def browse_opds(
    source_id: str = Query(...),
    url: Optional[str] = Query(default=None),
    q: str = Query(default=""),
):
    try:
        return await ebook_download.browse_opds(source_id=source_id, target_url=url, query=q)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"书源访问失败: {exc}") from exc


@router.post("/upload")
async def upload_ebook(
    request: Request,
    filename: str = Query(default="ebook.epub", min_length=1, max_length=260),
):
    safe_name = Path(filename).name
    fmt = detect_format(safe_name, request.headers.get("content-type"))
    if not fmt:
        raise HTTPException(status_code=400, detail="仅支持 EPUB / PDF / TXT / MD 格式")

    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            delete=False,
            suffix=Path(safe_name).suffix or f".{fmt}",
            dir=str(ebook_store.ebooks_root_dir()),
        ) as tmp:
            tmp_path = Path(tmp.name)
            async for chunk in request.stream():
                if chunk:
                    tmp.write(chunk)

        book, created = await asyncio.to_thread(
            ebook_store.ingest_file,
            tmp_path,
            original_filename=safe_name,
            source_type="local",
            copy_mode=False,
        )
        tmp_path = None
        return {"book": book, "created": created}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


@router.post("/scan")
async def scan_ebooks(payload: EbookScanRequest):
    try:
        result = await asyncio.to_thread(
            ebook_store.scan_directory,
            Path(payload.directory).expanduser().resolve(),
            payload.recursive,
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/bilingual-exports")
async def list_bilingual_exports(
    book_id: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
):
    items = await asyncio.to_thread(ebook_store.list_bilingual_export_jobs, book_id, limit)
    return {"items": items}


@router.get("/bilingual-exports/{job_id}")
async def get_bilingual_export(job_id: str):
    job = await asyncio.to_thread(ebook_store.get_bilingual_export_job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="导出任务不存在")
    return {"job": job}


@router.post("/bilingual-exports/{job_id}/cancel")
async def cancel_bilingual_export(job_id: str):
    job = ebook_bilingual_export.cancel_bilingual_export(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="导出任务不存在")
    return {"job": job}


@router.delete("/bilingual-exports/{job_id}")
async def delete_bilingual_export(job_id: str):
    ebook_bilingual_export.cancel_bilingual_export(job_id)
    ok = await asyncio.to_thread(ebook_store.delete_bilingual_export_job, job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="导出任务不存在")
    return {"ok": True}


@router.get("/bilingual-exports/{job_id}/download")
async def download_bilingual_export(job_id: str):
    job = await asyncio.to_thread(ebook_store.get_bilingual_export_job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="导出任务不存在")
    out_path = Path(job.get("output_path") or "")
    if job.get("status") != "completed" or not out_path.is_file():
        raise HTTPException(status_code=409, detail="双语 EPUB 尚未生成完成或文件不存在")
    filename = job.get("output_filename") or f"{job.get('title') or 'book'}-bilingual.epub"
    encoded_name = quote(filename)
    return FileResponse(
        str(out_path),
        media_type="application/epub+zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
    )


@router.post("/{book_id}/export-bilingual")
async def start_bilingual_export(book_id: str, payload: EbookBilingualExportRequest):
    try:
        job = ebook_bilingual_export.start_bilingual_export(
            book_id,
            source_lang=payload.source_lang,
            target_lang=payload.target_lang,
            engine=payload.engine,
            auto_ingest=payload.auto_ingest,
            glossary=payload.glossary,
        )
        return {"job": job}
    except ebook_translate.EbookTranslateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/{book_id}/ai/summary")
async def ai_summarize_ebook(book_id: str, payload: EbookAiSummaryRequest):
    try:
        return await ebook_ai.summarize_ebook(
            book_id,
            mode=payload.mode,
            content=payload.content,
        )
    except ebook_translate.EbookTranslateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/{book_id}/ai/ask")
async def ai_ask_ebook(book_id: str, payload: EbookAiAskRequest):
    try:
        return await ebook_ai.ask_ebook(
            book_id,
            payload.question,
            history=payload.history,
        )
    except ebook_translate.EbookTranslateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/{book_id}/enrich")
async def enrich_ebook_metadata(book_id: str):
    try:
        return await ebook_download.enrich_book_metadata(book_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{book_id}")
async def get_ebook(book_id: str):
    book = await asyncio.to_thread(ebook_store.get_book, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="电子书不存在")
    return {"book": book}


@router.patch("/{book_id}")
async def update_ebook(book_id: str, payload: EbookUpdateRequest):
    book = await asyncio.to_thread(
        ebook_store.update_book,
        book_id,
        payload.model_dump(exclude_unset=True),
    )
    if not book:
        raise HTTPException(status_code=404, detail="电子书不存在")
    return {"book": book}


@router.delete("/{book_id}")
async def delete_ebook(book_id: str):
    ok = await asyncio.to_thread(ebook_store.delete_book, book_id)
    if not ok:
        raise HTTPException(status_code=404, detail="电子书不存在")
    return {"ok": True}


@router.get("/{book_id}/cover")
async def get_ebook_cover(book_id: str):
    cover_path = await asyncio.to_thread(ebook_store.resolve_cover_file, book_id)
    if not cover_path:
        raise HTTPException(status_code=404, detail="封面不存在")
    return FileResponse(str(cover_path))


def _iter_file_range(path: Path, start: int, end: int, chunk_size: int = 65536):
    with path.open("rb") as fh:
        fh.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            data = fh.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@router.get("/{book_id}/file")
async def get_ebook_file(
    book_id: str,
    request: Request,
    download: int = Query(default=0),
):
    resolved = await asyncio.to_thread(ebook_store.resolve_book_file, book_id)
    if not resolved:
        raise HTTPException(status_code=404, detail="电子书文件不存在")
    file_path, book = resolved
    fmt = book["format"]
    media_type = _MIME_TYPES.get(fmt, "application/octet-stream")
    safe_title = (book["title"] or book_id).replace('"', "'")
    ext = file_path.suffix or f".{fmt}"
    dl_name = f"{safe_title}{ext}"
    disposition = "attachment" if download else "inline"
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(dl_name)}",
    }

    file_size = file_path.stat().st_size
    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        spec = range_header[6:].split(",", 1)[0].strip()
        if "-" in spec:
            start_s, end_s = spec.split("-", 1)
            try:
                if start_s == "":
                    length = int(end_s)
                    start = max(0, file_size - length)
                    end = file_size - 1
                else:
                    start = int(start_s)
                    end = int(end_s) if end_s else file_size - 1
                if start < 0 or end >= file_size or start > end:
                    return Response(
                        status_code=416,
                        headers={"Content-Range": f"bytes */{file_size}"},
                    )
                headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
                headers["Content-Length"] = str(end - start + 1)
                return StreamingResponse(
                    _iter_file_range(file_path, start, end),
                    status_code=206,
                    media_type=media_type,
                    headers=headers,
                )
            except ValueError:
                pass

    return FileResponse(str(file_path), media_type=media_type, headers=headers)


@router.put("/{book_id}/progress")
async def update_progress(book_id: str, payload: EbookProgressUpdate):
    book = await asyncio.to_thread(
        ebook_store.save_progress,
        book_id,
        cfi=payload.cfi,
        page=payload.page,
        scroll_offset=payload.scroll_offset,
        percent=payload.percent,
    )
    if not book:
        raise HTTPException(status_code=404, detail="电子书不存在")
    return {"book": book}


@router.get("/{book_id}/bookmarks")
async def list_bookmarks(book_id: str):
    return {"items": await asyncio.to_thread(ebook_store.list_bookmarks, book_id)}


@router.post("/{book_id}/bookmarks")
async def create_bookmark(book_id: str, payload: EbookBookmarkCreate):
    bm = await asyncio.to_thread(
        ebook_store.add_bookmark,
        book_id,
        location=payload.location,
        label=payload.label or "",
        excerpt=payload.excerpt or "",
        note=payload.note or "",
        color=payload.color or "amber",
    )
    if not bm:
        raise HTTPException(status_code=404, detail="电子书不存在")
    return {"bookmark": bm}


@router.delete("/{book_id}/bookmarks/{bookmark_id}")
async def remove_bookmark(book_id: str, bookmark_id: str):
    ok = await asyncio.to_thread(ebook_store.delete_bookmark, book_id, bookmark_id)
    if not ok:
        raise HTTPException(status_code=404, detail="书签不存在")
    return {"ok": True}
