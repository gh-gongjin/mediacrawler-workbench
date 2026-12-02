# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Real-time progress counting for store backends without a file writer.

File-based stores count inside AsyncFileWriter / ExcelStoreBase because they are
the only path that writes a record. Database and MongoDB stores bypass those
writers, so their factories wrap the store instance with this proxy instead.
"""

from typing import Any

from tools.crawl_progress import record_progress

SELF_COUNTED_SAVE_OPTIONS = {"jsonl", "json", "csv", "excel"}


class _ProgressStoreProxy:
    def __init__(self, store: Any):
        self._store = store

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)

    async def store_content(self, *args, **kwargs) -> Any:
        result = await self._store.store_content(*args, **kwargs)
        await record_progress("contents")
        return result

    async def store_comment(self, *args, **kwargs) -> Any:
        result = await self._store.store_comment(*args, **kwargs)
        await record_progress("comments")
        return result


def with_progress_counting(store: Any, save_option: str) -> Any:
    """Wrap a store so each saved record increments the progress file."""
    if save_option in SELF_COUNTED_SAVE_OPTIONS:
        return store
    return _ProgressStoreProxy(store)
