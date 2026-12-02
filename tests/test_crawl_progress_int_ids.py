# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""平台侧整数 ID（如 B站 aid）不得让进度记录抛 AttributeError。"""

from __future__ import annotations

import asyncio

from tools.crawl_progress import _ProgressTracker


def test_int_item_id_is_stringified_everywhere(tmp_path):
    tracker = _ProgressTracker(tmp_path / "progress.json")

    async def run() -> str:
        await tracker.set_detail_checkpoint(12345, 2)
        await tracker.set_comment_cursor(12345, "12")
        await tracker.add_target_title(12345, " 示例\n标题 ")
        return await tracker.get_comment_cursor(12345)

    cursor = asyncio.run(run())

    assert cursor == "12"
    assert tracker.state["checkpoint"]["processed_ids"] == ["12345"]
    assert tracker.state["titles"] == {"12345": "示例 标题"}


def test_int_input_to_add_failure_does_not_raise(tmp_path):
    tracker = _ProgressTracker(tmp_path / "progress.json")

    asyncio.run(tracker.add_failure(67890, "示例原因"))

    assert tracker.state["failures"][0]["target"] == "67890"
