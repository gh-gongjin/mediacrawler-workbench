# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""单遍批量删除重复素材单元测试。"""

from __future__ import annotations

import json

from api.routers import data as data_router


def test_delete_records_batch_single_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(data_router, "DATA_DIR", tmp_path)
    monkeypatch.setattr(data_router, "_ensure_delete_allowed", lambda: None)
    monkeypatch.setattr(data_router, "_invalidate_caches", lambda: None)
    monkeypatch.setattr(data_router.content_favorites, "remove_contents", lambda p, ids: None)

    jsonl_dir = tmp_path / "douyin" / "jsonl"
    jsonl_dir.mkdir(parents=True)
    record_file = jsonl_dir / "search_contents_2026-12-27.jsonl"
    rows = [
        {"aweme_id": "1001", "title": "保留记录"},
        {"aweme_id": "1002", "title": "重复记录 A"},
        {"aweme_id": "1003", "title": "重复记录 B"},
    ]
    record_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )

    media_a = tmp_path / "douyin" / "media" / "1002"
    media_a.mkdir(parents=True)
    (media_a / "video.mp4").write_bytes(b"fake")

    deleted, failed = data_router.delete_records_batch(
        [
            ("social:dy:1002", "dy", "1002"),
            ("social:dy:1003", "dy", "1003"),
            ("social:dy:9999", "dy", "9999"),
        ]
    )

    assert deleted == 2
    assert len(failed) == 1
    assert failed[0]["id"] == "social:dy:9999"
    assert not media_a.exists()

    remaining = [
        json.loads(line)
        for line in record_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["aweme_id"] for r in remaining] == ["1001"]
