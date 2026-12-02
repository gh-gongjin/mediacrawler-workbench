# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 视频总结 P0/P1 优化的单元测试。

覆盖：分层抽样保覆盖、时间戳压缩、缺失分钟摘录兼容两种格式、转写缓存
命中与失效、长视频分流阈值、分块、map-reduce 全片覆盖、单块降级与块缓存。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from api.services import model_settings, subtitle, summary

LONG_OVERVIEW = "作者先说清楚核心观点，然后用三个例子支撑，最后给出可以立刻执行的建议。" * 5

DENSE_522 = [0, 65, 130, 195, 260, 325, 390, 455, 510]
DENSE_300 = [0, 61, 122, 183, 244, 290]


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(summary, "TASKS_PATH", tmp_path / ".runtime" / "summary_tasks.json")
    monkeypatch.setattr(summary, "CACHE_DIR", tmp_path / ".runtime" / "summary_cache")
    monkeypatch.setattr(model_settings, "_store_path", lambda: tmp_path / ".runtime" / "model_settings.json")


def _manager() -> summary.SummaryManager:
    return summary.SummaryManager()


def _video(tmp_path: Path, name: str = "clip.mp4") -> Path:
    path = tmp_path / "data" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    return path


def _patch_video(monkeypatch, video: Path, duration: float = 522.0) -> None:
    monkeypatch.setattr(subtitle.subtitle_manager, "resolve_video", lambda ref: video)
    monkeypatch.setattr(
        subtitle.subtitle_manager, "_probe", lambda path: {"duration": duration, "has_audio": True}
    )


def _patch_settings(monkeypatch) -> None:
    monkeypatch.setattr(
        model_settings,
        "resolve_settings",
        lambda override=None: {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-test",
        },
    )


def _good_reply(starts) -> str:
    return json.dumps(
        {
            "overview": LONG_OVERVIEW,
            "points": [
                {
                    "start": start,
                    "title": f"要点{index}",
                    "detail": "这一段讲了核心论点、具体例子和最终结论。",
                }
                for index, start in enumerate(starts)
            ],
            "keywords": ["论点", "例子", "结论", "行动"],
            "quote": {"text": "引用", "start": starts[0]},
        },
        ensure_ascii=False,
    )


def _generate(
    manager: summary.SummaryManager, ref: str, force: bool = False, title: str | None = None
) -> summary.SummaryTask:
    async def scenario():
        task = await manager.generate(ref, force, title)
        await manager._runners[task.id]
        return manager.get_task(task.id)

    return asyncio.run(scenario())


# --------------------------------------------------------------- P0 抽样 / 压缩


def test_sample_lines_keeps_one_point_per_minute():
    lines = []
    for minute in range(10):
        for second in range(0, 60, 10):
            lines.append((float(minute * 60 + second), f"第{minute}分钟第{second}秒的一句话内容"))

    sampled = summary._sample_lines(lines, budget=200)

    minutes = {int(start // 60) for start, _text in sampled}
    assert minutes == set(range(10))
    assert len(sampled) < len(lines)


def test_format_transcript_groups_lines_within_minute():
    lines = [(1.0, "甲"), (5.0, "乙"), (9.0, "丙"), (62.0, "丁"), (65.0, "戊")]

    out = summary._format_transcript(lines, compress=True).splitlines()

    assert out[0] == "[00:01] 甲"
    assert out[1] == "乙"
    assert out[2] == "丙"
    assert out[3] == "[01:02] 丁"
    assert out[4] == "戊"


def test_transcript_excerpt_handles_grouped_lines():
    transcript = "\n".join(
        ["[00:01] 开头", "继续", "[01:02] 第二分钟", "第二分钟续", "[02:00] 第三分钟"]
    )

    excerpt = summary._transcript_excerpt(transcript, [1])

    assert "[01:02] 第二分钟" in excerpt
    assert "第二分钟续" in excerpt
    assert "开头" not in excerpt


def test_transcript_excerpt_backward_compatible_with_per_line_format():
    transcript = "[00:00] 开头\n[01:00] 第一分钟\n[02:10] 第二分钟"

    assert summary._transcript_excerpt(transcript, [2]) == "[02:10] 第二分钟"


# --------------------------------------------------------------- P0-d 转写缓存


def test_transcript_cache_skips_whisper_on_regenerate(tmp_path, monkeypatch):
    video = _video(tmp_path)
    _patch_video(monkeypatch, video, duration=522.0)
    _patch_settings(monkeypatch)
    calls = {"whisper": 0}

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        calls["whisper"] += 1
        return "zh", [(0.0, 1.5, "第一句"), (3.0, 4.5, "第二句")], 522.0

    async def fake_chat(config, messages, **kwargs):
        return _good_reply(DENSE_522)

    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_cues", fake_transcribe)
    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    first = _generate(manager, "data/clip.mp4")
    again = _generate(manager, "data/clip.mp4", force=True)

    assert first.status == "completed"
    assert again.status == "completed"
    assert calls["whisper"] == 1


def test_transcript_cache_invalidated_when_video_changes(tmp_path, monkeypatch):
    video = _video(tmp_path)
    _patch_video(monkeypatch, video, duration=522.0)
    _patch_settings(monkeypatch)
    calls = {"whisper": 0}

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        calls["whisper"] += 1
        return "zh", [(0.0, 1.5, "第一句"), (3.0, 4.5, "第二句")], 522.0

    async def fake_chat(config, messages, **kwargs):
        return _good_reply(DENSE_522)

    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_cues", fake_transcribe)
    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    _generate(manager, "data/clip.mp4")
    video.write_bytes(b"video-changed-and-longer")
    os.utime(video, None)
    _generate(manager, "data/clip.mp4", force=True)

    assert calls["whisper"] == 2


# --------------------------------------------------------------- P1 分流 / 分块


def test_should_map_reduce_thresholds():
    assert summary._should_map_reduce(1300.0, 1000) is True
    assert summary._should_map_reduce(600.0, summary.MAX_TRANSCRIPT_CHARS + 1) is True
    assert summary._should_map_reduce(600.0, summary.MAX_TRANSCRIPT_CHARS) is False
    assert summary._should_map_reduce(1199.0, summary.MAX_TRANSCRIPT_CHARS - 1) is False


def test_chunk_lines_splits_by_time_and_keeps_all_lines():
    cues = [(float(minute * 60), float(minute * 60 + 5), f"第{minute}分钟") for minute in range(25)]

    chunks = summary._chunk_lines(cues, chunk_seconds=480)

    assert len(chunks) >= 3
    for start, end, _lines in chunks:
        assert end - start < 480
    flat = [(start, text) for _a, _b, lines in chunks for start, text in lines]
    assert flat == [(float(minute * 60), f"第{minute}分钟") for minute in range(25)]


def _map_reduce_chat(fail_marker=None):
    map_calls = {"n": 0}

    async def fake_chat(config, messages, **kwargs):
        system = messages[0]["content"]
        if system == summary.MAP_SYSTEM_PROMPT:
            map_calls["n"] += 1
            user = messages[1]["content"]
            # 按块内容固定失败，重试也会命中同一段，才能测出「降级不是重试成功」
            if fail_marker is not None and fail_marker in user:
                raise model_settings.ModelSettingsError("分段失败", status_code=502)
            match = re.search(r"\[(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})\]", user)
            start = int(match.group(1)) * 60 + int(match.group(2))
            end = int(match.group(3)) * 60 + int(match.group(4))
            starts = list(range(start, end + 1, 60))
            return json.dumps(
                {
                    "summary": f"{start}-{end} 段概括",
                    "points": [
                        {
                            "start": second,
                            "title": f"要点{second}",
                            "detail": "这一段讲了核心论点、具体例子和最终结论。",
                        }
                        for second in starts
                    ],
                    "keywords": ["关键词"],
                    "quote": {"text": "分段原话", "start": start},
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "overview": LONG_OVERVIEW,
                "keywords": ["论点", "例子"],
                "quote": {"text": "分段原话", "start": 0},
            },
            ensure_ascii=False,
        )

    return fake_chat, map_calls


def _long_cues():
    return [(float(minute * 60), float(minute * 60 + 50), f"第{minute}分钟讲了具体内容") for minute in range(22)]


def _patch_long_video(monkeypatch, video: Path, transcribe):
    _patch_video(monkeypatch, video, duration=1300.0)
    _patch_settings(monkeypatch)
    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_cues", transcribe)


def test_map_reduce_covers_long_video(tmp_path, monkeypatch):
    video = _video(tmp_path)
    cues = _long_cues()

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        return "zh", cues, 1300.0

    _patch_long_video(monkeypatch, video, fake_transcribe)
    fake_chat, map_calls = _map_reduce_chat()
    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    task = _generate(manager, "data/clip.mp4")

    assert task.status == "completed"
    assert map_calls["n"] >= 2
    data = json.loads(summary.summary_path(video).read_text(encoding="utf-8"))
    starts = [point["start"] for point in data["points"]]
    assert summary._missing_minutes(starts, 1300.0) == []
    assert len(starts) >= 22
    assert data["overview"].startswith("作者")


def test_map_reduce_degrades_when_one_chunk_fails(tmp_path, monkeypatch):
    video = _video(tmp_path)
    cues = _long_cues()

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        return "zh", cues, 1300.0

    _patch_long_video(monkeypatch, video, fake_transcribe)
    fake_chat, map_calls = _map_reduce_chat(fail_marker="[08:00-")
    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    task = _generate(manager, "data/clip.mp4")

    assert task.status == "completed"
    assert map_calls["n"] >= 2
    data = json.loads(summary.summary_path(video).read_text(encoding="utf-8"))
    assert data.get("note")
    assert data["partial_chunks"] == 1
    assert data["points"]
    # 前端从结果接口读同一份字段，重启后也能提示缺了分段
    assert manager.result("data/clip.mp4").partial_chunks == 1


def test_map_reduce_reuses_chunk_cache_on_force(tmp_path, monkeypatch):
    video = _video(tmp_path)
    cues = _long_cues()

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        return "zh", cues, 1300.0

    _patch_long_video(monkeypatch, video, fake_transcribe)
    fake_chat, map_calls = _map_reduce_chat()
    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    _generate(manager, "data/clip.mp4")
    first = map_calls["n"]
    _generate(manager, "data/clip.mp4", force=True)

    assert first >= 2
    assert map_calls["n"] == first


def test_short_video_uses_single_shot(tmp_path, monkeypatch):
    video = _video(tmp_path)
    _patch_video(monkeypatch, video, duration=300.0)
    _patch_settings(monkeypatch)
    systems = []

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        return "zh", [(0.0, 1.5, "第一句"), (3.0, 4.5, "第二句")], 300.0

    async def fake_chat(config, messages, **kwargs):
        systems.append(messages[0]["content"])
        return _good_reply(DENSE_300)

    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_cues", fake_transcribe)
    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    task = _generate(manager, "data/clip.mp4")

    assert task.status == "completed"
    assert summary.MAP_SYSTEM_PROMPT not in systems
    assert summary.REDUCE_SYSTEM_PROMPT not in systems
