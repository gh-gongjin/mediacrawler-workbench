# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Mastodon 采集模块。"""

from .core import MastodonCrawler
from .helpers import MastodonInputError

__all__ = ["MastodonCrawler", "MastodonInputError"]
