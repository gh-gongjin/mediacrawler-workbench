# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""文本捏音色（Voice Design）、OpenAI 兼容 TTS API 及视频译制接口测试。"""

from __future__ import annotations

import json
from pathlib import Path
import wave

from fastapi.testclient import TestClient
import pytest

from api.main import app
from api.services import tts as tts_module
from api.services import tts_voice_design
import paths


def _write_wav(path: Path, seconds: float = 4.0, rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * frames)


def test_parse_voice_description_extracts_features():
    male = tts_voice_design.parse_voice_description("35岁低沉磁性男播音员，节奏从容")
    assert male["gender"] == "male"
    assert male["lang"] == "zh"
    assert male["pitch_shift"] < 0
    assert male["speed"] < 1.0
    assert male["eq_preset"] == "warm"
    assert "35岁低沉磁性男播音员" in male["instruct"]

    girl = tts_voice_design.parse_voice_description("元气活泼的年轻女孩，声音清脆甜美")
    assert girl["gender"] == "female"
    assert girl["pitch_shift"] > 0
    assert girl["eq_preset"] == "bright"

    en = tts_voice_design.parse_voice_description("Natural English male narrator")
    assert en["lang"] == "en"
    assert en["gender"] == "male"


def test_select_base_voice_id_matches_profile():
    voices = [
        type("V", (), {"id": "vc_builtin_xiaoxiao"})(),
        type("V", (), {"id": "vc_builtin_yunyang"})(),
        type("V", (), {"id": "vc_builtin_andrew"})(),
    ]
    assert tts_voice_design.select_base_voice_id(voices, {"lang": "en", "gender": "male"}) == "vc_builtin_andrew"
    assert tts_voice_design.select_base_voice_id(voices, {"lang": "zh", "gender": "male", "age": "mature", "eq_preset": "warm"}) == "vc_builtin_yunyang"
    assert tts_voice_design.select_base_voice_id(voices, {"lang": "zh", "gender": "female", "age": "mature", "eq_preset": "neutral"}) == "vc_builtin_xiaoxiao"


def test_voice_design_preview_and_save_endpoints(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    runtime_dir = tmp_path / ".runtime"
    base_dir = data_dir / "voices" / "vc_builtin_yunyang"
    _write_wav(base_dir / "ref.wav", 4.0)
    (base_dir / "meta.json").write_text(
        json.dumps({"name": "云扬", "prompt_text": "你好世界", "duration": 4.0, "source": "builtin"}),
        encoding="utf-8",
    )

    monkeypatch.setattr(paths, "DATA_DIR", data_dir)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime_dir)
    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_models, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_runtime, "status", lambda: {"variant": "cpu"})
    monkeypatch.setattr(tts_module.tts_engine, "ensure_loaded", lambda device: None)

    def fake_synth(task_id, text, ref_text, ref_wav, out_wav, speed, instruct):
        _write_wav(Path(out_wav), 4.0)
        return {"type": "done"}

    monkeypatch.setattr(tts_module.tts_engine, "synthesize", fake_synth)
    monkeypatch.setattr(
        tts_voice_design,
        "apply_acoustic_shaping",
        lambda src, dst, pitch_semitones=0.0, eq_preset="neutral", ffmpeg_bin="ffmpeg": _write_wav(dst, 4.0),
    )
    monkeypatch.setattr(tts_module.tts_manager, "_auto_prompt_text", lambda ref: "你好世界")
    tts_module.tts_manager._voices_cache.clear()

    client = TestClient(app)

    presets_resp = client.get("/api/tts/voices/design/presets")
    assert presets_resp.status_code == 200
    assert len(presets_resp.json()["presets"]) >= 4

    preview_resp = client.post(
        "/api/tts/voices/design/preview",
        json={"description": "低沉磁性男播音员", "sample_text": "欢迎收听今天的节目"},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["preview_id"].startswith("vd_")
    assert preview["base_voice_id"] == "vc_builtin_yunyang"

    audio_resp = client.get(preview["audio_url"])
    assert audio_resp.status_code == 200

    save_resp = client.post(
        "/api/tts/voices/design",
        json={"name": "我的磁性男声", "preview_id": preview["preview_id"]},
    )
    assert save_resp.status_code == 200, save_resp.text
    saved = save_resp.json()
    assert saved["name"] == "我的磁性男声"
    assert saved["source"] == "designed"
    assert "文本捏音色" in (saved.get("tags") or [])


def test_openai_compatible_models_and_speech(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    runtime_dir = tmp_path / ".runtime"
    base_dir = data_dir / "voices" / "vc_builtin_xiaoxiao"
    _write_wav(base_dir / "ref.wav", 4.0)
    (base_dir / "meta.json").write_text(
        json.dumps({"name": "晓晓", "prompt_text": "你好世界", "duration": 4.0, "source": "builtin"}),
        encoding="utf-8",
    )

    monkeypatch.setattr(paths, "DATA_DIR", data_dir)
    monkeypatch.setattr(paths, "RUNTIME_DIR", runtime_dir)
    monkeypatch.setattr(tts_module.tts_runtime, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_models, "is_ready", lambda: True)
    monkeypatch.setattr(tts_module.tts_runtime, "status", lambda: {"variant": "cpu"})
    monkeypatch.setattr(tts_module.tts_engine, "ensure_loaded", lambda device: None)

    def fake_synth(task_id, text, ref_text, ref_wav, out_wav, speed, instruct):
        _write_wav(Path(out_wav), 2.0)
        return {"type": "done"}

    monkeypatch.setattr(tts_module.tts_engine, "synthesize", fake_synth)
    tts_module.tts_manager._voices_cache.clear()

    client = TestClient(app)
    models_resp = client.get("/v1/models")
    assert models_resp.status_code == 200
    ids = {item["id"] for item in models_resp.json()["data"]}
    assert "cosyvoice3" in ids

    speech_resp = client.post(
        "/v1/audio/speech",
        json={"model": "cosyvoice3", "voice": "alloy", "input": "测试语音", "response_format": "wav"},
    )
    assert speech_resp.status_code == 200, speech_resp.text
    assert speech_resp.headers["content-type"].startswith("audio/wav")
    assert len(speech_resp.content) > 44


def test_video_dub_task_listing(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path / "data")
    client = TestClient(app)
    resp = client.get("/api/tts/video-dub/tasks")
    assert resp.status_code == 200
    assert isinstance(resp.json()["tasks"], list)
