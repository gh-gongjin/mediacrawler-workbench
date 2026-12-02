# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Auto tracking settings and runtime state."""

from fastapi import APIRouter, HTTPException

from ..schemas import AutoTrackingState, AutoTrackingUpdate
from ..services import auto_tracking

router = APIRouter(prefix="/tracking", tags=["tracking"])


@router.get("", response_model=AutoTrackingState)
async def get_auto_tracking():
    """Current auto tracking settings, selection and scheduler state."""
    return auto_tracking.snapshot()


@router.put("", response_model=AutoTrackingState)
async def update_auto_tracking(payload: AutoTrackingUpdate):
    """Replace settings and the tracked creator selection."""
    try:
        return auto_tracking.update_tracking(
            payload.settings.model_dump(),
            [(item.platform.value, item.creator_id) for item in payload.creators],
            payload.platform_scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
