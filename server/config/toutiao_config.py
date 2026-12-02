# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""今日头条配置。

列表、评论、回复都由页面内 fetch 取，签名交给页面，所以这里只有
浏览器相关的节奏参数；Cookie 走全局 ``COOKIES``（平台配置或命令行）。
"""

# 代理地址，例如 "http://127.0.0.1:7897"；留空时按环境变量/系统代理解析
TOUTIAO_PROXY = ""

# 留空时用浏览器自带 UA，避免和真实 Chrome 的指纹对不上
TOUTIAO_USER_AGENT = ""

# 两次请求之间的最小间隔（秒）
TOUTIAO_REQUEST_INTERVAL = 1.2

# 单次页面/接口超时（秒）
TOUTIAO_TIMEOUT = 45

# 页面内 fetch 依赖真实浏览器会话，默认有头
TOUTIAO_HEADLESS = False

# 作者模式：主页链接、作者 token 或数字主页地址（由命令行参数填充）
TOUTIAO_CREATOR_ID_LIST = []

# 详情模式：文章/视频地址或作品 ID（由命令行参数填充）
TOUTIAO_SPECIFIED_ID_LIST = []
