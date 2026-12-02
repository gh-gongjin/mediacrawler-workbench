# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Browser profile directories, isolated per platform account.

The default account (empty account_id) keeps the legacy directory name, so
existing logins and running crawls are untouched. Adding a second account of
the same platform suffixes the directory with its account ID, which gives
every account its own cookies, cache and single-instance lock.
"""

from pathlib import Path

import config
from paths import BROWSER_DATA_DIR


def profile_key(platform: str, account_id: str = "") -> str:
    platform = str(platform or "").strip()
    account_id = str(account_id or "").strip()
    return f"{platform}__{account_id}" if account_id else platform


def profile_dir(platform: str, account_id: str = "", cdp: bool = False) -> Path:
    name = config.USER_DATA_DIR % profile_key(platform, account_id)
    return BROWSER_DATA_DIR / (f"cdp_{name}" if cdp else name)