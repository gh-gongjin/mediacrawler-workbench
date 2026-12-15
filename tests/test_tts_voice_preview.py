# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音色重新识别与合成试听的编排：转写回填、门禁、临时成品与清理。

引擎用替身：这里只验主进程的切句、落盘、清理与错误映射，真实合成在走查里做。
"""

from __future__ import annotations

import asyncio
import json
import struct
import wave
from pathlib import Path

import pytest

from api.services import tts as tts_service
from api.services.tts import PREVIEW_DEFAULT_TEXT, TtsError, TtsManager


def _write_wav(path: Path, seconds: float = 0.2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * int(16000 * seconds))


def _make_voice(root: Path, voice_id: str = "vc_test", prompt_text: str = "参考音频的原文") -> Path:
    folder = root / voice_id
    _write_wav(folder / "ref.wav", 1.0)
    (folder / "meta.json").write_text(
        json.dumps(
            {
                "name": "测试音色",
                "prompt_text": prompt_text,
                "duration": 1.0,
                "created_at": "2026-11-12T10:00:00",
                "source": "upload",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return folder


@pytest.fixture()
def env(tmp_path, monkeypatch):
    voices = tmp_path / "voices"
    voices.mkdir()
    _make_voice(voices)
    monkeypatch.setattr(tts_service, "_voices_root", lambda: voices)
    monkeypatch.setattr(tts_service.paths, "RUNTIME_DIR", tmp_path / ".runtime")
    monkeypatch.setattr(tts_service.tts_runtime, "is_ready", lambda root=None: True)
    monkeypatch.setattr(tts_service.tts_models, "is_ready", lambda: True)
    monkeypatch.setattr(tts_service.tts_runtime, "status", lambda root=None: {"variant": "cpu"})
    monkeypatch.setattr(
        tts_service.tts_engine, "ensure_loaded", lambda device="cpu": {"device": device}
    )

    calls: list[tuple[str, str, float]] = []

    def fake_synthesize(
        ident, text, prompt_text, prompt_wav, out_path, speed=1.0, instruct=""
    ):
        calls.append((text, prompt_text, speed))
        _write_wav(Path(out_path), 0.3)
        return {"type": "done", "seconds": 0.3}

    monkeypatch.setattr(tts_service.tts_engine, "synthesize", fake_synthesize)
    return {"voices": voices, "calls": calls}


def test_transcribe_voice_returns_sense_voice_text(env, monkeypatch):
    monkeypatch.setattr(
        tts_service.sense_voice,
        "transcribe_words",
        lambda ref, vad_parameters=None: (("zh",), [(0, 300, "先"), (300, 600, "生")]),
    )

    text = TtsManager().transcribe_voice("vc_test")

    assert text == "先生"


def test_transcribe_voice_empty_result_maps_to_422(env, monkeypatch):
    monkeypatch.setattr(
        tts_service.sense_voice, "transcribe_words", lambda ref, vad_parameters=None: None
    )

    with pytest.raises(TtsError) as caught:
        TtsManager().transcribe_voice("vc_test")

    assert caught.value.status_code == 422
    assert caught.value.message == "没听出这段语音"


def test_preview_voice_synthesizes_sentences_and_cleans_up(env):
    result = asyncio.run(TtsManager().preview_voice("vc_test", "第一句。第二句。", 1.25))

    assert result["voice_id"] == "vc_test"
    assert result["text"] == "第一句。第二句。"
    assert result["duration"] == pytest.approx(0.72, abs=0.02)
    assert len(env["calls"]) == 2
    assert all(call[1] == "参考音频的原文" for call in env["calls"])
    assert all(call[2] == 1.25 for call in env["calls"])
    target = Path(tts_service.paths.RUNTIME_DIR) / "tts_preview" / "vc_test.wav"
    assert target.is_file()
    assert list(target.parent.glob("*.chunks")) == []
    assert list(target.parent.glob("*.part")) == []


def test_preview_voice_reports_sentence_progress(env, monkeypatch):
    manager = TtsManager()
    seen = []

    def fake_synthesize(
        ident, text, prompt_text, prompt_wav, out_path, speed=1.0, instruct=""
    ):
        seen.append(manager.preview_progress("vc_test"))
        _write_wav(Path(out_path), 0.3)
        return {"type": "done", "seconds": 0.3}

    monkeypatch.setattr(tts_service.tts_engine, "synthesize", fake_synthesize)
    asyncio.run(manager.preview_voice("vc_test", "第一句。第二句。第三句。"))

    # 每句开始前上报「已完成 index 句」，前端据此显示「第 index+1/3 句」
    assert [(item["done"], item["total"], item["stage"]) for item in seen] == [
        (0, 3, "synthesizing"),
        (1, 3, "synthesizing"),
        (2, 3, "synthesizing"),
    ]
    final = manager.preview_progress("vc_test")
    assert final["stage"] == "done"
    assert final["percent"] == 100


def test_preview_voice_marks_progress_failed(env, monkeypatch):
    manager = TtsManager()

    def broken_synthesize(
        ident, text, prompt_text, prompt_wav, out_path, speed=1.0, instruct=""
    ):
        raise tts_service.TtsEngineError("boom")

    monkeypatch.setattr(tts_service.tts_engine, "synthesize", broken_synthesize)

    with pytest.raises(TtsError):
        asyncio.run(manager.preview_voice("vc_test", "第一句。第二句。"))

    state = manager.preview_progress("vc_test")
    assert state["stage"] == "failed"
    assert state["error"]


def test_preview_progress_idle_for_unknown_voice(env):
    state = TtsManager().preview_progress("vc_missing")

    assert state["stage"] == "idle"
    assert state["percent"] == 0


def test_preview_voice_falls_back_to_sample_text(env):
    result = asyncio.run(TtsManager().preview_voice("vc_test", "   "))

    assert result["text"] == PREVIEW_DEFAULT_TEXT
    assert env["calls"][0][0] == PREVIEW_DEFAULT_TEXT


def test_preview_voice_rejects_text_over_limit(env):
    with pytest.raises(TtsError) as caught:
        asyncio.run(TtsManager().preview_voice("vc_test", "长" * 101))

    assert caught.value.status_code == 400
    assert env["calls"] == []


def test_preview_voice_requires_reference_text(env):
    _make_voice(env["voices"], "vc_empty", prompt_text="")

    with pytest.raises(TtsError) as caught:
        asyncio.run(TtsManager().preview_voice("vc_empty", "你好。"))

    assert caught.value.status_code == 409
    assert caught.value.message == "音色缺少参考文本"


def test_preview_voice_requires_runtime(env, monkeypatch):
    monkeypatch.setattr(tts_service.tts_runtime, "is_ready", lambda root=None: False)

    with pytest.raises(TtsError) as caught:
        asyncio.run(TtsManager().preview_voice("vc_test", "你好。"))

    assert caught.value.status_code == 409
    assert caught.value.message == "语音引擎未安装"


def test_preview_voice_keeps_previous_sample_when_resynthesis_fails(env, monkeypatch):
    manager = TtsManager()
    asyncio.run(manager.preview_voice("vc_test", "第一句。"))
    target = manager.preview_audio("vc_test")
    good = target.read_bytes()

    def broken_synthesize(
        ident, text, prompt_text, prompt_wav, out_path, speed=1.0, instruct=""
    ):
        raise tts_service.TtsEngineError("boom")

    monkeypatch.setattr(tts_service.tts_engine, "synthesize", broken_synthesize)

    with pytest.raises(TtsError):
        asyncio.run(manager.preview_voice("vc_test", "第二句。"))

    assert manager.preview_audio("vc_test").read_bytes() == good
    assert list(target.parent.glob("*.part")) == []


def test_waveform_returns_normalized_peaks(env):
    ref = env["voices"] / "vc_test" / "ref.wav"
    with wave.open(str(ref), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(struct.pack("<16000h", *([30000] * 8000 + [300] * 8000)))

    result = TtsManager().waveform("vc_test")

    assert result["voice_id"] == "vc_test"
    assert result["duration"] == 1.0
    assert len(result["peaks"]) == tts_service.WAVEFORM_BINS
    assert max(result["peaks"]) == 1.0
    # 前一半响、后一半轻：柱子高低要跟着走，不能整条一样
    assert result["peaks"][0] > result["peaks"][-1] * 3


def test_waveform_unknown_voice_raises(env):
    with pytest.raises(TtsError) as caught:
        TtsManager().waveform("vc_missing")

    assert caught.value.status_code == 404


def test_preview_audio_missing_and_present(env):
    manager = TtsManager()

    with pytest.raises(TtsError) as caught:
        manager.preview_audio("vc_test")
    assert caught.value.status_code == 404

    asyncio.run(manager.preview_voice("vc_test", "你好。"))
    assert manager.preview_audio("vc_test").name == "vc_test.wav"


def test_delete_voice_removes_preview_cache(env):
    manager = TtsManager()
    asyncio.run(manager.preview_voice("vc_test", "你好。"))
    preview = Path(tts_service.paths.RUNTIME_DIR) / "tts_preview" / "vc_test.wav"
    assert preview.is_file()

    manager.delete_voice("vc_test")

    assert not preview.exists()
    assert not (env["voices"] / "vc_test").exists()
