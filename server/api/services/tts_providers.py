# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""多引擎外部 TTS 适配器：OpenAI 兼容接口、主流云端厂商与免费 Edge-TTS。"""

from __future__ import annotations

import base64
import contextlib
import json
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

import httpx

import paths

_LOCK = threading.RLock()

PROVIDER_IDS = (
    "cosyvoice3",
    "kokoro_onnx",
    "edge_tts",
    "openai_compat",
    "elevenlabs",
    "minimax",
    "fish_audio",
    "volcengine",
    "azure",
)

KOKORO_VOICES: List[Dict[str, str]] = [
    {"id": "zf_xiaoxiao", "name": "晓晓（女 · 离线中文）", "lang": "cmn"},
    {"id": "zm_yunxi", "name": "云希（男 · 离线中文）", "lang": "cmn"},
    {"id": "af_heart", "name": "Heart（女 · 离线英文）", "lang": "en-us"},
    {"id": "am_adam", "name": "Adam（男 · 离线英文）", "lang": "en-us"},
]

EDGE_TTS_VOICES: List[Dict[str, str]] = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓（女 · 温暖自然）", "lang": "zh-CN"},
    {"id": "zh-CN-YunxiNeural", "name": "云希（男 · 阳光少年）", "lang": "zh-CN"},
    {"id": "zh-CN-YunjianNeural", "name": "云健（男 · 激情解说）", "lang": "zh-CN"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬（男 · 专业播音）", "lang": "zh-CN"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊（女 · 活泼可爱）", "lang": "zh-CN"},
    {"id": "zh-CN-liaoning-XiaobeiNeural", "name": "晓北（女 · 东北口音）", "lang": "zh-CN"},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "name": "晓妮（女 · 陕西口音）", "lang": "zh-CN"},
    {"id": "en-US-AndrewMultilingualNeural", "name": "Andrew（男 · 多语种英语）", "lang": "en-US"},
    {"id": "en-US-AvaMultilingualNeural", "name": "Ava（女 · 多语种英语）", "lang": "en-US"},
    {"id": "ja-JP-NanamiNeural", "name": "Nanami（女 · 日语）", "lang": "ja-JP"},
    {"id": "ko-KR-SunHiNeural", "name": "SunHi（女 · 韩语）", "lang": "ko-KR"},
]

PROVIDER_META: List[Dict[str, str]] = [
    {
        "id": "cosyvoice3",
        "name": "CosyVoice 3（本地）",
        "category": "local",
        "description": "本地独立运行时，支持零样本音色克隆、语气指令与单句重读",
    },
    {
        "id": "kokoro_onnx",
        "name": "Kokoro-ONNX（离线轻量）",
        "category": "local",
        "description": "82M 纯 ONNX 离线神经语音合成，无 torch 依赖，断网可用",
    },
    {
        "id": "edge_tts",
        "name": "Edge-TTS（免费）",
        "category": "free",
        "description": "免 API Key、无需显卡与模型下载，内置微软多语种高自然度音色",
    },
    {
        "id": "openai_compat",
        "name": "OpenAI 兼容接口",
        "category": "custom",
        "description": "支持 OpenAI 官方、中转 API，以及 Kokoro-FastAPI / VoiceStudio / Fish Speech 兼容服务",
    },
    {
        "id": "elevenlabs",
        "name": "ElevenLabs",
        "category": "cloud",
        "description": "高质量多语种情感合成与克隆云端 API",
    },
    {
        "id": "minimax",
        "name": "MiniMax（海螺）",
        "category": "cloud",
        "description": "国内高自然度中文/多语种语音合成 API",
    },
    {
        "id": "fish_audio",
        "name": "Fish Audio",
        "category": "cloud",
        "description": "高表现力二次元/解说/克隆云端语音 API",
    },
    {
        "id": "volcengine",
        "name": "火山引擎（豆包语音）",
        "category": "cloud",
        "description": "字节跳动豆包语音合成 HTTP API",
    },
    {
        "id": "azure",
        "name": "Azure Speech",
        "category": "cloud",
        "description": "微软 Azure 认知服务企业级 SSML 语音合成",
    },
]

_DEFAULT_PROVIDERS_CONFIG: Dict[str, Dict[str, Any]] = {
    "kokoro_onnx": {
        "voice": "zf_xiaoxiao",
        "lang": "cmn",
        "model_dir": "",
    },
    "edge_tts": {"voice": "zh-CN-XiaoxiaoNeural"},
    "openai_compat": {
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "tts-1",
        "voice": "alloy",
    },
    "elevenlabs": {
        "base_url": "https://api.elevenlabs.io",
        "api_key": "",
        "voice_id": "21m00Tcm4TlvDq8ikWAM",
        "model_id": "eleven_multilingual_v2",
    },
    "minimax": {
        "base_url": "https://api.minimax.chat",
        "api_key": "",
        "group_id": "",
        "model": "speech-01-turbo",
        "voice_id": "female-shaonv",
    },
    "fish_audio": {
        "base_url": "https://api.fish.audio",
        "api_key": "",
        "reference_id": "",
    },
    "volcengine": {
        "base_url": "https://openspeech.bytedance.com",
        "app_id": "",
        "access_token": "",
        "cluster": "volcano_tts",
        "voice_type": "BV700_streaming",
    },
    "azure": {
        "region": "eastasia",
        "api_key": "",
        "voice": "zh-CN-XiaoxiaoNeural",
    },
}


def _config_path() -> Path:
    return Path(paths.RUNTIME_DIR) / "tts_providers.json"


def _default_config() -> Dict[str, Any]:
    return {
        "active_provider": "cosyvoice3",
        "providers": {k: dict(v) for k, v in _DEFAULT_PROVIDERS_CONFIG.items()},
    }


def load_config() -> Dict[str, Any]:
    with _LOCK:
        cfg = _default_config()
        path = _config_path()
        if path.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError):
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    ap = str(raw.get("active_provider") or "cosyvoice3").strip()
                    if ap in PROVIDER_IDS:
                        cfg["active_provider"] = ap
                    raw_providers = raw.get("providers")
                    if isinstance(raw_providers, dict):
                        for pid, defaults in _DEFAULT_PROVIDERS_CONFIG.items():
                            incoming = raw_providers.get(pid)
                            if isinstance(incoming, dict):
                                merged = dict(defaults)
                                for k, v in incoming.items():
                                    if v is not None:
                                        merged[k] = v
                                cfg["providers"][pid] = merged
        return cfg


def save_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    with _LOCK:
        cfg = load_config()
        if "active_provider" in updates and updates["active_provider"]:
            ap = str(updates["active_provider"]).strip()
            if ap in PROVIDER_IDS:
                cfg["active_provider"] = ap
        incoming_providers = updates.get("providers")
        if isinstance(incoming_providers, dict):
            for pid, values in incoming_providers.items():
                if pid not in _DEFAULT_PROVIDERS_CONFIG or not isinstance(values, dict):
                    continue
                target = dict(cfg["providers"].get(pid) or _DEFAULT_PROVIDERS_CONFIG[pid])
                for k, v in values.items():
                    if v is not None:
                        target[k] = str(v).strip() if isinstance(v, str) else v
                cfg["providers"][pid] = target
        path = _config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return load_config()


def active_provider_id() -> str:
    return str(load_config().get("active_provider") or "cosyvoice3")


def is_external_active() -> bool:
    return active_provider_id() != "cosyvoice3"


def validate_provider_config(provider_id: str, pcfg: Dict[str, Any]) -> Tuple[bool, str]:
    pid = (provider_id or "cosyvoice3").strip()
    if pid == "cosyvoice3":
        return True, ""
    if pid == "kokoro_onnx":
        return True, ""
    if pid == "edge_tts":
        return True, ""
    if pid == "openai_compat":
        if not str(pcfg.get("base_url") or "").strip():
            return False, "请填写 OpenAI 兼容接口的 Base URL"
        return True, ""
    if pid == "elevenlabs":
        if not str(pcfg.get("api_key") or "").strip():
            return False, "请填写 ElevenLabs API Key"
        if not str(pcfg.get("voice_id") or "").strip():
            return False, "请填写 ElevenLabs Voice ID"
        return True, ""
    if pid == "minimax":
        if not str(pcfg.get("api_key") or "").strip():
            return False, "请填写 MiniMax API Key"
        if not str(pcfg.get("group_id") or "").strip():
            return False, "请填写 MiniMax Group ID"
        return True, ""
    if pid == "fish_audio":
        if not str(pcfg.get("api_key") or "").strip():
            return False, "请填写 Fish Audio API Key"
        return True, ""
    if pid == "volcengine":
        if not str(pcfg.get("app_id") or "").strip() or not str(pcfg.get("access_token") or "").strip():
            return False, "请填写火山引擎 App ID 与 Access Token"
        return True, ""
    if pid == "azure":
        if not str(pcfg.get("api_key") or "").strip() or not str(pcfg.get("region") or "").strip():
            return False, "请填写 Azure Speech API Key 与 Region"
        return True, ""
    return False, f"不支持的 TTS 引擎：{pid}"


def validate_active_external() -> Tuple[bool, str]:
    cfg = load_config()
    pid = cfg["active_provider"]
    return validate_provider_config(pid, cfg["providers"].get(pid) or {})


def public_config() -> Dict[str, Any]:
    cfg = load_config()
    providers_out: List[Dict[str, Any]] = []
    for meta in PROVIDER_META:
        pid = meta["id"]
        pcfg = cfg["providers"].get(pid) or {}
        if pid == "cosyvoice3":
            configured = True
        else:
            ok, _ = validate_provider_config(pid, pcfg)
            configured = ok
        providers_out.append({**meta, "configured": configured})
    return {
        "active_provider": cfg["active_provider"],
        "providers_config": cfg["providers"],
        "providers": providers_out,
        "edge_voices": EDGE_TTS_VOICES,
    }


def _convert_to_wav(src: Path, dst_wav: Path, ffmpeg_bin: str = "ffmpeg") -> None:
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "24000",
        "-c:a",
        "pcm_s16le",
        str(dst_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not dst_wav.is_file():
        if src.suffix.lower() == ".wav" and src.is_file():
            shutil.copy2(src, dst_wav)
            return
        raise RuntimeError(f"音频转码失败：{(proc.stderr or proc.stdout or '')[-400:]}")


async def _synth_edge_tts(text: str, out_mp3: Path, pcfg: Dict[str, Any], speed: float) -> None:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("未安装 edge-tts，请先运行 uv pip install edge-tts") from exc
    voice = str(pcfg.get("voice") or "zh-CN-XiaoxiaoNeural").strip()
    pct = max(-50, min(100, int(round((float(speed or 1.0) - 1.0) * 100))))
    rate = f"{pct:+d}%"
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(str(out_mp3))


async def _synth_openai_compat(
    text: str, out_audio: Path, pcfg: Dict[str, Any], speed: float, instruct: str
) -> None:
    base_url = str(pcfg.get("base_url") or "https://api.openai.com/v1").strip().rstrip("/")
    url = base_url if base_url.endswith("/audio/speech") else f"{base_url}/audio/speech"
    api_key = str(pcfg.get("api_key") or "").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: Dict[str, Any] = {
        "model": str(pcfg.get("model") or "tts-1").strip() or "tts-1",
        "input": text,
        "voice": str(pcfg.get("voice") or "alloy").strip() or "alloy",
        "response_format": "mp3",
        "speed": max(0.25, min(4.0, float(speed or 1.0))),
    }
    if instruct:
        payload["instructions"] = instruct
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI 兼容 TTS 请求失败 ({resp.status_code}): {resp.text[:300]}")
        out_audio.write_bytes(resp.content)


async def _synth_elevenlabs(text: str, out_mp3: Path, pcfg: Dict[str, Any]) -> None:
    base_url = str(pcfg.get("base_url") or "https://api.elevenlabs.io").strip().rstrip("/")
    voice_id = str(pcfg.get("voice_id") or "").strip()
    api_key = str(pcfg.get("api_key") or "").strip()
    url = f"{base_url}/v1/text-to-speech/{voice_id}"
    headers = {"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"}
    payload = {
        "text": text,
        "model_id": str(pcfg.get("model_id") or "eleven_multilingual_v2").strip(),
    }
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"ElevenLabs 请求失败 ({resp.status_code}): {resp.text[:300]}")
        out_mp3.write_bytes(resp.content)


async def _synth_minimax(text: str, out_mp3: Path, pcfg: Dict[str, Any], speed: float) -> None:
    base_url = str(pcfg.get("base_url") or "https://api.minimax.chat").strip().rstrip("/")
    group_id = str(pcfg.get("group_id") or "").strip()
    api_key = str(pcfg.get("api_key") or "").strip()
    url = f"{base_url}/v1/t2a_v2?GroupId={group_id}"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": str(pcfg.get("model") or "speech-01-turbo").strip(),
        "text": text,
        "stream": False,
        "voice_setting": {
            "voice_id": str(pcfg.get("voice_id") or "female-shaonv").strip(),
            "speed": max(0.5, min(2.0, float(speed or 1.0))),
            "vol": 1.0,
            "pitch": 0,
        },
        "audio_setting": {"sample_rate": 24000, "format": "mp3", "channel": 1},
    }
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"MiniMax 请求失败 ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        hex_audio = str(((data.get("data") or {}).get("audio")) or "")
        if not hex_audio:
            raise RuntimeError(f"MiniMax 未返回音频数据: {str(data)[:240]}")
        out_mp3.write_bytes(bytes.fromhex(hex_audio))


async def _synth_fish_audio(text: str, out_mp3: Path, pcfg: Dict[str, Any]) -> None:
    base_url = str(pcfg.get("base_url") or "https://api.fish.audio").strip().rstrip("/")
    api_key = str(pcfg.get("api_key") or "").strip()
    url = f"{base_url}/v1/tts"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload: Dict[str, Any] = {"text": text, "format": "mp3"}
    ref_id = str(pcfg.get("reference_id") or "").strip()
    if ref_id:
        payload["reference_id"] = ref_id
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Fish Audio 请求失败 ({resp.status_code}): {resp.text[:300]}")
        out_mp3.write_bytes(resp.content)


async def _synth_volcengine(text: str, out_mp3: Path, pcfg: Dict[str, Any], speed: float) -> None:
    base_url = str(pcfg.get("base_url") or "https://openspeech.bytedance.com").strip().rstrip("/")
    url = f"{base_url}/api/v1/tts"
    app_id = str(pcfg.get("app_id") or "").strip()
    token = str(pcfg.get("access_token") or "").strip()
    headers = {"Authorization": f"Bearer;{token}", "Content-Type": "application/json"}
    payload = {
        "app": {
            "appid": app_id,
            "token": token,
            "cluster": str(pcfg.get("cluster") or "volcano_tts").strip(),
        },
        "user": {"uid": "media-workbench"},
        "audio": {
            "voice_type": str(pcfg.get("voice_type") or "BV700_streaming").strip(),
            "encoding": "mp3",
            "speed_ratio": max(0.5, min(2.0, float(speed or 1.0))),
        },
        "request": {
            "reqid": uuid.uuid4().hex,
            "text": text,
            "text_type": "plain",
            "operation": "query",
        },
    }
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"火山引擎请求失败 ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        b64 = str(data.get("data") or "")
        if not b64:
            raise RuntimeError(f"火山引擎未返回音频数据: {str(data)[:240]}")
        out_mp3.write_bytes(base64.b64decode(b64))


async def _synth_azure(text: str, out_mp3: Path, pcfg: Dict[str, Any], speed: float) -> None:
    region = str(pcfg.get("region") or "eastasia").strip()
    api_key = str(pcfg.get("api_key") or "").strip()
    voice = str(pcfg.get("voice") or "zh-CN-XiaoxiaoNeural").strip()
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    pct = max(-50, min(100, int(round((float(speed or 1.0) - 1.0) * 100))))
    lang = "-".join(voice.split("-")[:2]) if "-" in voice else "zh-CN"
    ssml = (
        f"<speak version='1.0' xml:lang='{xml_escape(lang)}'>"
        f"<voice name='{xml_escape(voice)}'>"
        f"<prosody rate='{pct:+d}%'>{xml_escape(text)}</prosody>"
        f"</voice></speak>"
    )
    headers = {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
    }
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, headers=headers, content=ssml.encode("utf-8"))
        if resp.status_code >= 400:
            raise RuntimeError(f"Azure Speech 请求失败 ({resp.status_code}): {resp.text[:300]}")
        out_mp3.write_bytes(resp.content)


def kokoro_available() -> bool:
    try:
        import kokoro_onnx  # noqa: F401

        return True
    except Exception:
        return False


async def _synth_kokoro_onnx(text: str, out_wav: Path, pcfg: Dict[str, Any], speed: float) -> None:
    if not kokoro_available():
        raise RuntimeError("未安装 kokoro-onnx，无法使用离线 Kokoro 语音合成")
    import wave
    import numpy as np
    from kokoro_onnx import Kokoro  # type: ignore[import-untyped]

    model_dir = Path(str(pcfg.get("model_dir") or "").strip()) if pcfg.get("model_dir") else (paths.MODELS_DIR / "kokoro-onnx")
    model_file = model_dir / "kokoro-v1.0.onnx"
    voices_file = model_dir / "voices-v1.0.bin"
    if not model_file.is_file() or not voices_file.is_file():
        raise RuntimeError(
            f"请将 kokoro-v1.0.onnx 与 voices-v1.0.bin 放到 {model_dir}"
        )
    kokoro = Kokoro(str(model_file), str(voices_file))
    voice = str(pcfg.get("voice") or "zf_xiaoxiao")
    lang = str(pcfg.get("lang") or "cmn")
    samples, sample_rate = kokoro.create(text, voice=voice, speed=float(speed or 1.0), lang=lang)
    pcm = np.clip(np.asarray(samples, dtype=np.float32) * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())


async def synthesize_external_wav(
    text: str,
    out_wav: Path,
    *,
    speed: float = 1.0,
    instruct: str = "",
    provider_override: Optional[str] = None,
    config_override: Optional[Dict[str, Any]] = None,
    ffmpeg_bin: str = "ffmpeg",
) -> None:
    """调用当前（或指定）外部 TTS 引擎合成单句，统一转为 24kHz 单声道 WAV。"""
    cfg = load_config()
    pid = (provider_override or cfg["active_provider"]).strip()
    pcfg = dict(cfg["providers"].get(pid) or _DEFAULT_PROVIDERS_CONFIG.get(pid) or {})
    if isinstance(config_override, dict):
        for k, v in config_override.items():
            if v is not None:
                pcfg[k] = v

    ok, err = validate_provider_config(pid, pcfg)
    if not ok:
        raise RuntimeError(err)

    tmp_dir = Path(paths.RUNTIME_DIR) / "tts_ext_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    if pid == "kokoro_onnx":
        raw_wav = tmp_dir / f"{uuid.uuid4().hex[:12]}.wav"
        try:
            await _synth_kokoro_onnx(text, raw_wav, pcfg, speed)
            _convert_to_wav(raw_wav, out_wav, ffmpeg_bin=ffmpeg_bin)
        finally:
            with contextlib.suppress(OSError):
                raw_wav.unlink()
        return
    raw_mp3 = tmp_dir / f"{uuid.uuid4().hex[:12]}.mp3"
    try:
        if pid == "edge_tts":
            await _synth_edge_tts(text, raw_mp3, pcfg, speed)
        elif pid == "openai_compat":
            await _synth_openai_compat(text, raw_mp3, pcfg, speed, instruct)
        elif pid == "elevenlabs":
            await _synth_elevenlabs(text, raw_mp3, pcfg)
        elif pid == "minimax":
            await _synth_minimax(text, raw_mp3, pcfg, speed)
        elif pid == "fish_audio":
            await _synth_fish_audio(text, raw_mp3, pcfg)
        elif pid == "volcengine":
            await _synth_volcengine(text, raw_mp3, pcfg, speed)
        elif pid == "azure":
            await _synth_azure(text, raw_mp3, pcfg, speed)
        else:
            raise RuntimeError(f"不支持的外部 TTS 引擎：{pid}")

        if not raw_mp3.is_file() or raw_mp3.stat().st_size < 32:
            raise RuntimeError(f"{pid} 未生成有效音频文件")
        _convert_to_wav(raw_mp3, out_wav, ffmpeg_bin=ffmpeg_bin)
    finally:
        with contextlib.suppress(OSError):
            raw_mp3.unlink()
