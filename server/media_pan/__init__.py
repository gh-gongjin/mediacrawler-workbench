# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""网盘分享解析与直链签发。

只做「分享链接 → 文件树 → 文件直链」这三步，不实现转存：分享里的文件
由下载引擎直接落到本地目录。各网盘协议各自独立实现，公共的云盘接口形态
放在 ``providers/clouddrive.py``。
"""
