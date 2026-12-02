# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# Kuaishou platform configuration

# Specify Kuaishou video URL list (supports complete URL or pure ID)
# Supported formats:
# 1. Full video URL: "https://www.kuaishou.com/short-video/3x3zxz4mjrsc8ke?authorId=3x84qugg4ch9zhs&streamSource=search"
# 2. Pure video ID: "3xf8enb8dbj6uig"
# 3. Share short link: "https://www.kuaishou.com/f/X9Idt15MQb9L2cv"
#    (路径里是 share_token 不是视频 ID，会自动跟随 302 重定向解析)

KS_SPECIFIED_ID_LIST = [
    "https://www.kuaishou.com/f/X9Idt15MQb9L2cv",
    "https://www.kuaishou.com/f/X-a8vLyTxvEvN2jg",
    "a8vLyTxvEvN2jg",
    # ........................
]

# Specify Kuaishou creator URL list (supports full URL or pure ID)
# Supported formats:
# 1. Creator homepage URL: "https://www.kuaishou.com/profile/3x84qugg4ch9zhs"
# 2. Pure user_id: "3x4sm73aye7jq7i"
KS_CREATOR_ID_LIST = [
    "https://www.kuaishou.com/profile/3xf79edg9msa85c",
    "3x4sm73aye7jq7i",
    # ........................
]
