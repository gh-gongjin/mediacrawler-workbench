# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""热榜适配器共用的请求头、数值格式化与异常类型。"""

from __future__ import annotations

import time
from typing import Optional

from api.schemas.discover import HotSourceStatus

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class HotAdapterError(Exception):
    """适配器按状态降级，不让单个平台把整页拖成 5xx。"""

    def __init__(self, status: HotSourceStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def now_ts() -> int:
    return int(time.time())


def clean_text(value: object) -> str:
    return str(value or "").strip()


def format_heat(value: Optional[int]) -> str:
    if value is None:
        return ""
    if value >= 100_000_000:
        return f"{value / 100_000_000:.1f}亿"
    if value >= 10_000:
        return f"{value / 10_000:.1f}万"
    return str(value)


def to_int(value: object) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None
