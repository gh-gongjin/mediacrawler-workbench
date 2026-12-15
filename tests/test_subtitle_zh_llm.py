# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""中文目标与大模型翻译：从英文视频生成中文字幕这条路。

覆盖三件事：
1. ``zh`` 进得了 generate，默认仍走离线 M2M100；
2. 勾「高质量」时改走设置页配置的大模型，且不再要求本地翻译权重；
3. 源语言与目标一致时不自己翻自己；大模型中途失败时回退离线。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from api.services import subtitle


@pytest.fixture(autouse=True)
def _isolate_model_dirs(monkeypatch, tmp_path):
    """模型目录全部指到临时目录，避免测试碰到本机已下载的权重。"""
    monkeypatch.setattr(subtitle, "RUNTIME_DIR", tmp_path / ".runtime")
    monkeypatch.setattr(subtitle, "WHISPER_DIR", tmp_path / "models" / "whisper")
    monkeypatch.setattr(subtitle, "TRANSLATE_DIR", tmp_path / "models" / "m2m100-jf-int8")
    sense_voice_dir = tmp_path / "models" / "sense-voice"
    monkeypatch.setattr(subtitle, "SENSE_VOICE_DIR", sense_voice_dir)
    monkeypatch.setattr(subtitle.sense_voice, "model_dir", lambda: sense_voice_dir)
    subtitle.sense_voice.release()


def _manager(whisper_ready: bool = True) -> subtitle.SubtitleManager:
    manager = subtitle.SubtitleManager.__new__(subtitle.SubtitleManager)
    manager._tasks = {}
    manager._runners = {}
    manager._procs = {}
    manager._model = None
    manager._model_size = None
    manager._asr_device = "cpu"
    manager._translator = None
    manager._sp = None
    manager.model_ready = False
    manager._whisper_ready = whisper_ready
    manager._model_download = {
        "status": "idle",
        "target": "all",
        "progress": 0,
        "bytes": 0,
        "expected_bytes": 0,
        "error": None,
        "finished_at": None,
    }
    manager.translate_model_ready = False
    return manager


def _write(path: Path, payload: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _llm_config(override=None):
    return {
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key": "k",
    }


# ---------------------------------------------------------------- 大模型回复解析


def test_parse_llm_translation_accepts_plain_and_fenced_json():
    assert subtitle.parse_llm_translation('{"lines": ["甲", "乙"]}', 2) == ["甲", "乙"]
    # 模型偶尔会裹一层 markdown 代码块
    assert subtitle.parse_llm_translation('```json\n{"lines": ["甲"]}\n```', 1) == ["甲"]


def test_parse_llm_translation_rejects_wrong_shape():
    # 条数不符会让整轨错位，宁可判失败走回退
    assert subtitle.parse_llm_translation('{"lines": ["甲"]}', 2) is None
    # 换个键名交回来的（{"translations": ...}）不认
    assert subtitle.parse_llm_translation('{"translations": ["甲"]}', 1) is None
    assert subtitle.parse_llm_translation("not json", 1) is None
    assert subtitle.parse_llm_translation('{"lines": ["甲", 3]}', 2) is None
    assert subtitle.parse_llm_translation("", 1) is None


# ---------------------------------------------------------------- generate 校验


def test_generate_accepts_chinese_target(monkeypatch, tmp_path):
    """英文视频要中文字幕：zh 必须进得了 generate，且默认仍走离线模型。"""
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "lesson.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.asyncio, "create_task", lambda coro: coro.close())
    manager = _manager()
    monkeypatch.setattr(manager, "_probe", lambda path: {})
    monkeypatch.setattr(manager, "_translate_files_ready", lambda: True)

    task = asyncio.run(manager.generate("downloads/lesson.mp4", "zh"))

    assert task.target == "zh"
    assert task.high_quality is False
    assert task.status == "queued"


def test_generate_llm_quality_skips_translate_model(monkeypatch, tmp_path):
    """勾了高质量就不用本地翻译权重，只要模型服务配好。"""
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "lesson.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.asyncio, "create_task", lambda coro: coro.close())
    monkeypatch.setattr(subtitle.model_settings, "resolve_settings", _llm_config)
    manager = _manager()
    monkeypatch.setattr(manager, "_probe", lambda path: {})
    monkeypatch.setattr(manager, "_translate_files_ready", lambda: False)

    task = asyncio.run(
        manager.generate("downloads/lesson.mp4", "zh", False, None, False, True)
    )

    assert task.high_quality is True


def test_generate_llm_quality_requires_model_settings(monkeypatch, tmp_path):
    """模型服务没配就当场拦住，别等识别跑完才在翻译阶段失败。"""
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "lesson.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")

    def boom(override=None):
        raise subtitle.model_settings.ModelSettingsError("模型服务未配置")

    monkeypatch.setattr(subtitle.model_settings, "resolve_settings", boom)
    manager = _manager()
    monkeypatch.setattr(manager, "_translate_files_ready", lambda: True)

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(
            manager.generate("downloads/lesson.mp4", "zh", False, None, False, True)
        )

    assert exc.value.status_code == 409
    assert "模型服务" in exc.value.message


def test_generate_ignores_llm_quality_for_english_target(monkeypatch, tmp_path):
    """英文轨由 Whisper 直接译出，没有「换翻译引擎」这回事。"""
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "lesson.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.asyncio, "create_task", lambda coro: coro.close())
    manager = _manager()
    monkeypatch.setattr(manager, "_probe", lambda path: {})

    task = asyncio.run(
        manager.generate("downloads/lesson.mp4", "en", False, None, False, True)
    )

    assert task.high_quality is False


# ---------------------------------------------------------------- 识别阶段的护栏


def test_recognize_reuses_source_track_when_target_matches(monkeypatch, tmp_path):
    """中文素材要中文字幕：识别结果就是成品，别再自己翻自己。"""
    manager = _manager()
    task = {
        "id": "st_same",
        "target": "zh",
        "keep_source": True,
        "fast": False,
        "duration": 10.0,
        "progress": 0,
        "stage": "",
    }
    monkeypatch.setattr(
        manager,
        "_whisper_pass",
        lambda *args, **kwargs: ("zh", [(0.0, 1.5, "大家好")]),
    )
    touched: list[str] = []
    monkeypatch.setattr(manager, "_load_translator", lambda: touched.append("load"))
    monkeypatch.setattr(
        manager,
        "_translate_cues",
        lambda *args, **kwargs: touched.append("translate") or [],
    )

    segments = manager._recognize(task, tmp_path / "x.wav")

    assert segments == {"zh": [(0.0, 1.5, "大家好")]}
    assert touched == []


def test_recognize_routes_to_llm_when_high_quality(monkeypatch, tmp_path):
    """勾了高质量就走大模型那条路，不能顺手把本地翻译模型也加载起来。"""
    manager = _manager()
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    task = {
        "id": "st_hq",
        "target": "zh",
        "keep_source": False,
        "fast": False,
        "duration": 10.0,
        "progress": 0,
        "stage": "",
        "high_quality": True,
    }
    monkeypatch.setattr(
        manager,
        "_whisper_pass",
        lambda *args, **kwargs: ("en", [(0.0, 1.0, "hello")]),
    )
    offline: list[str] = []
    monkeypatch.setattr(manager, "_load_translator", lambda: offline.append("load"))
    monkeypatch.setattr(
        manager,
        "_translate_cues",
        lambda *args, **kwargs: offline.append("offline") or [],
    )
    routed: list[tuple[str, str]] = []
    monkeypatch.setattr(
        manager,
        "_translate_cues_llm",
        lambda task_, cues, source_lang, target_lang, *rest: routed.append(
            (source_lang, target_lang)
        )
        or [(0.0, 1.0, "你好")],
    )

    segments = manager._recognize(task, tmp_path / "x.wav")

    assert segments == {"zh": [(0.0, 1.0, "你好")]}
    assert routed == [("en", "zh")]
    assert offline == []


# ---------------------------------------------------------------- 大模型翻译链路


def test_translate_cues_llm_batches_and_keeps_source_timeline(monkeypatch, tmp_path):
    manager = _manager()
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "LLM_BATCH_SIZE", 2)
    monkeypatch.setattr(subtitle.model_settings, "resolve_settings", _llm_config)
    batches: list[list[str]] = []

    async def fake_chat(config, messages, **kwargs):
        lines = json.loads(messages[-1]["content"])["lines"]
        batches.append(lines)
        return json.dumps({"lines": [f"中：{line}" for line in lines]}, ensure_ascii=False)

    monkeypatch.setattr(subtitle.model_settings, "chat", fake_chat)
    cues = [(float(i), float(i) + 1.0, f"line {i}") for i in range(5)]
    task = {"id": "st_llm", "stage": "", "progress": 0}

    outputs = manager._translate_cues_llm(task, cues, "en", "zh", 50, 97)

    # 5 条按每批 2 条切成 3 批
    assert [len(batch) for batch in batches] == [2, 2, 1]
    # 时间轴沿用源轨切分，只换文字
    assert [(start, end) for start, end, _text in outputs] == [
        (0.0, 1.0),
        (1.0, 2.0),
        (2.0, 3.0),
        (3.0, 4.0),
        (4.0, 5.0),
    ]
    assert [text for _start, _end, text in outputs][:2] == ["中：line 0", "中：line 1"]
    assert task["progress"] == 97


def test_translate_cues_llm_raises_when_first_batch_fails(monkeypatch, tmp_path):
    """首批就失败＝配置或额度问题，不能静默降级成机翻。"""
    manager = _manager()
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle.model_settings, "resolve_settings", _llm_config)

    async def fake_chat(config, messages, **kwargs):
        raise RuntimeError("401 unauthorized")

    monkeypatch.setattr(subtitle.model_settings, "chat", fake_chat)
    task = {"id": "st_llm", "stage": "", "progress": 0}

    with pytest.raises(subtitle.SubtitleError) as exc:
        manager._translate_cues_llm(task, [(0.0, 1.0, "hello")], "en", "zh", 50, 97)

    assert exc.value.status_code == 502


def test_translate_cues_llm_falls_back_to_offline_after_first_batch(monkeypatch, tmp_path):
    """跑到一半失败：剩下的整段交回离线模型，长视频不至于全废。"""
    manager = _manager()
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "LLM_BATCH_SIZE", 2)
    monkeypatch.setattr(subtitle.model_settings, "resolve_settings", _llm_config)
    calls = {"n": 0}

    async def fake_chat(config, messages, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            lines = json.loads(messages[-1]["content"])["lines"]
            return json.dumps(
                {"lines": [f"中：{line}" for line in lines]}, ensure_ascii=False
            )
        raise RuntimeError("network down")

    monkeypatch.setattr(subtitle.model_settings, "chat", fake_chat)
    monkeypatch.setattr(manager, "_load_translator", lambda: None)
    offline_seen: list[int] = []

    def fake_offline(task, cues, source_lang, target_lang, start_pct, end_pct):
        offline_seen.append(len(cues))
        return [(start, end, f"离线：{text}") for start, end, text in cues]

    monkeypatch.setattr(manager, "_translate_cues", fake_offline)
    cues = [(float(i), float(i) + 1.0, f"line {i}") for i in range(4)]
    task = {"id": "st_llm", "stage": "", "progress": 0}

    outputs = manager._translate_cues_llm(task, cues, "en", "zh", 50, 97)

    assert [text for _start, _end, text in outputs][:2] == ["中：line 0", "中：line 1"]
    # 第二批（含）之后整段交给离线，条数对得上
    assert offline_seen == [2]
    assert [text for _start, _end, text in outputs][2:] == ["离线：line 2", "离线：line 3"]
