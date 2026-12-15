# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""音色库扩展能力单测：缓存、默认预设、降噪与还原、智能切片、导入导出、SRT、对话编排、worker 音色缓存。"""

from __future__ import annotations

import asyncio
import json
import math
import struct
import wave
import zipfile
from pathlib import Path

import pytest

from api.services import tts as tts_service
from api.services import tts_pronunciation, tts_worker
from api.services.tts import TtsError, TtsManager


def _write_tone_wav(path: Path, seconds: float = 4.0, amp: int = 12000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rate = 16000
    total = int(rate * seconds)
    frames = bytearray()
    for i in range(total):
        # 周期性语音包络 + 停顿，方便质检算出有效 SNR
        env = 0.0 if (i % 16000) > 12000 else 1.0
        sample = int(amp * env * math.sin(2 * math.pi * 220 * i / rate))
        frames.extend(struct.pack("<h", max(-32767, min(32767, sample))))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))


def _make_voice(
    root: Path,
    voice_id: str = "vc_a",
    name: str = "音色甲",
    prompt_text: str = "这是参考文本",
) -> Path:
    folder = root / voice_id
    _write_tone_wav(folder / "ref.wav", 4.0)
    (folder / "meta.json").write_text(
        json.dumps(
            {
                "name": name,
                "prompt_text": prompt_text,
                "duration": 4.0,
                "created_at": "2026-12-09T10:00:00",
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
    _make_voice(voices, "vc_a", "音色甲", "参考文本甲")
    _make_voice(voices, "vc_b", "音色乙", "参考文本乙")
    monkeypatch.setattr(tts_service, "_voices_root", lambda: voices)
    monkeypatch.setattr(tts_service, "TASKS_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(tts_service, "_tts_output_root", lambda: tmp_path / "tts_out")
    monkeypatch.setattr(tts_service.paths, "RUNTIME_DIR", tmp_path / ".runtime")
    monkeypatch.setattr(
        tts_pronunciation, "_store_path", lambda: tmp_path / "pronunciations.json"
    )
    monkeypatch.setattr(tts_service.tts_runtime, "is_ready", lambda root=None: True)
    monkeypatch.setattr(tts_service.tts_models, "is_ready", lambda: True)
    monkeypatch.setattr(tts_service.tts_runtime, "status", lambda root=None: {"variant": "cpu"})
    monkeypatch.setattr(
        tts_service.tts_engine, "ensure_loaded", lambda device="cpu": {"device": device}
    )
    return {"voices": voices, "tmp": tmp_path}


def test_update_voice_persists_defaults_and_uses_cache(env, monkeypatch):
    manager = TtsManager()
    first = manager.voices()
    assert len(first) == 2

    # 第二次读取应命中缓存，不重复解析 meta.json
    updated = manager.update_voice(
        "vc_a",
        name=None,
        prompt_text=None,
        tags=["口播", "男声"],
        default_speed=1.35,
        default_instruct="用沉稳语气说",
    )
    assert updated.default_speed == 1.35
    assert updated.default_instruct == "用沉稳语气说"
    assert updated.tags == ["口播", "男声"]

    reloaded = TtsManager().voices()
    a = next(v for v in reloaded if v.id == "vc_a")
    assert a.default_speed == 1.35
    assert a.default_instruct == "用沉稳语气说"


def test_optimize_creates_backup_and_restore_recovers(env):
    manager = TtsManager()
    orig_bytes = (env["voices"] / "vc_a" / "ref.wav").read_bytes()

    optimized = manager.optimize_voice(
        "vc_a", trim_silence=True, normalize=True, denoise=True
    )
    assert optimized.has_original is True
    assert (env["voices"] / "vc_a" / "ref.orig.wav").read_bytes() == orig_bytes

    restored = manager.restore_voice("vc_a")
    assert restored.has_original is False
    assert (env["voices"] / "vc_a" / "ref.wav").read_bytes() == orig_bytes

    with pytest.raises(TtsError) as caught:
        manager.restore_voice("vc_a")
    assert caught.value.status_code == 404


def test_suggest_clips_picks_clean_speech_over_silence(env):
    # 构造 16 秒音频：前 6 秒静音，中间 8 秒清晰语音，后 2 秒静音
    source = env["tmp"] / "source.wav"
    rate = 16000
    frames = bytearray()
    frames.extend(b"\x00\x00" * (rate * 6))
    for i in range(rate * 8):
        env_amp = 0.0 if (i % 16000) > 13000 else 1.0
        sample = int(14000 * env_amp * math.sin(2 * math.pi * 240 * i / rate))
        frames.extend(struct.pack("<h", sample))
    frames.extend(b"\x00\x00" * (rate * 2))
    with wave.open(str(source), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))

    clips = TtsManager().suggest_clips(source, clip_duration=6.0, max_clips=3)
    assert len(clips) >= 1
    best = clips[0]
    # 最佳区间应落在有语音的中段（约 6s 附近），而非纯静音前段
    assert 4.0 <= best["start"] <= 10.0
    assert best["score"] >= 70


def test_export_and_import_voice_roundtrip_with_pronunciations(env):
    manager = TtsManager()
    manager.update_voice(
        "vc_a",
        name=None,
        prompt_text=None,
        tags=["解说"],
        default_speed=1.2,
        default_instruct="自然口播",
    )
    tts_pronunciation.add("重读", "chóng dú", "vc_a", True)

    bundle = manager.export_voice("vc_a")
    assert bundle.is_file()
    with zipfile.ZipFile(bundle, "r") as zf:
        assert {"ref.wav", "meta.json", "pronunciations.json"} <= set(zf.namelist())

    imported = manager.import_voice(bundle)
    bundle.unlink()

    assert imported.id != "vc_a"
    assert imported.name.startswith("音色甲_")
    assert imported.source == "import"
    assert imported.default_speed == 1.2
    assert imported.default_instruct == "自然口播"
    assert imported.tags == ["解说"]
    imported_rules = [
        r for r in tts_pronunciation.entries(imported.id) if r["voice_id"] == imported.id
    ]
    assert len(imported_rules) == 1
    assert imported_rules[0]["from"] == "重读"
    assert imported_rules[0]["to"] == "chóng dú"


def test_dialogue_synthesis_and_srt_export(env, monkeypatch):
    calls: list[tuple[str, str, float, str]] = []

    def fake_synth(ident, text, prompt_text, prompt_wav, out_path, speed=1.0, instruct=""):
        calls.append((Path(prompt_wav).parent.name, text, speed, instruct))
        _write_tone_wav(Path(out_path), 1.0)
        return {"type": "done", "seconds": 1.0}

    monkeypatch.setattr(tts_service.tts_engine, "synthesize", fake_synth)

    async def run():
        manager = TtsManager()
        task = await manager.generate_dialogue(
            [
                {"voice_id": "vc_a", "text": "第一句台词。", "speed": 1.1, "instruct": "开心"},
                {"voice_id": "vc_b", "text": "第二句台词。", "speed": 0.9, "instruct": "低沉"},
            ],
            fmt="wav",
            title="双人对话",
        )
        await manager._runners[task.id]
        done = manager.task(task.id)
        assert done.status == "completed"
        assert done.sentence_total == 2

        srt = manager.task_srt(task.id)
        assert "00:00:00,000 --> 00:00:01,000" in srt
        assert "第一句台词。" in srt
        assert "00:00:01,120 --> 00:00:02,120" in srt
        assert "第二句台词。" in srt

        # 单句重读也应使用该句对应的音色与参数
        await manager.regenerate_segment(task.id, 1, "修改后的台词。")
        assert calls[-1][0] == "vc_b"
        assert calls[-1][1] == "修改后的台词。"
        assert calls[-1][2] == 0.9
        assert calls[-1][3] == "低沉"

    asyncio.run(run())
    assert calls[0][0] == "vc_a"
    assert calls[1][0] == "vc_b"


def test_worker_speaker_cache_reuses_spk_id(tmp_path):
    ref = tmp_path / "ref.wav"
    _write_tone_wav(ref, 1.0)

    class FakeModel:
        def __init__(self) -> None:
            self.added = 0
            self.calls: list[str | None] = []

        def add_zero_shot_spk(self, prompt_text: str, prompt_wav: str, spk_id: str) -> None:
            self.added += 1

        def inference_zero_shot(
            self, text: str, prompt_text: str, prompt_wav: str, zero_shot_spk_id=None, **kwargs
        ):
            self.calls.append(zero_shot_spk_id)
            return [{"tts_speech": "ok"}]

    w = tts_worker.Worker()
    w.model = FakeModel()
    w._infer_zero_shot("第一句", "参考", str(ref), 1.0)
    w._infer_zero_shot("第二句", "参考", str(ref), 1.0)

    assert w.model.added == 1
    assert len(w.model.calls) == 2
    assert w.model.calls[0] is not None
    assert w.model.calls[0] == w.model.calls[1]


def test_adaptive_snr_computes_without_explicit_silence_pauses(tmp_path):
    # 构造紧凑语音：无 <= -45dBFS 静音停顿，但有强弱调制（12000 vs 2400 -> ~14dB）
    from api.services import tts_audio

    path = tmp_path / "compact.wav"
    rate = 16000
    frames = bytearray()
    for i in range(rate * 4):
        amp = 2400 if (i % 8000) > 6000 else 12000
        sample = int(amp * math.sin(2 * math.pi * 220 * i / rate))
        frames.extend(struct.pack("<h", sample))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))

    info = tts_audio.analyze(path)
    assert info["snr_db"] is not None
    assert 10.0 <= info["snr_db"] <= 18.0


def test_material_waveform_returns_peaks(env):
    source = env["tmp"] / "mat.wav"
    _write_tone_wav(source, 5.0)

    wf = TtsManager().material_waveform(source)
    assert wf["voice_id"] == "material"
    assert wf["duration"] == pytest.approx(5.0, abs=0.1)
    assert len(wf["peaks"]) == 320
    assert max(wf["peaks"]) == 1.0


def test_builtin_voices_seed_idempotently_and_restore(env):
    manager = TtsManager()
    added = manager.seed_builtin_voices()
    assert added == 8

    voices = manager.voices()
    builtins = [v for v in voices if v.source == "builtin"]
    assert len(builtins) == 8
    assert all(v.quality and v.quality.score == 100 for v in builtins)

    # 删除其中 1 个后，常规 seed 不会强行恢复
    victim = builtins[0].id
    manager.delete_voice(victim)
    assert manager.seed_builtin_voices() == 0
    assert all(v.id != victim for v in manager.voices())

    # restore_builtin_voices() 会补回缺失的内置音色
    restored_list = manager.restore_builtin_voices()
    assert any(v.id == victim for v in restored_list)
