# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
"""5 项进阶能力集成测试：引擎控制台、FastEmbed、kokoro-onnx、人声分离、Netflix 字幕精修、Camoufox。"""

from __future__ import annotations

import math
import struct
import wave

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.services import (
    engine_settings,
    image_ocr,
    semantic_index,
    subtitle_refine,
    tts_providers,
    vocal_separator,
)
from media_downloader import m3u8dl
from tools import stealth_playwright


def _write_stereo_wav(target, duration_sec: float = 0.2, rate: int = 16000):
    n = int(duration_sec * rate)
    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = bytearray()
        for i in range(n):
            val = int(12000 * math.sin(2.0 * math.pi * 440.0 * i / rate))
            frames.extend(struct.pack("<hh", val, -val))
        wf.writeframes(bytes(frames))
    return target


def test_engine_settings_and_api(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_settings.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(image_ocr.paths, "RUNTIME_DIR", tmp_path)
    monkeypatch.delenv("MW_BROWSER_ENGINE", raising=False)
    monkeypatch.delenv("MW_HTTP_ENGINE", raising=False)
    monkeypatch.delenv("MW_DISABLE_M3U8DL", raising=False)

    client = TestClient(app)

    status_resp = client.get("/api/engines/status")
    assert status_resp.status_code == 200
    body = status_resp.json()
    assert body["capabilities"]["sqlite_vec"] is True
    assert body["capabilities"]["rapidocr"] is True
    assert body["capabilities"]["curl_cffi"] is True
    assert body["capabilities"]["fastembed"] is True
    assert body["capabilities"]["kokoro_onnx"] is True

    put_resp = client.put(
        "/api/engines/settings",
        json={
            "browser_engine": "playwright",
            "http_engine": "httpx",
            "m3u8dl_enabled": False,
            "subtitle_refine_mode": "netflix_3step",
        },
    )
    assert put_resp.status_code == 200
    updated = put_resp.json()
    assert updated["settings"]["browser_engine"] == "playwright"
    assert updated["settings"]["subtitle_refine_mode"] == "netflix_3step"
    assert stealth_playwright.get_browser_engine() == "playwright"
    assert m3u8dl.is_m3u8dl_enabled() is False

    clear_resp = client.post("/api/engines/ocr-cache/clear")
    assert clear_resp.status_code == 200
    assert clear_resp.json()["cleared"] == 0

    reset_resp = client.post("/api/engines/reset")
    assert reset_resp.status_code == 200
    reset_body = reset_resp.json()
    assert reset_body["settings"]["browser_engine"] == "auto"
    assert reset_body["settings"]["http_engine"] == "auto"
    assert reset_body["settings"]["semantic_embedding_mode"] == "auto"
    assert reset_body["settings"]["subtitle_refine_mode"] == "auto"
    assert reset_body["active"]["subtitle_refine_mode"] == "netflix_3step"


def test_subtitle_refine_wrap_bilingual_and_fallback():
    long_zh = "这是一句非常长非常长的中文字幕用来测试智能断句是否能够平衡换行并且不出错"
    wrapped = subtitle_refine.smart_wrap_subtitle(long_zh, lang="zh", max_cjk=18)
    assert "\n" in wrapped

    srt = subtitle_refine.format_bilingual_srt(
        [(0.0, 2.5, "Hello world")],
        [(0.0, 2.5, "你好世界")],
        source_lang="en",
        target_lang="zh",
    )
    assert "00:00:00,000 --> 00:00:02,500" in srt
    assert "你好世界\nHello world" in srt

    # 正常精修路径
    refined = subtitle_refine.refine_batch_three_step(
        lambda cfg, sys_p, lines: ["更自然的译文"],
        {},
        ["Original line"],
        ["生硬初稿"],
        source_lang="en",
        target_lang="zh",
    )
    assert refined == ["更自然的译文"]

    # 条数不匹配时安全回退初稿
    fallback = subtitle_refine.refine_batch_three_step(
        lambda cfg, sys_p, lines: ["多余", "两条"],
        {},
        ["Original line"],
        ["保留初稿"],
        source_lang="en",
        target_lang="zh",
    )
    assert fallback == ["保留初稿"]


def test_kokoro_onnx_registered_and_validates():
    assert "kokoro_onnx" in tts_providers.PROVIDER_IDS
    assert any(p["id"] == "kokoro_onnx" for p in tts_providers.PROVIDER_META)
    ok, err = tts_providers.validate_provider_config("kokoro_onnx", {})
    assert ok is True and err == ""
    assert tts_providers.kokoro_available() is True


def test_vocal_separator_security_and_dsp(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    wav_file = _write_stereo_wav(tmp_path / "stereo.wav")

    with pytest.raises(PermissionError):
        vocal_separator.separate_audio(tmp_path.parent / "nope.wav", allowed_roots=(tmp_path,))

    from media_downloader.ffmpeg import ffmpeg_path

    if ffmpeg_path():
        res = vocal_separator.separate_audio(wav_file, mode="both", allowed_roots=(tmp_path,))
        assert res["engine"] in ("onnx", "ffmpeg_dsp")
        assert res["vocals_path"] and res["accompaniment_path"]


def test_semantic_index_reports_fastembed_available(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic_index.paths, "RUNTIME_DIR", tmp_path)
    st = semantic_index.status()
    assert st["fastembed_available"] is True
    assert "embedding_model" in st


def test_camoufox_check_safe():
    assert isinstance(stealth_playwright.camoufox_available(), bool)
