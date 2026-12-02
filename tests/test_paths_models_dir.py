# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""模型下载目录配置的持久化与恢复默认。"""

from __future__ import annotations

import json

import paths


def _isolate(monkeypatch, tmp_path):
    user_cfg = tmp_path / "user.json"
    repo_cfg = tmp_path / "repo.json"
    monkeypatch.setattr(paths, "_USER_CONFIG_FILE", user_cfg)
    monkeypatch.setattr(paths, "_REPO_CONFIG_FILE", repo_cfg)
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path / "home")
    monkeypatch.setattr(paths, "MODELS_DIR", tmp_path / "home" / "models")
    monkeypatch.setattr(paths, "MODELS_DIR_CUSTOM", False)
    monkeypatch.setattr(paths, "ensure_dirs", lambda: None)
    return user_cfg, repo_cfg


def test_set_models_dir_persists_custom_path(monkeypatch, tmp_path):
    user_cfg, repo_cfg = _isolate(monkeypatch, tmp_path)
    custom = tmp_path / "weights"

    cfg = paths.set_models_dir(str(custom))

    assert cfg["models_dir"] == str(custom.resolve())
    assert cfg["is_models_custom"] is True
    assert paths.MODELS_DIR == custom.resolve()
    for file in (user_cfg, repo_cfg):
        assert json.loads(file.read_text(encoding="utf-8"))["models_dir"] == str(custom.resolve())


def test_set_models_dir_empty_restores_default(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    paths.set_models_dir(str(tmp_path / "weights"))

    cfg = paths.set_models_dir("")

    assert cfg["models_dir"] == str((tmp_path / "home" / "models").resolve())
    assert cfg["is_models_custom"] is False
    assert paths.MODELS_DIR_CUSTOM is False


def test_set_models_dir_keeps_data_home_config(monkeypatch, tmp_path):
    user_cfg, _repo_cfg = _isolate(monkeypatch, tmp_path)
    user_cfg.write_text(json.dumps({"data_home": "D:/data"}), encoding="utf-8")

    paths.set_models_dir(str(tmp_path / "weights"))

    payload = json.loads(user_cfg.read_text(encoding="utf-8"))
    assert payload["data_home"] == "D:/data"
    assert payload["models_dir"] == str((tmp_path / "weights").resolve())


def test_set_data_home_keeps_custom_models_dir(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    custom = tmp_path / "weights"
    paths.set_models_dir(str(custom))
    monkeypatch.setenv("MW_DATA_HOME", "")

    paths.set_data_home(str(tmp_path / "new-home"))

    assert paths.MODELS_DIR == custom.resolve()
    assert paths.MODELS_DIR_CUSTOM is True


def test_set_data_home_moves_default_models_dir(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("MW_DATA_HOME", "")

    paths.set_data_home(str(tmp_path / "new-home"))

    assert paths.MODELS_DIR == (tmp_path / "new-home" / "models").resolve()
    assert paths.MODELS_DIR_CUSTOM is False
