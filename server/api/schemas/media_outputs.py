# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""「提取内容」入口的轻量汇总：只回答已有几份产出，用来点亮入口小圆点。"""

from __future__ import annotations

from pydantic import BaseModel


class MediaOutputsSummary(BaseModel):
    audio: int = 0
    text: int = 0
    subtitles: int = 0
    tts: int = 0
