# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""X（Twitter）采集配置：接口与账号池都走登录 Cookie。"""

# X 的搜索、详情与创作者采集都要登录，Cookie 从采集页或「平台配置」传入

# 留空则用系统代理设置（与其它平台一致）
X_PROXY = ""

# 单次接口等待上限（秒）
X_TIMEOUT = 60

# 详情模式：推文链接或推文 ID
X_SPECIFIED_ID_LIST = []

# 创作者模式：用户名或用户 ID
X_CREATOR_ID_LIST = []
