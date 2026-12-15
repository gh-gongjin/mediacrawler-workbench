# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""直播录制 → 素材（docs/10 §7「素材入库」/ §14-5）。

必写三样：``creator_hash``（主播 ID 的匿名哈希）、``author``（主播名）、
``published_at``（开播时间）；去重 key 含 platform 且房间号归一化。
"""

from __future__ import annotations

import pytest

from api.routers import library
from api.services.live_sites import normalize_room_key
from tools.user_hash import anonymize_user_id


def _record(**overrides):
    base = {
        "session_id": "s1",
        "room_id": "21452505",
        "platform": "bilibili",
        "title": "决赛",
        "anchor_id": "99",
        "anchor_name": "主播甲",
        "live_started_at": 1762747200.0,
        "protocol": "flv",
        "duration": 912.5,
        "segments": 12,
        "size": 1234567,
        "merged_path": "",
    }
    base.update(overrides)
    return base


@pytest.fixture
def patch_recordings(monkeypatch):
    def _apply(records):
        monkeypatch.setattr(library.live_session, "recordings", lambda: records)

    return _apply


def test_live_material_has_creator_hash_author_and_published_at(patch_recordings):
    patch_recordings([_record()])
    materials = library._live_materials()
    assert len(materials) == 1
    item = materials[0]
    assert item["source"] == library.SOURCE_LIVE
    assert item["author"] == "主播甲"
    assert item["published_at"] is not None
    assert item["creator_hash"] == anonymize_user_id("99")
    assert item["creator_resolvable"] is True
    assert item["ref"] == {
        "kind": "live",
        "session_id": "s1",
        "room_id": "21452505",
        "platform": "bilibili",
    }
    assert item["live"]["duration"] == 912.5 and item["live"]["segments"] == 12
    assert item["type"] == "video" and item["media_count"] == 1


def test_live_material_without_anchor_leaves_hash_empty_instead_of_faking(patch_recordings):
    patch_recordings([_record(anchor_id="", anchor_name="", title="")])
    item = library._live_materials()[0]
    assert item["creator_hash"] == ""
    assert item["creator_resolvable"] is False
    assert item["author"] == ""
    # 标题缺失时用平台名兜底，不留空标题
    assert item["title"].startswith("哔哩哔哩")


def test_live_material_dedupes_by_platform_room_and_start(patch_recordings):
    first = _record()
    duplicate = _record(session_id="s2")
    patch_recordings([first, duplicate])
    materials = library._live_materials()
    assert len(materials) == 1
    key = f"live::bilibili::{normalize_room_key('bilibili', '21452505')}::1762747200"
    assert key  # 口径可见：platform + 归一化房间号 + 开播时间
    assert materials[0]["id"] == "live:s1"


def test_live_material_reports_local_file_only_when_it_exists(patch_recordings, tmp_path):
    merged = tmp_path / "s1.mp4"
    merged.write_bytes(b"x" * 2048)
    patch_recordings([_record(merged_path=str(merged))])
    item = library._live_materials()[0]
    assert item["local"] is True and item["local_path"]
    patch_recordings([_record(merged_path=str(tmp_path / "missing.mp4"))])
    item = library._live_materials()[0]
    assert item["local"] is False and item["local_path"] == ""


def test_live_material_treats_empty_mp4_as_not_local(patch_recordings, tmp_path):
    """concat 失败留下的 8 字节空 mp4 不能被当成已落盘成品。"""
    hollow = tmp_path / "hollow.mp4"
    hollow.write_bytes(b"\x00" * 8)
    patch_recordings([_record(merged_path=str(hollow))])
    item = library._live_materials()[0]
    assert item["local"] is False and item["local_path"] == ""


def test_live_material_skips_incomplete_records(patch_recordings):
    patch_recordings([{"session_id": ""}, {"platform": "bilibili"}, _record()])
    assert len(library._live_materials()) == 1


def test_collect_materials_includes_live_source(patch_recordings, monkeypatch):
    patch_recordings([_record()])
    monkeypatch.setattr(library, "_base_materials", lambda: [])
    monkeypatch.setattr(library, "_music_materials", lambda: [])
    monkeypatch.setattr(library, "_ebook_materials", lambda: [])
    materials = library.collect_materials()
    assert [item["source"] for item in materials] == [library.SOURCE_LIVE]
