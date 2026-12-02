# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""Per-platform run options: storage sanitizing and the config endpoints."""

import json

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import platform_options


@pytest.fixture
def store(tmp_path, monkeypatch):
    runtime = tmp_path / ".runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime)
    return runtime


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_sanitize_drops_unknown_keys_and_values():
    clean = platform_options._sanitize(
        {
            "login_type": "password",
            "headless": "invisible",
            "start_page": "not-a-number",
            "save_option": "parquet",
            "keywords": "should-not-leak",
        }
    )
    assert "login_type" not in clean
    assert "headless" not in clean
    assert clean["start_page"] == 1
    assert "save_option" not in clean
    assert "keywords" not in clean


def test_save_merges_and_load_round_trips(store):
    platform_options.save_options("ks", {"save_option": "csv"})
    saved = platform_options.save_options(
        "ks", {"headless": "headless", "start_page": 3, "login_type": "cookie"}
    )
    assert saved == {
        "login_type": "cookie",
        "headless": "headless",
        "start_page": 3,
        "save_option": "csv",
    }
    assert platform_options.load_options()["ks"] == saved

    data = json.loads((store / "platform_run_options.json").read_text(encoding="utf-8"))
    assert data["ks"]["save_option"] == "csv"


def test_save_start_page_is_clamped_to_one(store):
    saved = platform_options.save_options("dy", {"start_page": 0})
    assert saved["start_page"] == 1


def test_save_empty_options_removes_platform(store):
    platform_options.save_options("dy", {"save_option": "json"})
    platform_options.save_options("dy", {})
    assert "dy" not in platform_options.load_options()


def test_endpoints_round_trip(client, store):
    resp = client.put(
        "/api/config/platform-options",
        json={"platform": "ks", "options": {"save_option": "csv", "start_page": 2}},
    )
    assert resp.status_code == 200
    assert resp.json()["options"]["save_option"] == "csv"

    resp = client.get("/api/config/platform-options")
    assert resp.status_code == 200
    assert resp.json()["options"]["ks"]["start_page"] == 2

    resp = client.put("/api/config/platform-options", json={"options": {"headless": "auto"}})
    assert resp.status_code == 200
    assert resp.json().get("error") == "platform is required"
