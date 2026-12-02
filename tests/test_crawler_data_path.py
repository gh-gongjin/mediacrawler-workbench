# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""采集产物的落盘目录测试。

爬虫子进程的工作目录是 server/，但数据页读的是 paths.DATA_DIR。
SAVE_DATA_PATH 必须是绝对路径，否则网页端发起的采集会写到数据目录外面，
数据页看不到刚采回来的东西。
"""

from __future__ import annotations

from pathlib import Path

import config
import pytest
from cmd_arg import parse_cmd
from paths import DATA_DIR

BASE_ARGS = [
    "--platform",
    "feed",
    "--type",
    "creator",
    "--creator_id",
    "https://example.com/feed.xml",
]


@pytest.fixture(autouse=True)
def _isolate_config(monkeypatch):
    monkeypatch.setattr(config, "SAVE_DATA_PATH", "")
    monkeypatch.setattr(config, "PLATFORM", "feed")
    monkeypatch.setattr(config, "CRAWLER_TYPE", "creator")
    yield


@pytest.mark.asyncio
async def test_save_data_path_defaults_to_data_dir():
    await parse_cmd(list(BASE_ARGS))

    assert config.SAVE_DATA_PATH == str(DATA_DIR)
    assert Path(config.SAVE_DATA_PATH).is_absolute()


@pytest.mark.asyncio
async def test_explicit_save_data_path_wins():
    await parse_cmd([*BASE_ARGS, "--save_data_path", "F:/tmp/mw-records"])

    assert config.SAVE_DATA_PATH == "F:/tmp/mw-records"


@pytest.mark.asyncio
async def test_record_path_ignores_working_directory(tmp_path, monkeypatch):
    """换个工作目录，记录仍然落在 DATA_DIR 里。"""
    await parse_cmd(list(BASE_ARGS))
    monkeypatch.chdir(tmp_path)

    from tools.async_file_writer import AsyncFileWriter

    writer = AsyncFileWriter(platform="feed", crawler_type="creator")
    file_path = Path(writer._get_file_path("jsonl", "posts"))

    assert file_path.is_absolute()
    assert file_path.is_relative_to(DATA_DIR)
