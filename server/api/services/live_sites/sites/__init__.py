# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""各平台直播适配器（docs/10 §5.1：一平台一文件）。

只有**真跑到媒体首字节**的平台才注册进 ``SiteRegistry``；未验证的平台不注册，
``GET /api/live/platforms`` 如实给 ``implemented=false``。
"""

from __future__ import annotations

__all__ = ["bilibili", "kuaishou"]
