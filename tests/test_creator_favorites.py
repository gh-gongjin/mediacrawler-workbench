# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Creator favorites storage and endpoints."""

import json

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routers import creators as creators_router
from api.services import auto_tracking, creator_favorites


@pytest.fixture
def favorites_path(tmp_path, monkeypatch):
    path = tmp_path / "creator_favorites.json"
    monkeypatch.setattr(creator_favorites, "FAVORITES_PATH", path)
    monkeypatch.setattr(creators_router.creator_favorites, "FAVORITES_PATH", path)
    # Merging a row can move a tracked creator, so keep that state local too.
    monkeypatch.setattr(auto_tracking, "STATE_PATH", tmp_path / "auto_tracking.json")
    return path


def _client() -> TestClient:
    return TestClient(app)


def test_save_and_list_newest_first(favorites_path):
    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "sec_a",
            "nickname": "A",
            "avatar": "https://img/a.jpg",
        }
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_b", "nickname": "B"}
    )

    favorites = creator_favorites.load_favorites("dy")

    assert [item["creator_id"] for item in favorites] == ["sec_b", "sec_a"]
    assert favorites[1]["avatar"] == "https://img/a.jpg"


def test_saving_same_creator_updates_instead_of_duplicating(favorites_path):
    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "sec_a",
            "nickname": "Old name",
            "unique_id": "old_id",
        }
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "New name"}
    )

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["nickname"] == "New name"
    # Metadata the client did not resend is kept.
    assert favorites[0]["unique_id"] == "old_id"


def test_favorites_are_scoped_by_platform(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "same", "nickname": "Douyin"}
    )
    creator_favorites.save_favorite(
        {"platform": "xhs", "creator_id": "same", "nickname": "Xhs"}
    )

    assert len(creator_favorites.load_favorites()) == 2
    assert [item["nickname"] for item in creator_favorites.load_favorites("xhs")] == [
        "Xhs"
    ]


def test_delete_removes_only_matching_entry(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A"}
    )

    assert creator_favorites.delete_favorite("dy", "sec_a") is True
    assert creator_favorites.delete_favorite("dy", "sec_a") is False
    assert creator_favorites.load_favorites() == []


def test_favorites_endpoints_round_trip(favorites_path):
    client = _client()

    saved = client.post(
        "/api/creators/favorites",
        json={
            "platform": "dy",
            "creator_id": "sec_a",
            "nickname": "A",
            "source": "https://www.douyin.com/user/sec_a",
        },
    )
    assert saved.status_code == 200
    assert saved.json()["creator_id"] == "sec_a"

    listed = client.get("/api/creators/favorites", params={"platform": "dy"})
    assert listed.status_code == 200
    assert [item["nickname"] for item in listed.json()["favorites"]] == ["A"]

    deleted = client.delete(
        "/api/creators/favorites", params={"platform": "dy", "creator_id": "sec_a"}
    )
    assert deleted.status_code == 200
    assert client.get("/api/creators/favorites").json()["favorites"] == []

    missing = client.delete(
        "/api/creators/favorites", params={"platform": "dy", "creator_id": "sec_a"}
    )
    assert missing.status_code == 404


def test_reorder_endpoint_stores_the_new_order(favorites_path):
    client = _client()
    for creator_id in ("sec_a", "sec_b"):
        client.post(
            "/api/creators/favorites",
            json={"platform": "dy", "creator_id": creator_id, "nickname": creator_id},
        )

    reordered = client.post(
        "/api/creators/favorites/reorder",
        json={
            "order": [
                {"platform": "dy", "creator_id": "sec_b"},
                {"platform": "dy", "creator_id": "sec_a"},
            ]
        },
    )

    assert reordered.status_code == 200
    assert [item["creator_id"] for item in reordered.json()["favorites"]] == [
        "sec_b",
        "sec_a",
    ]
    listed = client.get("/api/creators/favorites")
    assert [item["creator_id"] for item in listed.json()["favorites"]] == [
        "sec_b",
        "sec_a",
    ]


def test_favorite_endpoint_accepts_creator_hash_and_rejects_invalid_values(favorites_path):
    client = _client()

    saved = client.post(
        "/api/creators/favorites",
        json={
            "platform": "dy",
            "creator_id": "sec_a",
            "nickname": "A",
            "creator_hash": "D501BD13E40326A1",
        },
    )

    assert saved.status_code == 200
    assert saved.json()["creator_hash"] == "d501bd13e40326a1"

    invalid = client.post(
        "/api/creators/favorites",
        json={"platform": "dy", "creator_id": "sec_b", "creator_hash": "not-a-hash"},
    )
    assert invalid.status_code == 400
    assert [item["creator_id"] for item in creator_favorites.load_favorites()] == ["sec_a"]


def test_corrupt_favorites_file_is_treated_as_empty(favorites_path):
    favorites_path.write_text("{not json", encoding="utf-8")

    assert creator_favorites.load_favorites() == []


def test_legacy_file_without_positions_keeps_newest_first(favorites_path):
    favorites_path.write_text(
        json.dumps(
            [
                {
                    "platform": "dy",
                    "creator_id": "sec_a",
                    "nickname": "A",
                    "updated_at": "2026-01-01T00:00:00.000000+00:00",
                },
                {
                    "platform": "dy",
                    "creator_id": "sec_b",
                    "nickname": "B",
                    "updated_at": "2026-02-01T00:00:00.000000+00:00",
                },
            ]
        ),
        encoding="utf-8",
    )

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == ["sec_b", "sec_a"]
    assert [item["position"] for item in favorites] == [0, 1]


def test_positions_are_dense_and_follow_the_saved_order(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A"}
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_b", "nickname": "B"}
    )

    favorites = creator_favorites.load_favorites()

    assert [item["position"] for item in favorites] == [0, 1]
    assert [item["creator_id"] for item in favorites] == ["sec_b", "sec_a"]


def test_resaving_a_creator_keeps_its_position(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A"}
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_b", "nickname": "B"}
    )

    creator_favorites.reorder_favorites([("dy", "sec_a"), ("dy", "sec_b")])
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_b", "nickname": "B2"}
    )

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == ["sec_a", "sec_b"]
    assert favorites[1]["nickname"] == "B2"


def test_reorder_applies_the_given_order(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A"}
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_b", "nickname": "B"}
    )
    creator_favorites.save_favorite(
        {"platform": "xhs", "creator_id": "xhs_c", "nickname": "C"}
    )

    creator_favorites.reorder_favorites(
        [("xhs", "xhs_c"), ("dy", "sec_b"), ("dy", "sec_a")]
    )

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == ["xhs_c", "sec_b", "sec_a"]
    assert [item["position"] for item in favorites] == [0, 1, 2]


def test_reorder_keeps_omitted_entries_at_the_end(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A"}
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_b", "nickname": "B"}
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_c", "nickname": "C"}
    )

    creator_favorites.reorder_favorites([("dy", "sec_c")])

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == ["sec_c", "sec_b", "sec_a"]


def test_delete_renumbers_the_remaining_positions(favorites_path):
    for creator_id in ("sec_a", "sec_b", "sec_c"):
        creator_favorites.save_favorite(
            {"platform": "dy", "creator_id": creator_id, "nickname": creator_id}
        )

    creator_favorites.delete_favorite("dy", "sec_b")

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == ["sec_c", "sec_a"]
    assert [item["position"] for item in favorites] == [0, 1]


def test_saved_file_is_utf8_json(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_中文", "nickname": "名字"}
    )

    data = json.loads(favorites_path.read_text(encoding="utf-8"))

    assert data[0]["nickname"] == "名字"


def test_creator_hash_is_stored_and_preserved_on_upsert(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A"}
    )
    hash_value = "d501bd13e40326a1"

    assert creator_favorites.set_creator_hash("dy", "sec_a", hash_value) is True
    assert creator_favorites.get_creator_hash("dy", "sec_a") == hash_value

    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A2"}
    )

    favorites = creator_favorites.load_favorites("dy")
    assert favorites[0]["nickname"] == "A2"
    assert favorites[0]["creator_hash"] == hash_value


def test_creator_hash_ignores_invalid_values_and_unknown_favorites(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "sec_a", "nickname": "A"}
    )

    assert creator_favorites.set_creator_hash("dy", "sec_a", "not-a-hash") is False
    assert creator_favorites.set_creator_hash("dy", "sec_missing", "0" * 16) is False
    assert creator_favorites.get_creator_hash("dy", "sec_a") == ""
    assert creator_favorites.get_creator_hash("dy", "sec_missing") == ""


def test_resolved_account_replaces_the_name_only_row(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "重庆纹身师周周"}
    )

    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "重庆纹身师周周",
        }
    )

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["creator_id"] == "MS4wLjABAAAAabc"
    assert favorites[0]["nickname"] == "重庆纹身师周周"


def test_saving_the_same_account_twice_keeps_one_row(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "MS4wLjABAAAAabc", "nickname": "A"}
    )

    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "A2",
            "avatar": "https://img/a.jpg",
        }
    )

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["nickname"] == "A2"
    assert favorites[0]["avatar"] == "https://img/a.jpg"


def test_bare_name_save_updates_the_known_account(favorites_path):
    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "人妻",
            "unique_id": "dzxjq",
        }
    )

    creator_favorites.save_favorite({"platform": "dy", "creator_id": "人妻"})

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["creator_id"] == "MS4wLjABAAAAabc"
    assert favorites[0]["nickname"] == "人妻"


def test_save_by_unique_id_updates_the_known_account(favorites_path):
    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "人妻",
            "unique_id": "dzxjq",
        }
    )

    creator_favorites.save_favorite({"platform": "dy", "creator_id": "dzxjq"})

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["creator_id"] == "MS4wLjABAAAAabc"


def test_two_accounts_with_the_same_name_stay_separate(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "MS4wLjABAAAAaaa", "nickname": "人妻"}
    )

    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "MS4wLjABAAAAbbb", "nickname": "人妻"}
    )

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == [
        "MS4wLjABAAAAbbb",
        "MS4wLjABAAAAaaa",
    ]


def test_merging_keeps_the_row_position(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "MS4wLjABAAAAaaa", "nickname": "A"}
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "重庆纹身师周周"}
    )
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "MS4wLjABAAAAccc", "nickname": "C"}
    )

    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAbbb",
            "nickname": "重庆纹身师周周",
        }
    )

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == [
        "MS4wLjABAAAAccc",
        "MS4wLjABAAAAbbb",
        "MS4wLjABAAAAaaa",
    ]
    assert [item["position"] for item in favorites] == [0, 1, 2]


def test_saving_the_account_again_drops_the_name_only_twin(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "重庆纹身师周周"}
    )
    for _ in range(2):
        creator_favorites.save_favorite(
            {
                "platform": "dy",
                "creator_id": "MS4wLjABAAAAabc",
                "nickname": "重庆纹身师周周",
            }
        )

    favorites = creator_favorites.load_favorites()

    assert [item["creator_id"] for item in favorites] == ["MS4wLjABAAAAabc"]


def test_resolved_account_replaces_a_shorter_name_row(favorites_path):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "重庆纹身师周周"}
    )

    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "重庆纹身师周周（招徒弟）",
            "unique_id": "cqws99",
        }
    )

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["creator_id"] == "MS4wLjABAAAAabc"
    assert favorites[0]["nickname"] == "重庆纹身师周周（招徒弟）"


def test_resolved_account_replaces_a_name_resolved_before(favorites_path, monkeypatch):
    monkeypatch.setattr(
        creator_favorites,
        "lookup_resolution",
        lambda platform, value: {"sec_uid": "MS4wLjABAAAAabc"}
        if value == "someguy"
        else None,
    )
    creator_favorites.save_favorite({"platform": "dy", "creator_id": "someguy"})

    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "Some Guy",
        }
    )

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["creator_id"] == "MS4wLjABAAAAabc"


def test_saving_a_known_handle_updates_the_account(favorites_path, monkeypatch):
    monkeypatch.setattr(
        creator_favorites,
        "lookup_resolution",
        lambda platform, value: {"sec_uid": "MS4wLjABAAAAabc"}
        if value == "lulu_eat"
        else None,
    )
    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "A",
            "unique_id": "lulu_eat",
        }
    )

    creator_favorites.save_favorite({"platform": "dy", "creator_id": "lulu_eat"})

    favorites = creator_favorites.load_favorites()

    assert len(favorites) == 1
    assert favorites[0]["creator_id"] == "MS4wLjABAAAAabc"


def test_tracking_follows_a_merged_creator(favorites_path, tmp_path, monkeypatch):
    creator_favorites.save_favorite(
        {"platform": "dy", "creator_id": "重庆纹身师周周"}
    )
    auto_tracking.update_tracking(
        {"enabled": True, "interval_hours": 6, "per_creator": 15},
        [("dy", "重庆纹身师周周")],
    )

    creator_favorites.save_favorite(
        {
            "platform": "dy",
            "creator_id": "MS4wLjABAAAAabc",
            "nickname": "重庆纹身师周周",
        }
    )

    state = auto_tracking.load_state()
    assert state["creators"] == [
        {"platform": "dy", "creator_id": "MS4wLjABAAAAabc"}
    ]
