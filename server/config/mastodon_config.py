# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Mastodon 配置。

Mastodon 是去中心化的，账号与动态都挂在各自的实例上，
``MASTODON_INSTANCE`` 是没有写实例时使用的默认实例。
"""

MASTODON_PROXY = ""

# 默认实例：账号没写 @实例域名 时用它
MASTODON_INSTANCE = "https://mastodon.social"

MASTODON_USER_AGENT = "media-workbench:0.1 (mastodon collector)"
MASTODON_REQUEST_INTERVAL = 0.5
MASTODON_TIMEOUT = 20

# 详情模式：要抓的动态（动态地址或动态 ID）
MASTODON_SPECIFIED_ID_LIST = []
# 创作者模式：要抓的账号（用户名@实例域名 或主页地址）
MASTODON_CREATOR_ID_LIST = []
