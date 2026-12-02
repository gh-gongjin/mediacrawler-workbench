# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Creator id -> anonymous hash map written by crawls."""

import json

import pytest

from api.services import creator_favorites
from media_platform.douyin.core import DouYinCrawler
from tools import creator_hash_map
from tools.user_hash import anonymize_user_id

HASH = "d501bd13e40326a1"


@pytest.fixture
def map_path(tmp_path, monkeypatch):
    path = tmp_path / "creator_hash_map.json"
    monkeypatch.setattr(creator_hash_map, "MAP_PATH", path)
    return path


def test_remember_and_lookup_roundtrip(map_path):
    assert creator_hash_map.remember("dy", "sec_a", HASH) is True
    assert creator_hash_map.remember("dy", "sec_a", HASH) is False
    assert creator_hash_map.lookup("dy", "sec_a") == HASH
    assert creator_hash_map.lookup("dy", "sec_b") == ""
    assert json.loads(map_path.read_text(encoding="utf-8"))["dy:sec_a"]["creator_hash"] == HASH


def test_remember_rejects_invalid_values(map_path):
    assert creator_hash_map.remember("dy", "sec_a", "not-a-hash") is False
    assert creator_hash_map.remember("dy", "", HASH) is False
    assert creator_hash_map.lookup("dy", "sec_a") == ""


def test_favorite_hash_falls_back_to_map(map_path, tmp_path, monkeypatch):
    favorites_path = tmp_path / "creator_favorites.json"
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", favorites_path)
    creator_favorites.save_favorite({"platform": "dy", "creator_id": "sec_a", "nickname": "A"})

    assert creator_favorites.get_creator_hash("dy", "sec_a") == ""

    creator_hash_map.remember("dy", "sec_a", HASH)

    assert creator_favorites.get_creator_hash("dy", "sec_a") == HASH


def test_crawler_remembers_hash_from_post_author(map_path):
    DouYinCrawler._remember_creator_hash(
        "sec_a",
        [{"author": {"uid": "123"}}],
        {"uid": "999"},
    )

    assert creator_hash_map.lookup("dy", "sec_a") == anonymize_user_id("123")


def test_crawler_falls_back_to_creator_info(map_path):
    DouYinCrawler._remember_creator_hash("sec_a", [], {"uid": "999"})

    assert creator_hash_map.lookup("dy", "sec_a") == anonymize_user_id("999")
