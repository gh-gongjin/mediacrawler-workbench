# -*- coding: utf-8 -*-
"""外部 TTS 多引擎适配器、路由与 TtsManager 旁路测试。"""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.api.routers import tts as tts_router
from server.api.services import tts_providers
from server.api.services.tts import TtsManager


@pytest.fixture()
def isolated_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(tts_providers.paths, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(tts_providers.paths, "DATA_HOME", str(tmp_path))
    return tmp_path


@pytest.fixture()
def client(isolated_runtime: Path) -> TestClient:
    app = FastAPI()
    app.include_router(tts_router.router, prefix="/api")
    return TestClient(app)


def test_config_persistence_and_public_view(isolated_runtime: Path):
    cfg = tts_providers.load_config()
    assert cfg["active_provider"] == "cosyvoice3"

    saved = tts_providers.save_config(
        {
            "active_provider": "openai_compat",
            "providers": {
                "openai_compat": {
                    "base_url": "http://127.0.0.1:8880/v1",
                    "api_key": "sk-test",
                    "model": "kokoro",
                    "voice": "af_sky",
                }
            },
        }
    )
    assert saved["active_provider"] == "openai_compat"
    assert saved["providers"]["openai_compat"]["base_url"] == "http://127.0.0.1:8880/v1"
    assert tts_providers.is_external_active() is True

    pub = tts_providers.public_config()
    assert pub["active_provider"] == "openai_compat"
    assert len(pub["providers"]) == len(tts_providers.PROVIDER_IDS)
    assert len(pub["edge_voices"]) >= 5
    by_id = {p["id"]: p for p in pub["providers"]}
    assert by_id["openai_compat"]["configured"] is True
    assert by_id["elevenlabs"]["configured"] is False


def test_validate_provider_config():
    assert tts_providers.validate_provider_config("cosyvoice3", {})[0] is True
    assert tts_providers.validate_provider_config("edge_tts", {})[0] is True
    assert tts_providers.validate_provider_config("openai_compat", {"base_url": ""})[0] is False
    assert tts_providers.validate_provider_config("elevenlabs", {"api_key": "k"})[0] is False
    assert tts_providers.validate_provider_config("minimax", {"api_key": "k"})[0] is False
    assert tts_providers.validate_provider_config("fish_audio", {})[0] is False
    assert tts_providers.validate_provider_config("volcengine", {"app_id": "1"})[0] is False
    assert tts_providers.validate_provider_config("azure", {"region": "eastasia"})[0] is False
    assert tts_providers.validate_provider_config("unknown", {})[0] is False


def test_synthesize_all_seven_external_providers_mocked(
    isolated_runtime: Path, monkeypatch: pytest.MonkeyPatch
):
    fake_mp3 = b"ID3" + b"\x00" * 128
    fake_b64 = base64.b64encode(fake_mp3).decode("ascii")

    def fake_convert(src: Path, dst: Path, ffmpeg_bin: str = "ffmpeg") -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"RIFF" + b"\x00" * 64)

    monkeypatch.setattr(tts_providers, "_convert_to_wav", fake_convert)

    class FakeResp:
        def __init__(self, status_code=200, content=fake_mp3, json_data=None, text="ok"):
            self.status_code = status_code
            self.content = content
            self._json = json_data or {}
            self.text = text

        def json(self):
            return self._json

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            if "minimax" in url:
                return FakeResp(json_data={"data": {"audio": fake_mp3.hex()}})
            if "bytedance" in url:
                return FakeResp(json_data={"code": 3000, "data": fake_b64})
            return FakeResp(content=fake_mp3)

    class FakeCommunicate:
        def __init__(self, text, voice, rate="+0%"):
            self.text = text
            self.voice = voice
            self.rate = rate

        async def save(self, path: str):
            Path(path).write_bytes(fake_mp3)

    fake_edge_mod = SimpleNamespace(Communicate=FakeCommunicate)

    cases = [
        ("edge_tts", {"voice": "zh-CN-XiaoxiaoNeural"}),
        ("openai_compat", {"base_url": "https://api.openai.com/v1", "api_key": "k"}),
        ("elevenlabs", {"api_key": "k", "voice_id": "v1"}),
        ("minimax", {"api_key": "k", "group_id": "g1"}),
        ("fish_audio", {"api_key": "k"}),
        ("volcengine", {"app_id": "a1", "access_token": "t1"}),
        ("azure", {"api_key": "k", "region": "eastasia"}),
    ]

    with (
        patch.dict("sys.modules", {"edge_tts": fake_edge_mod}),
        patch.object(tts_providers.httpx, "AsyncClient", FakeAsyncClient),
    ):
        for pid, cfg in cases:
            out = isolated_runtime / f"{pid}.wav"
            asyncio.run(
                tts_providers.synthesize_external_wav(
                    "测试文本",
                    out,
                    speed=1.1,
                    provider_override=pid,
                    config_override=cfg,
                )
            )
            assert out.is_file() and out.stat().st_size > 10, f"{pid} failed"


def test_providers_routes_and_test_audio(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    r = client.get("/api/tts/providers")
    assert r.status_code == 200
    assert r.json()["active_provider"] == "cosyvoice3"

    bad = client.put("/api/tts/providers", json={"active_provider": "nonexistent"})
    assert bad.status_code == 400

    ok = client.put(
        "/api/tts/providers",
        json={
            "active_provider": "edge_tts",
            "providers": {"edge_tts": {"voice": "zh-CN-YunxiNeural"}},
        },
    )
    assert ok.status_code == 200
    assert ok.json()["active_provider"] == "edge_tts"

    async def fake_synth(text, out_wav: Path, **kwargs):
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        out_wav.write_bytes(b"RIFF" + b"\x00" * 100)

    monkeypatch.setattr(tts_providers, "synthesize_external_wav", fake_synth)

    test_res = client.post(
        "/api/tts/providers/test",
        json={"provider_id": "edge_tts", "text": "试听一句"},
    )
    assert test_res.status_code == 200
    assert test_res.json()["ok"] is True

    audio_res = client.get("/api/tts/providers/test/audio")
    assert audio_res.status_code == 200
    assert audio_res.headers["content-type"].startswith("audio/wav")


def test_tts_manager_bypasses_local_runtime_when_external(isolated_runtime: Path):
    tts_providers.save_config({"active_provider": "edge_tts"})
    manager = TtsManager()
    assert manager._ensure_engine_ready() == "edge_tts"
    status = manager.status()
    assert status.active_provider == "edge_tts"
    assert status.external_ready is True
