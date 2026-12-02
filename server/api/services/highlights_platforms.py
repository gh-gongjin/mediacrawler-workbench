# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""高光出片的平台规格表。

出片规格、平台时长上限、物料字数上限都只在这里写一份：预览、自动选段、
渲染入参、物料校验全部读它，避免前端再抄一份尺寸后两边漂移。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

PLATFORMS: List[Dict[str, Any]] = [
    {
        "code": "douyin",
        "label": "抖音",
        "short": "9:16",
        "ratio": "v",
        "resolution": "1080x1920",
        "max_duration": 180,
        "max_title": 55,
        "max_tags": 5,
    },
    {
        "code": "wechat",
        "label": "视频号",
        "short": "9:16",
        "ratio": "v",
        "resolution": "1080x1920",
        "max_duration": 300,
        "max_title": 60,
        "max_tags": 10,
    },
    {
        "code": "xhs",
        "label": "小红书",
        "short": "3:4",
        "ratio": "v",
        "resolution": "1080x1440",
        "max_duration": 300,
        "max_title": 20,
        "max_tags": 10,
    },
    {
        "code": "bili",
        "label": "B站",
        "short": "16:9",
        "ratio": "h",
        "resolution": "1920x1080",
        "max_duration": 600,
        "max_title": 80,
        "max_tags": 10,
    },
    {
        "code": "shorts",
        "label": "Shorts",
        "short": "9:16",
        "ratio": "v",
        "resolution": "1080x1920",
        "max_duration": 180,
        "max_title": 100,
        "max_tags": 15,
    },
]

_BY_CODE: Dict[str, Dict[str, Any]] = {item["code"]: item for item in PLATFORMS}


class PlatformError(ValueError):
    pass


def list_platforms() -> List[Dict[str, Any]]:
    """返回副本：调用方随手改字段不会污染全局表。"""
    return [dict(item) for item in PLATFORMS]


def get_platform(code: str) -> Dict[str, Any]:
    spec = _BY_CODE.get(str(code or "").strip())
    if spec is None:
        raise PlatformError(f"不认识的发布平台：{code}")
    return dict(spec)


def normalize(codes: Any) -> List[str]:
    """去重并保持平台表顺序，未知平台直接拒绝。"""
    wanted = {str(item or "").strip() for item in (codes or [])}
    wanted.discard("")
    unknown = sorted(wanted - set(_BY_CODE))
    if unknown:
        raise PlatformError(f"不认识的发布平台：{'、'.join(unknown)}")
    return [item["code"] for item in PLATFORMS if item["code"] in wanted]


def spec_summary(codes: List[str]) -> str:
    """平台时长上限的一句话说明，用在自动选段规则下方。"""
    parts = []
    for code in codes:
        spec = _BY_CODE.get(code)
        if spec is None:
            continue
        parts.append(f"{spec['label']} ≤{spec['max_duration']}s")
    return " · ".join(parts)


def title_limit(codes: List[str]) -> Optional[int]:
    limits = [
        int(_BY_CODE[code]["max_title"])
        for code in codes
        if code in _BY_CODE and _BY_CODE[code].get("max_title")
    ]
    return min(limits) if limits else None
