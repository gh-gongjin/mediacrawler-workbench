# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""UC 网盘：分享链接形如 ``https://drive.uc.cn/s/<id>``。"""

import re

from .clouddrive import CloudDriveProvider


class UcProvider(CloudDriveProvider):
    key = "uc"
    name = "UC 网盘"
    auth_platform = "pan_uc"
    api_host = "pc-api.uc.cn"
    share_origin = "https://drive.uc.cn"
    share_url_re = re.compile(r"(?:drive|fast)\.uc\.cn/s/([0-9A-Za-z]+)")
    pr = "UCBrowser"
    fr = "pc"
