# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""夸克网盘：分享链接形如 ``https://pan.quark.cn/s/<id>``。"""

import re

from .clouddrive import CloudDriveProvider


class QuarkProvider(CloudDriveProvider):
    key = "quark"
    name = "夸克网盘"
    auth_platform = "pan_quark"
    api_host = "drive-pc.quark.cn"
    share_origin = "https://pan.quark.cn"
    share_url_re = re.compile(r"pan\.quark\.cn/s/([0-9A-Za-z]+)")
    pr = "ucpro"
    fr = "pc"
