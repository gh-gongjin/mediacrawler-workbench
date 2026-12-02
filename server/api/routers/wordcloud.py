# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Comment word cloud: word frequency and related comments over locally saved data."""

from fastapi import APIRouter, HTTPException, Query

from ..services import wordcloud_stats as wc

router = APIRouter(prefix="/wordcloud", tags=["wordcloud"])


def _run_window(run_id: str, platform: str):
    window = wc.window_from_run(run_id)
    if window is None:
        raise HTTPException(status_code=404, detail="采集批次不存在")
    since, until, run_platform = window
    return since, until, platform or run_platform


@router.get("/stats")
def get_wordcloud_stats(
    platform: str = "",
    run_id: str = "",
    since: str = "",
    until: str = "",
    include_sub: bool = False,
    top: int = Query(200, ge=10, le=500),
):
    if run_id:
        since, until, platform = _run_window(run_id, platform)
    return wc.wordcloud_stats(
        platform=platform.strip(),
        since=since or None,
        until=until or None,
        include_sub=include_sub,
        top=top,
    )


@router.get("/related")
def get_related_comments(
    word: str = Query(..., min_length=1),
    platform: str = "",
    run_id: str = "",
    since: str = "",
    until: str = "",
    include_sub: bool = False,
    limit: int = Query(10, ge=1, le=50),
):
    if run_id:
        since, until, platform = _run_window(run_id, platform)
    return wc.related_comments(
        word,
        platform=platform.strip(),
        since=since or None,
        until=until or None,
        include_sub=include_sub,
        limit=limit,
    )
