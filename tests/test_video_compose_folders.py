# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""应用内文件夹浏览器：只读目录列表、路径解析与本机访问限制。"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import api.routers.video_compose as vc
from api.services.video_compose import VideoComposeError


class _Request:
    def __init__(self, host: str):
        self.client = SimpleNamespace(host=host)


def _library(tmp_path: Path) -> Path:
    root = tmp_path / "素材"
    (root / "b").mkdir(parents=True)
    (root / "a").mkdir()
    (root / ".hidden").mkdir()
    (root / "说明.txt").write_text("not a folder", encoding="utf-8")
    return root


def test_browse_lists_only_visible_subfolders(tmp_path):
    root = _library(tmp_path)

    payload = vc._browse_folders(str(root))

    assert payload["current"] == str(root.resolve())
    assert [item["name"] for item in payload["entries"]] == ["a", "b"]
    assert all(Path(item["path"]).is_dir() for item in payload["entries"])
    assert payload["parent"] == str(tmp_path.resolve())
    assert payload["segments"][-1] == {"name": "素材", "path": str(root.resolve())}
    assert payload["truncated"] is False


def test_browse_reports_truncation(tmp_path, monkeypatch):
    root = tmp_path / "many"
    for name in ("a", "b", "c"):
        (root / name).mkdir(parents=True)
    monkeypatch.setattr(vc, "_FOLDER_ENTRY_LIMIT", 2)

    payload = vc._browse_folders(str(root))

    assert [item["name"] for item in payload["entries"]] == ["a", "b"]
    assert payload["truncated"] is True


def test_browse_rejects_missing_folder_and_file(tmp_path):
    with pytest.raises(VideoComposeError) as missing:
        vc._browse_folders(str(tmp_path / "nope"))
    assert missing.value.status_code == 404

    file_path = tmp_path / "note.txt"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(VideoComposeError) as not_dir:
        vc._browse_folders(str(file_path))
    assert not_dir.value.status_code == 404


def test_browse_defaults_to_data_home(tmp_path, monkeypatch):
    data_home = tmp_path / "data-home"
    data_home.mkdir()
    monkeypatch.setattr(vc.paths, "DATA_HOME", data_home)

    payload = vc._browse_folders("")

    assert payload["current"] == str(data_home.resolve())
    assert any(place["key"] == "data" for place in payload["places"])
    assert payload["roots"]


def test_folder_browsing_is_loopback_only():
    vc._require_local(_Request("127.0.0.1"))
    vc._require_local(_Request("::1"))
    vc._require_local(_Request("testclient"))

    with pytest.raises(HTTPException) as lan:
        vc._require_local(_Request("192.168.1.20"))
    assert lan.value.status_code == 403
