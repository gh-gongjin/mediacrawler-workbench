# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""创作者模式断点续采的共享设置与边界过滤。

抖音 / 小红书 / B站 / 微博的创作者列表都是「最新在前」的流式分页，
这里统一三件事：
1. ``creator_scope_settings``——非续采时按档位（latest/all/since）换算上限与日期下界；
2. ``creator_resume_settings``——续采时的方向、边界、上限（latest 重试只补剩余条数）；
3. ``within_resume``——一条作品落在边界的哪一侧，同秒兄弟归 newer。
"""

from __future__ import annotations

from datetime import datetime
from typing import Tuple

import config
from tools import utils


def _since_epoch(platform: str) -> int:
    raw_date = str(getattr(config, "CRAWLER_CREATOR_SINCE_DATE", "") or "").strip()
    try:
        return int(datetime.strptime(raw_date, "%Y-%m-%d").timestamp())
    except ValueError as exc:
        raise ValueError(
            f"Invalid creator since date {raw_date!r}; expected YYYY-MM-DD"
        ) from exc


def creator_scope_settings(platform: str) -> Tuple[str, int, int]:
    """Return (scope, latest max_count, since epoch) for creator mode."""
    scope = str(getattr(config, "CRAWLER_CREATOR_SCOPE", "latest") or "latest").strip().lower()
    if scope not in {"latest", "all", "since"}:
        utils.logger.warning(f"[{platform}] Unknown creator scope {scope!r}, falling back to latest")
        scope = "latest"

    max_count = 0
    published_after = 0
    if scope == "latest":
        max_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT or 0))
    elif scope == "since":
        published_after = _since_epoch(platform)
    return scope, max_count, published_after


def creator_resume_settings(platform: str) -> Tuple[str, int, str, int, int]:
    """Return (resume, boundary, boundary_id, max_count, published_after) for resume mode.

    The cap and lower bound follow the scope of the original run: a "latest"
    retry only needs the works it has not reached yet (the caller passes the
    remaining count), an "all" retry is uncapped, and a "since" retry stops at
    the original date instead of walking past it.
    """
    resume = str(getattr(config, "CRAWLER_CREATOR_RESUME", "") or "").strip().lower()
    if not resume:
        return "", 0, "", 0, 0
    if resume not in {"newer", "older"}:
        raise ValueError(
            f"Invalid creator resume direction {resume!r}; expected newer or older"
        )
    try:
        boundary = int(getattr(config, "CRAWLER_CREATOR_BOUNDARY", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid creator resume boundary") from exc
    if boundary <= 0:
        raise ValueError("Creator resume requires a positive boundary timestamp")
    boundary_id = str(getattr(config, "CRAWLER_CREATOR_BOUNDARY_ID", "") or "").strip()

    scope = str(getattr(config, "CRAWLER_CREATOR_SCOPE", "latest") or "latest").strip().lower()
    if scope not in {"latest", "all", "since"}:
        scope = "latest"
    max_count = 0
    published_after = 0
    if scope == "latest":
        max_count = max(1, int(config.CRAWLER_MAX_NOTES_COUNT or 0))
    elif scope == "since":
        published_after = _since_epoch(platform)
    return resume, boundary, boundary_id, max_count, published_after


def within_resume(
    created: int,
    item_id: str,
    resume: str,
    boundary: int,
    boundary_id: str = "",
    published_after: int = 0,
) -> bool:
    """Whether an item falls on the requested side of the local resume point.

    The boundary itself is excluded. Same-second siblings go to ``newer`` so a
    batch uploaded within one second is not skipped by either direction.
    ``published_after`` is an optional lower bound used when resuming an older
    scan of a date-scoped run.
    """
    if created <= 0:
        return False
    if resume == "newer":
        if created > boundary:
            return True
        return created == boundary and (not boundary_id or str(item_id) != boundary_id)
    if published_after > 0 and created < published_after:
        return False
    return created < boundary


def checkpoint_allowed(creator_count: int, resume: str) -> bool:
    """Only a single-creator run that is not a "newer" top-up may write checkpoints."""
    return creator_count == 1 and resume != "newer"
