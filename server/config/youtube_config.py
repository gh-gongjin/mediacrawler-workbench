# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# YouTube 采集配置

# 代理地址，例如 "http://127.0.0.1:7897"。
# 留空时自动依次尝试环境变量（HTTPS_PROXY/HTTP_PROXY/ALL_PROXY）与 Windows 系统代理。

YT_PROXY = ""

# 可选：YouTube Cookie 字符串（"name=value; name2=value2"）。
# 仅在需要访问受限内容时填写，普通公开视频无需登录。
YT_COOKIE = ""

# yt-dlp 的格式选择表达式，默认优先选取 H.264 (avc1) + AAC (mp4a) 最高 1080P，确保 macOS WKWebView / QuickTime 100% 原生硬解播放
YT_FORMAT = "bv*[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]/bv*[vcodec^=avc1][height<=1080]+ba/b[vcodec^=avc1][height<=1080]/bv*[height<=1080]+ba/b[height<=1080]/b"

# 详情模式与创作者模式的输入列表（由命令行参数填充）
YT_SPECIFIED_ID_LIST = []
YT_CREATOR_ID_LIST = []
