# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# 本文件为 MediaCrawler Workbench 教学版的一部分。
# 出于教学与防骚扰定位，爬取结果中不保留任何可定位到真人的用户个人信息
# （用户 ID、IP 归属地、头像、主页链接、签名、性别等一律不采集；
# 昵称保留但做中间脱敏）。本模块提供匿名化与脱敏工具。

import hashlib


def anonymize_user_id(user_id) -> str:
    """把原始用户 ID 转成匿名哈希，用于内容/评论记录的创作者分组，
    不暴露真实身份。返回 sha256 截断 16 位的十六进制串。"""
    if user_id is None:
        return ""
    s = str(user_id).strip()
    if not s:
        return ""
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def mask_nickname(name) -> str:
    """昵称处理：按 2026-10-31 产品决策，创作者昵称保留原文显示（素材库创作者
    下拉需要全名区分与搜索）。函数名与签名保留以兼容既有调用点（60+ 处）；
    原始用户 ID 仍经 anonymize_user_id 匿名化，其余禁用字段（IP/头像/签名等）
    的采集禁令不变。"""
    if name is None:
        return ""
    return str(name)
