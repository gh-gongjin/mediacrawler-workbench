# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音乐成品设置：页面开关落盘、即时生效，不用改环境变量也不用重启服务。

硬约束：
* 没有配置文件时环境变量 ``MW_MUSIC_EMBED_METADATA`` 只当**初始默认**；
  文件一旦存在就完全以文件为准（页面关了就必须真关）。
* 开关是「每次用到时现读」的：同一个进程里改完立刻生效。
* 坏 JSON / 缺文件 / 裸字段一律自愈成合法结构，接口不因配置读不出来而 500。
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from music import embed as embed_lib
from music import settings as settings_mod
from music.settings import EMBED_ENV, MusicSettings


@pytest.fixture
def store(tmp_path, monkeypatch):
    """每个用例一个独立运行目录，绝不碰真实的 .runtime。"""
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    monkeypatch.delenv(EMBED_ENV, raising=False)
    settings = MusicSettings()
    yield settings
    (tmp_path / ".runtime" / "music_settings.json").unlink(missing_ok=True)


# ---------------------------------------------------------------- 默认值与初始种子


def test_settings_default_to_off_without_file_or_env(store):
    assert store.get() == dict(settings_mod.DEFAULTS)
    assert store.path.is_file() is False, "只是读一下不应该凭空造出配置文件"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), (" 1 ", True), ("0", False), ("true", False), ("", False), ("2", False)],
)
def test_env_is_only_the_initial_default(store, monkeypatch, value, expected):
    """老部署的环境变量仍然有效，但只有 1 算开，且仅限「还没有配置文件」时。"""
    monkeypatch.setenv(EMBED_ENV, value)
    assert store.get()["embed_metadata"] is expected


def test_saved_file_wins_over_env(store, monkeypatch):
    """页面关了就必须真关：环境变量不能把开关再打开。"""
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps({"embed_metadata": False}), encoding="utf-8")
    monkeypatch.setenv(EMBED_ENV, "1")

    fresh = MusicSettings()
    assert fresh.get()["embed_metadata"] is False


# ---------------------------------------------------------------- 写入与归一化


def test_update_persists_and_survives_restart(store):
    assert store.update({"embed_metadata": True})["embed_metadata"] is True

    saved = json.loads(store.path.read_text(encoding="utf-8"))
    assert saved["embed_metadata"] is True
    assert store.path.with_name(store.path.name + ".tmp").exists() is False, "原子写不能留临时文件"

    # 模拟重启：新实例从盘上读回来
    assert MusicSettings().get()["embed_metadata"] is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        (False, False),
        ("1", True),
        ("true", True),
        ("on", True),
        ("0", False),
        ("no", False),
        (1, True),
        (0, False),
        (None, False),
        ({"junk": 1}, False),
    ],
)
def test_non_boolean_values_are_normalized(store, raw, expected):
    assert store._normalize({"embed_metadata": raw})["embed_metadata"] is expected


def test_unknown_fields_are_dropped(store):
    data = store.update({"embed_metadata": True, "whatever": "x"})
    assert data["embed_metadata"] is True
    assert "whatever" not in data


def test_string_false_values_are_not_truthy(store):
    """手写配置里 "0" / "no" 是「关」，不能靠 bool('0') 判成开。"""
    assert store._normalize({"embed_metadata": "0"})["embed_metadata"] is False
    assert store._normalize({"embed_metadata": "no"})["embed_metadata"] is False


def test_empty_update_keeps_current_value(store):
    store.update({"embed_metadata": True})
    assert store.update({})["embed_metadata"] is True


def test_corrupt_file_falls_back_to_default(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("{ not json", encoding="utf-8")
    assert MusicSettings().get() == dict(settings_mod.DEFAULTS)


def test_reload_picks_up_a_new_data_home(store, tmp_path, monkeypatch):
    store.update({"embed_metadata": True})

    other = tmp_path / "another"
    monkeypatch.setattr(paths, "RUNTIME_DIR", other)
    assert store.reload()["embed_metadata"] is False, "换目录后要读新目录那份，而不是沿用旧内存值"


# ---------------------------------------------------------------- 即时生效


def test_page_switch_takes_effect_without_restart(store, monkeypatch):
    """用户骂的就是这点：改开关不该重启服务。"""
    monkeypatch.setattr(settings_mod, "music_settings", store)
    monkeypatch.setattr(embed_lib, "music_settings", store, raising=False)

    assert embed_lib.is_enabled() is False
    store.update({"embed_metadata": True})
    assert embed_lib.is_enabled() is True, "改完配置下一次调用就该读到新值"
    store.update({"embed_metadata": False})
    assert embed_lib.is_enabled() is False


# ---------------------------------------------------------------- 接口往返


def test_settings_endpoint_round_trip(store, monkeypatch):
    monkeypatch.setattr(settings_mod, "music_settings", store)
    import api.routers.music as music_router

    monkeypatch.setattr(music_router, "music_settings", store)
    client = TestClient(app)

    first = client.get("/api/music/settings")
    assert first.status_code == 200
    assert first.json()["embed_metadata"] is False

    saved = client.patch("/api/music/settings", json={"embed_metadata": True})
    assert saved.status_code == 200
    assert saved.json()["embed_metadata"] is True
    assert json.loads(store.path.read_text(encoding="utf-8"))["embed_metadata"] is True

    assert client.get("/api/music/settings").json()["embed_metadata"] is True


def test_settings_endpoint_ignores_empty_patch(store, monkeypatch):
    import api.routers.music as music_router

    monkeypatch.setattr(music_router, "music_settings", store)
    store.update({"embed_metadata": True})
    client = TestClient(app)

    assert client.patch("/api/music/settings", json={}).json()["embed_metadata"] is True
