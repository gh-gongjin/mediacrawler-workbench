# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""成品清单：按输出文件去重、以磁盘文件为准，同名历史与其它来源互不串。"""

from __future__ import annotations

from pathlib import Path

from api.services.tts import TtsManager

SOURCE = "data/downloads/clip.mp4"


def _manager() -> TtsManager:
    manager = TtsManager()
    manager._tasks.clear()
    return manager


def _task(
    path: Path,
    task_id: str,
    status: str = "completed",
    created_at: str = "2026-11-12T10:00:00",
    source_ref: str = SOURCE,
) -> dict:
    return {
        "id": task_id,
        "status": status,
        "format": "wav",
        "voice_id": "vc_1",
        "voice_name": "测试音色",
        "output_path": str(path),
        "output_name": path.name,
        "output_size": path.stat().st_size if path.is_file() else 0,
        "duration": 3.5,
        "source_kind": "material",
        "source_ref": source_ref,
        "title": "片段",
        "created_at": created_at,
        "finished_at": created_at,
        "error": None,
    }


def test_outputs_dedupes_by_file_and_keeps_history(tmp_path):
    output = tmp_path / "clip.tts.wav"
    output.write_bytes(b"RIFF" + b"\x00" * 64)
    other = tmp_path / "other.tts.wav"
    other.write_bytes(b"RIFF" + b"\x00" * 32)

    manager = _manager()
    manager._tasks = {
        "tt_new": _task(output, "tt_new", created_at="2026-11-12T12:00:00"),
        "tt_old": _task(output, "tt_old", created_at="2026-11-12T11:00:00"),
        "tt_failed": _task(output, "tt_failed", status="failed", created_at="2026-11-12T10:30:00"),
        "tt_elsewhere": _task(other, "tt_elsewhere", source_ref="data/downloads/other.mp4"),
    }

    result = manager.outputs("material", SOURCE)

    assert len(result["outputs"]) == 1
    entry = result["outputs"][0]
    assert entry["task_id"] == "tt_new"
    assert entry["name"] == "clip.tts.wav"
    assert entry["size"] == output.stat().st_size
    assert entry["versions"] == 2
    assert [item["task_id"] for item in entry["history"]] == ["tt_old", "tt_failed"]
    assert entry["history"][1]["status"] == "failed"
    assert manager.output_count("material", SOURCE) == 1


def test_outputs_skips_deleted_file_and_reports_active_task(tmp_path):
    gone = tmp_path / "clip.tts.wav"
    manager = _manager()
    manager._tasks = {
        "tt_done": _task(gone, "tt_done"),
        "tt_live": _task(gone, "tt_live", status="processing", created_at="2026-11-12T13:00:00"),
    }

    result = manager.outputs("material", SOURCE)

    # 任务记录还在但文件被删了：不算成品，只报告还在跑的任务
    assert result["outputs"] == []
    assert result["active_task"].id == "tt_live"
    assert manager.output_count("material", SOURCE) == 0


def test_outputs_without_source_returns_empty(tmp_path):
    output = tmp_path / "clip.tts.wav"
    output.write_bytes(b"RIFF" + b"\x00" * 64)
    manager = _manager()
    manager._tasks = {"tt_1": _task(output, "tt_1")}

    assert manager.outputs(None, SOURCE) == {"outputs": [], "active_task": None}
    assert manager.outputs("material", "") == {"outputs": [], "active_task": None}
