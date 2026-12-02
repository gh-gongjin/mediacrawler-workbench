# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""头条采集异常：把页面/接口失败翻译成调用方看得懂的几类。"""

from __future__ import annotations


class ToutiaoError(Exception):
    """头条采集失败（基类）"""


class ToutiaoFetchError(ToutiaoError):
    """接口或页面读取失败：超时、非 200、响应不是 JSON"""


class ToutiaoAuthError(ToutiaoFetchError):
    """登录态缺失或被拒绝（401/403）"""


class ToutiaoPageError(ToutiaoFetchError):
    """页面能打开，但结构不符（缺少正文或内嵌数据）"""
