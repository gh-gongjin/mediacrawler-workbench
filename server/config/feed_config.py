# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# RSS 订阅源采集配置

# 代理地址，例如 "http://127.0.0.1:7897"。
# 留空时自动依次尝试环境变量（HTTPS_PROXY/HTTP_PROXY/ALL_PROXY）与 Windows 系统代理。
FEED_PROXY = ""

# 请求头里的客户端标识。订阅源公开可读，留一个能看出是谁在请求。
FEED_USER_AGENT = "media-workbench:0.1 (rss collector)"

# 两次请求之间的最小间隔（秒）。很多站点对高频请求会直接拒绝。
FEED_REQUEST_INTERVAL = 0.5

# 单次请求超时（秒）
FEED_TIMEOUT = 20

# 单个订阅源最多取多少条（命令行与网页端通常会被 CRAWLER_MAX_NOTES_COUNT 覆盖）
FEED_MAX_ENTRIES = 30

# 指定订阅源地址列表（由命令行参数填充）
FEED_SPECIFIED_ID_LIST = []

# 订阅源地址列表（由命令行参数填充）
FEED_CREATOR_ID_LIST = []
