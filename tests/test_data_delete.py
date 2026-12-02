# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

import csv
import json
from pathlib import Path

from fastapi.testclient import TestClient

from api.main import app
from api.routers import data as data_router
from api.services import crawler_manager


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_json(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _client(monkeypatch, data_dir: Path) -> TestClient:
    monkeypatch.setattr(data_router, "DATA_DIR", data_dir)
    data_router._RECORD_CACHE.clear()
    return TestClient(app)


def _yt_note(video_id: str, title: str) -> dict:
    return {"video_id": video_id, "title": title, "last_modify_ts": 1792682059798}


def _yt_comment(video_id: str, comment_id: str, content: str) -> dict:
    return {
        "comment_id": comment_id,
        "video_id": video_id,
        "content": content,
        "create_time": 1792682059,
    }


def test_delete_removes_all_note_copies_comments_and_media(tmp_path, monkeypatch):
    data_dir = tmp_path
    _write_jsonl(
        data_dir / "youtube" / "jsonl" / "detail_videos_2026-10-23.jsonl",
        [_yt_note("target-vid", "target note")],
    )
    _write_jsonl(
        data_dir / "youtube" / "jsonl" / "search_videos_2026-10-22.jsonl",
        [_yt_note("target-vid", "target note"), _yt_note("keep-vid", "keep note")],
    )
    _write_jsonl(
        data_dir / "youtube" / "jsonl" / "detail_comments_2026-10-23.jsonl",
        [
            _yt_comment("target-vid", "c1", "target comment"),
            _yt_comment("target-vid", "c2", "another target comment"),
            _yt_comment("keep-vid", "c3", "other note comment"),
        ],
    )
    media_dir = data_dir / "youtube" / "media" / "target-vid"
    media_dir.mkdir(parents=True)
    (media_dir / "video.mp4").write_bytes(b"video" * 10)
    (media_dir / "cover.jpg").write_bytes(b"cover")
    (data_dir / "youtube" / "media" / "keep-vid").mkdir(parents=True)
    (data_dir / "youtube" / "media" / "keep-vid" / "video.mp4").write_bytes(b"keep")

    client = _client(monkeypatch, data_dir)

    preview = client.get(
        "/api/data/records/delete-preview", params={"platform": "yt", "id": "target-vid"}
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["notes"] == 1
    assert body["note_copies"] == 2
    assert body["comments"] == 2
    assert body["comment_copies"] == 2
    assert body["media_files"] == 2
    assert body["media_bytes"] == 55
    assert body["record_files"] == 3

    response = client.post(
        "/api/data/records/delete", json={"platform": "yt", "id": "target-vid"}
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["deleted"]["notes"] == 2
    assert result["deleted"]["comments"] == 2
    assert result["deleted"]["media_files"] == 2

    detail_file = data_dir / "youtube" / "jsonl" / "detail_videos_2026-10-23.jsonl"
    assert not detail_file.exists()

    search_records = data_router._read_records(
        data_dir / "youtube" / "jsonl" / "search_videos_2026-10-22.jsonl"
    )
    assert [row["video_id"] for row in search_records] == ["keep-vid"]

    comments = data_router._read_records(
        data_dir / "youtube" / "jsonl" / "detail_comments_2026-10-23.jsonl"
    )
    assert [row["comment_id"] for row in comments] == ["c3"]

    assert not media_dir.exists()
    assert (data_dir / "youtube" / "media" / "keep-vid" / "video.mp4").exists()

    notes = client.get("/api/data/records", params={"kind": "note"}).json()
    assert notes["total"] == 1
    assert notes["items"][0]["id"] == "keep-vid"


def test_delete_rewrites_csv_and_json_records(tmp_path, monkeypatch):
    data_dir = tmp_path
    _write_csv(
        data_dir / "dy" / "csv" / "search_contents_2026-10-22.csv",
        ["aweme_id", "title"],
        [
            {"aweme_id": "drop-note", "title": "drop"},
            {"aweme_id": "keep-note", "title": "keep"},
        ],
    )
    _write_json(
        data_dir / "dy" / "json" / "search_comments_2026-10-22.json",
        [
            {"comment_id": "c1", "aweme_id": "drop-note", "content": "drop comment"},
            {"comment_id": "c2", "aweme_id": "keep-note", "content": "keep comment"},
        ],
    )

    client = _client(monkeypatch, data_dir)
    response = client.post(
        "/api/data/records/delete", json={"platform": "dy", "id": "drop-note"}
    )
    assert response.status_code == 200, response.text

    rows = data_router._read_records(
        data_dir / "dy" / "csv" / "search_contents_2026-10-22.csv"
    )
    assert [row["aweme_id"] for row in rows] == ["keep-note"]

    comments = data_router._read_records(
        data_dir / "dy" / "json" / "search_comments_2026-10-22.json"
    )
    assert [row["comment_id"] for row in comments] == ["c2"]


def test_delete_single_object_json_file(tmp_path, monkeypatch):
    data_dir = tmp_path
    _write_json(
        data_dir / "yt" / "json" / "detail_videos_2026-10-23.json",
        _yt_note("solo", "only note"),
    )

    client = _client(monkeypatch, data_dir)
    response = client.post("/api/data/records/delete", json={"platform": "yt", "id": "solo"})
    assert response.status_code == 200, response.text
    assert not (data_dir / "yt" / "json" / "detail_videos_2026-10-23.json").exists()


def test_delete_preview_rejects_unknown_and_unsafe_ids(tmp_path, monkeypatch):
    client = _client(monkeypatch, tmp_path)

    missing = client.get(
        "/api/data/records/delete-preview", params={"platform": "yt", "id": "nope"}
    )
    assert missing.status_code == 404

    unsafe = client.get(
        "/api/data/records/delete-preview", params={"platform": "yt", "id": "../escape"}
    )
    assert unsafe.status_code == 400

    unknown_platform = client.get(
        "/api/data/records/delete-preview", params={"platform": "unknown", "id": "x"}
    )
    assert unknown_platform.status_code == 400


def test_delete_is_rejected_while_crawler_runs(tmp_path, monkeypatch):
    data_dir = tmp_path
    _write_jsonl(
        data_dir / "yt" / "jsonl" / "detail_videos_2026-10-23.jsonl",
        [_yt_note("busy-note", "busy")],
    )
    client = _client(monkeypatch, data_dir)

    monkeypatch.setattr(crawler_manager, "get_status", lambda: {"status": "running"})
    response = client.post(
        "/api/data/records/delete", json={"platform": "yt", "id": "busy-note"}
    )
    assert response.status_code == 409
    assert (data_dir / "yt" / "jsonl" / "detail_videos_2026-10-23.jsonl").exists()


def test_batch_delete_removes_notes_comments_and_media(tmp_path, monkeypatch):
    data_dir = tmp_path
    a_start, a_end = 1_792_682_000_000, 1_792_682_100_000
    b_start, b_end = 1_792_683_000_000, 1_792_683_100_000
    windows = [
        {"id": "run:batch-a", "platform": "yt", "start": a_start, "end": a_end, "run": {}},
        {"id": "run:batch-b", "platform": "yt", "start": b_start, "end": b_end, "run": {}},
    ]
    monkeypatch.setattr(data_router, "_run_windows", lambda: windows)

    _write_jsonl(
        data_dir / "youtube" / "jsonl" / "detail_videos_2026-10-23.jsonl",
        [
            {**_yt_note("n1", "note one"), "last_modify_ts": a_start + 50_000},
            {**_yt_note("n2", "note two"), "last_modify_ts": a_start + 60_000},
            {**_yt_note("n3", "note three"), "last_modify_ts": b_start + 50_000},
        ],
    )
    _write_jsonl(
        data_dir / "youtube" / "jsonl" / "search_videos_2026-10-22.jsonl",
        [{**_yt_note("n1", "note one"), "last_modify_ts": a_start + 50_000}],
    )
    _write_jsonl(
        data_dir / "youtube" / "jsonl" / "detail_comments_2026-10-23.jsonl",
        [
            {
                **_yt_comment("n1", "c1", "note one comment"),
                "create_time": a_start + 50_000,
                "last_modify_ts": a_start + 50_000,
            },
            {
                **_yt_comment("n2", "c2", "note two comment"),
                "create_time": b_start + 50_000,
                "last_modify_ts": b_start + 50_000,
            },
            {
                **_yt_comment("n3", "c3", "note three comment"),
                "create_time": b_start + 50_000,
                "last_modify_ts": b_start + 50_000,
            },
        ],
    )
    for note_id, size in (("n1", 40), ("n3", 10)):
        media_dir = data_dir / "youtube" / "media" / note_id
        media_dir.mkdir(parents=True)
        (media_dir / "video.mp4").write_bytes(b"x" * size)

    client = _client(monkeypatch, data_dir)

    preview = client.get(
        "/api/data/batches/delete-preview", params={"run": "run:batch-a"}
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["notes"] == 2
    assert body["note_copies"] == 3
    assert body["assigned_comments"] == 1
    assert body["comments"] == 2
    assert body["media_files"] == 1
    assert body["media_bytes"] == 40

    response = client.post("/api/data/batches/delete", json={"run": "run:batch-a"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["deleted"]["notes"] == 3
    assert result["deleted"]["comments"] == 2
    assert result["deleted"]["media_files"] == 1

    remaining_notes = data_router._read_records(
        data_dir / "youtube" / "jsonl" / "detail_videos_2026-10-23.jsonl"
    )
    assert [row["video_id"] for row in remaining_notes] == ["n3"]
    assert not (data_dir / "youtube" / "jsonl" / "search_videos_2026-10-22.jsonl").exists()

    remaining_comments = data_router._read_records(
        data_dir / "youtube" / "jsonl" / "detail_comments_2026-10-23.jsonl"
    )
    assert [row["comment_id"] for row in remaining_comments] == ["c3"]
    assert not (data_dir / "youtube" / "media" / "n1").exists()
    assert (data_dir / "youtube" / "media" / "n3" / "video.mp4").exists()

    groups = client.get("/api/data/runs").json()["runs"]
    assert [group["id"] for group in groups] == ["run:batch-b"]


def test_batch_delete_legacy_group(tmp_path, monkeypatch):
    data_dir = tmp_path
    monkeypatch.setattr(data_router, "_run_windows", lambda: [])
    _write_jsonl(
        data_dir / "yt" / "jsonl" / "detail_videos_2026-10-22.jsonl",
        [{**_yt_note("legacy-note", "legacy"), "last_modify_ts": 1_792_682_000_000}],
    )
    _write_jsonl(
        data_dir / "yt" / "jsonl" / "detail_comments_2026-10-22.jsonl",
        [
            {
                **_yt_comment("legacy-note", "lc1", "legacy comment"),
                "create_time": 1_792_682_000_000,
                "last_modify_ts": 1_792_682_000_000,
            }
        ],
    )
    client = _client(monkeypatch, data_dir)

    groups = client.get("/api/data/runs").json()["runs"]
    assert len(groups) == 1
    batch_id = groups[0]["id"]
    assert batch_id.startswith("legacy:yt:2026-10-22")

    preview = client.get("/api/data/batches/delete-preview", params={"run": batch_id})
    assert preview.status_code == 200, preview.text
    assert preview.json()["notes"] == 1
    assert preview.json()["comments"] == 1

    response = client.post("/api/data/batches/delete", json={"run": batch_id})
    assert response.status_code == 200, response.text
    assert client.get("/api/data/runs").json()["runs"] == []


def test_batch_delete_rejects_unknown_batch(tmp_path, monkeypatch):
    client = _client(monkeypatch, tmp_path)
    missing = client.get(
        "/api/data/batches/delete-preview", params={"run": "run:missing"}
    )
    assert missing.status_code == 404
    response = client.post("/api/data/batches/delete", json={"run": "run:missing"})
    assert response.status_code == 404

