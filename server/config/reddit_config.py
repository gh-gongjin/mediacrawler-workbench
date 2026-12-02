# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# Reddit 采集配置
import os

# 代理地址，例如 "http://127.0.0.1:7897"。
# 留空时自动依次尝试环境变量（HTTPS_PROXY/HTTP_PROXY/ALL_PROXY）与 Windows 系统代理。
REDDIT_PROXY = ""

# Reddit 要求客户端声明可识别的 User-Agent，默认值见 client.py 里的 DEFAULT_USER_AGENT
REDDIT_USER_AGENT = ""

# 官方 API 凭据：只从环境变量读，不落库、不入库。
# 在 https://www.reddit.com/prefs/apps 申请 "script" 类型应用，
# 把 Client ID 填进 REDDIT_CLIENT_ID；需要访问私有版块时再加 REDDIT_REFRESH_TOKEN。
# 三者都为空时退回公开 JSON 接口（Reddit 现已对该接口做 IP 级风控，可能直接 403）。
REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
REDDIT_REFRESH_TOKEN = os.getenv("REDDIT_REFRESH_TOKEN", "")

# 两次请求之间的最小间隔（秒）。Reddit 官方建议匿名调用不超过 60 次/分钟。
# 实际间隔以响应里的 x-ratelimit-reset 为准，这里只是下限。
REDDIT_REQUEST_INTERVAL = 1.0

# RSS 降级通道的最小间隔（秒），同样只是下限。
# Reddit 对订阅接口的限流很严，会在响应里给出 x-ratelimit-reset（约 30 秒），
# 采集器按它排期，所以这个值不用调大。
REDDIT_RSS_INTERVAL = 15.0

# 单次请求超时（秒）
REDDIT_TIMEOUT = 20

# 评论树深度（Reddit 单次请求最大 10）
REDDIT_COMMENT_DEPTH = 3

# 搜索排序与时间范围：sort 取 relevance/hot/top/new/comments，time_range 取 hour/day/week/month/year/all
REDDIT_SORT = "relevance"
REDDIT_TIME_RANGE = "week"

# 版块列表排序：new/hot/top/rising
REDDIT_SUBREDDIT_SORT = "new"

# 详情模式与创作者模式的输入列表（由命令行参数填充）
REDDIT_SPECIFIED_ID_LIST = []
REDDIT_CREATOR_ID_LIST = []
