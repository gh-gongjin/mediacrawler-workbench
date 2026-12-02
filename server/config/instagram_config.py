# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Instagram 配置。

公开主页的作品可以匿名读取；评论、私密账号与部分媒体必须登录，
登录信息通过 Cookie（``sessionid`` 等）传入。
"""

INSTAGRAM_PROXY = ""

# 留空时用 instaloader 自带的 UA；填了会覆盖它。
INSTAGRAM_USER_AGENT = ""

# 两次请求之间的最小间隔（秒）。Instagram 对匿名请求限流很严。
INSTAGRAM_REQUEST_INTERVAL = 1.5

# 单次请求超时（秒）
INSTAGRAM_TIMEOUT = 30

# 详情模式：要抓的作品（作品地址或 shortcode）
INSTAGRAM_SPECIFIED_ID_LIST = []
# 创作者模式：要抓的账号（用户名或主页地址）
INSTAGRAM_CREATOR_ID_LIST = []
