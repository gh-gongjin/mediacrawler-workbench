# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""提取文字：SRT 复用、段落切分、同目录产物、任务生命周期与真实媒体端到端。"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

import paths
from api.routers.text_extract import router as text_extract_router
from api.services import text_extract
from api.services.text_extract import (
    TextExtractError,
    TextExtractManager,
    compose_paragraphs,
    count_chars,
    parse_srt,
)


def _manager(monkeypatch, tmp_path: Path) -> TextExtractManager:
    """绕过构造器里的真实运行态读取，用最小状态做单元测试。"""
    monkeypatch.setattr(
        text_extract, "TASKS_PATH", tmp_path / ".runtime" / "text_extract_tasks.json"
    )
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    manager = TextExtractManager.__new__(TextExtractManager)
    manager._tasks = {}
    manager._runners = {}
    manager._semaphore = asyncio.Semaphore(1)
    return manager


def _task(task_id: str = "tx_1", **overrides: Any) -> Dict[str, Any]:
    task: Dict[str, Any] = {
        "id": task_id,
        "source_kind": "download",
        "source_ref": "dl_1",
        "title": "片段",
        "filename": "clip.mp4",
        "status": "completed",
        "stage": "",
        "progress": 100,
        "duration": 2.0,
        "source_size": 1000,
        "source_path": "",
        "output_path": "",
        "output_size": 100,
        "char_count": 8,
        "paragraphs": 1,
        "origin": "whisper",
        "subtitle_file": "",
        "error": None,
        "created_at": "2026-11-10T10:00:00",
        "finished_at": "2026-11-10T10:00:01",
    }
    task.update(overrides)
    return task


# ---------------------------------------------------------------------- SRT 复用


def test_parse_srt_tolerates_bom_missing_index_and_wrapped_lines():
    content = (
        "\ufeff1\n00:00:01,000 --> 00:00:02,500\n你好\n世界\n\n"
        "00:00:03,000 --> 00:00:04,000\n再见\n"
    )

    cues = parse_srt(content)

    assert cues == [(1.0, 2.5, "你好世界"), (3.0, 4.0, "再见")]


def test_subtitle_cues_prefers_chinese(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    source.with_suffix(".en.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8"
    )
    source.with_suffix(".zh.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8"
    )

    lang, name, cues = manager._subtitle_cues(source)

    assert (lang, name) == ("zh", "clip.zh.srt")
    assert cues[0][2] == "你好"


def test_subtitle_cues_returns_empty_when_no_subtitle(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")

    assert manager._subtitle_cues(source) == ("", "", [])


# ---------------------------------------------------------------------- 段落


def test_compose_paragraphs_merges_sentences_and_breaks_on_pause():
    body, paragraphs = compose_paragraphs(
        [
            (0.0, 1.0, "第一句。"),
            (1.2, 2.0, "第二句。"),
            (5.0, 6.0, "第三句。"),
        ]
    )

    assert body == "第一句。第二句。\n\n第三句。"
    assert paragraphs == 2


def test_compose_paragraphs_separates_unpunctuated_cues_by_line():
    body, paragraphs = compose_paragraphs(
        [
            (0.0, 1.0, "这个世界是可以作弊的"),
            (1.1, 2.0, "而且正大光明的作弊"),
        ]
    )

    assert body == "这个世界是可以作弊的\n而且正大光明的作弊"
    assert paragraphs == 1


def test_compose_paragraphs_wraps_long_unpunctuated_cue_at_soft_break():
    text = "一" * 50 + "，" + "二" * 50 + "，" + "三" * 50

    body, _paragraphs = compose_paragraphs([(0.0, 10.0, text)])

    lines = body.splitlines()
    assert len(lines) >= 3
    assert all(len(line) <= text_extract.LINE_CHARS_CJK for line in lines)
    assert "".join(lines) == text
    # 折行优先落在逗号后，标点不落行首
    assert any(line.endswith("，") for line in lines)
    assert not any(line[:1] in "，。！？" for line in lines)


def test_compose_paragraphs_merges_english_sentences():
    body, paragraphs = compose_paragraphs(
        [(0.0, 1.0, "Hello there."), (1.1, 2.0, "How are you?")]
    )

    assert body == "Hello there. How are you?"
    assert paragraphs == 1


def test_count_chars_ignores_whitespace():
    assert count_chars("第一句。\n\n第二句。") == 8


# ---------------------------------------------------------------------- 路径


def test_output_path_puts_text_next_to_source(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "合集" / "clip.mp4"

    output = manager._output_path("download", "dl_1", source)

    assert output == source.with_suffix(".txt")
    assert output.parent == source.parent


def test_output_path_reuses_own_previous_output(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    previous = source.with_suffix(".txt")
    previous.parent.mkdir(parents=True)
    previous.write_text("旧文本", encoding="utf-8")
    manager._tasks["tx_old"] = _task("tx_old", output_path=str(previous))

    assert manager._output_path("download", "dl_1", source) == previous


def test_output_path_adds_sequence_for_foreign_file(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    foreign = source.with_suffix(".txt")
    foreign.parent.mkdir(parents=True)
    foreign.write_text("用户自己的笔记", encoding="utf-8")

    output = manager._output_path("download", "dl_1", source)

    assert output.name == "clip (1).txt"


# ---------------------------------------------------------------------- 来源校验


def test_material_media_accepts_path_under_data_home(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")

    media = manager._material_media("data/downloads/dy/clip.mp4")

    assert media.path == source.resolve()
    assert media.title == "clip"


@pytest.mark.parametrize(
    "ref",
    ["", "/etc/passwd", "../secret.mp4", "C:\\Windows\\win.ini"],
)
def test_material_media_rejects_escaping_paths(monkeypatch, tmp_path, ref):
    manager = _manager(monkeypatch, tmp_path)

    with pytest.raises(TextExtractError) as excinfo:
        manager._material_media(ref)
    assert excinfo.value.status_code == 403


def test_material_media_reports_missing_file(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    with pytest.raises(TextExtractError) as excinfo:
        manager._material_media("data/downloads/dy/gone.mp4")
    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------- 重启


def test_load_adopts_finished_output_and_fails_missing(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = tmp_path / "data" / "downloads" / "提取" / "文字" / "clip.txt"
    output.parent.mkdir(parents=True)
    output.write_text("段落一。\n\n段落二。\n", encoding="utf-8")
    payload = [
        _task(
            "tx_done",
            status="processing",
            part_path=str(output.with_name("clip.part.txt")),
            output_path=str(output),
            output_size=None,
            char_count=0,
            paragraphs=0,
            finished_at=None,
        ),
        _task(
            "tx_lost",
            status="queued",
            output_path=str(tmp_path / "data" / "downloads" / "提取" / "文字" / "gone.txt"),
        ),
    ]
    text_extract.TASKS_PATH.parent.mkdir(parents=True)
    text_extract.TASKS_PATH.write_text(json.dumps(payload), encoding="utf-8")

    manager._load()

    done = manager._tasks["tx_done"]
    assert done["status"] == "completed"
    assert done["progress"] == 100
    assert done["char_count"] == 8
    assert done["paragraphs"] == 2
    assert "part_path" not in done
    lost = manager._tasks["tx_lost"]
    assert lost["status"] == "failed"
    assert lost["error"] == text_extract.RESTART_INTERRUPTED


# ---------------------------------------------------------------------- 启动


def _stub_start(manager, tmp_path: Path, source: Path, cues=None):
    calls = {"transcribe": 0}
    manager._media = lambda kind, ref: text_extract._Media(source, "片段")
    manager._probe = lambda path: {"duration": 2.0, "has_audio": True, "size": 1000}
    manager._subtitle_cues = lambda path: (
        ("zh", "clip.zh.srt", cues) if cues else ("", "", [])
    )

    async def fake_transcribe(task):
        calls["transcribe"] += 1
        return "zh", cues or [(0.0, 1.0, "第一句。"), (1.2, 2.0, "第二句。")], 2.0

    manager._transcribe = fake_transcribe

    async def fake_run(task_id: str) -> None:
        manager._runners.pop(task_id, None)

    manager._run = fake_run
    return source.with_suffix(".txt"), calls


@pytest.mark.asyncio
async def test_start_is_idempotent_for_same_source(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    output, _calls = _stub_start(manager, tmp_path, source)

    first = manager.start("download", "dl_1")
    second = manager.start("download", "dl_1")
    assert second.id == first.id

    manager._tasks[first.id]["status"] = "completed"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("旧文本\n", encoding="utf-8")
    again = manager.start("download", "dl_1")
    assert again.id == first.id


@pytest.mark.asyncio
async def test_force_replaces_previous_output(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    output, _calls = _stub_start(manager, tmp_path, source)

    first = manager.start("download", "dl_1")
    manager._tasks[first.id]["status"] = "completed"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("旧文本\n", encoding="utf-8")

    again = manager.start("download", "dl_1", force=True)

    assert again.id != first.id
    assert first.id not in manager._tasks
    assert not output.exists()


def test_start_rejects_file_without_audio_when_no_subtitle(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    _stub_start(manager, tmp_path, source)
    manager._probe = lambda path: {"duration": 2.0, "has_audio": False, "size": 1000}

    with pytest.raises(TextExtractError) as excinfo:
        manager.start("download", "dl_1")
    assert excinfo.value.status_code == 400
    assert "没有音轨" in excinfo.value.message


def test_start_requires_whisper_model_when_no_subtitle(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    _stub_start(manager, tmp_path, source)
    monkeypatch.setattr(
        text_extract.subtitle_manager,
        "model_status",
        lambda: {"whisper": {"ready": False}, "sense_voice": {"ready": False}},
    )

    with pytest.raises(TextExtractError) as excinfo:
        manager.start("download", "dl_1")
    assert excinfo.value.status_code == 409
    assert excinfo.value.detail == "whisper"


@pytest.mark.asyncio
async def test_start_accepts_sense_voice_only(monkeypatch, tmp_path):
    """只下了新识别引擎也该能提取文字，不必再下 Whisper。"""
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    _stub_start(manager, tmp_path, source)
    monkeypatch.setattr(
        text_extract.subtitle_manager,
        "model_status",
        lambda: {"whisper": {"ready": False}, "sense_voice": {"ready": True}},
    )

    task = manager.start("download", "dl_1")

    assert task.status == "queued"


@pytest.mark.asyncio
async def test_start_allows_missing_model_when_subtitle_exists(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    _stub_start(manager, tmp_path, source, cues=[(0.0, 1.0, "你好。")])
    monkeypatch.setattr(
        text_extract.subtitle_manager,
        "model_status",
        lambda: {"whisper": {"ready": False}, "sense_voice": {"ready": False}},
    )

    task = manager.start("download", "dl_1")

    assert task.origin == "subtitle"
    assert task.subtitle_file == "clip.zh.srt"


# ---------------------------------------------------------------------- 取消


@pytest.mark.asyncio
async def test_cancel_marks_task_and_removes_partial_file(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    part = tmp_path / "clip.part.txt"
    part.write_text("半截", encoding="utf-8")
    manager._tasks["tx_1"] = _task(
        status="processing", stage="transcribing", part_path=str(part)
    )

    result = await manager.cancel("tx_1")

    assert result.status == "canceled"
    assert result.error == "已取消提取"
    assert not part.exists()
    assert "part_path" not in manager._tasks["tx_1"]


# ---------------------------------------------------------------------- 读取


def test_read_file_returns_output_text(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    output = source.with_suffix(".txt")
    output.write_text("第一段。\n\n第二段。\n", encoding="utf-8")
    manager._tasks["tx_1"] = _task("tx_1", output_path=str(output))
    manager._media = lambda kind, ref: text_extract._Media(source, "片段")

    result = manager.read_file("download", "dl_1")

    assert result["content"].startswith("第一段。")
    assert result["char_count"] == 8
    assert result["paragraphs"] == 2


def test_read_file_reports_missing_output(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    manager._media = lambda kind, ref: text_extract._Media(source, "片段")

    with pytest.raises(TextExtractError) as excinfo:
        manager.read_file("download", "dl_1")
    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------- 路由


def test_router_exposes_text_extract_endpoints():
    routes = {route.path for route in text_extract_router.routes}

    assert routes == {
        "/text-extract/inspect",
        "/text-extract/start",
        "/text-extract/tasks",
        "/text-extract/tasks/{task_id}",
        "/text-extract/tasks/{task_id}/cancel",
        "/text-extract/file",
        "/text-extract/polish",
        "/text-extract/polish/apply",
    }


# ---------------------------------------------------------------------- 校对


def _stub_polish(manager, source: Path, reply: str):
    manager._media = lambda kind, ref: text_extract._Media(source, "片段")
    calls = {"count": 0}

    async def fake_chat(config, messages, **kwargs):
        calls["count"] += 1
        return reply

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        text_extract.text_polish.model_settings,
        "resolve_settings",
        lambda: {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-test",
        },
    )
    monkeypatch.setattr(text_extract.text_polish.model_settings, "chat", fake_chat)
    return calls, monkeypatch


@pytest.mark.asyncio
async def test_polish_apply_and_revert_keep_original(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    output = source.with_suffix(".txt")
    output.write_text("且把那半壶酒，举手紧古灯。\n", encoding="utf-8")
    manager._tasks["tx_1"] = _task("tx_1", output_path=str(output))
    calls, patch = _stub_polish(
        manager, source, '{"text": "且把那半壶酒，举杯敬孤灯。"}'
    )

    try:
        result = await manager.polish("download", "dl_1")
        assert result["skipped"] == 0
        assert result["changed"] > 0
        assert "举杯敬孤灯" in result["content"]
        assert result["model"] == "deepseek-chat"
        # 差异清单与歌词标记随校对结果一起回给前端
        assert result["diffs"] and result["diffs"][0]["before"]
        assert result["diffs"][0]["after"]
        assert result["lyrics"] is False

        applied = manager.apply_polish("download", "dl_1", result["content"])
        sidecar = output.with_name("clip.校对.txt")
        assert sidecar.is_file()
        assert applied["polished"] is True
        assert "举杯敬孤灯" in applied["content"]
        assert manager.read_file("download", "dl_1")["polished"] is True
        assert manager.download_path("download", "dl_1") == sidecar

        reverted = manager.revert_polish("download", "dl_1")
        assert reverted["polished"] is False
        assert "举手紧古灯" in reverted["content"]
        assert not sidecar.exists()
        assert calls["count"] == 1
    finally:
        patch.undo()


@pytest.mark.asyncio
async def test_polish_keeps_chunk_when_reply_rewrites_it(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    output = source.with_suffix(".txt")
    output.write_text("第一句。第二句。\n", encoding="utf-8")
    manager._tasks["tx_1"] = _task("tx_1", output_path=str(output))
    patch = None

    try:
        _calls, patch = _stub_polish(
            manager, source, '{"text": "这是一段完全不相干的另一篇长文内容。"}'
        )
        result = await manager.polish("download", "dl_1")

        assert result["skipped"] == 1
        assert result["changed"] == 0
        assert "第一句。" in result["content"]
    finally:
        if patch is not None:
            patch.undo()


def test_apply_polish_rejects_unrelated_content(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x00")
    output = source.with_suffix(".txt")
    output.write_text("第一句。第二句。\n", encoding="utf-8")
    manager._tasks["tx_1"] = _task("tx_1", output_path=str(output))
    manager._media = lambda kind, ref: text_extract._Media(source, "片段")

    with pytest.raises(TextExtractError) as excinfo:
        manager.apply_polish("download", "dl_1", "短。")

    assert excinfo.value.status_code == 400
    assert not output.with_name("clip.校对.txt").exists()


# ---------------------------------------------------------------------- 实跑


def _make_sample_video(path: Path, seconds: float = 1.5) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = "ffmpeg"
    from media_downloader.ffmpeg import ffmpeg_path

    ffmpeg = ffmpeg_path() or ffmpeg
    cmd = [
        ffmpeg,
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


@pytest.mark.asyncio
async def test_extract_writes_text_then_reuses_subtitle(monkeypatch, tmp_path):
    from media_downloader.ffmpeg import ffmpeg_path, ffprobe_path

    if not (ffmpeg_path() and ffprobe_path()):
        pytest.skip("需要 ffmpeg/ffprobe")

    manager = _manager(monkeypatch, tmp_path)
    source = tmp_path / "data" / "downloads" / "dy" / "合集" / "clip.mp4"
    _make_sample_video(source)
    monkeypatch.setattr(
        text_extract.link_download_manager, "media_path", lambda ref: source
    )
    monkeypatch.setattr(
        text_extract.link_download_manager,
        "job_dict",
        lambda ref: {"title": "片段", "url": "https://example.com/v"},
    )
    monkeypatch.setattr(
        text_extract.subtitle_manager,
        "model_status",
        lambda: {"whisper": {"ready": True}, "sense_voice": {"ready": False}},
    )
    calls = {"transcribe": 0, "permissive": []}

    async def fake_transcribe(
        path, on_progress=None, should_cancel=None, permissive=False, prose=False
    ):
        calls["transcribe"] += 1
        calls["permissive"].append((permissive, prose))
        if on_progress:
            on_progress("extracting", 5)
            on_progress("transcribing", 60)
        return "zh", [(0.0, 1.0, "第一句。"), (1.2, 2.0, "第二句。")], 1.5

    monkeypatch.setattr(
        text_extract.subtitle_manager, "transcribe_path", fake_transcribe
    )

    task = manager.start("download", "dl_1")
    await asyncio.wait_for(manager._runners[task.id], timeout=60)
    done = manager.get_task(task.id)

    assert done.status == "completed"
    assert done.origin == "whisper"
    assert done.output_name == "clip.txt"
    assert done.char_count == 8
    assert done.paragraphs == 1
    output = tmp_path / done.output_path
    assert output == source.with_suffix(".txt")
    assert output.read_text(encoding="utf-8") == "第一句。第二句。\n"
    assert source.is_file()
    assert [item.name for item in manager._existing_output("download", "dl_1")] == [
        "clip.txt"
    ]
    assert manager.read_file("download", "dl_1")["char_count"] == 8
    assert calls["transcribe"] == 1
    assert calls["permissive"] == [(True, True)]

    # 已有字幕时直接复用，不再跑模型
    source.with_suffix(".zh.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n字幕里的第一句。\n\n"
        "2\n00:00:01,200 --> 00:00:02,000\n字幕里的第二句。\n",
        encoding="utf-8",
    )
    redo = manager.start("download", "dl_1", force=True)
    assert redo.id != task.id
    await asyncio.wait_for(manager._runners[redo.id], timeout=60)
    redone = manager.get_task(redo.id)

    assert redone.status == "completed"
    assert redone.origin == "subtitle"
    assert redone.subtitle_file == "clip.zh.srt"
    assert calls["transcribe"] == 1
    assert "字幕里的第一句" in output.read_text(encoding="utf-8")
