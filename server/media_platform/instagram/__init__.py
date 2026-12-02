# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Instagram 采集器入口。"""

from .client import InstagramAuthError, InstagramFetchError
from .core import InstagramCrawler
from .helpers import InstagramInputError

__all__ = [
    "InstagramCrawler",
    "InstagramAuthError",
    "InstagramFetchError",
    "InstagramInputError",
]
