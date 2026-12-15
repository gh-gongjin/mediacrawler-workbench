# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网页内容提取接口：先预览正文，确认后再落库进素材库。"""

from __future__ import annotations

from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..services import content_extract
from ..services.content_extract import ContentExtractError

router = APIRouter(prefix="/content", tags=["content"])


class ContentExtractRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    render_js: Literal["auto", "always", "never"] = "auto"
    force: bool = False


class ContentDiscoverRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    render_js: Literal["auto", "always", "never"] = "auto"
    limit: int = Field(120, ge=1, le=200)


class ContentBatchSaveRequest(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=30)
    render_js: Literal["auto", "always", "never"] = "auto"


class ContentExtractOut(BaseModel):
    url: str
    title: str
    author: str
    published_at: int
    markdown: str
    excerpt: str
    images: list[str]
    videos: list[str]
    embeds: list[str]
    word_count: int
    elapsed: float
    notice: str
    rendered_by: str = "static"


class ContentSaveOut(BaseModel):
    article_id: str
    title: str
    images_saved: int
    videos_saved: int
    media_failed: int
    notice: str
    record_path: str


class ContentSavedItem(BaseModel):
    article_id: str
    title: str
    author: str
    url: str
    host: str
    saved_at: int
    word_count: int
    image_count: int
    video_count: int
    cover: str


class ContentSavedListOut(BaseModel):
    items: list[ContentSavedItem]
    total: int


class ContentSavedOut(ContentSavedItem):
    markdown: str
    excerpt: str
    published_at: int
    notice: str
    images: list[str]
    videos: list[str]


@router.post("/extract")
def extract_content(payload: ContentExtractRequest) -> ContentExtractOut:
    try:
        result = content_extract.extract_page(
            content_extract.assert_public_url(payload.url),
            render_js=payload.render_js,
            force=payload.force,
        )
    except ContentExtractError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ContentExtractOut(
        url=result.url,
        title=result.title,
        author=result.author,
        published_at=result.published_at,
        markdown=result.markdown,
        excerpt=result.excerpt,
        images=result.images,
        videos=result.videos,
        embeds=result.embeds,
        word_count=result.word_count,
        elapsed=result.elapsed,
        notice=result.notice,
        rendered_by=result.rendered_by,
    )


@router.post("/save")
def save_content(payload: ContentExtractRequest) -> ContentSaveOut:
    try:
        summary = content_extract.save_article(
            content_extract.assert_public_url(payload.url),
            render_js=payload.render_js,
            force=payload.force,
        )
    except ContentExtractError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ContentSaveOut(**summary)


@router.post("/discover")
def discover_content_links(payload: ContentDiscoverRequest) -> dict:
    try:
        return content_extract.discover_links(
            content_extract.assert_public_url(payload.url),
            render_js=payload.render_js,
            limit=payload.limit,
        )
    except ContentExtractError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/batch-save")
def batch_save_content(payload: ContentBatchSaveRequest) -> dict:
    return content_extract.batch_save(payload.urls, render_js=payload.render_js)


@router.get("/recent")
def recent_content(limit: int = Query(6, ge=1, le=30)) -> ContentSavedListOut:
    """最近提取记录：只含保存进素材库的文章，仅预览未保存的不算。"""
    return ContentSavedListOut(**content_extract.list_saved(limit))


@router.get("/saved/{article_id}")
def saved_content(article_id: str) -> ContentSavedOut:
    detail = content_extract.get_saved(article_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="记录不存在或已被删除")
    return ContentSavedOut(**detail)


@router.delete("/saved/{article_id}")
def delete_saved_content(article_id: str) -> dict:
    if not content_extract.delete_saved(article_id):
        raise HTTPException(status_code=404, detail="记录不存在或已被删除")
    return {"ok": True, "article_id": article_id}


@router.get("/saved/{article_id}/export")
def export_saved_content(
    article_id: str,
    format: Literal["md", "zip"] = Query("md"),
) -> Response:
    exported = (
        content_extract.export_saved_zip(article_id)
        if format == "zip"
        else content_extract.export_saved_markdown(article_id)
    )
    if exported is None:
        raise HTTPException(status_code=404, detail="记录不存在或已被删除")
    filename, data = exported
    media_type = "application/zip" if format == "zip" else "text/markdown; charset=utf-8"
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
    }
    return Response(content=data, media_type=media_type, headers=headers)
