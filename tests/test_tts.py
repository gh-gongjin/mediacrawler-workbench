# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""语音合成：切句、落盘命名、任务恢复、取消与假引擎下的完整闭环。"""

from __future__ import annotations

import json
import math
import shutil
import struct
import types
import wave
from pathlib import Path
from typing import Any, Dict, List

import pytest

import paths
from api.services import tts_audio, tts_common, tts_pronunciation
from api.services import tts as tts_module
from api.services.tts import TtsError, TtsManager
from api.services.tts_engine import TtsEngine, TtsEngineError


def _manager(monkeypatch, tmp_path: Path) -> TtsManager:
    monkeypatch.setattr(tts_module, "TASKS_PATH", tmp_path / ".runtime" / "tts_tasks.json")
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    return TtsManager()


def _write_wav(path: Path, seconds: float = 1.0, rate: int = 24000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(rate * seconds)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


def _voice(tmp_path: Path, voice_id: str = "vc_test", prompt: str = "参考音频") -> Path:
    folder = tmp_path / "data" / "voices" / voice_id
    _write_wav(folder / "ref.wav", 4.0)
    (folder / "meta.json").write_text(
        json.dumps(
            {"name": "测试音色", "prompt_text": prompt, "duration": 4.0, "created_at": "2026-11-11T10:00:00"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return folder


class FakeEngine:
    """替身只负责写出可被 wave 读取的分片，不加载任何模型。"""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.canceled: List[str] = []
        self.seconds = 1.5

    def ensure_loaded(self, device: str) -> None:
        self.device = device

    def synthesize(self, ident, text, reference_text, reference_wav, output, speed, instruct=""):
        self.calls.append(
            {
                "id": ident,
                "text": text,
                "reference": reference_text,
                "speed": speed,
                "instruct": instruct,
                "output": str(output),
            }
        )
        _write_wav(Path(output), self.seconds)
        return {"type": "progress", "seconds": self.seconds}

    def cancel(self, task_id: str) -> None:
        self.canceled.append(task_id)

    def shutdown(self) -> None:
        pass


class CrashOnceEngine(FakeEngine):
    """第一次合成时进程「崩溃」，重启后恢复正常。"""

    def __init__(self) -> None:
        super().__init__()
        self.alive = True
        self.loads = 0
        self.crashed = False
        self.log_path = Path("logs/tts_worker.log")

    def ensure_loaded(self, device: str) -> None:
        self.loads += 1
        self.alive = True

    def shutdown(self) -> None:
        self.alive = False

    def synthesize(self, ident, text, reference_text, reference_wav, output, speed, instruct=""):
        if not self.crashed:
            self.crashed = True
            self.alive = False
            raise TtsEngineError("语音引擎异常退出", "worker 无输出")
        return super().synthesize(
            ident, text, reference_text, reference_wav, output, speed, instruct
        )


class DeadEngine(CrashOnceEngine):
    """重启也起不来：任务必须以 failed 收尾，并带日志路径。"""

    def synthesize(self, ident, text, reference_text, reference_wav, output, speed, instruct=""):
        self.alive = False
        raise TtsEngineError("语音引擎异常退出", "worker 无输出")

    def ensure_loaded(self, device: str) -> None:
        self.loads += 1
        self.alive = False
        raise TtsEngineError("语音引擎异常退出", "worker 起不来")


class CancelAfterFirstEngine(FakeEngine):
    """第一句合成完就把任务标成取消，覆盖「处理中被取消」的收尾路径。"""

    def __init__(self, manager: TtsManager) -> None:
        super().__init__()
        self.manager = manager

    def synthesize(self, ident, text, reference_text, reference_wav, output, speed, instruct=""):
        result = super().synthesize(
            ident, text, reference_text, reference_wav, output, speed, instruct
        )
        task_id = ident.rsplit("-", 1)[0]
        self.manager._tasks[task_id]["_cancel"] = True
        return result


def _ready(monkeypatch) -> None:
    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_models, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_runtime, "status", lambda: {"variant": "cpu"})


# ---------------------------------------------------------------------- 切句


def test_split_sentences_keeps_punctuation():
    assert tts_common.split_sentences("你好。世界！在吗？") == ["你好。", "世界！", "在吗？"]


def test_split_sentences_splits_long_cjk_and_keeps_content():
    text = "字" * 150
    parts = tts_common.split_sentences(text)
    assert len(parts) == 3
    assert all(len(part) <= tts_common.MAX_SENTENCE_CHARS for part in parts)
    assert "".join(parts) == text


def test_split_sentences_prefers_comma_for_overlong_sentence():
    text = "甲" * 40 + "，" + "乙" * 40 + "。"
    parts = tts_common.split_sentences(text)
    assert [len(part) for part in parts] == [41, 41]
    assert parts[0].endswith("，")
    assert "".join(parts) == text


def test_split_sentences_allows_longer_ascii():
    text = "a" * 200
    parts = tts_common.split_sentences(text)
    assert all(len(part) <= tts_common.MAX_SENTENCE_ASCII for part in parts)
    assert "".join(parts) == text


def test_split_sentences_empty_returns_list():
    assert tts_common.split_sentences("   \n ") == []


# ---------------------------------------------------------------------- 路径


def test_material_path_accepts_data_relative_file(monkeypatch, tmp_path):
    _manager(monkeypatch, tmp_path)
    media = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"\x00")

    assert tts_module._material_path("data/downloads/dy/clip.mp4") == media.resolve()


def test_material_path_rejects_traversal_absolute_and_missing(monkeypatch, tmp_path):
    _manager(monkeypatch, tmp_path)
    outside = tmp_path.parent / "outside.mp4"
    for ref in ("data/../secret.mp4", str(outside), "/etc/passwd"):
        with pytest.raises(TtsError) as excinfo:
            tts_module._material_path(ref)
        assert excinfo.value.status_code == 403

    with pytest.raises(TtsError) as missing:
        tts_module._material_path("data/downloads/none.mp4")
    assert missing.value.status_code == 404


def test_output_path_names_beside_source_and_avoids_overwrite(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    media = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"\x00")

    first = manager._output_path("material", "data/downloads/dy/clip.mp4", media, "wav")
    assert first.name == "clip.tts.wav"

    first.write_bytes(b"old")
    second = manager._output_path("material", "data/downloads/dy/clip.mp4", media, "wav")
    assert second.name == "clip.tts (1).wav"

    manager._tasks["tt_old"] = {
        "output_path": str(first),
        "source_kind": "material",
        "source_ref": "data/downloads/dy/clip.mp4",
    }
    assert manager._output_path("material", "data/downloads/dy/clip.mp4", media, "wav") == first


def test_output_path_pure_text_goes_to_data_tts(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)

    output = manager._output_path(None, None, None, "mp3")

    assert output.parent == tmp_path / "data" / "tts"
    assert output.suffix == ".mp3"


# ---------------------------------------------------------------------- 增量成品


def test_live_wav_is_playable_after_each_sentence(tmp_path):
    """每追加一句就重写头：合成中随时能整段播放，句间留静音，结尾不留空。"""
    first = _write_wav(tmp_path / "0000.wav", 1.0)
    second = _write_wav(tmp_path / "0001.wav", 0.5)
    live = tmp_path / "live.wav"

    writer = tts_module._LiveWav(live)
    assert writer.append(first) == live.stat().st_size
    with wave.open(str(live), "rb") as handle:
        assert handle.getnframes() == 24000
    writer.append(second)
    writer.close()

    gap_frames = int(24000 * tts_module.SENTENCE_GAP_MS / 1000)
    with wave.open(str(live), "rb") as handle:
        assert handle.getnframes() == 24000 + gap_frames + 12000
        assert handle.getsampwidth() == 2
    writer.close()


def test_live_wav_rejects_mismatched_chunks(tmp_path):
    _write_wav(tmp_path / "0000.wav", 0.5, rate=24000)
    _write_wav(tmp_path / "0001.wav", 0.5, rate=16000)
    writer = tts_module._LiveWav(tmp_path / "live.wav")

    writer.append(tmp_path / "0000.wav")
    with pytest.raises(TtsError) as excinfo:
        writer.append(tmp_path / "0001.wav")
    writer.close()
    assert "格式不一致" in excinfo.value.message


def test_task_output_serves_live_file_while_synthesizing(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = tmp_path / "data" / "downloads" / "clip.tts.mp3"
    live = tts_module._live_path(output)
    _write_wav(live, 1.0)
    manager._tasks["tt_1"] = {
        "id": "tt_1",
        "status": "processing",
        "output_path": str(output),
        "sentence_done": 1,
    }

    assert manager.task_output("tt_1") == live


def test_task_output_ignores_empty_live_file(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = tmp_path / "data" / "downloads" / "clip.tts.wav"
    live = tts_module._live_path(output)
    live.parent.mkdir(parents=True)
    live.write_bytes(b"\x00" * tts_module._LiveWav.HEADER)
    manager._tasks["tt_1"] = {"id": "tt_1", "status": "processing", "output_path": str(output)}

    with pytest.raises(TtsError) as excinfo:
        manager.task_output("tt_1")
    assert excinfo.value.status_code == 404


def test_task_segments_lists_finished_sentences(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = tmp_path / "data" / "downloads" / "clip.tts.wav"
    folder = tts_module._chunks_path(output, "tt_1")
    _write_wav(folder / "0000.wav", 1.0)
    _write_wav(folder / "0001.wav", 2.5)
    manager._tasks["tt_1"] = {
        "id": "tt_1",
        "status": "processing",
        "output_path": str(output),
        "sentence_done": 2,
    }
    manager._texts["tt_1"] = "第一句。第二句。"

    segments = manager.task_segments("tt_1")

    assert [item["index"] for item in segments] == [0, 1]
    assert [item["text"] for item in segments] == ["第一句。", "第二句。"]
    assert segments[1]["seconds"] == pytest.approx(2.5)
    assert segments[0]["size"] == (folder / "0000.wav").stat().st_size
    assert manager.segment_audio("tt_1", 1) == folder / "0001.wav"


def test_task_segments_and_audio_reject_unfinished_index(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    output = tmp_path / "data" / "downloads" / "clip.tts.wav"
    folder = tts_module._chunks_path(output, "tt_1")
    _write_wav(folder / "0000.wav", 1.0)
    manager._tasks["tt_1"] = {
        "id": "tt_1",
        "status": "processing",
        "output_path": str(output),
        "sentence_done": 1,
    }

    assert len(manager.task_segments("tt_1")) == 1
    for index in (-1, 1):
        with pytest.raises(TtsError) as excinfo:
            manager.segment_audio("tt_1", index)
        assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------- 持久化


def test_load_marks_interrupted_task_failed(monkeypatch, tmp_path):
    tasks_path = tmp_path / ".runtime" / "tts_tasks.json"
    tasks_path.parent.mkdir(parents=True)
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "tt_1",
                    "status": "processing",
                    "output_path": str(tmp_path / "missing.wav"),
                    "created_at": "2026-11-11T10:00:00",
                }
            ]
        ),
        encoding="utf-8",
    )
    manager = _manager(monkeypatch, tmp_path)

    task = manager.task("tt_1")
    assert task.status == "failed"
    assert task.error == tts_module.RESTART_INTERRUPTED


def test_load_completes_task_marked_complete(monkeypatch, tmp_path):
    output = _write_wav(tmp_path / "data" / "downloads" / "clip.tts.wav", 0.5)
    tasks_path = tmp_path / ".runtime" / "tts_tasks.json"
    tasks_path.parent.mkdir(parents=True)
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "tt_2",
                    "status": "processing",
                    "complete": True,
                    "output_path": str(output),
                    "created_at": "2026-11-11T10:00:00",
                }
            ]
        ),
        encoding="utf-8",
    )
    manager = _manager(monkeypatch, tmp_path)

    task = manager.task("tt_2")
    assert task.status == "completed"
    assert task.progress == 100
    assert task.output_path == "data/downloads/clip.tts.wav"


def test_load_fails_task_without_complete_marker(monkeypatch, tmp_path):
    """文件在但没打 complete：多半是写完最后一句就崩了，不能冒充成品。"""
    output = _write_wav(tmp_path / "data" / "downloads" / "clip.tts.wav", 0.5)
    tasks_path = tmp_path / ".runtime" / "tts_tasks.json"
    tasks_path.parent.mkdir(parents=True)
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "tt_3",
                    "status": "processing",
                    "output_path": str(output),
                    "sentence_done": 1,
                    "created_at": "2026-11-11T10:00:00",
                }
            ]
        ),
        encoding="utf-8",
    )
    manager = _manager(monkeypatch, tmp_path)

    task = manager.task("tt_3")
    assert task.status == "failed"
    assert "已保留前 1 句" in task.error
    assert task.output_size == output.stat().st_size


def test_load_finalizes_live_file_of_interrupted_task(monkeypatch, tmp_path):
    output = tmp_path / "data" / "downloads" / "clip.tts.wav"
    _write_wav(tts_module._live_path(output), 1.5)
    tasks_path = tmp_path / ".runtime" / "tts_tasks.json"
    tasks_path.parent.mkdir(parents=True)
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "tt_4",
                    "status": "processing",
                    "output_path": str(output),
                    "sentence_done": 2,
                    "created_at": "2026-11-11T10:00:00",
                }
            ]
        ),
        encoding="utf-8",
    )
    manager = _manager(monkeypatch, tmp_path)

    task = manager.task("tt_4")
    assert task.status == "failed"
    assert "已保留前 2 句" in task.error
    assert output.is_file()
    assert not tts_module._live_path(output).exists()


def test_load_drops_empty_live_file(monkeypatch, tmp_path):
    """只有占位头说明一句都没合好，别把空壳留成成品。"""
    output = tmp_path / "data" / "downloads" / "clip.tts.wav"
    live = tts_module._live_path(output)
    live.parent.mkdir(parents=True)
    live.write_bytes(b"\x00" * tts_module._LiveWav.HEADER)
    tasks_path = tmp_path / ".runtime" / "tts_tasks.json"
    tasks_path.parent.mkdir(parents=True)
    tasks_path.write_text(
        json.dumps([{"id": "tt_5", "status": "processing", "output_path": str(output)}]),
        encoding="utf-8",
    )
    manager = _manager(monkeypatch, tmp_path)

    assert manager.task("tt_5").status == "failed"
    assert not live.exists()
    assert not output.exists()


# ---------------------------------------------------------------------- 生成


@pytest.mark.asyncio
async def test_generate_requires_runtime_and_models(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)

    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: False)
    with pytest.raises(TtsError) as no_runtime:
        await manager.generate("你好。", "vc_test")
    assert no_runtime.value.status_code == 409

    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_models, "is_ready", lambda: False)
    with pytest.raises(TtsError) as no_models:
        await manager.generate("你好。", "vc_test")
    assert no_models.value.status_code == 409


def test_auto_prompt_text_joins_recognized_words(monkeypatch, tmp_path):
    """SenseVoice 返回的是 (语言, 词列表)，拿第一项当文本会存成 "zh"。"""
    manager = _manager(monkeypatch, tmp_path)
    words = [(0.0, 0.3, "先"), (0.3, 0.6, "生"), (0.6, 0.9, "好")]
    monkeypatch.setattr(
        tts_module.sense_voice, "transcribe_words", lambda *args, **kwargs: ("zh", words)
    )

    assert manager._auto_prompt_text(_write_wav(tmp_path / "ref.wav")) == "先生好"


def test_auto_prompt_text_empty_when_recognition_is_empty(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(
        tts_module.sense_voice, "transcribe_words", lambda *args, **kwargs: None
    )

    assert manager._auto_prompt_text(_write_wav(tmp_path / "ref.wav")) == ""


def test_worker_prefixes_prompt_text_for_cosyvoice3():
    """CosyVoice3 的 llm 断言提示文本必须带 <|endofprompt|>，缺了会输出 0 个 token。"""
    from api.services import tts_worker

    prefixed = "You are a helpful assistant.<|endofprompt|>你好"
    assert tts_worker._cosyvoice3_prompt_text("你好") == prefixed
    assert tts_worker._cosyvoice3_prompt_text(prefixed) == prefixed


def test_worker_wraps_instruct_text_for_cosyvoice3():
    """instruct2 的指令走 prompt_text 槽位，同样会被 llm 断言，必须补全首尾。"""
    from api.services import tts_worker

    wrapped = "You are a helpful assistant. 轻快明亮地说<|endofprompt|>"
    assert tts_worker._cosyvoice3_instruct_text("轻快明亮地说") == wrapped
    assert tts_worker._cosyvoice3_instruct_text(wrapped) == wrapped
    assert tts_worker._cosyvoice3_instruct_text("You are a helpful assistant. 轻快明亮地说") == wrapped


def test_worker_saves_audio_as_16bit_pcm():
    """float32 WAV 会被主进程按整数 PCM 拼接，必须显式存 16 位。"""
    source = (Path(__file__).resolve().parents[1] / "server" / "api" / "services" / "tts_worker.py")
    text = source.read_text(encoding="utf-8")

    assert "bits_per_sample=16" in text
    assert 'encoding="PCM_S"' in text


@pytest.mark.asyncio
async def test_generate_rejects_voice_without_prompt_text(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path, prompt="")
    _ready(monkeypatch)

    with pytest.raises(TtsError) as excinfo:
        await manager.generate("你好。", "vc_test")
    assert excinfo.value.status_code == 409
    assert "参考文本" in excinfo.value.message


@pytest.mark.asyncio
async def test_generate_runs_end_to_end_with_fake_engine(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    engine = FakeEngine()
    monkeypatch.setattr(tts_module, "tts_engine", engine)
    emitted: List[Dict[str, Any]] = []
    monkeypatch.setattr(tts_module.notifications, "emit", lambda **kwargs: emitted.append(kwargs))
    media = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"\x00")

    task = await manager.generate(
        "第一句。第二句！",
        "vc_test",
        source_kind="material",
        source_ref="data/downloads/dy/clip.mp4",
        title="片段",
    )
    await manager._runners[task.id]

    finished = manager.task(task.id)
    assert finished.status == "completed"
    assert finished.progress == 100
    assert finished.sentence_total == 2
    assert finished.sentence_done == 2
    assert [call["text"] for call in engine.calls] == ["第一句。", "第二句！"]
    assert engine.calls[0]["reference"] == "参考音频"
    output = media.parent / "clip.tts.wav"
    assert output.is_file()
    assert finished.output_path == "data/downloads/dy/clip.tts.wav"
    assert finished.output_size == output.stat().st_size
    assert finished.duration == pytest.approx(3.0 + tts_module.SENTENCE_GAP_MS / 1000, abs=0.05)
    assert len(emitted) == 1
    assert emitted[0]["type"] == "tts.completed"


@pytest.mark.asyncio
async def test_generate_reuses_running_task_for_same_source(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    monkeypatch.setattr(tts_module, "tts_engine", FakeEngine())
    media = tmp_path / "data" / "downloads" / "dy" / "clip.mp4"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"\x00")

    first = await manager.generate(
        "一句。", "vc_test", source_kind="material", source_ref="data/downloads/dy/clip.mp4"
    )
    second = await manager.generate(
        "另一句。", "vc_test", source_kind="material", source_ref="data/downloads/dy/clip.mp4"
    )

    assert second.id == first.id
    await manager._runners[first.id]


@pytest.mark.asyncio
async def test_worker_crash_restarts_once_and_completes(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    engine = CrashOnceEngine()
    monkeypatch.setattr(tts_module, "tts_engine", engine)
    monkeypatch.setattr(tts_module.notifications, "emit", lambda **kwargs: None)

    task = await manager.generate("一句。", "vc_test")
    await manager._runners[task.id]

    finished = manager.task(task.id)
    assert finished.status == "completed"
    assert engine.loads == 2
    assert finished.sentence_done == 1


@pytest.mark.asyncio
async def test_worker_crash_twice_fails_with_log_path(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    engine = DeadEngine()
    monkeypatch.setattr(tts_module, "tts_engine", engine)

    task = await manager.generate("一句。", "vc_test")
    await manager._runners[task.id]

    finished = manager.task(task.id)
    assert finished.status == "failed"
    assert "日志：" in finished.error
    assert "tts_worker.log" in finished.error


@pytest.mark.asyncio
async def test_cancel_during_run_keeps_partial_output(monkeypatch, tmp_path):
    """取消后已合成的句子照样能听：成品文件与分段都留在原位。"""
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    monkeypatch.setattr(tts_module, "tts_engine", CancelAfterFirstEngine(manager))
    monkeypatch.setattr(tts_module.notifications, "emit", lambda **kwargs: None)

    task = await manager.generate("甲。乙。", "vc_test")
    await manager._runners[task.id]

    finished = manager.task(task.id)
    assert finished.status == "canceled"
    assert finished.error == "已取消合成"
    assert finished.current_sentence == ""
    output = Path(manager._tasks[task.id]["output_path"])
    live = manager.task_output(task.id)
    assert live == tts_module._live_path(output)
    assert finished.output_size == live.stat().st_size
    _channels, _width, _rate, seconds = tts_module._wav_info(live)
    assert seconds == pytest.approx(1.5, abs=0.05)
    segments = manager.task_segments(task.id)
    assert [item["text"] for item in segments] == ["甲。"]
    assert not output.exists()


@pytest.mark.asyncio
async def test_completed_task_moves_live_to_output(monkeypatch, tmp_path):
    """跑完把增量成品改成正式文件名；分片留着给逐句重读用。"""
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    monkeypatch.setattr(tts_module, "tts_engine", FakeEngine())
    monkeypatch.setattr(tts_module.notifications, "emit", lambda **kwargs: None)

    task = await manager.generate("甲。乙。", "vc_test")
    await manager._runners[task.id]

    output = Path(manager._tasks[task.id]["output_path"])
    assert output.is_file()
    assert not tts_module._live_path(output).exists()
    assert manager.task_output(task.id) == output
    assert list(output.parent.glob(f".{output.stem}.chunks-*")) != []
    assert [item["text"] for item in manager.task_segments(task.id)] == ["甲。", "乙。"]


@pytest.mark.asyncio
async def test_cancel_queued_task_notifies_engine(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    engine = FakeEngine()
    monkeypatch.setattr(tts_module, "tts_engine", engine)
    manager._tasks["tt_1"] = {
        "id": "tt_1",
        "status": "queued",
        "output_path": str(tmp_path / "x.wav"),
        "created_at": "2026-11-11T10:00:00",
    }

    result = await manager.cancel("tt_1")

    assert result.status == "canceled"
    assert engine.canceled == ["tt_1"]


def test_install_runtime_same_variant_is_noop(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    calls: List[str] = []
    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: True)
    monkeypatch.setattr(
        tts_module.tts_runtime,
        "status",
        lambda: {"variant": "cpu", "download": tts_common.idle_download()},
    )
    monkeypatch.setattr(tts_module.tts_runtime, "install", lambda variant, **kwargs: calls.append(variant))
    monkeypatch.setattr(
        tts_module.tts_runtime,
        "probe_device",
        lambda: {"cuda": False, "name": "", "total_mb": 0, "free_mb": 0},
    )

    manager.install_runtime("cpu")

    assert calls == []
    assert manager._download_threads == {}


def test_install_runtime_switching_variant_stops_engine_and_reinstalls(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    events: List[Any] = []

    class RecordingEngine:
        def shutdown(self) -> None:
            events.append(("shutdown",))

    monkeypatch.setattr(tts_module, "tts_engine", RecordingEngine())
    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: True)
    monkeypatch.setattr(
        tts_module.tts_runtime,
        "status",
        lambda: {"variant": "cpu", "download": tts_common.idle_download()},
    )
    monkeypatch.setattr(tts_module.tts_runtime, "EXPECTED_BYTES", {"cpu": 1, "cuda": 2})
    monkeypatch.setattr(
        tts_module.tts_runtime,
        "install",
        lambda variant, on_progress=None: events.append(("install", variant)),
    )
    monkeypatch.setattr(
        tts_module.tts_runtime,
        "probe_device",
        lambda: {"cuda": True, "name": "GTX 1660", "total_mb": 6144, "free_mb": 4096},
    )

    manager.install_runtime("cuda")
    manager._download_threads["runtime"].join(timeout=5)

    assert events == [("shutdown",), ("install", "cuda")]
    assert manager._downloads["runtime"]["status"] == "completed"


def test_install_runtime_rejects_switch_while_synthesizing(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_runtime, "status", lambda: {"variant": "cpu"})
    manager._tasks["tt_1"] = {
        "id": "tt_1",
        "status": "processing",
        "created_at": "2026-11-11T10:00:00",
    }

    with pytest.raises(TtsError) as info:
        manager.install_runtime("cuda")

    assert info.value.status_code == 409


def test_download_state_keeps_live_bytes_and_progress_while_downloading(monkeypatch, tmp_path):
    """轮询时现算的落盘字节不能被内存里恒为 0 的旧值盖掉，进度要跟着涨。"""
    manager = _manager(monkeypatch, tmp_path)
    expected = 1024**3
    manager._downloads["runtime"] = tts_common.idle_download(
        status="downloading", progress=5, expected=expected
    )

    merged = manager._download_state(
        "runtime", tts_common.idle_download(bytes=expected // 4, expected=expected)
    )

    assert merged["bytes"] == expected // 4
    assert merged["progress"] == 25
    assert merged["status"] == "downloading"


def test_download_state_keeps_finished_progress(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    expected = 1024**3
    manager._downloads["runtime"] = tts_common.idle_download(
        status="completed", progress=100, expected=expected
    )

    merged = manager._download_state(
        "runtime", tts_common.idle_download(bytes=expected, expected=expected)
    )

    assert merged["progress"] == 100
    assert merged["status"] == "completed"
    assert merged["bytes"] == expected


# ---------------------------------------------------------------------- 参考音质检


def _tone_wav(
    path: Path,
    seconds: float = 4.0,
    rate: int = 16000,
    amplitude: int = 8000,
    lead_silence: float = 0.1,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lead = int(rate * lead_silence)
    total = max(0, int(rate * seconds) - lead)
    samples = [0] * lead
    samples.extend(
        int(amplitude * math.sin(2 * math.pi * 220 * index / rate)) for index in range(total)
    )
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return path


def test_tts_audio_scores_clean_tone_as_good(tmp_path):
    quality = tts_audio.analyze(_tone_wav(tmp_path / "ref.wav", amplitude=8000))

    assert quality["level"] == "good"
    assert quality["score"] >= 85
    assert quality["issues"] == []
    assert quality["duration"] == pytest.approx(4.0)
    assert quality["peak_dbfs"] == pytest.approx(-12.2, abs=1.0)


def test_tts_audio_flags_silence_quiet_and_clipping(tmp_path):
    silent = tts_audio.analyze(_write_wav(tmp_path / "silent.wav", 4.0, rate=16000))
    assert silent["level"] == "poor"
    assert {"too_quiet", "too_much_silence"} <= set(silent["issues"])

    clipped = tts_audio.analyze(_tone_wav(tmp_path / "clipped.wav", amplitude=32767))
    assert "clipping" in clipped["issues"]
    assert clipped["clip_ratio"] > 0.002


def test_voice_quality_persists_to_meta(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    folder = _voice(tmp_path)

    first = manager.voice_quality("vc_test")
    assert first.level == "poor"
    saved = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert saved["quality"]["level"] == "poor"
    assert manager.voices()[0].quality.level == "poor"

    _tone_wav(folder / "ref.wav", rate=16000)
    refreshed = manager.voice_quality("vc_test", refresh=True)
    assert refreshed.level == "good"


# ---------------------------------------------------------------------- 发音词典


def _pronunciation(monkeypatch, tmp_path) -> None:
    _manager(monkeypatch, tmp_path)


def test_pronunciation_prefers_longest_match_and_voice_scope(monkeypatch, tmp_path):
    _pronunciation(monkeypatch, tmp_path)
    tts_pronunciation.add("重庆", "崇庆")
    tts_pronunciation.add("重庆话", "重庆方言语调")
    tts_pronunciation.add("重庆", "山城", voice_id="vc_test")

    result, hits = tts_pronunciation.apply("重庆话和重庆", "vc_test")

    assert result == "重庆方言语调和山城"
    assert {hit["from"] for hit in hits} == {"重庆话", "重庆"}
    without_voice, _ = tts_pronunciation.apply("重庆话和重庆", "")
    assert without_voice == "重庆方言语调和崇庆"


def test_pronunciation_rejects_duplicates_and_unmapped(monkeypatch, tmp_path):
    _pronunciation(monkeypatch, tmp_path)
    tts_pronunciation.add("行", "航")

    with pytest.raises(tts_pronunciation.PronunciationError) as duplicated:
        tts_pronunciation.add("行", "形")
    assert duplicated.value.status_code == 409

    with pytest.raises(tts_pronunciation.PronunciationError) as same:
        tts_pronunciation.add("乐", "乐")
    assert same.value.status_code == 400

    entries = tts_pronunciation.entries()
    tts_pronunciation.update(entries[0]["id"], enabled=False)
    assert tts_pronunciation.apply("行", "")[0] == "行"
    tts_pronunciation.delete(entries[0]["id"])
    assert tts_pronunciation.entries() == []


def test_pronunciation_keeps_other_voices_out(monkeypatch, tmp_path):
    _pronunciation(monkeypatch, tmp_path)
    tts_pronunciation.add("嗯", "", voice_id="vc_other")

    assert tts_pronunciation.apply("嗯。", "vc_test")[0] == "嗯。"
    assert tts_pronunciation.apply("嗯。", "vc_other")[0] == "。"


# ---------------------------------------------------------------------- 语气指令


@pytest.mark.asyncio
async def test_generate_passes_instruct_and_pronunciation(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    tts_pronunciation.add("银行", "银航")
    engine = FakeEngine()
    monkeypatch.setattr(tts_module, "tts_engine", engine)
    monkeypatch.setattr(tts_module.notifications, "emit", lambda **kwargs: None)

    task = await manager.generate("去银行。", "vc_test", instruct="用温柔的语气说")
    await manager._runners[task.id]

    assert [call["text"] for call in engine.calls] == ["去银航。"]
    assert engine.calls[0]["instruct"] == "用温柔的语气说"
    assert manager.task(task.id).instruct == "用温柔的语气说"


def test_engine_sends_instruct_only_when_present(monkeypatch):
    engine = TtsEngine()
    sent: List[Dict[str, Any]] = []
    monkeypatch.setattr(engine, "_send", lambda payload: sent.append(payload))
    monkeypatch.setattr(engine, "_wait", lambda *args, **kwargs: {"type": "done"})

    engine.synthesize("tt_1", "你好。", "参考", Path("ref.wav"), Path("out.wav"), 1.0)
    engine.synthesize("tt_2", "你好。", "参考", Path("ref.wav"), Path("out.wav"), 1.0, "温柔")

    assert "instruct" not in sent[0]
    assert sent[1]["instruct"] == "温柔"


def test_worker_declares_instruct_capability():
    source = (Path(__file__).resolve().parents[1] / "server" / "api" / "services" / "tts_worker.py")
    text = source.read_text(encoding="utf-8")

    assert "inference_instruct2" in text
    assert '"instruct": hasattr(self.model, "inference_instruct2")' in text
    assert "当前引擎不支持语气指令" in text


# ---------------------------------------------------------------------- 逐句重读


@pytest.mark.asyncio
async def test_regenerate_segment_rebuilds_output(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    _voice(tmp_path)
    _ready(monkeypatch)
    engine = FakeEngine()
    monkeypatch.setattr(tts_module, "tts_engine", engine)
    monkeypatch.setattr(tts_module.notifications, "emit", lambda **kwargs: None)

    task = await manager.generate("甲。乙。", "vc_test")
    await manager._runners[task.id]
    output = Path(manager._tasks[task.id]["output_path"])
    before = tts_module._wav_info(output)[3]

    engine.seconds = 2.5
    updated = await manager.regenerate_segment(task.id, 1, "乙，重说过。")

    assert manager._tasks[task.id]["sentences"] == ["甲。", "乙，重说过。"]
    assert engine.calls[-1]["text"] == "乙，重说过。"
    assert manager.task_segments(task.id)[1]["text"] == "乙，重说过。"
    assert manager.task_segments(task.id)[1]["seconds"] == pytest.approx(2.5)
    after = tts_module._wav_info(output)[3]
    assert after == pytest.approx(before + 1.0, abs=0.1)
    assert updated.output_size == output.stat().st_size
    # 引擎靠扩展名选封装格式，重读的临时分片必须以 .wav 结尾
    assert engine.calls[-1]["output"].endswith(".wav")
    assert not list(output.parent.glob("*.new"))
    assert not list(output.parent.glob("*.new.wav"))


@pytest.mark.asyncio
async def test_regenerate_rejects_unfinished_task(monkeypatch, tmp_path):
    manager = _manager(monkeypatch, tmp_path)
    manager._tasks["tt_1"] = {
        "id": "tt_1",
        "status": "processing",
        "output_path": str(tmp_path / "x.wav"),
        "sentences": ["甲。"],
    }

    with pytest.raises(TtsError) as excinfo:
        await manager.regenerate_segment("tt_1", 0)
    assert excinfo.value.status_code == 409


def test_task_segments_read_text_from_persisted_sentences(monkeypatch, tmp_path):
    output = tmp_path / "data" / "downloads" / "clip.tts.wav"
    folder = tts_module._chunks_path(output, "tt_9")
    _write_wav(folder / "0000.wav", 1.0)
    tasks_path = tmp_path / ".runtime" / "tts_tasks.json"
    tasks_path.parent.mkdir(parents=True)
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "tt_9",
                    "status": "completed",
                    "output_path": str(output),
                    "sentence_done": 1,
                    "sentence_total": 1,
                    "sentences": ["重启后还在。"],
                    "created_at": "2026-11-13T10:00:00",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    manager = _manager(monkeypatch, tmp_path)

    assert manager.task_segments("tt_9")[0]["text"] == "重启后还在。"


# ---------------------------------------------------------------------- 响度规范


def _stub_ffmpeg(monkeypatch, captured: Dict[str, Any]) -> None:
    def run(command, **kwargs):
        captured["command"] = command
        shutil.copyfile(command[command.index("-i") + 1], command[-1])
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(tts_module.subprocess, "run", run)
    monkeypatch.setattr(tts_module, "_ffmpeg", lambda: "ffmpeg")


def test_finalize_applies_loudnorm_for_wav_and_mp3(monkeypatch, tmp_path):
    captured: Dict[str, Any] = {}
    _stub_ffmpeg(monkeypatch, captured)
    live = _tone_wav(tmp_path / "live.wav", 1.0)

    wav_out = tmp_path / "out.wav"
    tts_module._finalize_live(live, wav_out, "wav")
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in captured["command"]
    assert "pcm_s16le" in captured["command"]
    assert wav_out.is_file()
    assert not live.exists()

    live = _tone_wav(tmp_path / "live2.wav", 1.0)
    mp3_out = tmp_path / "out.mp3"
    tts_module._finalize_live(live, mp3_out, "mp3")
    assert "libmp3lame" in captured["command"]
    assert mp3_out.is_file()


def test_finalize_falls_back_to_plain_wav_without_ffmpeg(monkeypatch, tmp_path):
    def missing():
        raise TtsError("缺少 ffmpeg")

    monkeypatch.setattr(tts_module, "_ffmpeg", missing)
    live = _tone_wav(tmp_path / "live.wav", 1.0)
    output = tmp_path / "out.wav"

    tts_module._finalize_live(live, output, "wav")

    assert output.is_file()
    assert not live.exists()


def test_create_voice_passes_start_and_duration(monkeypatch, tmp_path):
    monkeypatch.setattr(tts_module, "_voices_root", lambda: tmp_path / "voices")
    monkeypatch.setattr(tts_module, "_ffmpeg", lambda: "ffmpeg")
    src = _tone_wav(tmp_path / "src.wav", 12.0)
    captured: Dict[str, Any] = {}

    def fake_run(command, capture_output=True, text=True, check=False):
        captured["command"] = list(command)
        _tone_wav(Path(command[-1]), 6.0)
        return type("Proc", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    monkeypatch.setattr(tts_module.subprocess, "run", fake_run)
    voice = TtsManager().create_voice("测试切片", src, "material", "参考文本", start=2.5, duration=6.0)
    assert "-ss" in captured["command"]
    assert "2.50" in captured["command"]
    assert "6.00" in captured["command"]
    assert voice.duration == 6.0


def test_optimize_voice_trims_and_normalizes(monkeypatch, tmp_path):
    monkeypatch.setattr(tts_module, "_voices_root", lambda: tmp_path / "voices")
    monkeypatch.setattr(tts_module, "_ffmpeg", lambda: "ffmpeg")
    folder = tmp_path / "voices" / "vc_opt"
    folder.mkdir(parents=True)
    _tone_wav(folder / "ref.wav", 8.0)
    (folder / "meta.json").write_text(
        '{"name":"优化测试","prompt_text":"你好","duration":8.0,"created_at":"2026-12-07T00:00:00","source":"upload"}',
        encoding="utf-8",
    )
    captured: Dict[str, Any] = {}

    def fake_run(command, capture_output=True, text=True, check=False):
        captured["command"] = list(command)
        _tone_wav(Path(command[-1]), 5.0)
        return type("Proc", (), {"returncode": 0, "stderr": "", "stdout": ""})()

    monkeypatch.setattr(tts_module.subprocess, "run", fake_run)
    updated = TtsManager().optimize_voice("vc_opt", start=1.0, end=6.0, trim_silence=True, normalize=True)
    assert "-ss" in captured["command"]
    assert "-to" in captured["command"]
    assert any("silenceremove" in str(arg) and "loudnorm" in str(arg) for arg in captured["command"])
    assert updated.duration == 5.0


def test_update_voice_persists_and_dedups_tags(monkeypatch, tmp_path):
    monkeypatch.setattr(tts_module, "_voices_root", lambda: tmp_path / "voices")
    folder = tmp_path / "voices" / "vc_tag"
    folder.mkdir(parents=True)
    _tone_wav(folder / "ref.wav", 4.0)
    (folder / "meta.json").write_text(
        '{"name":"标签测试","prompt_text":"你好","duration":4.0,"created_at":"2026-12-07T00:00:00","source":"upload"}',
        encoding="utf-8",
    )
    updated = TtsManager().update_voice("vc_tag", None, None, ["男声", "口播", "男声", "  "])
    assert updated.tags == ["男声", "口播"]
    listed = TtsManager().voices()
    assert listed[0].tags == ["男声", "口播"]
