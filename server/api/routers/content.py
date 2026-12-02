# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网页内容提取接口：先预览正文，确认后再落库进素材库。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..services import content_extract
from ..services.content_extract import ContentExtractError

router = APIRouter(prefix="/content", tags=["content"])


class ContentExtractRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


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
        result = content_extract.extract_page(content_extract.assert_public_url(payload.url))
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
    )


@router.post("/save")
def save_content(payload: ContentExtractRequest) -> ContentSaveOut:
    try:
        summary = content_extract.save_article(content_extract.assert_public_url(payload.url))
    except ContentExtractError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ContentSaveOut(**summary)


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
