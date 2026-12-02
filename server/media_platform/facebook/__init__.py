# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Facebook 采集模块。"""

from .client import FacebookAuthError, FacebookClient, FacebookFetchError
from .core import FacebookCrawler
from .helpers import FacebookInputError

__all__ = [
    "FacebookCrawler",
    "FacebookClient",
    "FacebookAuthError",
    "FacebookFetchError",
    "FacebookInputError",
]
