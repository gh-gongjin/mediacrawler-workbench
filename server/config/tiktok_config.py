# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""TikTok 采集配置。"""

TIKTOK_PROXY = ""
TIKTOK_TIMEOUT = 90
# 反爬用的 msToken；留空时从粘贴的 Cookie 里读，读不到交给 TikTokApi 自己生成
TIKTOK_MS_TOKEN = ""
TIKTOK_SPECIFIED_ID_LIST = []
TIKTOK_CREATOR_ID_LIST = []
