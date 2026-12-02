# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""英文字幕生成的单元测试。

只验证不依赖模型与 ffmpeg 的纯逻辑：路径校验、SRT 格式化、任务状态、
重启收编与字幕写出；真实识别链路由本地实测覆盖。
"""

from __future__ import annotations

import asyncio
import json
import time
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


def test_srt_timestamp_formats_millis():
    assert subtitle.srt_timestamp(0) == "00:00:00,000"
    assert subtitle.srt_timestamp(3661.5) == "01:01:01,500"
    assert subtitle.srt_timestamp(-1) == "00:00:00,000"


def test_format_srt_numbers_and_skips_empty():
    content = subtitle.format_srt(
        [(0.0, 1.5, "你好"), (1.5, 2.0, "  "), (2.0, 3.25, "世界")]
    )
    assert content == (
        "1\n00:00:00,000 --> 00:00:01,500\n你好\n\n"
        "2\n00:00:02,000 --> 00:00:03,250\n世界\n"
    )


def test_subtitle_path_follows_sidecar_convention():
    assert subtitle.subtitle_path(Path("data/dy/media/abc/video.mp4"), "en") == Path(
        "data/dy/media/abc/video.en.srt"
    )


def test_media_path_accepts_data_prefix(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    target = _write(data_dir / "dy" / "media" / "abc" / "video.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)

    assert _manager()._media_path("data/dy/media/abc/video.mp4") == target.resolve()
    assert _manager()._title(target) == "abc"


@pytest.mark.parametrize(
    "ref,code",
    [
        ("../secret.mp4", 403),
        ("/etc/passwd", 403),
        ("C:/Windows/x.mp4", 403),
        ("dy/media/missing/video.mp4", 404),
    ],
)
def test_media_path_rejects_outside_or_missing(monkeypatch, tmp_path, ref, code):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)

    with pytest.raises(subtitle.SubtitleError) as exc:
        _manager()._media_path(ref)

    assert exc.value.status_code == code


@pytest.mark.parametrize("suffix", [".flac", ".mp3", ".m4a", ".ape", ".wav"])
def test_media_path_accepts_audio_formats(monkeypatch, tmp_path, suffix):
    """音乐成品是纯音频，同样要能抽音轨转写。"""
    data_dir = tmp_path / "data"
    audio = _write(data_dir / "music" / "qq" / "某歌手" / f"某首歌{suffix}")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)

    assert _manager()._media_path(f"music/qq/某歌手/某首歌{suffix}") == audio.resolve()


def test_media_path_rejects_unsupported_suffix(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "说明.txt")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)

    with pytest.raises(subtitle.SubtitleError) as exc:
        _manager()._media_path("downloads/说明.txt")

    assert exc.value.status_code == 400


def test_write_outputs_bilingual_and_atomic(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    source = _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    manager = _manager()
    task = {"source_path": str(source)}

    outputs = manager._write_outputs(
        task,
        {"zh": [(0.0, 1.0, "你好")], "en": [(0.0, 1.0, "Hello")]},
    )

    assert outputs == ["风景.zh.srt", "风景.en.srt"]
    assert "你好" in subtitle.subtitle_path(source, "zh").read_text(encoding="utf-8")
    assert "Hello" in subtitle.subtitle_path(source, "en").read_text(encoding="utf-8")
    assert not list(data_dir.rglob("*.part"))


def test_write_outputs_empty_raises(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    source = _write(data_dir / "downloads" / "静音.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)

    with pytest.raises(subtitle.SubtitleError) as exc:
        _manager()._write_outputs({"source_path": str(source)}, {"en": []})

    assert exc.value.status_code == 400


def test_read_file_requires_existing_subtitle(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    source = _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    manager = _manager()

    with pytest.raises(subtitle.SubtitleError) as exc:
        manager.read_file("downloads/风景.mp4", "en")
    assert exc.value.status_code == 404

    subtitle.subtitle_path(source, "en").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8-sig"
    )
    result = manager.read_file("downloads/风景.mp4", "en")
    assert result.lang == "en"
    assert "Hello" in result.content
    assert not result.content.startswith("﻿")


def test_load_adopts_finished_and_interrupts_rest(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    done_video = _write(data_dir / "downloads" / "已完成.mp4")
    subtitle.subtitle_path(done_video, "en").write_text("x", encoding="utf-8")
    _write(data_dir / "downloads" / "中断.mp4")
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "st_done",
                    "source_ref": "downloads/已完成.mp4",
                    "source_path": str(done_video),
                    "mode": "en",
                    "status": "processing",
                },
                {
                    "id": "st_lost",
                    "source_ref": "downloads/中断.mp4",
                    "source_path": str(data_dir / "downloads" / "中断.mp4"),
                    "mode": "en",
                    "status": "queued",
                },
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(subtitle, "TASKS_PATH", tasks_path)

    manager = subtitle.SubtitleManager()

    assert manager._tasks["st_done"]["status"] == "completed"
    assert manager._tasks["st_done"]["outputs"] == ["已完成.en.srt"]
    assert manager._tasks["st_lost"]["status"] == "failed"
    assert manager._tasks["st_lost"]["error"] == subtitle.RESTART_INTERRUPTED


def test_load_migrates_legacy_mode_and_adopts_bilingual(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    done_video = _write(data_dir / "downloads" / "双语.mp4")
    subtitle.subtitle_path(done_video, "zh").write_text("x", encoding="utf-8")
    subtitle.subtitle_path(done_video, "en").write_text("x", encoding="utf-8")
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "st_legacy",
                    "source_ref": "downloads/双语.mp4",
                    "source_path": str(done_video),
                    "mode": "bilingual",
                    "status": "processing",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(subtitle, "TASKS_PATH", tasks_path)

    manager = subtitle.SubtitleManager()

    task = manager._tasks["st_legacy"]
    assert task["target"] == "en"
    assert task["keep_source"] is True
    assert task["status"] == "completed"
    assert set(task["outputs"]) == {"双语.zh.srt", "双语.en.srt"}


def test_load_adopts_ko_task_by_target_sidecar(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    done_video = _write(data_dir / "downloads" / "韩语.mp4")
    subtitle.subtitle_path(done_video, "ko").write_text("x", encoding="utf-8")
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "st_ko",
                    "source_ref": "downloads/韩语.mp4",
                    "source_path": str(done_video),
                    "target": "ko",
                    "keep_source": False,
                    "status": "queued",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(subtitle, "TASKS_PATH", tasks_path)

    manager = subtitle.SubtitleManager()

    assert manager._tasks["st_ko"]["status"] == "completed"
    assert manager._tasks["st_ko"]["outputs"] == ["韩语.ko.srt"]


def test_load_marks_unfinished_ko_task_interrupted(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "未完成.mp4")
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(
        json.dumps(
            [
                {
                    "id": "st_lost",
                    "source_ref": "downloads/未完成.mp4",
                    "source_path": str(data_dir / "downloads" / "未完成.mp4"),
                    "target": "ja",
                    "status": "processing",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(subtitle, "TASKS_PATH", tasks_path)

    manager = subtitle.SubtitleManager()

    assert manager._tasks["st_lost"]["status"] == "failed"
    assert manager._tasks["st_lost"]["error"] == subtitle.RESTART_INTERRUPTED


def test_strip_lang_tokens_removes_m2m100_prefix():
    assert subtitle.SubtitleManager._strip_lang_tokens(
        ["__ko__", "안녕", "하세요", "_x"]
    ) == ["안녕", "하세요", "_x"]


def test_device_plan_falls_back_to_cpu_without_cuda_runtime(monkeypatch):
    manager = _manager()
    manager._asr_device = None
    monkeypatch.setattr(subtitle, "cuda_ready", lambda: True)
    assert manager._device_plan() == ("cuda", "float16")

    manager = _manager()
    manager._asr_device = None
    monkeypatch.setattr(subtitle, "cuda_ready", lambda: False)
    assert manager._device_plan() == ("cpu", "int8")


def test_generate_dedupes_running(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    manager = _manager()
    manager._tasks["st_running"] = {
        "id": "st_running",
        "source_ref": "downloads/风景.mp4",
        "target": "en",
        "keep_source": False,
        "status": "processing",
        "created_at": "2026-11-08T00:00:00",
    }

    task = asyncio.run(manager.generate("downloads/风景.mp4", "en"))

    assert task.id == "st_running"
    assert len(manager._tasks) == 1


def test_generate_allows_new_target_while_other_runs(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    manager = _manager()
    manager._tasks["st_running"] = {
        "id": "st_running",
        "source_ref": "downloads/风景.mp4",
        "target": "en",
        "keep_source": False,
        "status": "processing",
        "created_at": "2026-11-08T00:00:00",
    }
    monkeypatch.setattr(manager, "_probe", lambda path: {})
    monkeypatch.setattr(manager, "_translate_files_ready", lambda: True)
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.asyncio, "create_task", lambda coro: coro.close())

    task = asyncio.run(manager.generate("downloads/风景.mp4", "ko"))

    assert task.id != "st_running"
    assert task.target == "ko"
    assert len(manager._tasks) == 2


def test_generate_accepts_sense_voice_only(monkeypatch, tmp_path):
    """只下了 SenseVoice 也能出字幕：韩 / 日轨的转写不需要 Whisper。"""
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: True)
    manager = _manager(whisper_ready=False)
    monkeypatch.setattr(manager, "_probe", lambda path: {})
    monkeypatch.setattr(manager, "_translate_files_ready", lambda: True)
    monkeypatch.setattr(subtitle.asyncio, "create_task", lambda coro: coro.close())

    task = asyncio.run(manager.generate("downloads/风景.mp4", "ko"))

    assert task.target == "ko"
    assert task.status == "queued"


def test_generate_still_requires_whisper_for_english(monkeypatch, tmp_path):
    """英文轨的整句翻译只有 Whisper 能做，SenseVoice 就绪也不能放行。"""
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: True)

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(_manager(whisper_ready=False).generate("downloads/风景.mp4", "en"))

    assert exc.value.status_code == 409
    assert exc.value.detail == "whisper"


def test_generate_requires_whisper_model(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(_manager(whisper_ready=False).generate("downloads/风景.mp4", "en"))

    assert exc.value.status_code == 409
    assert exc.value.detail == "whisper"


def test_generate_requires_translate_model_for_ko(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(_manager().generate("downloads/风景.mp4", "ko"))

    assert exc.value.status_code == 409
    assert exc.value.detail == "translate"


def test_refresh_model_paths_follows_paths_models_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(subtitle.paths, "MODELS_DIR", tmp_path / "custom-models")

    subtitle.refresh_model_paths()

    assert subtitle.WHISPER_DIR == tmp_path / "custom-models" / "whisper"
    assert subtitle.TRANSLATE_DIR == tmp_path / "custom-models" / "m2m100-jf-int8"
    assert subtitle.SENSE_VOICE_DIR == tmp_path / "custom-models" / "sense-voice"


def test_dir_bytes_counts_nested_files(monkeypatch, tmp_path):
    folder = tmp_path / "weights"
    _write(folder / "a.bin", b"1234")
    _write(folder / "nested" / "b.bin", b"56")

    assert subtitle._dir_bytes(folder) == 6
    assert subtitle._dir_bytes(tmp_path / "missing") == 0


def test_model_status_reports_missing_models(monkeypatch, tmp_path):
    monkeypatch.setattr(subtitle.paths, "MODELS_DIR", tmp_path / "models")

    status = _manager(whisper_ready=False).model_status()

    assert status["models_dir"] == str(tmp_path / "models")
    assert status["whisper"]["ready"] is False
    assert status["translate"]["ready"] is False
    assert status["download"]["status"] == "idle"


def test_model_status_separates_voice_component_from_weights(monkeypatch):
    # 权重齐了但组件没装：ready 仍按权重算，runtime 单独暴露，前端据此提示回退
    monkeypatch.setattr(subtitle.sense_voice, "files_ready", lambda: True)
    monkeypatch.setattr(subtitle.sense_voice, "runtime_ready", lambda: False)

    status = _manager().model_status()

    assert status["sense_voice"]["ready"] is True
    assert status["sense_voice"]["runtime"] is False


def test_model_status_reports_ready_models(monkeypatch, tmp_path):
    _write(subtitle.WHISPER_DIR / "model.bin", b"1234")
    for name in subtitle.TRANSLATE_FILES:
        _write(subtitle.TRANSLATE_DIR / name, b"12")
    monkeypatch.setattr(subtitle.paths, "MODELS_DIR", tmp_path / "models")

    status = _manager().model_status()

    assert status["whisper"]["ready"] is True
    assert status["whisper"]["bytes"] == 4
    assert status["translate"]["ready"] is True
    assert status["translate"]["bytes"] == 2 * len(subtitle.TRANSLATE_FILES)


def test_start_model_download_completes_and_refreshes_state(monkeypatch, tmp_path):
    manager = _manager(whisper_ready=False)
    monkeypatch.setattr(manager, "_download_whisper", lambda: None)
    monkeypatch.setattr(manager, "_download_translate_files", lambda: None)

    started = manager.start_model_download("whisper")

    assert started["download"]["status"] == "downloading"
    deadline = time.time() + 3
    while time.time() < deadline and manager.model_status()["download"]["status"] != "completed":
        time.sleep(0.02)
    state = manager.model_status()["download"]
    assert state["status"] == "completed"
    assert state["progress"] == 100
    assert state["error"] is None


def test_start_model_download_rejects_while_running():
    manager = _manager()
    manager._model_download["status"] = "downloading"

    with pytest.raises(subtitle.SubtitleError) as exc:
        manager.start_model_download("all")

    assert exc.value.status_code == 409


def test_start_model_download_skips_when_models_ready(monkeypatch, tmp_path):
    _write(subtitle.TRANSLATE_DIR / "model.bin")
    manager = _manager(whisper_ready=True)

    result = manager.start_model_download("whisper")

    assert result["download"]["status"] == "idle"


def test_model_status_lists_three_whisper_tiers(monkeypatch, tmp_path):
    _write(subtitle.WHISPER_DIR / "models--Systran--faster-whisper-medium" / "model.bin", b"1234")
    monkeypatch.setattr(subtitle.paths, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(
        subtitle.SubtitleManager,
        "_probe_whisper_files",
        staticmethod(lambda size=None: size == "medium"),
    )

    status = _manager(whisper_ready=False).model_status()

    tiers = {tier["size"]: tier for tier in status["whisper_tiers"]}
    assert list(tiers) == ["small", "medium", "large-v3"]
    assert tiers["small"]["ready"] is False
    assert tiers["medium"]["ready"] is True
    assert tiers["medium"]["bytes"] == 4
    assert tiers["large-v3"]["expected_bytes"] == subtitle.WHISPER_TIER_BYTES["large-v3"]


def test_generate_rejects_unknown_whisper_tier(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(_manager().generate("downloads/风景.mp4", "en", model="tiny"))

    assert exc.value.status_code == 400


def test_generate_records_selected_tier_and_requires_that_tier(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.asyncio, "create_task", lambda coro: coro.close())
    manager = _manager(whisper_ready=True)
    monkeypatch.setattr(manager, "_probe", lambda path: {})
    ready_tiers: list[str | None] = []

    def fake_ready(size=None):
        ready_tiers.append(size)
        return size == "medium"

    monkeypatch.setattr(manager, "_whisper_files_ready", fake_ready)

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(manager.generate("downloads/风景.mp4", "en", model="small"))

    assert exc.value.status_code == 409
    assert exc.value.detail == "whisper"

    task = asyncio.run(manager.generate("downloads/风景.mp4", "en", model="medium"))

    assert task.model == "medium"
    assert manager._tasks[task.id]["model"] == "medium"
    assert "medium" in ready_tiers


def test_start_model_download_uses_selected_tier(monkeypatch, tmp_path):
    manager = _manager(whisper_ready=False)
    monkeypatch.setattr(manager, "_download_whisper", lambda: None)
    monkeypatch.setattr(manager, "_download_translate_files", lambda: None)

    started = manager.start_model_download("whisper", "medium")

    assert started["download"]["model"] == "medium"
    assert started["download"]["expected_bytes"] == subtitle.WHISPER_TIER_BYTES["medium"]
    assert manager._model_download["model"] == "medium"


def test_start_model_download_rejects_unknown_tier(monkeypatch):
    manager = _manager(whisper_ready=False)

    with pytest.raises(subtitle.SubtitleError) as exc:
        manager.start_model_download("whisper", "tiny")

    assert exc.value.status_code == 400


def _segment(start, end, text, logprob=-0.4, compression=1.0, no_speech=0.0):
    from types import SimpleNamespace

    return SimpleNamespace(
        start=start,
        end=end,
        text=text,
        avg_logprob=logprob,
        compression_ratio=compression,
        no_speech_prob=no_speech,
    )


def test_collapse_repeats_compacts_single_phrase_loop():
    manager = _manager()

    assert manager._collapse_repeats("放放放放") == "放"
    assert manager._collapse_repeats("快 快 快") == "快 快 快"
    assert manager._collapse_repeats("中央阻断口的缺口处") == "中央阻断口的缺口处"


def test_collect_segments_drops_hallucinations_and_merges_neighbors():
    manager = _manager()
    segments = [
        _segment(0, 1, "谢大王"),
        _segment(1, 2, "谢大王", logprob=-0.5),
        _segment(2, 3, "吟唱", logprob=-0.97),
        _segment(3, 4, "重复", compression=2.8),
        _segment(4, 5, "噪声", logprob=-0.8, no_speech=0.9),
        _segment(6, 7, "世子", logprob=-0.3),
    ]

    collected = manager._collect_segments(segments, offset=10.0)

    assert collected == [(10.0, 12.0, "谢大王"), (16.0, 17.0, "世子")]


def test_collect_segments_keeps_translate_lines_above_relaxed_threshold():
    """translate 的 logprob 天然偏低，用转写阈值会把真实台词整段丢掉。"""
    manager = _manager()
    segments = [
        _segment(0, 2, "Charge!", logprob=-1.03),
        _segment(2, 4, "Kill them all!", logprob=-1.15),
        _segment(4, 6, "背景音乐", logprob=-1.31),
        _segment(6, 7, "重复", logprob=-0.5, compression=2.8),
    ]

    strict = manager._collect_segments(segments)
    relaxed = manager._collect_segments(
        segments, max_logprob=subtitle.GAP_FILL_MAX_LOGPROB_TRANSLATE
    )

    assert strict == []
    assert relaxed == [(0.0, 2.0, "Charge!"), (2.0, 4.0, "Kill them all!")]


def test_enough_speech_drops_sparse_noise_in_long_gap():
    manager = _manager()

    assert manager._enough_speech([(1.0, 2.0, "冲")], 0.0, 30.0) is False
    assert manager._enough_speech([(1.0, 3.0, "冲")], 0.0, 20.0) is True
    assert manager._enough_speech([(0.5, 2.5, "a"), (30.0, 33.4, "b")], 0.0, 34.19) is True
    assert manager._enough_speech([], 0.0, 34.19) is False


def test_words_to_cues_splits_by_punctuation_and_length():
    manager = _manager()
    words = [
        (0.0, 0.3, "世子"),
        (0.3, 0.6, "令"),
        (0.6, 0.9, "拿下"),
        (0.9, 1.2, "竹朵。"),
        (1.2, 1.5, "敢死"),
        (1.5, 1.8, "队"),
        (1.8, 2.1, "跟我走。"),
    ]

    cues = manager._words_to_cues(words, "zh", duration=10.0)

    assert [text for _start, _end, text in cues] == ["世子令拿下竹朵。", "敢死队跟我走。"]
    assert cues[0][0] == 0.0 and cues[0][1] <= 1.4


def test_words_to_cues_drops_punctuation_only_cues():
    """识别器单独切出的「。」不能变成字幕，否则翻译轨会得到「and .」这类垃圾条。"""
    manager = _manager()
    words = [
        (0.0, 0.6, "今天天气不错。"),
        (0.62, 0.7, "。"),
        (0.72, 1.3, "我们出门吧。"),
        (1.35, 1.4, "…"),
    ]

    cues = manager._words_to_cues(words, "zh", duration=10.0)

    assert [text for _start, _end, text in cues] == ["今天天气不错。", "我们出门吧。"]


def test_words_to_cues_keeps_punctuation_inside_real_sentence():
    manager = _manager()
    words = [
        (0.0, 0.6, "今天天气不错"),
        (0.62, 0.7, "。"),
        (1.4, 1.8, "出门吧"),
    ]

    cues = manager._words_to_cues(words, "zh", duration=10.0)

    assert [text for _start, _end, text in cues] == ["今天天气不错。", "出门吧"]


def test_words_to_cues_keeps_short_but_meaningful_lines():
    manager = _manager()

    assert [text for _s, _e, text in manager._words_to_cues([(0.0, 0.5, "OK.")], "en")] == ["OK."]
    assert [text for _s, _e, text in manager._words_to_cues([(0.0, 0.5, "好。")], "zh")] == ["好。"]


def test_words_to_cues_caps_long_word_span_without_waiting_for_silence():
    """segment 的 end 会被长静音拖到 99 秒，字幕结束时间必须由最后一个词决定。"""
    manager = _manager()
    words = [
        (45.4, 45.9, "The"),
        (45.9, 46.4, "army"),
        (46.4, 47.0, "has"),
        (47.0, 47.6, "been"),
        (47.6, 48.4, "defeated."),
    ]

    cues = manager._words_to_cues(words, "en", duration=833.0)

    assert len(cues) == 1
    start, end, text = cues[0]
    assert text == "The army has been defeated."
    assert start == 45.4
    assert end <= 48.4 + subtitle.CUE_TAIL_PADDING + 1e-6
    assert end - start <= subtitle.MAX_CUE_SECONDS


def test_words_to_cues_extends_short_cue_without_overlapping_next():
    manager = _manager()
    words = [
        (0.0, 0.2, "好"),
        (0.4, 0.6, "走"),
    ]

    cues = manager._words_to_cues(words, "zh", duration=10.0)

    # 两个词间隔 0.2s 不触发切分，合成一条并按最短时长延长
    assert len(cues) == 1
    assert cues[0][1] - cues[0][0] >= subtitle.MIN_CUE_SECONDS - 1e-6

    cues = manager._words_to_cues(
        [(0.0, 0.2, "好"), (1.5, 1.7, "走")], "zh", duration=10.0
    )

    # 间隔 1.3s 触发切分，前一条补足最短时长但不能压到后一条上
    assert len(cues) == 2
    assert cues[0][1] - cues[0][0] >= subtitle.MIN_CUE_SECONDS - 1e-6
    assert cues[0][1] <= cues[1][0] - 0.01


def test_words_to_cues_splits_latin_lines_at_character_limit():
    manager = _manager()
    words = [(index * 0.4, index * 0.4 + 0.35, word) for index, word in enumerate(
        ["This", "is", "a", "very", "long", "subtitle", "line", "that", "must", "wrap", "now"]
    )]

    cues = manager._words_to_cues(words, "en", duration=10.0)

    assert len(cues) >= 2
    assert all(len(text) <= subtitle.MAX_CUE_CHARS_LATIN for _s, _e, text in cues)
    assert all(end - start <= subtitle.MAX_CUE_SECONDS for start, end, _t in cues)


def test_words_to_cues_keeps_whisper_token_spacing():
    """Whisper 的 token 自带前导空格，直接拼回原文而不是每个 token 之间补空格。"""
    manager = _manager()
    words = [
        (0.0, 0.1, " Go,"),
        (0.6, 0.9, " let"),
        (0.9, 1.0, " Liu"),
        (1.0, 1.1, " Er"),
        (1.1, 1.2, "gu"),
        (1.2, 1.3, "ang"),
        (1.3, 1.4, " don"),
        (1.4, 1.5, "'t"),
        (1.5, 1.8, " stop"),
    ]

    cues = manager._words_to_cues(words, "en", duration=10.0)

    assert [text for _s, _e, text in cues] == ["Go, let Liu Erguang don't stop"]


def test_words_to_cues_join_mode_follows_whole_stream_not_subgroup():
    """半句里续接 token 占多数时也要沿用整条词流的拼接方式，避免 Huo 被拆成 Hu o。"""
    manager = _manager()
    words = [
        (0.0, 0.2, " Wake"),
        (0.2, 0.4, " up,"),
        (0.4, 0.6, " I"),
        (0.6, 0.8, " remember"),
        (0.8, 1.0, " Wake"),
        (1.0, 1.2, " now."),
        (1.2, 1.4, " up,"),
        (1.4, 1.6, " Hu"),
        (1.6, 1.8, "o"),
        (1.8, 2.0, " Xia"),
        (2.0, 2.2, "ox"),
        (2.2, 2.4, "ang"),
        (2.4, 2.6, "i."),
    ]

    cues = manager._words_to_cues(words, "en", duration=10.0)
    texts = [text for _start, _end, text in cues]

    assert all("Hu o" not in text for text in texts)
    assert any("Huo Xiaoxangi" in text for text in texts)


def test_words_to_cues_never_splits_inside_a_glued_word():
    """字符上限落在同一个词的 token 中间时，要等词结束再切。"""
    manager = _manager()
    words = [(index * 0.2, index * 0.2 + 0.15, token) for index, token in enumerate(
        [
            " Let",
            " Liu",
            " Er",
            "gu",
            "ang",
            " move",
            " all",
            " the",
            " wires",
            " in",
            " the",
            " right",
            " side",
        ]
    )]

    cues = manager._words_to_cues(words, "en", duration=10.0)
    texts = [text for _s, _e, text in cues]

    assert all("Er gu" not in text and "gu ang" not in text for text in texts)
    assert any("Erguang" in text for text in texts)


def test_drop_overlapped_discards_duplicate_decode():
    existing = [(10.0, 10.4, "Wake"), (10.4, 10.8, "up")]

    assert subtitle.SubtitleManager._drop_overlapped(
        [(10.1, 10.5, "Get"), (10.5, 10.9, "ready"), (11.2, 11.6, "now")],
        existing,
    ) == [(11.2, 11.6, "now")]


def test_dedupe_words_merges_gap_fill_overlap():
    manager = _manager()
    words = [
        (10.0, 10.4, "冲"),
        (10.4, 10.8, "撤"),
        (10.38, 10.82, "撤"),
    ]

    assert manager._dedupe_words(words) == [(10.0, 10.4, "冲"), (10.38, 10.82, "撤")]


def test_collect_words_drops_segment_that_is_a_repeat_loop():
    manager = _manager()

    class Word:
        def __init__(self, start, end, text):
            self.start = start
            self.end = end
            self.word = text

    from types import SimpleNamespace

    segment = _segment(0, 2, "不许侍却不许侍却")
    segment.words = [Word(0.0, 1.0, "不许侍却"), Word(1.0, 2.0, "不许侍却")]
    noise = _segment(2, 3, "谢大王")
    noise.words = [Word(2.0, 3.0, "谢大王")]

    words = manager._collect_words(iter([segment, noise]))

    assert words == [(2.0, 3.0, "谢大王")]


def test_gap_windows_include_leading_middle_and_trailing_silence():
    manager = _manager()
    cues = [(5.0, 10.0, "a"), (14.0, 20.0, "b")]

    assert manager._gap_windows(cues, duration=30.0) == [
        (0.0, 5.0),
        (10.0, 14.0),
        (20.0, 30.0),
    ]
    assert manager._gap_windows([(0.0, 30.0, "a")], duration=30.0) == []
    assert manager._gap_windows([], duration=3.0) == []


def test_whisper_pass_fills_gaps_with_primary_language(monkeypatch):
    manager = _manager()
    seen: list[tuple[float, float, str | None]] = []

    class FakeModel:
        def transcribe(self, _path, **_kwargs):
            from types import SimpleNamespace

            segments = iter([_segment(5.0, 8.0, "主轨")])
            return segments, SimpleNamespace(language="zh")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(
        manager,
        "_transcribe_gap",
        lambda task, wav, task_name, start, end, language=None, **kwargs: (
            seen.append((start, end, language)) or [(start + 0.5, start + 1.5, "补识别")]
        ),
    )

    _language, cues = manager._whisper_pass(
        {"id": "t", "duration": 20.0}, Path("x.wav"), "transcribe", "recognizing", 0, 100
    )

    # 长空档按 8s 片段 + 1s 重叠切片，片段首尾带 0.75s padding
    assert seen == [(0.0, 5.75, "zh"), (7.25, 15.25, "zh"), (14.25, 20.0, "zh")]
    assert cues == [
        (0.5, 1.5 + subtitle.CUE_TAIL_PADDING, "补识别"),
        (5.0, 8.75 + subtitle.CUE_TAIL_PADDING, "主轨补识别"),
        (14.75, 15.75 + subtitle.CUE_TAIL_PADDING, "补识别"),
    ]


def test_whisper_pass_ends_cue_at_last_word_not_segment_end(monkeypatch):
    """关键回归：segment 覆盖 45–99 秒，但词只说到 48.4 秒，字幕不能在画面上挂 54 秒。"""
    manager = _manager()

    class Word:
        def __init__(self, start, end, text):
            self.start = start
            self.end = end
            self.word = text

    class FakeModel:
        def transcribe(self, _path, **kwargs):
            from types import SimpleNamespace

            assert kwargs["word_timestamps"] is True
            assert kwargs["vad_parameters"] == subtitle.VAD_PARAMETERS
            segment = _segment(45.0, 99.0, "The army has been defeated.")
            segment.words = [
                Word(45.4, 45.9, "The"),
                Word(45.9, 46.4, "army"),
                Word(46.4, 47.0, "has"),
                Word(47.0, 47.6, "been"),
                Word(47.6, 48.4, "defeated."),
            ]
            return iter([segment]), SimpleNamespace(language="zh")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(
        manager, "_transcribe_gap", lambda *args, **kwargs: []
    )

    _language, cues = manager._whisper_pass(
        {"id": "t", "duration": 833.0}, Path("x.wav"), "translate", "translating", 0, 100
    )

    assert len(cues) == 1
    start, end, text = cues[0]
    assert text == "The army has been defeated."
    assert start == 45.4
    assert end <= 48.4 + subtitle.CUE_TAIL_PADDING + 1e-6
    assert end - start <= subtitle.MAX_CUE_SECONDS


def test_whisper_pass_keeps_only_gap_words_outside_source_windows(monkeypatch):
    manager = _manager()

    class FakeModel:
        def transcribe(self, _path, **_kwargs):
            from types import SimpleNamespace

            return iter([_segment(5.0, 8.0, "Main track")]), SimpleNamespace(language="zh")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(
        manager,
        "_transcribe_gap",
        lambda task, wav, task_name, start, end, language=None, **kwargs: [
            (start + 0.5, start + 1.5, "filled")
        ],
    )

    _language, cues = manager._whisper_pass(
        {"id": "t", "duration": 20.0},
        Path("x.wav"),
        "translate",
        "translating",
        0,
        100,
        exclude_windows=[(0.0, 2.0, "源")],
    )

    # 0.5–1.5 落在源字幕窗口内，交给逐窗补译；其余空档补出的句子保留
    assert cues == [
        (5.0, 8.75 + subtitle.CUE_TAIL_PADDING, "Main track filled"),
        (14.75, 15.75 + subtitle.CUE_TAIL_PADDING, "filled"),
    ]


def test_gap_slices_pad_edges_and_split_long_gaps():
    """整段长空档会被静音拉低置信度，也会在空档边界切断台词。"""
    manager = _manager()

    assert manager._gap_slices(10.0, 16.0, 30.0) == [(9.25, 16.75)]
    assert manager._gap_slices(10.0, 30.0, 40.0) == [
        (9.25, 17.25),
        (16.25, 24.25),
        (23.25, 30.75),
    ]
    assert manager._gap_slices(25.0, 30.0, 30.0) == [(24.25, 30.0)]


def test_snap_english_cues_groups_by_largest_overlap():
    source = [(0.0, 2.0, "一"), (2.5, 4.0, "二")]
    english = [
        (0.2, 1.2, "one"),
        (1.3, 2.2, "first"),
        (2.6, 3.1, "two"),
        (4.1, 4.6, "late"),
    ]

    buckets, orphans = subtitle.SubtitleManager._snap_english_cues(source, english)

    assert [
        text for bucket in buckets for _start, _end, text in bucket
    ] == ["one", "first", "two"]
    assert orphans == [(4.1, 4.6, "late")]


def test_align_english_cues_tiles_source_window_and_backfills(monkeypatch):
    manager = _manager()
    source = [(0.0, 4.0, "一"), (5.0, 7.0, "二")]
    english = [(0.1, 1.0, "A"), (1.2, 2.0, "B")]
    calls: list[tuple[str, float, float]] = []

    def fake_gap(_task, _wav, task_name, start, end, language=None):
        calls.append((task_name, start, end))
        return [(5.1, 5.6, "third"), (7.5, 7.9, "outside")]

    monkeypatch.setattr(manager, "_transcribe_gap", fake_gap)

    cues = manager._align_english_cues(
        {"id": "t"}, Path("x.wav"), source, english, "zh"
    )

    # A/B 按原时长占比铺满 0–4s，缺失窗口补翻译后继承窗口时间，窗口外的词丢弃
    assert cues[0][0] == 0.0 and cues[0][2] == "A"
    assert abs(cues[0][1] - 4.0 * (0.9 / 1.7)) < 1e-6
    assert cues[1][0] == cues[0][1] and cues[1][1] == 4.0 and cues[1][2] == "B"
    assert cues[2] == (5.0, 7.0, "third")
    assert calls == [("translate", 4.25, 7.0)]


def test_align_english_cues_splits_backfilled_sentences_inside_window(monkeypatch):
    """缺失窗口里压着多句时必须切条，不能把整窗词流拼成一条超长字幕。"""
    manager = _manager()
    source = [(0.0, 8.0, "一")]

    def fake_gap(_task, _wav, task_name, start, end, language=None):
        return [
            (0.1, 0.3, " First"),
            (0.3, 0.5, " sentence!"),
            (0.6, 0.8, " Second"),
            (0.8, 1.0, " sentence?"),
            (1.2, 1.4, " Third"),
            (1.4, 1.6, " sentence."),
        ]

    monkeypatch.setattr(manager, "_transcribe_gap", fake_gap)

    cues = manager._align_english_cues({"id": "t"}, Path("x.wav"), source, [], "zh")

    assert [text for _s, _e, text in cues] == [
        "First sentence!",
        "Second sentence?",
        "Third sentence.",
    ]
    assert cues[0][0] == 0.0 and cues[-1][1] == 8.0
    assert all(start <= end for start, end, _text in cues)
    assert all(
        cues[index][1] == cues[index + 1][0] for index in range(len(cues) - 1)
    )
    assert all(
        len(text) <= subtitle.MAX_CUE_CHARS_LATIN for _s, _e, text in cues
    )


def test_align_english_cues_drops_missing_window_when_fill_empty(monkeypatch):
    manager = _manager()
    source = [(0.0, 2.0, "一"), (3.0, 4.0, "二")]

    monkeypatch.setattr(manager, "_transcribe_gap", lambda *args, **kwargs: [])

    cues = manager._align_english_cues(
        {"id": "t"}, Path("x.wav"), source, [(0.2, 0.8, "Hi")], "zh"
    )

    assert cues == [(0.0, 2.0, "Hi")]


def test_collect_words_drops_consecutive_duplicate_segments():
    """空档切片实测会把同一句英文复读成多条，连续第三次起按解码循环丢弃。"""
    manager = _manager()
    line = "He was so rude to his father."

    words = manager._collect_words(
        iter([_segment(index * 2, index * 2 + 2, line) for index in range(4)])
    )

    assert [text for _start, _end, text in words] == [line, line]


def test_gap_fill_acceptance_aligns_with_whisper_no_speech_semantics():
    """A1：no_speech 单独高不否决，极端 no_speech 与低置信度才丢弃。

    实测整段演唱被 VAD 判成噪声，补识别分段 no_speech 0.6~0.8、logprob 仍在 -0.9 以上。
    旧逻辑按「no_speech>0.6 且 logprob<-0.5」整段挡掉，字幕与文字提取都只剩十几个字。
    """
    song = _segment(2.13, 7.23, "不懂落花的友誼", logprob=-0.58, compression=0.83, no_speech=0.74)
    assert subtitle.SubtitleManager._accept_segment(
        song, subtitle.GAP_FILL_MAX_LOGPROB
    ) is True
    assert subtitle.SubtitleManager._accept_segment(
        song, subtitle.PERMISSIVE_MAX_LOGPROB
    ) is True

    # 模型对幻听也会很自信：no_speech 到极端值就按非语音丢弃，不看 logprob
    hallucination = _segment(
        0.0, 1.0, "字幕由Amara.org社区提供", logprob=-0.6, compression=1.0, no_speech=0.95
    )
    assert subtitle.SubtitleManager._accept_segment(
        hallucination, subtitle.PERMISSIVE_MAX_LOGPROB
    ) is False

    # 置信度地板保留：没有 no_speech 佐证的低置信度解码仍不写进成品
    faint = _segment(0.0, 1.0, "听不清", logprob=-1.2, compression=1.0, no_speech=0.2)
    assert subtitle.SubtitleManager._accept_segment(
        faint, subtitle.GAP_FILL_MAX_LOGPROB
    ) is False

    loop = _segment(0.0, 1.0, "谢谢观看", logprob=-0.6, compression=3.1, no_speech=0.4)
    assert subtitle.SubtitleManager._accept_segment(
        loop, subtitle.PERMISSIVE_MAX_LOGPROB
    ) is False


def test_collect_words_keeps_confident_song_slices_from_gap_fill():
    """A1 回归：空档里 no_speech 0.6~0.8、logprob -0.58~-0.90 的演唱片段要留下。"""
    manager = _manager()
    words = manager._collect_words(
        iter(
            [
                _segment(2.13, 7.23, "不懂落花的友誼", logprob=-0.58, no_speech=0.74),
                _segment(9.13, 14.23, "月落花红", logprob=-0.90, no_speech=0.81),
                _segment(16.13, 18.88, "压你", logprob=-0.62, no_speech=0.66),
                _segment(20.0, 21.0, "字幕由Amara.org社区提供", logprob=-0.6, no_speech=0.95),
            ]
        )
    )

    assert [text for _start, _end, text in words] == ["不懂落花的友誼", "月落花红", "压你"]


def test_gap_slices_permissive_decodes_whole_gap_without_overlap_pad():
    """宽松模式不再把空档切成 8 秒短片、也不再向主轨里带重叠，避免同一句解两遍。"""
    assert subtitle.SubtitleManager._gap_slices(
        10.0,
        16.0,
        30.0,
        slice_seconds=subtitle.PERMISSIVE_GAP_SLICE_SECONDS,
        pad_seconds=0.0,
    ) == [(10.0, 16.0)]
    assert subtitle.SubtitleManager._gap_slices(
        10.0,
        50.0,
        60.0,
        slice_seconds=subtitle.PERMISSIVE_GAP_SLICE_SECONDS,
        pad_seconds=0.0,
    ) == [(10.0, 40.0), (39.0, 50.0)]


def test_whisper_pass_permissive_relaxes_gap_fill(monkeypatch):
    manager = _manager()
    seen: list[tuple[float, float, dict]] = []

    class FakeModel:
        def transcribe(self, _path, **_kwargs):
            from types import SimpleNamespace

            return iter([_segment(5.0, 8.0, "主轨")]), SimpleNamespace(language="zh")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(subtitle.audio_scene, "has_singing", lambda _wav: True)
    monkeypatch.setattr(
        manager,
        "_transcribe_gap",
        lambda task, wav, task_name, start, end, language=None, **kwargs: (
            seen.append((start, end, kwargs)) or [(start + 0.5, start + 1.5, "补识别")]
        ),
    )

    manager._whisper_pass(
        {"id": "t", "duration": 20.0},
        Path("x.wav"),
        "transcribe",
        "recognizing",
        0,
        100,
        permissive=True,
    )

    # 空档按整段解码（2.13–18.88 实测切成 8 秒会丢词），首尾不再带 padding
    assert seen == [
        (
            0.0,
            5.0,
            {"max_logprob": subtitle.PERMISSIVE_MAX_LOGPROB},
        ),
        (
            8.0,
            20.0,
            {"max_logprob": subtitle.PERMISSIVE_MAX_LOGPROB},
        ),
    ]


def test_whisper_pass_permissive_keeps_strict_gap_fill_for_instrumental(monkeypatch):
    """纯器乐确认没有演唱时，补识别退回严格阈值与 8 秒切片，防止解出循环歌词。"""
    manager = _manager()
    seen: list[tuple[float, float, dict]] = []

    class FakeModel:
        def transcribe(self, _path, **_kwargs):
            from types import SimpleNamespace

            return iter([_segment(5.0, 8.0, "主轨")]), SimpleNamespace(language="zh")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(subtitle.audio_scene, "has_singing", lambda _wav: False)
    monkeypatch.setattr(
        manager,
        "_transcribe_gap",
        lambda task, wav, task_name, start, end, language=None, **kwargs: (
            seen.append((start, end, kwargs)) or [(start + 0.5, start + 1.5, "补识别")]
        ),
    )

    manager._whisper_pass(
        {"id": "t", "duration": 20.0},
        Path("x.wav"),
        "transcribe",
        "recognizing",
        0,
        100,
        permissive=True,
    )

    strict = {"max_logprob": subtitle.GAP_FILL_MAX_LOGPROB}
    assert seen == [
        (0.0, 5.75, strict),
        (7.25, 15.25, strict),
        (14.25, 20.0, strict),
    ]


def test_whisper_pass_permissive_falls_back_when_scene_detector_missing(monkeypatch):
    """模型没下载/判定失败时按原宽松逻辑走，不能因为判定不可用而丢内容。"""
    manager = _manager()
    seen: list[tuple[float, float, dict]] = []

    class FakeModel:
        def transcribe(self, _path, **_kwargs):
            from types import SimpleNamespace

            return iter([_segment(5.0, 8.0, "主轨")]), SimpleNamespace(language="zh")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(subtitle.audio_scene, "has_singing", lambda _wav: None)
    monkeypatch.setattr(
        manager,
        "_transcribe_gap",
        lambda task, wav, task_name, start, end, language=None, **kwargs: (
            seen.append((start, end, kwargs)) or [(start + 0.5, start + 1.5, "补识别")]
        ),
    )

    manager._whisper_pass(
        {"id": "t", "duration": 20.0},
        Path("x.wav"),
        "transcribe",
        "recognizing",
        0,
        100,
        permissive=True,
    )

    assert seen == [
        (0.0, 5.0, {"max_logprob": subtitle.PERMISSIVE_MAX_LOGPROB}),
        (8.0, 20.0, {"max_logprob": subtitle.PERMISSIVE_MAX_LOGPROB}),
    ]


def test_whisper_pass_without_permissive_skips_scene_detection(monkeypatch):
    manager = _manager()
    calls: list[object] = []

    class FakeModel:
        def transcribe(self, _path, **_kwargs):
            from types import SimpleNamespace

            return iter([_segment(5.0, 8.0, "主轨")]), SimpleNamespace(language="zh")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(
        subtitle.audio_scene,
        "has_singing",
        lambda wav: calls.append(wav) or True,
    )
    monkeypatch.setattr(manager, "_transcribe_gap", lambda *args, **kwargs: [])

    manager._whisper_pass(
        {"id": "t", "duration": 20.0},
        Path("x.wav"),
        "transcribe",
        "recognizing",
        0,
        100,
        permissive=False,
    )

    # 字幕与摘要走严格链路，不该为演唱判定付出下载/推理开销
    assert calls == []


def test_transcribe_path_forwards_permissive_to_whisper_pass(monkeypatch, tmp_path):
    manager = _manager()
    manager._semaphore = asyncio.Semaphore(1)
    seen: list[dict] = []

    async def fake_extract(_task, _wav):
        return None

    monkeypatch.setattr(subtitle, "TMP_DIR", tmp_path / "tmp")
    monkeypatch.setattr(manager, "_whisper_files_ready", lambda _size=None: True)
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(
        manager, "_probe", lambda _path: {"duration": 1.0, "has_audio": True}
    )
    monkeypatch.setattr(manager, "_extract_audio", fake_extract)
    monkeypatch.setattr(manager, "_load_model", lambda _size=None: None)
    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: False)
    monkeypatch.setattr(
        manager,
        "_whisper_pass",
        lambda *args, **kwargs: (
            seen.append(kwargs) or ("zh", [(0.0, 1.0, "内容")])
        ),
    )

    language, cues, duration = asyncio.run(
        manager.transcribe_path(Path("x.mp4"), permissive=True)
    )

    assert seen == [{"permissive": True, "prose": False}]
    assert (language, cues, duration) == ("zh", [(0.0, 1.0, "内容")], 1.0)


# ------------------------------------------------------- SenseVoice 引擎接线


def test_model_status_reports_sense_voice(monkeypatch):
    manager = _manager()
    monkeypatch.setattr(manager, "_device_plan", lambda: ("cpu", "int8"))

    status = manager.model_status()

    assert status["sense_voice"]["ready"] is False
    assert status["sense_voice"]["expected_bytes"] == (
        subtitle.sense_voice.SENSE_VOICE_EXPECTED_BYTES
    )

    for name in subtitle.sense_voice.SENSE_VOICE_FILES:
        _write(subtitle.SENSE_VOICE_DIR / name, b"1234")

    assert manager.model_status()["sense_voice"]["ready"] is True
    assert manager.model_status()["sense_voice"]["bytes"] == 8


def test_start_model_download_sense_voice_only(monkeypatch):
    manager = _manager(whisper_ready=False)
    called: list[str] = []
    monkeypatch.setattr(manager, "_download_whisper", lambda: called.append("whisper"))
    monkeypatch.setattr(manager, "_download_translate_files", lambda: called.append("translate"))
    monkeypatch.setattr(
        subtitle.sense_voice, "download", lambda _folder=None: called.append("sense_voice")
    )

    started = manager.start_model_download("sense_voice")

    assert started["download"]["status"] == "downloading"
    deadline = time.time() + 3
    while time.time() < deadline and manager.model_status()["download"]["status"] != "completed":
        time.sleep(0.02)
    assert called == ["sense_voice"]
    assert manager.model_status()["download"]["expected_bytes"] == (
        subtitle.sense_voice.SENSE_VOICE_EXPECTED_BYTES
    )


def test_start_model_download_accepts_comma_subset(monkeypatch):
    """英文轨首次下载只要识别 + Whisper，不该把用不上的翻译模型也拉下来。"""
    manager = _manager(whisper_ready=False)
    called: list[str] = []
    monkeypatch.setattr(manager, "_download_whisper", lambda: called.append("whisper"))
    monkeypatch.setattr(manager, "_download_translate_files", lambda: called.append("translate"))
    monkeypatch.setattr(
        subtitle.sense_voice, "download", lambda _folder=None: called.append("sense_voice")
    )

    manager.start_model_download("sense_voice,whisper")

    deadline = time.time() + 3
    while time.time() < deadline and manager.model_status()["download"]["status"] != "completed":
        time.sleep(0.02)
    assert sorted(called) == ["sense_voice", "whisper"]


@pytest.mark.parametrize("target", ["", "bogus", "whisper,bogus"])
def test_start_model_download_rejects_unknown_target(target):
    manager = _manager()

    with pytest.raises(subtitle.SubtitleError) as exc:
        manager.start_model_download(target)

    assert exc.value.status_code == 400


def _sense_voice_words(monkeypatch, words, language="zh"):
    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: True)
    monkeypatch.setattr(
        subtitle.sense_voice,
        "transcribe_words",
        lambda *_a, **_k: (language, words),
    )


def test_whisper_words_uses_sense_voice_for_transcribe(monkeypatch):
    manager = _manager()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    words = [(0.0, 0.4, "月儿"), (0.4, 0.9, "高高挂，")]
    _sense_voice_words(monkeypatch, words)

    def _no_whisper(*_a, **_k):
        raise AssertionError("SenseVoice 就绪时不该加载 Whisper")

    monkeypatch.setattr(manager, "_load_model", _no_whisper)
    task = {"id": "t", "duration": 4.0}

    language, got = manager._whisper_words(
        task, Path("x.wav"), "transcribe", "transcribing", 5, 45
    )

    assert (language, got) == ("zh", words)
    assert task["progress"] == 45


def test_whisper_words_keeps_repeated_tokens_from_sense_voice(monkeypatch):
    """关键回归：_dedupe_words 会把「5000」的连续 0 当成重复合并成「50」。"""
    manager = _manager()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    words = [(i * 0.1, i * 0.1 + 0.1, ch) for i, ch in enumerate("5000多颗星")]
    _sense_voice_words(monkeypatch, words)

    _language, got = manager._whisper_words(
        {"id": "t", "duration": 4.0}, Path("x.wav"), "transcribe", "transcribing", 5, 45
    )

    assert "".join(item[2] for item in got) == "5000多颗星"


def test_whisper_words_translate_track_never_uses_sense_voice(monkeypatch):
    from types import SimpleNamespace

    manager = _manager()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    monkeypatch.setattr(manager, "_load_model", lambda _size=None: None)

    def _no_sense_voice(*_a, **_k):
        raise AssertionError("翻译轨不该走 SenseVoice")

    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: True)
    monkeypatch.setattr(subtitle.sense_voice, "transcribe_words", _no_sense_voice)

    class FakeModel:
        def transcribe(self, _path, **kwargs):
            assert kwargs["task"] == "translate"
            return iter([]), SimpleNamespace(language="en")

    manager._model = FakeModel()
    monkeypatch.setattr(manager, "_transcribe_gap", lambda *_a, **_k: [])

    language, got = manager._whisper_words(
        {"id": "t", "duration": 4.0}, Path("x.wav"), "translate", "translating", 50, 97
    )

    assert (language, got) == ("en", [])


def test_whisper_words_falls_back_and_loads_task_tier(monkeypatch):
    """语种超出支持范围时退回 Whisper，且要用任务选的档位而不是默认档位。"""
    from types import SimpleNamespace

    manager = _manager()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    loaded: list[str | None] = []
    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: True)
    monkeypatch.setattr(subtitle.sense_voice, "transcribe_words", lambda *_a, **_k: None)

    class FakeModel:
        def transcribe(self, _path, **_kwargs):
            return iter([]), SimpleNamespace(language="zh")

    def _load(size=None):
        loaded.append(size)
        manager._model = FakeModel()

    monkeypatch.setattr(manager, "_load_model", _load)
    monkeypatch.setattr(manager, "_transcribe_gap", lambda *_a, **_k: [])
    task = {"id": "t", "duration": 4.0, "model": "medium"}

    manager._whisper_words(task, Path("x.wav"), "transcribe", "transcribing", 5, 45)

    assert loaded == ["medium"]
    assert task["stage"] == "transcribing"


def test_transcribe_path_skips_whisper_load_when_sense_voice_ready(monkeypatch, tmp_path):
    manager = _manager()
    manager._semaphore = asyncio.Semaphore(1)

    async def fake_extract(_task, _wav):
        return None

    monkeypatch.setattr(subtitle, "TMP_DIR", tmp_path / "tmp")
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(manager, "_probe", lambda _path: {"duration": 1.0, "has_audio": True})
    monkeypatch.setattr(manager, "_extract_audio", fake_extract)
    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: True)

    def _no_whisper(*_a, **_k):
        raise AssertionError("只下了 SenseVoice 也该能识别")

    monkeypatch.setattr(manager, "_load_model", _no_whisper)
    monkeypatch.setattr(manager, "_whisper_files_ready", _no_whisper)
    monkeypatch.setattr(
        manager, "_whisper_pass", lambda *_a, **_k: ("zh", [(0.0, 1.0, "内容")])
    )

    language, cues, duration = asyncio.run(manager.transcribe_path(Path("x.mp4")))

    assert (language, cues, duration) == ("zh", [(0.0, 1.0, "内容")], 1.0)


def test_transcribe_path_requires_some_engine(monkeypatch):
    manager = _manager(whisper_ready=False)
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(manager, "_whisper_files_ready", lambda _size=None: False)
    monkeypatch.setattr(subtitle.sense_voice, "available", lambda: False)

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(manager.transcribe_path(Path("x.mp4")))

    assert exc.value.status_code == 409
    assert exc.value.detail == "whisper"


# ------------------------------------------------------------------ 散文断句


def test_words_to_cues_prose_keeps_long_sentence_whole():
    """关键回归：字幕的 20 字 / 7 秒上限会把「…的明月。」劈成「…的明 / 月。」。"""
    manager = _manager()
    text = "窗外的麻雀在电线杆上多嘴你说这一句很有夏天的感觉手中的铅笔。"
    words = [(i * 0.3, i * 0.3 + 0.3, ch) for i, ch in enumerate(text)]
    tail = words[-1][1]

    subtitle_cues = manager._words_to_cues(words, "zh", tail + 3.0)
    prose_cues = manager._words_to_cues(words, "zh", tail + 3.0, prose=True)

    assert len(subtitle_cues) > 1
    assert prose_cues == [(0.0, tail + subtitle.CUE_TAIL_PADDING, text)]


def test_words_to_cues_prose_still_splits_on_sentence_end():
    manager = _manager()
    words = [(0.0, 0.4, "第一句。"), (0.5, 0.9, "第二句。")]

    cues = manager._words_to_cues(words, "zh", 2.0, prose=True)

    assert [item[2] for item in cues] == ["第一句。", "第二句。"]


def test_recognize_fast_english_runs_single_translate_pass(monkeypatch):
    """快速模式只出英文：不再先跑一遍中文转写，也不做逐窗对齐。"""
    manager = _manager()
    calls = []

    def fake_pass(task, wav, whisper_task, stage, start, end, **kwargs):
        calls.append((whisper_task, stage, start, end, kwargs))
        return "zh", [(0.2, 1.4, "Hello there.")]

    monkeypatch.setattr(manager, "_whisper_pass", fake_pass)

    result = manager._recognize(
        {"id": "t", "target": "en", "fast": True, "keep_source": True, "duration": 12.0},
        Path("x.wav"),
    )

    assert calls == [("translate", "translating", 5, 97, {"fill_gaps": False, "beam_size": 1})]
    assert result == {"en": [(0.2, 1.4, "Hello there.")]}


def test_recognize_fast_english_raises_when_nothing_recognized(monkeypatch):
    manager = _manager()
    monkeypatch.setattr(manager, "_whisper_pass", lambda *_a, **_k: ("zh", []))

    with pytest.raises(subtitle.SubtitleError) as exc:
        manager._recognize(
            {"id": "t", "target": "en", "fast": True, "duration": 12.0},
            Path("x.wav"),
        )

    assert exc.value.status_code == 400


def _ready_generate_manager(monkeypatch, tmp_path) -> subtitle.SubtitleManager:
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)
    monkeypatch.setattr(subtitle, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(subtitle, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(subtitle.asyncio, "create_task", lambda coro: coro.close())
    manager = _manager()
    monkeypatch.setattr(manager, "_probe", lambda path: {})
    return manager


def test_generate_fast_english_forces_source_off_and_marks_task(monkeypatch, tmp_path):
    """快速模式与常规任务互不去重；即便传了保留原文也不会写中文轨。"""
    manager = _ready_generate_manager(monkeypatch, tmp_path)
    manager._tasks["st_normal"] = {
        "id": "st_normal",
        "source_ref": "downloads/风景.mp4",
        "target": "en",
        "keep_source": False,
        "fast": False,
        "status": "processing",
        "created_at": "2026-11-08T00:00:00",
    }

    task = asyncio.run(manager.generate("downloads/风景.mp4", "en", keep_source=True, fast=True))

    assert task.id != "st_normal"
    assert task.fast is True
    assert task.keep_source is False
    assert manager._tasks[task.id]["fast"] is True


def test_generate_fast_mode_rejects_non_english(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    _write(data_dir / "downloads" / "风景.mp4")
    monkeypatch.setattr(subtitle, "DATA_DIR", data_dir)

    with pytest.raises(subtitle.SubtitleError) as exc:
        asyncio.run(_manager().generate("downloads/风景.mp4", "ko", fast=True))

    assert exc.value.status_code == 400


def test_whisper_words_fast_pass_uses_greedy_beam_without_gap_fill(monkeypatch):
    from types import SimpleNamespace

    manager = _manager()
    monkeypatch.setattr(manager, "_persist", lambda: None)
    seen = {}

    class FakeModel:
        def transcribe(self, _path, **kwargs):
            seen.update(kwargs)
            return iter([_segment(0.0, 6.0, "Hello world.")]), SimpleNamespace(language="zh")

    manager._model = FakeModel()

    def _no_gap(*_args, **_kwargs):
        raise AssertionError("快速模式不该做空档补扫")

    monkeypatch.setattr(manager, "_transcribe_gap", _no_gap)
    task = {"id": "t", "duration": 30.0}

    language, cues = manager._whisper_words(
        task,
        Path("x.wav"),
        "translate",
        "translating",
        5,
        97,
        fill_gaps=False,
        beam_size=1,
    )

    assert seen["beam_size"] == 1
    assert seen["word_timestamps"] is True
    assert language == "zh"
    assert [cue[2] for cue in cues] == ["Hello world."]
    # 不补扫就没有留给补扫的进度尾巴，主轨直接跑到 97%
    assert task["progress"] == 97
