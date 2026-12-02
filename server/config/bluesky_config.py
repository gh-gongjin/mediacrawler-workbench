# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# Bluesky 采集配置
import os

# 代理地址，例如 "http://127.0.0.1:7897"。
# 留空时自动依次尝试环境变量（HTTPS_PROXY/HTTP_PROXY/ALL_PROXY）与 Windows 系统代理。
BLUESKY_PROXY = ""

# 公开 AppView。读接口不需要登录态，也不需要申请应用。
# 官方说明见 https://atproto.com/
BLUESKY_API_BASE = os.getenv("BLUESKY_API_BASE", "https://public.api.bsky.app")

# 请求头里的客户端标识。公开接口不校验它，但留一个能看出是谁在请求。
BLUESKY_USER_AGENT = "media-workbench:0.1 (bluesky collector)"

# 两次请求之间的最小间隔（秒）。公开 AppView 对高频请求会限流。
BLUESKY_REQUEST_INTERVAL = 0.5

# 单次请求超时（秒）
BLUESKY_TIMEOUT = 20

# 单页最多取多少条（接口上限 100）
BLUESKY_PAGE_SIZE = 50

# 评论树深度。接口按层返回，1 表示只看一层回复。
BLUESKY_COMMENT_DEPTH = 2

# 详情模式与创作者模式的输入列表（由命令行参数填充）
BLUESKY_SPECIFIED_ID_LIST = []
BLUESKY_CREATOR_ID_LIST = []
