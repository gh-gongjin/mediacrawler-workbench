# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Tag rule filtering and offline tag translation API endpoints."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..services import tag_filter

router = APIRouter(prefix="/tag-filter", tags=["tag-filter"])


class TagFilterConfigPayload(BaseModel):
    enabled: bool = True
    match_title: bool = True
    strong_enabled: bool = False
    rules: list[str] = Field(default_factory=list)
    strong_rules: list[str] = Field(default_factory=list)
    aliases: dict[str, list[str]] = Field(default_factory=dict)
    tag_translations: dict[str, str] = Field(default_factory=dict)


class TagFilterTestPayload(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    config: Optional[TagFilterConfigPayload] = None


class TagTranslatePayload(BaseModel):
    tags: list[str] = Field(default_factory=list)
    overrides: Optional[dict[str, str]] = None


@router.get("/config")
def get_tag_filter_config() -> dict[str, Any]:
    cfg = tag_filter.load_config()
    _, invalid_rules = tag_filter.compile_config(cfg)
    return {**cfg, "invalid_rules": invalid_rules}


@router.put("/config")
def update_tag_filter_config(body: TagFilterConfigPayload) -> dict[str, Any]:
    cfg = tag_filter.save_config(body.model_dump())
    _, invalid_rules = tag_filter.compile_config(cfg)
    return {**cfg, "invalid_rules": invalid_rules}


@router.post("/test")
def test_tag_filter(body: TagFilterTestPayload) -> dict[str, Any]:
    cfg = body.config.model_dump() if body.config is not None else None
    return tag_filter.filter_items(body.items, config=cfg)


@router.post("/translate")
def translate_tags_endpoint(body: TagTranslatePayload) -> dict[str, Any]:
    return {"items": tag_filter.translate_tags(body.tags, overrides=body.overrides)}
