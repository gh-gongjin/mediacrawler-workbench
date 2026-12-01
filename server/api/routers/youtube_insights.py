"""YouTube 增长诊断路由。

只对自己的频道生效，不做竞品抓取：竞品公开数据没有展现、CTR、留存，
拿不到漏斗就没法给出可信结论。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from ..schemas.youtube_insights import (
    YtInsightsStatus,
    YtOverview,
    YtReport,
    YtReportRequest,
    YtRetentionResponse,
    YtSyncRequest,
    YtSyncResponse,
)
from ..services import youtube_insights
from ..services.publish.base import PublishError

router = APIRouter(prefix="/youtube/insights", tags=["YouTube 增长诊断"])


def _raise(exc: Exception) -> None:
    if isinstance(exc, youtube_insights.InsightsError):
        raise HTTPException(
            status_code=400,
            detail={
                "message": exc.message,
                "detail": exc.detail,
                "code": getattr(exc, "code", "insights_error"),
            },
        ) from exc
    if isinstance(exc, PublishError):
        raise HTTPException(
            status_code=400,
            detail={"message": exc.message, "detail": exc.detail, "code": "publish_error"},
        ) from exc
    raise exc


@router.get("/status", response_model=YtInsightsStatus)
def insights_status() -> Dict[str, Any]:
    try:
        return youtube_insights.status()
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/sync", response_model=YtSyncResponse)
async def insights_sync(body: YtSyncRequest) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(youtube_insights.sync, body.days, body.limit)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/overview", response_model=YtOverview)
async def insights_overview(days: int = 90) -> Dict[str, Any]:
    days = max(7, min(int(days), 365))
    try:
        return await asyncio.to_thread(youtube_insights.overview, days)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/report", response_model=YtReport)
async def insights_report(body: YtReportRequest) -> Dict[str, Any]:
    try:
        return await youtube_insights.report(body.days, body.locale, body.force)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/videos/{video_id}/retention", response_model=YtRetentionResponse)
async def insights_retention(video_id: str) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(youtube_insights.retention, video_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}
