# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# Dev.to 采集配置

# 代理地址，例如 "http://127.0.0.1:7897"。
# 留空时自动依次尝试环境变量（HTTPS_PROXY/HTTP_PROXY/ALL_PROXY）与 Windows 系统代理。
DEVTO_PROXY = ""

# 站点地址。公开接口挂在站点根路径上（/api/articles、/api/comments 等），
# 自建 Forem 实例时改成对应域名即可。
DEVTO_API_BASE = "https://dev.to"

# 请求头里的客户端标识。公开接口不校验它，但留一个能看出是谁在请求。
DEVTO_USER_AGENT = "media-workbench:0.1 (dev.to collector)"

# 两次请求之间的最小间隔（秒）。公开接口对高频请求会限流。
DEVTO_REQUEST_INTERVAL = 0.5

# 单次请求超时（秒）
DEVTO_TIMEOUT = 20

# 单页最多取多少篇文章（接口上限 1000，这里按 30 取，翻页更细）
DEVTO_PAGE_SIZE = 30

# 翻页上限：一页取不满时会继续翻页，最多翻这么多页
DEVTO_MAX_PAGES = 20

# 详情模式与创作者模式的输入列表（由命令行参数填充）
DEVTO_SPECIFIED_ID_LIST = []
DEVTO_CREATOR_ID_LIST = []
