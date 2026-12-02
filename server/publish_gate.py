# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""发布总闸的判定口径（唯一事实源）。

发布功能**默认就是可用的**：用户装好、配好授权，重启服务就该能点发布。
把「能不能发布」交给一个必须在命令行里额外加的参数，等于让用户为内部的
验收纪律买单 —— ``run.py`` 与 ``api.services.publish.channels`` 都只从这里取结论，
避免两处各写一份判定后走偏。

只在需要「临时禁掉、避免误发」时关闸：``MW_PUBLISH_ENABLED=0``（或
``false`` / ``no`` / ``off``），或用 ``server/run.py --no-publish`` 启动。
"""

from __future__ import annotations

import os

# 只有这几个显式值才算关闭；未设置、空串、乱填都按「开启」处理。
DISABLED_VALUES = ("0", "false", "no", "off")


def gate_enabled(raw: "str | None" = None) -> bool:
    """发布总闸是否开启；``raw`` 为空时读 ``MW_PUBLISH_ENABLED``。"""
    value = os.getenv("MW_PUBLISH_ENABLED", "") if raw is None else raw
    return str(value or "").strip().lower() not in DISABLED_VALUES


__all__ = ["DISABLED_VALUES", "gate_enabled"]
