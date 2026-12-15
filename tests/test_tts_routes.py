# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""语音合成接口契约：状态、安装、生成、音色上传与错误映射。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

import paths
from api.main import app
from api.routers import tts as tts_router
from api.services.tts import TtsError
from api.schemas.tts import (
    TtsModelsStatus,
    TtsRuntimeStatus,
    TtsStatusResponse,
    TtsTask,
    TtsVoice,
)


def _task(task_id: str = "tt_1", status: str = "queued") -> TtsTask:
    return TtsTask(
        id=task_id,
        status=status,
        stage="",
        progress=0,
        text_preview="你好。",
        voice_id="vc_1",
        voice_name="测试音色",
        format="wav",
        speed=1.0,
        sentence_total=1,
        sentence_done=0,
        current_sentence="",
        output_path="data/downloads/clip.tts.wav",
        output_name="clip.tts.wav",
        output_size=None,
        duration=0.0,
        source_kind="material",
        source_ref="data/downloads/clip.mp4",
        title="片段",
        error=None,
        created_at="2026-11-11T10:00:00",
        finished_at=None,
    )


def _status(ready: bool = False) -> TtsStatusResponse:
    return TtsStatusResponse(
        runtime=TtsRuntimeStatus(ready=ready),
        models=TtsModelsStatus(ready=ready),
        gpu={"cuda": True, "name": "GTX 1660", "total_mb": 6144, "free_mb": 5000},
        models_dir="/models",
        runtimes_dir="/runtimes",
        voices=[
            TtsVoice(
                id="vc_1",
                name="测试音色",
                duration=4.0,
                prompt_text="参考",
                ref_path="data/voices/vc_1/ref.wav",
                source="upload",
                created_at="2026-11-11T10:00:00",
            )
        ],
        task=None,
        active_task=None,
    )


class FakeManager:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.voices: List[TtsVoice] = []
        self.install_variants: List[str] = []
        self.uploaded: List[Dict[str, Any]] = []
        self.generate_error: Exception | None = None
        self.task_error: Exception | None = None
        self.transcribe_error: Exception | None = None
        self.transcribe_text = "参考音频里说的话"
        self.preview_calls: List[Dict[str, Any]] = []
        self.preview_error: Exception | None = None
        self.preview_file: Path | None = None
        self.waveform_error: Exception | None = None

    def status(self) -> TtsStatusResponse:
        return _status()

    def install_runtime(self, variant: str) -> Dict[str, Any]:
        self.install_variants.append(variant)
        return {}

    def download_models(self) -> Dict[str, Any]:
        self.calls.append({"kind": "models"})
        return {}

    def voices(self):
        return self.voices

    def create_voice(
        self,
        name,
        source_audio: Path,
        source: str,
        prompt_text: str,
        start: float = 0.0,
        duration: float = 10.0,
    ):
        self.uploaded.append(
            {
                "name": name,
                "source": source,
                "prompt": prompt_text,
                "exists": Path(source_audio).is_file(),
                "bytes": Path(source_audio).read_bytes() if Path(source_audio).is_file() else b"",
            }
        )
        return TtsVoice(
            id="vc_new",
            name=name,
            duration=4.0,
            prompt_text=prompt_text,
            ref_path="data/voices/vc_new/ref.wav",
            source=source,
            created_at="2026-11-11T10:00:00",
        )

    async def generate(
        self,
        text,
        voice_id,
        speed,
        fmt,
        source_kind,
        source_ref,
        title,
        instruct: str = "",
    ):
        self.calls.append(
            {
                "kind": "generate",
                "text": text,
                "voice_id": voice_id,
                "speed": speed,
                "format": fmt,
                "source_kind": source_kind,
                "source_ref": source_ref,
                "title": title,
            }
        )
        if self.generate_error is not None:
            raise self.generate_error
        return _task()

    def tasks(self):
        return {"tasks": [_task()]}

    def outputs(self, source_kind, source_ref):
        return {
            "outputs": [
                {
                    "task_id": "tt_done",
                    "name": "clip.tts.wav",
                    "path": "data/downloads/clip.tts.wav",
                    "size": 1234,
                    "duration": 3.5,
                    "format": "wav",
                    "voice_id": "vc_1",
                    "voice_name": "测试音色",
                    "title": "片段",
                    "created_at": "2026-11-11T10:05:00",
                    "finished_at": "2026-11-11T10:06:00",
                    "versions": 2,
                    "history": [
                        {
                            "task_id": "tt_failed",
                            "status": "failed",
                            "created_at": "2026-11-11T10:02:00",
                            "duration": 0.0,
                            "size": 0,
                            "error": "参考文本有未保存的修改",
                        }
                    ],
                }
            ],
            "active_task": None,
        }

    def task(self, task_id: str):
        if self.task_error is not None:
            raise self.task_error
        return _task(task_id, "completed")

    async def cancel(self, task_id: str):
        return _task(task_id, "canceled")

    def task_output(self, task_id: str) -> Path:
        raise TtsError("成品还没生成", task_id, status_code=404)

    def task_segments(self, task_id: str):
        if self.task_error is not None:
            raise self.task_error
        return [
            {"index": 0, "text": "第一句。", "seconds": 1.5, "size": 72044},
        ]

    def segment_audio(self, task_id: str, index: int) -> Path:
        raise TtsError("这段还没合成好", f"第 {index + 1} 段", status_code=404)

    def transcribe_voice(self, voice_id: str) -> str:
        if self.transcribe_error is not None:
            raise self.transcribe_error
        return self.transcribe_text

    async def preview_voice(
        self, voice_id: str, text: str = "", speed: float = 1.0, instruct: str = ""
    ):
        self.preview_calls.append({"voice_id": voice_id, "text": text, "speed": speed})
        if self.preview_error is not None:
            raise self.preview_error
        return {"voice_id": voice_id, "text": text or "你好，我是这个音色的合成试听片段。", "duration": 2.5}

    def preview_audio(self, voice_id: str) -> Path:
        if self.preview_file is None:
            raise TtsError("还没有试听片段", "先点「合成试听」生成一段", status_code=404)
        return self.preview_file

    def preview_progress(self, voice_id: str):
        return {
            "voice_id": voice_id,
            "stage": "synthesizing",
            "done": 1,
            "total": 3,
            "percent": 33,
            "error": None,
        }

    def waveform(self, voice_id: str):
        if self.waveform_error is not None:
            raise self.waveform_error
        return {"voice_id": voice_id, "duration": 10.0, "peaks": [0.2, 1.0, 0.5]}

    def restore_voice(self, voice_id: str) -> TtsVoice:
        return TtsVoice(
            id=voice_id,
            name="测试音色",
            duration=4.0,
            prompt_text="参考",
            ref_path=f"data/voices/{voice_id}/ref.wav",
            source="upload",
            created_at="2026-11-11T10:00:00",
            has_original=False,
        )

    def suggest_clips(self, media: Path, duration: float = 8.0):
        return [
            {
                "start": 2.0,
                "duration": duration,
                "score": 92,
                "level": "good",
                "silence_ratio": 0.1,
                "snr_db": 28.0,
            }
        ]

    def export_voice(self, voice_id: str) -> Path:
        p = Path(paths.RUNTIME_DIR) / "tmp" / f"{voice_id}.zip"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
        return p

    def import_voice(self, zip_path: Path) -> TtsVoice:
        return TtsVoice(
            id="vc_imported",
            name="导入音色",
            duration=5.0,
            prompt_text="导入文本",
            ref_path="data/voices/vc_imported/ref.wav",
            source="import",
            created_at="2026-11-11T10:00:00",
        )

    async def generate_dialogue(self, lines, fmt, title):
        self.calls.append({"kind": "dialogue", "lines": lines, "format": fmt, "title": title})
        return _task("tt_dlg")

    def task_srt(self, task_id: str) -> str:
        return "1\n00:00:00,000 --> 00:00:01,500\n第一句。\n"

    def material_waveform(self, media: Path):
        return {"voice_id": "material", "duration": 12.0, "peaks": [0.1, 0.8, 0.4]}

    def restore_builtin_voices(self):
        return [
            TtsVoice(
                id="vc_builtin_xiaoxiao",
                name="温柔女声 · 旁白",
                duration=8.15,
                prompt_text="夜色慢慢降临。",
                ref_path="data/voices/vc_builtin_xiaoxiao/ref.wav",
                source="builtin",
                created_at="2026-12-09T12:00:00",
            )
        ]


@pytest.fixture()
def manager(monkeypatch):
    fake = FakeManager()
    monkeypatch.setattr(tts_router, "tts_manager", fake)
    return fake


@pytest.fixture()
def client():
    return TestClient(app)


def test_status_exposes_runtime_models_gpu_and_voices(client, manager):
    response = client.get("/api/tts/status")

    assert response.status_code == 200
    body = response.json()
    assert body["runtime"]["ready"] is False
    assert body["models"]["ready"] is False
    assert body["gpu"]["cuda"] is True
    assert body["gpu"]["total_mb"] == 6144
    assert body["voices"][0]["id"] == "vc_1"
    assert body["models_dir"] == "/models"


def test_install_runtime_passes_variant_and_returns_status(client, manager):
    response = client.post("/api/tts/runtime/install", json={"variant": "cuda"})

    assert response.status_code == 200
    assert manager.install_variants == ["cuda"]
    assert response.json()["runtime"]["ready"] is False


def test_generate_maps_payload_to_manager(client, manager):
    response = client.post(
        "/api/tts/generate",
        json={
            "text": "你好。",
            "voice_id": "vc_1",
            "speed": 1.25,
            "format": "mp3",
            "source_kind": "material",
            "source_ref": "data/downloads/clip.mp4",
            "title": "片段",
        },
    )

    assert response.status_code == 200
    assert response.json()["id"] == "tt_1"
    assert manager.calls == [
        {
            "kind": "generate",
            "text": "你好。",
            "voice_id": "vc_1",
            "speed": 1.25,
            "format": "mp3",
            "source_kind": "material",
            "source_ref": "data/downloads/clip.mp4",
            "title": "片段",
        }
    ]


def test_generate_maps_missing_models_to_409(client, manager):
    manager.generate_error = TtsError("缺语音模型（约 5.1GB）", "请先下载", status_code=409)

    response = client.post("/api/tts/generate", json={"text": "你好。", "voice_id": "vc_1"})

    assert response.status_code == 409
    assert response.json()["detail"]["message"] == "缺语音模型（约 5.1GB）"
    assert response.json()["detail"]["detail"] == "请先下载"


def test_task_not_found_maps_to_404(client, manager):
    manager.task_error = TtsError("找不到这个合成任务", "tt_x", status_code=404)

    response = client.get("/api/tts/tasks/tt_x")

    assert response.status_code == 404
    assert response.json()["detail"]["message"] == "找不到这个合成任务"


def test_cancel_endpoint_returns_canceled_task(client, manager):
    response = client.post("/api/tts/tasks/tt_1/cancel")

    assert response.status_code == 200
    assert response.json()["status"] == "canceled"


def test_outputs_lists_material_products_with_history(client, manager):
    response = client.get(
        "/api/tts/outputs",
        params={"source_kind": "material", "source_ref": "data/downloads/clip.mp4"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["outputs"][0]["name"] == "clip.tts.wav"
    assert body["outputs"][0]["versions"] == 2
    assert body["outputs"][0]["history"][0]["status"] == "failed"


def test_outputs_requires_source(client, manager):
    assert client.get("/api/tts/outputs").status_code == 422


def test_segments_endpoint_lists_finished_sentences(client, manager):
    response = client.get("/api/tts/tasks/tt_1/segments")

    assert response.status_code == 200
    assert response.json()["segments"] == [
        {"index": 0, "text": "第一句。", "seconds": 1.5, "size": 72044}
    ]


def test_segment_audio_missing_segment_maps_to_404(client, manager):
    response = client.get("/api/tts/tasks/tt_1/segments/0/audio")

    assert response.status_code == 404
    assert response.json()["detail"]["detail"] == "第 1 段"


def test_segments_unknown_task_maps_to_404(client, manager):
    manager.task_error = TtsError("找不到这个合成任务", "tt_x", status_code=404)

    response = client.get("/api/tts/tasks/tt_x/segments")

    assert response.status_code == 404


def test_upload_voice_writes_temp_body_and_removes_it(client, manager, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path / ".runtime")

    response = client.post(
        "/api/tts/voices/upload?name=新音色&filename=ref.wav&prompt_text=参考",
        content=b"RIFFfake",
        headers={"Content-Type": "audio/wav"},
    )

    assert response.status_code == 200
    assert manager.uploaded[0]["name"] == "新音色"
    assert manager.uploaded[0]["source"] == "upload"
    assert manager.uploaded[0]["bytes"] == b"RIFFfake"
    assert list((tmp_path / ".runtime" / "tmp").glob("tts-ref-*")) == []


def test_tts_file_rejects_path_outside_data_home(client, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)

    response = client.get("/api/tts/file", params={"path": "../secret.wav"})

    assert response.status_code == 400
    assert response.json()["detail"]["message"] == "路径越界"


def test_tts_file_serves_data_home_file(client, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    audio = tmp_path / "data" / "tts" / "a.wav"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"RIFFfake")

    response = client.get("/api/tts/file", params={"path": "data/tts/a.wav"})

    assert response.status_code == 200
    assert response.content == b"RIFFfake"


def test_tts_file_supports_range_so_preview_can_seek(client, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    audio = tmp_path / "data" / "tts" / "seek.wav"
    audio.parent.mkdir(parents=True)
    payload = bytes(range(256)) * 8
    audio.write_bytes(payload)

    response = client.get(
        "/api/tts/file",
        params={"path": "data/tts/seek.wav"},
        headers={"Range": "bytes=10-19"},
    )

    assert response.status_code == 206
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-range"] == f"bytes 10-19/{len(payload)}"
    assert response.content == payload[10:20]


def test_tts_file_rejects_range_outside_file(client, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    audio = tmp_path / "data" / "tts" / "short.wav"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"RIFFfake")

    response = client.get(
        "/api/tts/file",
        params={"path": "data/tts/short.wav"},
        headers={"Range": "bytes=999-1200"},
    )

    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */8"


def test_transcribe_voice_returns_recognized_text(client, manager):
    response = client.post("/api/tts/voices/vc_1/transcribe")

    assert response.status_code == 200
    assert response.json() == {"text": "参考音频里说的话"}


def test_transcribe_voice_empty_result_maps_to_422(client, manager):
    manager.transcribe_error = TtsError(
        "没听出这段语音", "换一段安静、吐字清楚的参考音频，或手动填写参考文本", status_code=422
    )

    response = client.post("/api/tts/voices/vc_1/transcribe")

    assert response.status_code == 422
    assert response.json()["detail"]["message"] == "没听出这段语音"


def test_preview_voice_passes_text_and_speed(client, manager):
    response = client.post(
        "/api/tts/voices/vc_1/preview",
        json={"text": "这是试听。", "speed": 1.25},
    )

    assert response.status_code == 200
    assert manager.preview_calls == [{"voice_id": "vc_1", "text": "这是试听。", "speed": 1.25}]
    assert response.json() == {"voice_id": "vc_1", "text": "这是试听。", "duration": 2.5}


def test_preview_voice_missing_reference_text_maps_to_409(client, manager):
    manager.preview_error = TtsError("音色缺少参考文本", "先填写或重新识别参考文本", status_code=409)

    response = client.post("/api/tts/voices/vc_1/preview", json={})

    assert response.status_code == 409
    assert response.json()["detail"]["message"] == "音色缺少参考文本"


def test_preview_progress_returns_current_sentence(client, manager):
    response = client.get("/api/tts/voices/vc_1/preview/progress")

    assert response.status_code == 200
    assert response.json() == {
        "voice_id": "vc_1",
        "stage": "synthesizing",
        "done": 1,
        "total": 3,
        "percent": 33,
        "error": None,
    }


def test_waveform_endpoint_returns_peaks(client, manager):
    response = client.get("/api/tts/voices/vc_1/waveform")

    assert response.status_code == 200
    assert response.json() == {"voice_id": "vc_1", "duration": 10.0, "peaks": [0.2, 1.0, 0.5]}


def test_waveform_unknown_voice_maps_to_404(client, manager):
    manager.waveform_error = TtsError("找不到这个音色", "vc_x", status_code=404)

    response = client.get("/api/tts/voices/vc_x/waveform")

    assert response.status_code == 404
    assert response.json()["detail"]["message"] == "找不到这个音色"


def test_preview_audio_missing_file_maps_to_404(client, manager):
    response = client.get("/api/tts/voices/vc_1/preview/audio")

    assert response.status_code == 404
    assert response.json()["detail"]["message"] == "还没有试听片段"


def test_preview_audio_streams_with_range(client, manager, tmp_path):
    audio = tmp_path / "preview.wav"
    payload = bytes(range(256)) * 4
    audio.write_bytes(payload)
    manager.preview_file = audio

    response = client.get(
        "/api/tts/voices/vc_1/preview/audio",
        headers={"Range": "bytes=100-199"},
    )

    assert response.status_code == 206
    assert response.headers["content-range"] == f"bytes 100-199/{len(payload)}"
    assert response.content == payload[100:200]


def test_restore_voice_endpoint(client, manager):
    response = client.post("/api/tts/voices/vc_1/restore")
    assert response.status_code == 200
    assert response.json()["has_original"] is False


def test_suggest_clips_endpoint(client, manager, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    media = tmp_path / "downloads" / "demo.mp4"
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_bytes(b"0000")

    response = client.post(
        "/api/tts/voices/suggest-clips",
        json={"path": "downloads/demo.mp4", "duration": 6.0},
    )
    assert response.status_code == 200
    clips = response.json()["clips"]
    assert len(clips) == 1
    assert clips[0]["score"] == 92


def test_export_and_import_voice_endpoints(client, manager, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    exp = client.get("/api/tts/voices/vc_1/export")
    assert exp.status_code == 200
    assert exp.headers["content-type"] == "application/zip"

    imp = client.post("/api/tts/voices/import", content=b"PK\x03\x04dummy")
    assert imp.status_code == 200
    assert imp.json()["id"] == "vc_imported"


def test_generate_dialogue_and_srt_endpoints(client, manager):
    res = client.post(
        "/api/tts/generate-dialogue",
        json={
            "lines": [
                {"voice_id": "vc_1", "text": "你好。", "instruct": "开心"},
                {"voice_id": "vc_2", "text": "欢迎。"},
            ],
            "format": "wav",
            "title": "对话测试",
        },
    )
    assert res.status_code == 200
    assert res.json()["id"] == "tt_dlg"
    assert manager.calls[-1]["kind"] == "dialogue"

    srt = client.get("/api/tts/tasks/tt_dlg/srt")
    assert srt.status_code == 200
    assert "00:00:00,000 --> 00:00:01,500" in srt.text


def test_material_waveform_endpoint(client, manager, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_HOME", tmp_path)
    media = tmp_path / "downloads" / "demo.mp4"
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_bytes(b"0000")

    res = client.get("/api/tts/voices/material-waveform", params={"path": "downloads/demo.mp4"})
    assert res.status_code == 200
    assert res.json() == {"voice_id": "material", "duration": 12.0, "peaks": [0.1, 0.8, 0.4]}


def test_restore_builtins_endpoint(client, manager):
    res = client.post("/api/tts/voices/restore-builtins")
    assert res.status_code == 200
    voices = res.json()["voices"]
    assert len(voices) == 1
    assert voices[0]["source"] == "builtin"
