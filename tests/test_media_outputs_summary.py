# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""产出汇总：单条与批量接口回答同一份计数，批量按入参顺序返回。"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import media_outputs as media_outputs_router


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        media_outputs_router.audio_extract_manager,
        "output_count",
        lambda kind, ref: 2 if kind == "material" else 0,
    )
    monkeypatch.setattr(
        media_outputs_router.text_extract_manager,
        "output_count",
        lambda kind, ref: 1 if kind == "material" else 0,
    )
    monkeypatch.setattr(
        media_outputs_router.subtitle_manager,
        "existing_langs",
        lambda path: ["zh"] if str(path or "").endswith(".mp4") else [],
    )
    monkeypatch.setattr(
        media_outputs_router.tts_manager,
        "output_count",
        lambda kind, ref: 3 if kind == "material" and str(ref or "").endswith(".mp4") else 0,
    )
    app = FastAPI()
    app.include_router(media_outputs_router.router, prefix="/api")
    return TestClient(app)


def test_summary_batch_matches_single_summary_in_order(client):
    payload = {
        "items": [
            {"source_kind": "material", "source_ref": "a.mp4", "path": "a.mp4"},
            {"source_kind": "download", "source_ref": "dl_1", "path": "b.jpg"},
        ]
    }
    batch = client.post("/api/media-outputs/summary-batch", json=payload)
    assert batch.status_code == 200
    items = batch.json()["items"]
    assert items == [
        {"audio": 2, "text": 1, "subtitles": 1, "tts": 3},
        {"audio": 0, "text": 0, "subtitles": 0, "tts": 0},
    ]

    single = client.get(
        "/api/media-outputs/summary",
        params={"source_kind": "material", "source_ref": "a.mp4", "path": "a.mp4"},
    )
    assert single.json() == items[0]


def test_summary_batch_defaults_to_empty_list(client):
    response = client.post("/api/media-outputs/summary-batch", json={})
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_summary_batch_rejects_oversized_payload(client):
    items = [{"source_kind": "material", "source_ref": "a.mp4"}] * 201
    response = client.post("/api/media-outputs/summary-batch", json={"items": items})
    assert response.status_code == 422
