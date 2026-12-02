# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""SenseVoice 识别引擎的纯逻辑测试：切窗、词流时间戳、语种与降级。

真实推理由本地实测覆盖，这里不加载 228MB 权重、也不访问网络。
"""

from __future__ import annotations

import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from api.services import sense_voice


@pytest.fixture(autouse=True)
def _isolate_model_dir(monkeypatch, tmp_path):
    folder = tmp_path / "models" / "sense-voice"
    monkeypatch.setattr(sense_voice, "model_dir", lambda: folder)
    sense_voice.release()
    yield folder
    sense_voice.release()


class _FakeStream:
    def __init__(self, result):
        self.result = result
        self.waveform: np.ndarray | None = None

    def accept_waveform(self, _rate, audio):
        self.waveform = np.asarray(audio)


class _FakeRecognizer:
    """按窗口顺序吐出预设结果，模拟 sherpa-onnx 的流式接口。"""

    def __init__(self, results):
        self._results = list(results)
        self.calls = 0

    def create_stream(self):
        index = min(self.calls, len(self._results) - 1)
        return _FakeStream(self._results[index])

    def decode_stream(self, _stream):
        self.calls += 1


def _result(tokens, timestamps, lang="<|zh|>"):
    return SimpleNamespace(tokens=tokens, timestamps=timestamps, lang=lang)


def _write_wav(path: Path, seconds: float = 2.0, rate: int = 16000, channels: int = 1) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(seconds * rate) * channels)
    return path


def _ready(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in sense_voice.SENSE_VOICE_FILES:
        (folder / name).write_bytes(b"x")


def _patch_vad(monkeypatch, segments):
    import faster_whisper.vad as vad

    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *_a, **_k: segments)


# ------------------------------------------------------------------ 语种


def test_normalize_language_strips_tag_and_takes_primary():
    assert sense_voice.normalize_language("<|zh|>") == "zh"
    assert sense_voice.normalize_language("<|zh/en|>") == "zh"
    assert sense_voice.normalize_language("<|YUE|>") == "yue"
    assert sense_voice.normalize_language("") == ""
    assert sense_voice.normalize_language(None) == ""


def test_dominant_language_picks_most_frequent_window():
    assert sense_voice._dominant_language(["zh", "en", "zh"]) == "zh"
    assert sense_voice._dominant_language([]) == ""


# ------------------------------------------------------------------ 就绪与降级


def test_files_ready_needs_both_weights_and_tokens(_isolate_model_dir):
    folder = _isolate_model_dir
    assert sense_voice.files_ready() is False
    folder.mkdir(parents=True)
    (folder / sense_voice.MODEL_FILE).write_bytes(b"x")
    assert sense_voice.files_ready() is False
    (folder / sense_voice.TOKENS_FILE).write_bytes(b"x")
    assert sense_voice.files_ready() is True


def test_runtime_ready_reports_missing_component(monkeypatch):
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)

    assert sense_voice.runtime_ready() is False


def test_runtime_ready_true_when_component_installed():
    pytest.importorskip("sherpa_onnx")

    assert sense_voice.runtime_ready() is True


def test_available_never_downloads_missing_weights(monkeypatch, _isolate_model_dir):
    def _no_download(*_a, **_k):
        raise AssertionError("就绪检查不许触发下载")

    monkeypatch.setattr(sense_voice, "download", _no_download)

    assert sense_voice.available() is False


def test_transcribe_words_returns_none_without_weights(_isolate_model_dir, tmp_path):
    wav = _write_wav(tmp_path / "a.wav")

    assert sense_voice.transcribe_words(wav, vad_parameters={}) is None


def test_transcribe_words_returns_none_when_runtime_missing(monkeypatch, _isolate_model_dir, tmp_path):
    _ready(_isolate_model_dir)
    monkeypatch.setattr(sense_voice, "_runtime", lambda _folder: None)
    wav = _write_wav(tmp_path / "a.wav")

    assert sense_voice.transcribe_words(wav, vad_parameters={}) is None


def test_transcribe_words_returns_none_for_unsupported_first_window(
    monkeypatch, _isolate_model_dir, tmp_path
):
    _ready(_isolate_model_dir)
    recognizer = _FakeRecognizer([_result(["bonjour"], [0.0], lang="<|fr|>")])
    monkeypatch.setattr(sense_voice, "_runtime", lambda _folder: recognizer)
    _patch_vad(monkeypatch, [])
    wav = _write_wav(tmp_path / "a.wav", seconds=4.0)

    assert sense_voice.transcribe_words(wav, vad_parameters={}) is None


def test_transcribe_words_aliases_cantonese_to_chinese(monkeypatch, _isolate_model_dir, tmp_path):
    _ready(_isolate_model_dir)
    recognizer = _FakeRecognizer([_result(["月儿"], [0.0], lang="<|yue|>")])
    monkeypatch.setattr(sense_voice, "_runtime", lambda _folder: recognizer)
    _patch_vad(monkeypatch, [])
    wav = _write_wav(tmp_path / "a.wav", seconds=4.0)

    language, words = sense_voice.transcribe_words(wav, vad_parameters={})

    assert language == "zh"
    assert [item[2] for item in words] == ["月儿"]


def test_transcribe_words_rejects_wrong_audio_format(monkeypatch, _isolate_model_dir, tmp_path):
    _ready(_isolate_model_dir)
    monkeypatch.setattr(sense_voice, "_runtime", lambda _folder: _FakeRecognizer([]))
    wav = _write_wav(tmp_path / "a.wav", rate=44100)

    assert sense_voice.transcribe_words(wav, vad_parameters={}) is None


def test_transcribe_words_reports_progress_and_honors_cancel(
    monkeypatch, _isolate_model_dir, tmp_path
):
    _ready(_isolate_model_dir)
    recognizer = _FakeRecognizer([_result(["你好"], [0.0])])
    monkeypatch.setattr(sense_voice, "_runtime", lambda _folder: recognizer)
    _patch_vad(monkeypatch, [])
    wav = _write_wav(tmp_path / "a.wav", seconds=40.0)
    seen: list[float] = []

    def _cancel():
        raise RuntimeError("canceled")

    with pytest.raises(RuntimeError):
        sense_voice.transcribe_words(
            wav, vad_parameters={}, check_cancel=_cancel, on_progress=seen.append
        )

    assert seen == []


# ------------------------------------------------------------------ 切窗


def test_windows_use_fixed_short_windows_when_speech_is_sparse(monkeypatch):
    """演唱会被 VAD 整段判成噪声，此时没有静音切点可用，必须等长窗覆盖全曲。"""
    _patch_vad(monkeypatch, [])
    audio = np.zeros(int(60 * sense_voice.SAMPLE_RATE), dtype=np.float32)

    windows = sense_voice._windows(audio, 60.0, {})

    assert windows == [
        (0.0, 12.0),
        (12.0, 24.0),
        (24.0, 36.0),
        (36.0, 48.0),
        (48.0, 60.0),
    ]


def test_windows_snap_to_silence_and_cap_length_for_speech(monkeypatch):
    rate = sense_voice.SAMPLE_RATE
    segments = [
        {"start": 0, "end": int(20 * rate)},
        {"start": int(22 * rate), "end": int(50 * rate)},
        {"start": int(52 * rate), "end": int(58 * rate)},
    ]
    _patch_vad(monkeypatch, segments)
    audio = np.zeros(int(60 * rate), dtype=np.float32)

    windows = sense_voice._windows(audio, 60.0, {})

    assert windows[0][0] == 0.0
    assert windows[-1][1] == 60.0
    # 相邻窗口首尾相接，整条音频都被覆盖
    assert all(left[1] == right[0] for left, right in zip(windows, windows[1:]))
    assert all(high - low <= sense_voice.WINDOW_SECONDS + 1e-6 for low, high in windows)
    # 20–22s 与 50–52s 是静音，切点落在中点
    assert 21.0 in [low for low, _ in windows]
    assert 51.0 in [low for low, _ in windows]


def test_windows_split_long_unbroken_speech_evenly(monkeypatch):
    rate = sense_voice.SAMPLE_RATE
    _patch_vad(monkeypatch, [{"start": 0, "end": int(70 * rate)}])
    audio = np.zeros(int(70 * rate), dtype=np.float32)

    windows = sense_voice._windows(audio, 70.0, {})

    assert len(windows) == 3
    assert all(high - low <= sense_voice.WINDOW_SECONDS + 1e-6 for low, high in windows)
    assert windows[0][0] == 0.0
    assert windows[-1][1] == 70.0


# ------------------------------------------------------------------ 词流


def test_decode_window_maps_timestamps_one_to_one_and_borrow_window_end():
    recognizer = _FakeRecognizer([_result(["你", "好", "。"], [0.0, 0.4, 0.9])])
    audio = np.zeros(int(4 * sense_voice.SAMPLE_RATE), dtype=np.float32)

    language, words = sense_voice._decode_window(recognizer, audio, 2.0, 6.0)

    assert language == "zh"
    assert words == [(2.0, 2.4, "你"), (2.4, 2.9, "好"), (2.9, 6.0, "。")]


def test_decode_window_drops_punctuation_only_output():
    """纯器乐窗会吐出一个孤零零的句号，不能当成识别成功。"""
    recognizer = _FakeRecognizer([_result([".", "。"], [0.0, 0.2], lang="<|en|>")])
    audio = np.zeros(int(30 * sense_voice.SAMPLE_RATE), dtype=np.float32)

    language, words = sense_voice._decode_window(recognizer, audio, 0.0, 30.0)

    assert (language, words) == ("", [])


def test_decode_window_skips_too_short_window():
    recognizer = _FakeRecognizer([_result(["你"], [0.0])])
    audio = np.zeros(int(4 * sense_voice.SAMPLE_RATE), dtype=np.float32)

    assert sense_voice._decode_window(recognizer, audio, 0.0, 0.05) == ("", [])
    assert recognizer.calls == 0


def test_transcribe_words_keeps_repeated_digit_tokens(monkeypatch, _isolate_model_dir, tmp_path):
    """「5000」是四个独立 token，任何去重都会把它变成「50」。"""
    _ready(_isolate_model_dir)
    recognizer = _FakeRecognizer(
        [_result(["5", "0", "0", "0", "多"], [0.0, 0.1, 0.2, 0.3, 0.4])]
    )
    monkeypatch.setattr(sense_voice, "_runtime", lambda _folder: recognizer)
    _patch_vad(monkeypatch, [])
    wav = _write_wav(tmp_path / "a.wav", seconds=4.0)

    _language, words = sense_voice.transcribe_words(wav, vad_parameters={})

    assert "".join(item[2] for item in words) == "5000多"


def test_transcribe_words_offsets_each_window(monkeypatch, _isolate_model_dir, tmp_path):
    _ready(_isolate_model_dir)
    recognizer = _FakeRecognizer(
        [
            _result(["第一"], [0.0]),
            _result(["第二"], [0.0]),
            _result(["第三"], [0.0]),
        ]
    )
    monkeypatch.setattr(sense_voice, "_runtime", lambda _folder: recognizer)
    _patch_vad(monkeypatch, [])
    wav = _write_wav(tmp_path / "a.wav", seconds=30.0)
    seen: list[float] = []

    _language, words = sense_voice.transcribe_words(
        wav, vad_parameters={}, on_progress=seen.append
    )

    assert [item[0] for item in words] == [0.0, 12.0, 24.0]
    assert seen == [0.4, 0.8, 1.0]


# ------------------------------------------------------------------ 下载


def test_download_skips_existing_files_and_sets_mirror(monkeypatch, _isolate_model_dir):
    folder = _isolate_model_dir
    folder.mkdir(parents=True)
    (folder / sense_voice.MODEL_FILE).write_bytes(b"x")
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    fetched: list[str] = []

    import huggingface_hub

    monkeypatch.setattr(
        huggingface_hub,
        "hf_hub_download",
        lambda **kwargs: fetched.append(kwargs["filename"]),
    )

    sense_voice.download()

    assert fetched == [sense_voice.TOKENS_FILE]
    assert sense_voice.os.environ["HF_ENDPOINT"] == "https://hf-mirror.com"