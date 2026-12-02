# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""提取音频：选流、格式决策、同目录产物、重新提取与任务生命周期。"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

import paths
from api.routers import library as library_router
from api.routers.audio_extract import router as audio_extract_router
from api.services import audio_extract
from api.services.audio_extract import AudioExtractError, AudioExtractManager


def _manager(monkeypatch, tmp_path: Path) -> AudioExtractManager:
    """绕过构造器里的真实运行态读取，用最小状态做单元测试。"""
    monkeypatch.setattr(
        audio_extract, "TASKS_PATH", tmp_path / ".runtime" / "audio_extract_tasks.json"
    )
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    manager = AudioExtractManager.__new__(AudioExtractManager)
    manager._tasks = {}
    manager._procs = {}
    manager._runners = {}
    manager._probes = {}
    manager._semaphore = asyncio.Semaphore(1)
    return manager


def _task(task_id: str = "ae_1", **overrides: Any) -> Dict[str, Any]:
    task: Dict[str, Any] = {
        "id": task_id,
        "source_kind": "download",
        "source_ref": "dl_1",
        "title": "片段",
        "filename": "clip.mp4",
        "format": "m4a",
        "track_index": 1,
        "codec": "aac",
        "mode": "copy",
        "status": "completed",
        "stage": "",
        "progress": 100,
        "duration": 1.5,
        "source_size": 1000,
        "source_path": "",
        "output_path": "",
        "output_size": 100,
        "error": None,
        "created_at": "2026-11-10T10:00:00",
        "finished_at": "2026-11-10T10:00:01",
    }
    task.update(overrides)
    return task


def _has_ffmpeg() -> bool:
    return bool(audio_extract.ffmpeg_path() and audio_extract.ffprobe_path())


# ---------------------------------------------------------------------- 选路


def test_mode_prefers_copy_for_compatible_codecs(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    assert manager._mode("m4a", "aac") == "copy"
    assert manager._mode("m4a", "alac") == "copy"
    assert manager._mode("mp3", "mp3") == "copy"
    assert manager._mode("wav", "pcm_s16le") == "copy"
    assert manager._mode("m4a", "opus") == "transcode"
    assert manager._mode("mp3", "aac") == "transcode"
    assert manager._mode("wav", "aac") == "transcode"


def test_track_of_prefers_default_then_first(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    tracks = [
        {"index": 1, "codec": "aac", "default": False},
        {"index": 2, "codec": "ac3", "default": True},
    ]

    assert manager._track_of(tracks, None)["index"] == 2
    assert manager._track_of(tracks, 1)["index"] == 1
    assert manager._track_of([tracks[0]], None)["index"] == 1


def test_track_of_rejects_unknown_index(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    with pytest.raises(AudioExtractError) as excinfo:
        manager._track_of([{"index": 1, "codec": "aac"}], 9)
    assert excinfo.value.status_code == 400


# ---------------------------------------------------------------------- 来源


def test_material_media_accepts_path_under_data_home(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00" * 16)

    media = manager._material_media("data/downloads/dy/clip.mp4")

    assert media.path == source.resolve()
    assert media.title == "clip"


@pytest.mark.parametrize(
    "ref",
    ["", "/etc/passwd", "..\\secret.mp4", "../secret.mp4", "C:\\Windows\\win.ini"],
)
def test_material_media_rejects_escaping_paths(monkeypatch, tmp_path, ref):
    manager = _manager(monkeypatch, tmp_path)

    with pytest.raises(AudioExtractError) as excinfo:
        manager._material_media(ref)
    assert excinfo.value.status_code == 403


def test_material_media_reports_missing_file(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    with pytest.raises(AudioExtractError) as excinfo:
        manager._material_media("data/downloads/dy/gone.mp4")
    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------- 路径


def test_output_path_puts_audio_next_to_source(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "合集" / "clip.mp4"

    output = manager._output_path("download", "dl_1", source, "m4a", 1)

    assert output == source.with_suffix(".m4a")
    assert output.parent == source.parent


def test_output_path_reuses_own_previous_output(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    previous = source.with_suffix(".m4a")
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"old")
    manager._tasks["ae_old"] = _task(
        "ae_old", output_path=str(previous), track_index=1
    )

    output = manager._output_path("download", "dl_1", source, "m4a", 1)

    assert output == previous


def test_output_path_adds_sequence_for_foreign_file(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    foreign = source.with_suffix(".mp3")
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"user file")

    output = manager._output_path("download", "dl_1", source, "mp3", 1)

    assert output.name == "clip (1).mp3"


def test_output_path_does_not_reuse_other_track_output(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    other_track = source.with_suffix(".m4a")
    other_track.parent.mkdir(parents=True)
    other_track.write_bytes(b"track 2")
    manager._tasks["ae_2"] = _task(
        "ae_2", output_path=str(other_track), track_index=2
    )

    output = manager._output_path("download", "dl_1", source, "m4a", 1)

    assert output.name == "clip (1).m4a"


# ---------------------------------------------------------------------- 命令


def test_command_copy_m4a_streams_codec(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(audio_extract, "ffmpeg_path", lambda: "ffmpeg")
    task = _task(
        mode="copy",
        source_path=str(tmp_path / "clip.mp4"),
        part_path=str(tmp_path / "clip.part.m4a"),
    )

    cmd = manager._command(task)

    assert cmd[0] == "ffmpeg"
    assert cmd[cmd.index("-map") + 1] == "0:1"
    assert cmd[cmd.index("-c:a") + 1] == "copy"
    assert "-movflags" in cmd and "+faststart" in cmd
    assert cmd[-1].endswith("clip.part.m4a")


def test_command_transcodes_mp3_and_wav(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(audio_extract, "ffmpeg_path", lambda: "ffmpeg")
    base = dict(
        mode="transcode",
        source_path=str(tmp_path / "clip.mp4"),
        part_path=str(tmp_path / "clip.part"),
    )

    mp3 = manager._command(_task(format="mp3", **base))
    wav = manager._command(_task(format="wav", **base))
    m4a = manager._command(_task(format="m4a", **base))

    assert mp3[mp3.index("-c:a") + 1] == "libmp3lame"
    assert mp3[mp3.index("-b:a") + 1] == "256k"
    assert wav[wav.index("-c:a") + 1] == "pcm_s16le"
    assert m4a[m4a.index("-c:a") + 1] == "aac"
    assert m4a[m4a.index("-b:a") + 1] == "192k"


# ---------------------------------------------------------------------- 重启


def test_load_adopts_finished_output_and_fails_missing(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = tmp_path / "data" / "downloads" / "提取" / "音频" / "clip.m4a"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"audio")
    payload = [
        _task(
            "ae_done",
            status="queued",
            progress=40,
            part_path=str(output.with_suffix(".part.m4a")),
            output_path=str(output),
            output_size=None,
            finished_at=None,
        ),
        _task(
            "ae_lost",
            status="processing",
            output_path=str(tmp_path / "data" / "downloads" / "提取" / "音频" / "gone.m4a"),
        ),
    ]
    audio_extract.TASKS_PATH.parent.mkdir(parents=True)
    audio_extract.TASKS_PATH.write_text(json.dumps(payload), encoding="utf-8")

    manager._load()

    done = manager._tasks["ae_done"]
    assert done["status"] == "completed"
    assert done["progress"] == 100
    assert done["output_size"] == 5
    assert "part_path" not in done
    lost = manager._tasks["ae_lost"]
    assert lost["status"] == "failed"
    assert lost["error"] == audio_extract.RESTART_INTERRUPTED


# ---------------------------------------------------------------------- 启动


def _stub_start(manager, monkeypatch, tmp_path, source: Path):
    monkeypatch.setattr(audio_extract, "ffmpeg_path", lambda: "ffmpeg")
    output = source.with_suffix(".m4a")

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._media = lambda kind, ref: audio_extract._Media(source, "片段")
    manager._probe = lambda path: {
        "tracks": [{"index": 1, "codec": "aac", "default": True}],
        "duration": 2.0,
        "size": 1000,
    }
    manager._output_path = lambda kind, ref, path, fmt, track_index: path.with_suffix(
        f".{fmt}"
    )
    manager._run = fake_run
    return output


def test_start_rejects_audio_source_with_same_format(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.m4a"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00" * 16)
    _stub_start(manager, monkeypatch, tmp_path, source)

    with pytest.raises(AudioExtractError) as excinfo:
        manager.start("download", "dl_1", "m4a")

    assert excinfo.value.status_code == 400
    assert "已经是该格式" in excinfo.value.message
    assert source.is_file()


@pytest.mark.asyncio
async def test_start_is_idempotent_for_same_source(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00" * 16)
    output = _stub_start(manager, monkeypatch, tmp_path, source)

    first = manager.start("download", "dl_1", "m4a")
    second = manager.start("download", "dl_1", "m4a")
    assert second.id == first.id

    manager._tasks[first.id]["status"] = "completed"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"audio")
    again = manager.start("download", "dl_1", "m4a")
    assert again.id == first.id

    other = manager.start("download", "dl_1", "mp3")
    assert other.id != first.id
    assert other.format == "mp3"


@pytest.mark.asyncio
async def test_force_replaces_previous_output(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00" * 16)
    output = _stub_start(manager, monkeypatch, tmp_path, source)

    first = manager.start("download", "dl_1", "m4a")
    manager._tasks[first.id]["status"] = "completed"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"old audio")

    again = manager.start("download", "dl_1", "m4a", force=True)

    assert again.id != first.id
    assert first.id not in manager._tasks
    assert not output.exists()
    assert again.output_name == "clip.m4a"


def test_start_rejects_unknown_format(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    with pytest.raises(AudioExtractError) as excinfo:
        manager.start("download", "dl_1", "ogg")
    assert excinfo.value.status_code == 400


# ---------------------------------------------------------------------- 取消


@pytest.mark.asyncio
async def test_cancel_removes_partial_file(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    part = tmp_path / "clip.part.m4a"
    part.write_bytes(b"\x00" * 8)
    manager._tasks["ae_1"] = _task(
        status="processing", stage="extracting", part_path=str(part)
    )

    result = await manager.cancel("ae_1")

    assert result.status == "canceled"
    assert result.error == "已取消提取"
    assert not part.exists()
    assert "part_path" not in manager._tasks["ae_1"]


# ---------------------------------------------------------------------- 成品列表


def test_existing_output_only_lists_finished_files(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = tmp_path / "data" / "downloads" / "dy" / "clip.m4a"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"audio")
    manager._tasks["ae_1"] = _task("ae_1", output_path=str(output))
    manager._tasks["ae_2"] = _task(
        "ae_2", output_path=str(output.with_name("lost.m4a"))
    )
    manager._tasks["ae_3"] = _task(
        "ae_3", status="processing", output_path=str(output)
    )

    outputs = manager._existing_output("download", "dl_1")

    assert [item.task_id for item in outputs] == ["ae_1"]
    assert outputs[0].path == "data/downloads/dy/clip.m4a"
    assert outputs[0].name == "clip.m4a"


def test_library_no_longer_exposes_extract_source():
    assert "extract" not in library_router.SOURCES
    assert not hasattr(library_router, "SOURCE_EXTRACT")
    assert "extract" not in library_router.SOURCE_LABELS


def test_router_exposes_audio_extract_endpoints():
    routes = {route.path for route in audio_extract_router.routes}

    assert routes == {
        "/audio-extract/inspect",
        "/audio-extract/start",
        "/audio-extract/tasks",
        "/audio-extract/tasks/{task_id}",
        "/audio-extract/tasks/{task_id}/cancel",
        "/audio-extract/formats",
    }


# ---------------------------------------------------------------------- 实跑


def _make_sample_video(path: Path, seconds: float = 1.5) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        audio_extract.ffmpeg_path(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={seconds}:size=160x120:rate=15",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={seconds}",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "mpeg4",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要 ffmpeg/ffprobe")
def test_probe_reads_all_audio_tracks(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "two_tracks.mp4"
    source.parent.mkdir(parents=True)
    _make_sample_video(source)

    info = manager._probe(source)

    assert len(info["tracks"]) == 1
    track = info["tracks"][0]
    assert track["codec"] == "aac"
    assert track["channels"] == 1
    assert 1.0 <= info["duration"] <= 2.2


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要 ffmpeg/ffprobe")
@pytest.mark.asyncio
async def test_extract_m4a_copies_then_mp3_transcodes(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "合集" / "clip.mp4"
    _make_sample_video(source)
    monkeypatch.setattr(
        audio_extract.link_download_manager, "media_path", lambda ref: source
    )
    monkeypatch.setattr(
        audio_extract.link_download_manager,
        "job_dict",
        lambda ref: {"title": "片段", "url": "https://example.com/v"},
    )

    copy_task = manager.start("download", "dl_1", "m4a")
    assert copy_task.mode == "copy"
    await asyncio.wait_for(manager._runners[copy_task.id], timeout=60)
    copied = manager.get_task(copy_task.id)

    assert copied.status == "completed"
    assert copied.progress == 100
    assert copied.output_name == "clip.m4a"
    copied_path = tmp_path / copied.output_path
    assert copied_path == source.with_suffix(".m4a")
    assert copied_path.is_file()
    assert source.is_file()
    assert manager._probe(copied_path)["tracks"][0]["codec"] == "aac"
    assert [item.name for item in manager._existing_output("download", "dl_1")] == [
        "clip.m4a"
    ]

    redo = manager.start("download", "dl_1", "m4a", force=True)
    assert redo.id != copy_task.id
    await asyncio.wait_for(manager._runners[redo.id], timeout=60)
    redone = manager.get_task(redo.id)
    assert redone.status == "completed"
    assert redone.output_name == "clip.m4a"
    assert copied_path.is_file()
    with pytest.raises(AudioExtractError) as excinfo:
        manager.get_task(copy_task.id)
    assert excinfo.value.status_code == 404
    assert len(manager._existing_output("download", "dl_1")) == 1

    transcode_task = manager.start("download", "dl_1", "mp3")
    assert transcode_task.mode == "transcode"
    await asyncio.wait_for(manager._runners[transcode_task.id], timeout=60)
    transcoded = manager.get_task(transcode_task.id)

    assert transcoded.status == "completed"
    assert transcoded.output_name == "clip.mp3"
    assert tmp_path / transcoded.output_path == source.with_suffix(".mp3")
    assert manager._probe(tmp_path / transcoded.output_path)["tracks"][0]["codec"] == "mp3"
