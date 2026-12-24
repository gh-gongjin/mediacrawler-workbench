# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""自动化流水线（Workflows）接口。"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services import workflows

router = APIRouter(prefix="/workflows", tags=["workflows"])


class WorkflowRuleCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    trigger: str = "crawl_completed"
    filter_platform: str = "all"
    filter_type: str = "all"
    filter_keyword: str = ""
    actions: List[str] = Field(min_length=1)
    collection_id: str = ""
    enabled: bool = True


class WorkflowRuleUpdateRequest(BaseModel):
    name: Optional[str] = None
    trigger: Optional[str] = None
    filter_platform: Optional[str] = None
    filter_type: Optional[str] = None
    filter_keyword: Optional[str] = None
    actions: Optional[List[str]] = None
    collection_id: Optional[str] = None
    enabled: Optional[bool] = None


@router.get("")
async def list_workflows():
    return {
        "rules": workflows.list_rules(),
        "runs": workflows.list_runs(),
        "presets": [
            {"id": pid, **pdata} for pid, pdata in workflows.PRESETS.items()
        ],
    }


@router.post("")
async def create_workflow(payload: WorkflowRuleCreateRequest):
    try:
        return workflows.create_rule(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/presets/{preset_id}")
async def create_workflow_from_preset(preset_id: str):
    try:
        return workflows.create_from_preset(preset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{rule_id}")
async def update_workflow(rule_id: str, payload: WorkflowRuleUpdateRequest):
    updated = workflows.update_rule(rule_id, payload.model_dump(exclude_unset=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="流水线规则不存在")
    return updated


@router.delete("/{rule_id}")
async def delete_workflow(rule_id: str):
    if not workflows.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="流水线规则不存在")
    return {"status": "ok", "id": rule_id}


@router.post("/{rule_id}/run")
async def run_workflow_now(rule_id: str, ignore_seen: bool = False):
    try:
        return await workflows.run_rule(rule_id, limit=10, ignore_seen=ignore_seen)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
