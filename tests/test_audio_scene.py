# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""演唱判定的纯逻辑测试：类名筛选、分块取峰值与降级行为。

真实模型推理由本地实测覆盖，这里不加载 16MB 权重、也不访问网络。
"""

from __future__ import annotations

import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from api.services import audio_scene


class _FakeSession:
    def __init__(self, chunks):
        self._chunks = [np.asarray(item, dtype=np.float32) for item in chunks]
        self.calls: list[int] = []

    def get_inputs(self):
        return [SimpleNamespace(name="waveform")]

    def run(self, _outputs, feed):
        self.calls.append(len(feed["waveform"]))
        index = min(len(self.calls) - 1, len(self._chunks) - 1)
        return [self._chunks[index], None, None]


def _write_wav(path: Path, seconds: float = 2.0, rate: int = 16000) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(seconds * rate))
    return path


def _labels(count: int = 4) -> list[str]:
    return ["Music", "Singing", "Speech", "Silence"][:count]


def test_singing_labels_keep_vocal_classes_and_skip_instruments():
    labels = [
        "Music",
        "Singing",
        "Chant",
        "Mantra",
        "Vocal music",
        "Singing bowl",
        "Hum",
        "Bird vocalization, bird call, bird song",
    ]

    assert audio_scene._indices_of(labels, audio_scene.SINGING_LABELS) == [1, 2, 3, 4]


def test_singing_indices_none_when_class_map_has_no_vocal_class():
    assert audio_scene._indices_of(["Music", "Speech"], audio_scene.SINGING_LABELS) is None


def test_score_file_takes_peak_across_chunks(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_scene, "CHUNK_SECONDS", 1.0)
    wav = _write_wav(tmp_path / "x.wav", seconds=3.0)
    session = _FakeSession(
        [
            [[0.0, 0.20, 0.0, 0.0], [0.0, 0.05, 0.0, 0.0]],
            [[0.0, 0.80, 0.0, 0.0], [0.0, 0.10, 0.0, 0.0]],
            [[0.0, 0.30, 0.0, 0.0], [0.0, 0.00, 0.0, 0.0]],
        ]
    )

    assert audio_scene._score_file(session, wav, [1]) == pytest.approx(0.80)
    assert len(session.calls) == 3


def test_has_singing_is_true_for_vocal_music(tmp_path, monkeypatch):
    wav = _write_wav(tmp_path / "song.wav")
    session = _FakeSession([[[0.0, 0.94, 0.0, 0.0]]])
    monkeypatch.setattr(audio_scene, "ensure_model", lambda: tmp_path)
    monkeypatch.setattr(audio_scene, "_runtime", lambda _folder: (session, _labels()))

    assert audio_scene.has_singing(wav) is True


def test_has_singing_is_false_for_instrumental(tmp_path, monkeypatch):
    wav = _write_wav(tmp_path / "instrumental.wav")
    session = _FakeSession([[[0.99, 0.04, 0.0, 0.0]]])
    monkeypatch.setattr(audio_scene, "ensure_model", lambda: tmp_path)
    monkeypatch.setattr(audio_scene, "_runtime", lambda _folder: (session, _labels()))

    assert audio_scene.has_singing(wav) is False


def test_has_singing_returns_none_when_model_unavailable(tmp_path, monkeypatch):
    wav = _write_wav(tmp_path / "x.wav")
    monkeypatch.setattr(audio_scene, "ensure_model", lambda: None)

    assert audio_scene.has_singing(wav) is None


def test_has_singing_skips_download_for_missing_file(tmp_path, monkeypatch):
    def _boom():
        raise AssertionError("不存在的音频不应触发模型下载")

    monkeypatch.setattr(audio_scene, "ensure_model", _boom)

    assert audio_scene.has_singing(tmp_path / "missing.wav") is None


def test_has_singing_returns_none_for_non_pipeline_wav(tmp_path, monkeypatch):
    wav = _write_wav(tmp_path / "x.wav", rate=8000)
    session = _FakeSession([[[0.0, 0.9, 0.0, 0.0]]])
    monkeypatch.setattr(audio_scene, "ensure_model", lambda: tmp_path)
    monkeypatch.setattr(audio_scene, "_runtime", lambda _folder: (session, _labels()))

    assert audio_scene.has_singing(wav) is None


def test_frame_loudness_reports_rms_per_frame(tmp_path):
    """逐帧电平：帧移与 event_strength 一致，响的帧明显高于静的帧。"""
    path = tmp_path / "loud.wav"
    rate = 16000
    step = int(rate * audio_scene.FRAME_SECONDS)
    quiet = np.zeros(step, dtype=np.int16)
    loud = np.full(step, 16000, dtype=np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(quiet.tobytes() + loud.tobytes() + loud.tobytes())

    rows = audio_scene.frame_loudness(path)

    assert rows is not None and len(rows) == 3
    assert rows[0][1] == pytest.approx(0.0, abs=0.01)
    assert rows[1][1] == pytest.approx(16000 / 32768, abs=0.02)
    assert rows[2][0] == pytest.approx(round(2 * audio_scene.FRAME_SECONDS, 2))


def test_frame_loudness_returns_none_for_non_pipeline_wav(tmp_path):
    wav = _write_wav(tmp_path / "x.wav", rate=8000)
    assert audio_scene.frame_loudness(wav) is None
