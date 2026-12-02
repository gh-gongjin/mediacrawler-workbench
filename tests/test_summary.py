# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""AI 视频摘要的单元测试。

只覆盖不依赖模型与 ffmpeg 的逻辑：SRT 复用时序、转写回退、结果落盘、
状态查询与重启收编；真实大模型与语音识别由本地实测覆盖。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from api.services import model_settings, subtitle, summary

SRT_TEXT = """1
00:00:00,000 --> 00:00:18,000
如果你做短视频做到第四个月，突然不知道拍什么了。

2
00:01:02,000 --> 00:01:20,000
我先说结论：前三个月最重要的不是爆款。

3
00:03:05,000 --> 00:03:20,000
你的身份，乘以一个具体场景，再加一句反常识的判断。
"""

MODEL_REPLY = json.dumps(
    {
        "overview": "前三个月先找到能持续讲下去的结构，再谈放大。",
        "points": [
            {"start": 185, "title": "可复用的公式", "detail": "身份乘场景再反常识。"},
            {"start": 62, "title": "先别追爆款", "detail": "先确定能一直讲的结构。"},
            {"start": 0, "title": "为什么停更", "detail": "不知道下一条拍什么。"},
        ],
        "keywords": ["选题结构", "冷启动", "选题结构", "完播率"],
        "quote": {"text": "前三个月最重要的不是爆款", "start": 9999},
    },
    ensure_ascii=False,
)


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


def _patch_model(monkeypatch, reply: str = MODEL_REPLY) -> None:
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

    async def fake_chat(config, messages, **kwargs):
        return reply

    monkeypatch.setattr(model_settings, "chat", fake_chat)


def _generate(
    manager: summary.SummaryManager, ref: str, force: bool = False, title: str | None = None
) -> summary.SummaryTask:
    """generate 与后台任务必须在同一个事件循环里跑完。"""

    async def scenario():
        task = await manager.generate(ref, force, title)
        await manager._runners[task.id]
        return manager.get_task(task.id)

    return asyncio.run(scenario())


def test_generate_reuses_srt_and_writes_sidecar(tmp_path, monkeypatch):
    video = _video(tmp_path)
    video.with_suffix(".zh.srt").write_text(SRT_TEXT, encoding="utf-8")
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch)
    manager = _manager()

    task = _generate(manager, "data/clip.mp4")

    saved = manager.get_task(task.id)
    assert saved.status == "completed"
    assert saved.progress == 100
    sidecar = summary.summary_path(video)
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    assert data["transcript_source"] == "subtitle"
    assert data["transcript_file"] == "clip.zh.srt"
    assert [point["start"] for point in data["points"]] == [0, 62, 185]
    assert data["keywords"] == ["选题结构", "冷启动", "完播率"]
    # 越界引用时间会被夹到视频时长以内
    assert data["quote"]["start"] == 522
    assert len(data["transcript"]) == 3

    result = manager.result("data/clip.mp4")
    assert result.overview.startswith("前三个月")
    assert result.provider == "deepseek"
    assert result.transcript[1].start == pytest.approx(62.0)


def test_ignores_translated_subtitle_for_chinese_video(tmp_path, monkeypatch):
    """字幕功能产出的 .en.srt 是译文：中文视频不能拿它当转写，金句会变英文。"""
    video = _video(tmp_path)
    video.with_suffix(".en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nThe first website is called Zlibrary\n",
        encoding="utf-8",
    )
    video.with_suffix(".txt").write_text("第一个网站叫做Zlibrary。", encoding="utf-8")
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch)

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        return "zh", [(1.0, 3.0, "第一个网站叫做Zlibrary")], 300.0

    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_cues", fake_transcribe)
    manager = _manager()
    task = _generate(manager, "data/clip.mp4")

    assert task.status == "completed"
    data = json.loads(summary.summary_path(video).read_text(encoding="utf-8"))
    assert data["transcript_source"] == "whisper"
    assert [cue["text"] for cue in data["transcript"]] == ["第一个网站叫做Zlibrary"]


def test_reuses_subtitle_when_it_matches_source_language(tmp_path, monkeypatch):
    """英文视频的 .en.srt 与旁侧原文语种一致，仍可直接复用。"""
    video = _video(tmp_path)
    video.with_suffix(".en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nThe first website is called Zlibrary\n",
        encoding="utf-8",
    )
    video.with_suffix(".txt").write_text("The first website is called Zlibrary.", encoding="utf-8")
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch)
    manager = _manager()

    task = _generate(manager, "data/clip.mp4")

    assert task.status == "completed"
    data = json.loads(summary.summary_path(video).read_text(encoding="utf-8"))
    assert data["transcript_source"] == "subtitle"
    assert data["transcript_file"] == "clip.en.srt"


def test_generate_stores_material_title(tmp_path, monkeypatch):
    """任务名用素材库传来的作品标题，不再是一串作品 id。"""
    video = _video(tmp_path)
    video.with_suffix(".zh.srt").write_text(SRT_TEXT, encoding="utf-8")
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch)
    seen = []

    async def fake_chat(config, messages, **kwargs):
        seen.append(messages[1]["content"])
        return MODEL_REPLY

    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    task = _generate(manager, "data/clip.mp4", title="  作弊  ")

    assert task.title == "作弊"
    sidecar = json.loads(summary.summary_path(video).read_text(encoding="utf-8"))
    assert sidecar["title"] == "作弊"
    # 标题也进了提示词，模型知道自己在总结哪条片子
    assert "视频标题：作弊" in seen[0]


def test_generate_falls_back_to_file_title_without_hint(tmp_path, monkeypatch):
    video = _video(tmp_path)
    video.with_suffix(".zh.srt").write_text(SRT_TEXT, encoding="utf-8")
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch)
    manager = _manager()

    task = _generate(manager, "data/clip.mp4", title="   ")

    assert task.title == "clip"


def test_generate_falls_back_to_whisper(tmp_path, monkeypatch):
    video = _video(tmp_path)
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch)
    calls = []

    async def fake_transcribe(ref, on_progress=None, should_cancel=None):
        calls.append(ref)
        if on_progress:
            on_progress("transcribing", 60)
        return "zh", [(0.0, 1.5, "第一句"), (3.0, 4.5, "第二句")], 300.0

    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_cues", fake_transcribe)
    manager = _manager()
    task = _generate(manager, "data/clip.mp4")

    assert task.status == "completed"
    assert calls == ["data/clip.mp4"]
    data = json.loads(summary.summary_path(video).read_text(encoding="utf-8"))
    assert data["transcript_source"] == "whisper"
    assert data["duration"] == 300.0
    assert [cue["text"] for cue in data["transcript"]] == ["第一句", "第二句"]


def test_whisper_missing_keeps_failure_detail(tmp_path, monkeypatch):
    video = _video(tmp_path)
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch)

    async def missing_model(ref, on_progress=None, should_cancel=None):
        raise subtitle.SubtitleError(
            "语音识别模型未下载，请先在字幕窗口下载模型",
            detail="whisper",
            status_code=409,
        )

    monkeypatch.setattr(subtitle.subtitle_manager, "transcribe_cues", missing_model)
    manager = _manager()
    task = _generate(manager, "data/clip.mp4")

    saved = manager.get_task(task.id)
    assert saved.status == "failed"
    assert saved.detail == "whisper"
    item = manager.lookup(["data/clip.mp4"]).items["data/clip.mp4"]
    assert item.detail == "whisper"

    # 错误归类随任务一起落盘，重启后重新读取仍能区分模型设置与语音模型
    reloaded = _manager()
    assert reloaded.get_task(task.id).detail == "whisper"


def test_generate_requires_model_settings(tmp_path, monkeypatch):
    video = _video(tmp_path)
    _patch_video(monkeypatch, video)

    def missing(override=None):
        raise model_settings.ModelSettingsError("请先在「模型设置」里填写 API Key", status_code=409)

    monkeypatch.setattr(model_settings, "resolve_settings", missing)
    manager = _manager()
    with pytest.raises(summary.SummaryError) as exc:
        asyncio.run(manager.generate("data/clip.mp4"))
    assert exc.value.detail == "models"
    assert exc.value.status_code == 409


def test_failure_keeps_message_and_lookup_reports_it(tmp_path, monkeypatch):
    video = _video(tmp_path)
    video.with_suffix(".zh.srt").write_text(SRT_TEXT, encoding="utf-8")
    _patch_video(monkeypatch, video)
    _patch_model(monkeypatch, reply="不是 JSON")
    manager = _manager()

    task = _generate(manager, "data/clip.mp4")

    saved = manager.get_task(task.id)
    assert saved.status == "failed"
    assert "JSON" in (saved.error or "")
    item = manager.lookup(["data/clip.mp4"]).items["data/clip.mp4"]
    assert item.state == "failed"
    assert item.task_id == task.id

    # 指定 force 时才跳过已完成的结果重新生成
    _patch_model(monkeypatch)
    again = _generate(manager, "data/clip.mp4", force=True)
    assert again.id != task.id
    assert again.status == "completed"


def test_lookup_states(tmp_path, monkeypatch):
    done = _video(tmp_path, "done.mp4")
    done.with_suffix(".ai-summary.json").write_text(
        json.dumps(
            {"title": "已完成", "overview": "概括", "created_at": "2026-01-01T00:00:00"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    missing = _video(tmp_path, "missing.mp4")
    paths = {"data/done.mp4": done, "data/missing.mp4": missing}

    def resolver(ref):
        if ref not in paths:
            raise subtitle.SubtitleError("文件已被移动或删除", status_code=404)
        return paths[ref]

    monkeypatch.setattr(subtitle.subtitle_manager, "resolve_video", resolver)

    manager = _manager()
    items = manager.lookup(["data/done.mp4", "data/missing.mp4", "data/gone.mp4"]).items
    assert items["data/done.mp4"].state == "done"
    assert items["data/done.mp4"].overview == "概括"
    assert items["data/missing.mp4"].state == "none"
    assert items["data/missing.mp4"].title == "missing"
    assert items["data/gone.mp4"].state == "none"


def test_restart_interrupted_tasks_are_settled(tmp_path):
    video = _video(tmp_path)
    tasks_path = tmp_path / ".runtime" / "summary_tasks.json"
    tasks_path.parent.mkdir(parents=True, exist_ok=True)
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "sm_done",
                    "ref": "data/clip.mp4",
                    "source_path": str(video),
                    "status": "processing",
                },
                {
                    "id": "sm_lost",
                    "ref": "data/other.mp4",
                    "source_path": str(tmp_path / "data" / "other.mp4"),
                    "status": "queued",
                    "created_at": "2026-01-01T00:00:00",
                },
            ]
        ),
        encoding="utf-8",
    )
    summary.summary_path(video).write_text("{}", encoding="utf-8")

    manager = _manager()
    assert manager.get_task("sm_done").status == "completed"
    lost = manager.get_task("sm_lost")
    assert lost.status == "failed"
    assert lost.error == summary.RESTART_INTERRUPTED


LONG_OVERVIEW = "作者先说清楚核心观点，然后用三个例子支撑，最后给出可以立刻执行的建议。" * 5


def _payload(overview, starts, duration=522.0):
    return {
        "overview": overview,
        "points": [
            {
                "start": start,
                "title": f"要点{index}",
                "detail": "这一段讲了作者的核心论点、具体例子和最终结论。",
            }
            for index, start in enumerate(starts)
        ],
        "keywords": ["论点", "例子", "结论", "行动"],
        "quote": None,
    }


def test_point_range_follows_duration():
    assert summary._point_range(0) == (3, 8)
    assert summary._point_range(120) == (3, 5)
    assert summary._point_range(300) == (6, 10)
    assert summary._point_range(522) == (9, 11)
    # 9:49 的片子按「每分钟至少 1 条」下限是 10 条，不是档位的 6 条
    assert summary._point_range(589.7) == (10, 12)
    assert summary._point_range(840) == (14, 16)
    assert summary._point_range(3600) == (60, 62)


DENSE_522 = [0, 65, 130, 195, 260, 325, 390, 455, 510]


def test_quality_problems_flags_short_overview_and_early_stop():
    issues = summary._quality_problems(_payload("太短了。", [0, 10, 20, 30, 40, 50, 60]), 522.0)

    assert any("overview" in issue and "字" in issue for issue in issues)
    assert any("覆盖到全片" in issue for issue in issues)


def test_quality_problems_flags_timestamp_beyond_duration():
    payload = _payload(LONG_OVERVIEW, [0, 90, 180, 270, 360, 450, 900])

    issues = summary._quality_problems(payload, 522.0)

    assert any("超出视频总长" in issue for issue in issues)


def test_quality_problems_flags_missing_minute():
    # 条数够、首尾也覆盖到，但第 4 分钟（04:00）整段没有要点
    payload = _payload(LONG_OVERVIEW, [0, 65, 130, 195, 325, 390, 455, 510, 520])

    issues = summary._quality_problems(payload, 522.0)

    assert any("分钟段没有要点" in issue and "04:00" in issue for issue in issues)


def test_quality_problems_accepts_full_coverage():
    payload = _payload(LONG_OVERVIEW, DENSE_522)

    assert summary._quality_problems(payload, 522.0) == []


def test_summarize_retries_once_when_outline_stops_early(tmp_path, monkeypatch):
    bad = json.dumps(_payload("太短了。", [0, 10, 20, 30, 40, 50, 60]), ensure_ascii=False)
    good = json.dumps(_payload(LONG_OVERVIEW, DENSE_522), ensure_ascii=False)
    seen = []

    async def fake_chat(config, messages, **kwargs):
        seen.append(messages)
        return bad if len(seen) == 1 else good

    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    data = asyncio.run(
        manager._summarize({"provider": "deepseek", "model": "deepseek-chat"}, "测试视频", 522.0, TRANSCRIPT_522, False)
    )

    assert len(seen) == 2
    feedback = seen[1][-1]["content"]
    assert "不合格" in feedback
    assert "覆盖到全片" in feedback
    assert "分钟段没有要点" in feedback
    assert "points 输出 9-11 条，每分钟至少 1 条" in feedback
    assert [point["start"] for point in data["points"]][-1] == 510


TRANSCRIPT_522 = chr(10).join(f"[{minute:02d}:10] 第 {minute} 分钟讲的具体内容" for minute in range(9))


def test_summarize_fills_missing_minutes_after_retries(tmp_path, monkeypatch):
    sparse = json.dumps(_payload(LONG_OVERVIEW, [0, 73, 206, 272, 374, 414, 492, 542]), ensure_ascii=False)
    fill = json.dumps(
        {
            "points": [
                {"start": 150, "title": "补第二分钟", "detail": "这一分钟讲了具体论点和例子与结论。"},
                {"start": 330, "title": "补第五分钟", "detail": "这一分钟讲了具体论点和例子与结论。"},
                {"start": 450, "title": "补第七分钟", "detail": "这一分钟讲了具体论点和例子与结论。"},
                {"start": 200, "title": "不在缺失段", "detail": "这一条不该被采用。"},
            ]
        },
        ensure_ascii=False,
    )
    seen = []

    async def fake_chat(config, messages, **kwargs):
        seen.append(messages)
        return fill if len(seen) == 4 else sparse

    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    data = asyncio.run(
        manager._summarize({"provider": "deepseek", "model": "deepseek-chat"}, "测试视频", 522.0, TRANSCRIPT_522, False)
    )

    assert len(seen) == 4
    assert "只为 02:00-03:00、05:00-06:00" in seen[3][-1]["content"]
    starts = [point["start"] for point in data["points"]]
    assert 150 in starts and 330 in starts and 450 in starts
    assert 200 not in starts
    assert summary._missing_minutes(starts, 522.0) == []


def test_summarize_keeps_outline_when_fill_pass_fails(tmp_path, monkeypatch):
    sparse = json.dumps(_payload(LONG_OVERVIEW, [0, 73, 206, 272, 374, 414, 492, 542]), ensure_ascii=False)
    seen = []

    async def fake_chat(config, messages, **kwargs):
        seen.append(messages)
        if len(seen) == 4:
            raise model_settings.ModelSettingsError("模型服务暂时不可用", status_code=502)
        return sparse

    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    data = asyncio.run(
        manager._summarize({"provider": "deepseek", "model": "deepseek-chat"}, "测试视频", 522.0, TRANSCRIPT_522, False)
    )

    assert len(seen) == 4
    assert [point["start"] for point in data["points"]] == [0, 73, 206, 272, 374, 414, 492, 522]


def test_normalize_keeps_tail_minutes_when_points_exceed_upper_bound():
    # 主稿已顶到上限（11 条），补齐又追加了几条：直接截断会把 08:30 那条砍掉
    crowded = [0, 60, 61, 120, 121, 180, 181, 240, 241, 300, 360, 420, 510]
    data = summary._normalize_summary(_payload(LONG_OVERVIEW, crowded), 522.0)

    starts = [point["start"] for point in data["points"]]
    assert len(starts) <= 11
    assert starts[-1] == 510
    assert summary._missing_minutes(starts, 522.0) == []


def test_normalize_keeps_upper_bound_when_duration_unknown():
    data = summary._normalize_summary(_payload(LONG_OVERVIEW, list(range(0, 120, 10)), 0), 0)

    assert len(data["points"]) == 8


def test_summarize_quotes_transcript_for_missing_minute(tmp_path, monkeypatch):
    transcript = "\n".join(
        [
            "[00:00] 开头先说核心观点",
            "[01:00] 接着讲第一个例子",
            "[02:00] 然后进入第三个话题",
            "[02:10] 这一段讲的是挑软柿子",
            "[02:40] 主动发起战斗再偷袭",
        ]
    )
    sparse = json.dumps(_payload(LONG_OVERVIEW, [0, 65], duration=180.0), ensure_ascii=False)
    good = json.dumps(_payload(LONG_OVERVIEW, [0, 70, 130, 140, 150, 175], duration=180.0), ensure_ascii=False)
    seen = []

    async def fake_chat(config, messages, **kwargs):
        seen.append(messages)
        return good if len(seen) == 2 else sparse

    monkeypatch.setattr(model_settings, "chat", fake_chat)
    manager = _manager()

    data = asyncio.run(
        manager._summarize({"provider": "deepseek", "model": "deepseek-chat"}, "测试视频", 180.0, transcript, False)
    )

    feedback = seen[1][-1]["content"]
    assert "02:00-03:00" in feedback
    # 缺的那一分钟要把转写原句摘给模型，不能只说“补一条”
    assert "[02:10] 这一段讲的是挑软柿子" in feedback
    assert "[00:00] 开头先说核心观点" not in feedback
    assert [point["start"] for point in data["points"]] == [0, 70, 130, 140, 150, 175]
