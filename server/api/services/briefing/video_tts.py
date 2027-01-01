# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of Media Workbench project.
# Licensed under the MIT License. See LICENSE in the project root.

"""AI 简报短视频 V2 多引擎拟真配音合成器。

支持：
- ``edge``（默认免费）：``edge-tts``，返回原生 ``SentenceBoundary``/``WordBoundary`` 时间戳
- ``minimax``：MiniMax Speech（``speech-02-hd`` 等）
- ``volcengine``：火山引擎豆包语音（``volcano_tts`` 等）
- ``openai_compat``：OpenAI 兼容 ``/v1/audio/speech`` 网关（可接 Fish Audio / SiliconFlow / 自建代理）

任意云端引擎失败时自动降级到 ``edge-tts`` 并返回 ``warning_msg``，绝不阻塞视频生成。
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from media_downloader.ffmpeg import ffprobe_path
from tools import utils

from . import video_studio_config
from .audio_briefing import DEFAULT_VOICE

_RATE_PCT_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*%$")


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _rate_to_speed(rate: str) -> float:
    raw = str(rate or "+0%").strip()
    m = _RATE_PCT_RE.match(raw)
    if not m:
        try:
            val = float(raw)
            return max(0.75, min(1.5, val))
        except ValueError:
            return 1.0
    pct = float(m.group(1))
    return round(max(0.75, min(1.5, 1.0 + pct / 100.0)), 2)


def probe_audio_duration(audio_path: Path) -> float:
    probe = ffprobe_path()
    if not probe or not audio_path.is_file():
        return 0.0
    try:
        proc = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=_flags(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return max(0.0, float(proc.stdout.strip()))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return 0.0


async def _synthesize_edge_tts(
    text: str,
    voice: str,
    rate: str,
    out_mp3: Path,
) -> Tuple[float, List[Dict[str, Any]]]:
    import edge_tts

    comm = edge_tts.Communicate(text=text, voice=voice or DEFAULT_VOICE, rate=rate or "+0%")
    audio_chunks: List[bytes] = []
    boundaries: List[Dict[str, Any]] = []
    async for msg in comm.stream():
        mtype = msg.get("type")
        if mtype == "audio":
            data = msg.get("data")
            if data:
                audio_chunks.append(bytes(data))
        elif mtype in ("SentenceBoundary", "WordBoundary"):
            offset = float(msg.get("offset") or 0) / 10_000_000.0
            dur = float(msg.get("duration") or 0) / 10_000_000.0
            t = str(msg.get("text") or "").strip()
            if t:
                boundaries.append({"start": offset, "end": offset + max(0.2, dur), "text": t, "type": mtype})

    full_audio = b"".join(audio_chunks)
    if not full_audio:
        raise RuntimeError("Edge-TTS 未返回音频数据")
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    out_mp3.write_bytes(full_audio)
    duration = probe_audio_duration(out_mp3)
    if duration <= 0.1:
        if boundaries:
            duration = max(b["end"] for b in boundaries) + 0.25
        else:
            duration = max(2.2, len(text) / 4.5)
    return round(duration, 3), boundaries


async def _synthesize_minimax(
    text: str,
    rate: str,
    out_mp3: Path,
    cfg: Dict[str, Any],
) -> float:
    api_key = str(cfg.get("tts_api_key") or "").strip()
    if not api_key:
        raise RuntimeError("未配置 MiniMax API Key")
    endpoint = str(cfg.get("tts_endpoint") or "https://api.minimaxi.com/v1/t2a_v2").strip()
    group_id = str(cfg.get("tts_app_id") or "").strip()
    if group_id and "GroupId=" not in endpoint:
        sep = "&" if "?" in endpoint else "?"
        endpoint = f"{endpoint}{sep}GroupId={group_id}"
    model = str(cfg.get("tts_model") or "speech-02-hd").strip()
    voice_id = str(cfg.get("tts_voice_id") or "male-qn-jingying").strip()
    speed = _rate_to_speed(rate)

    payload = {
        "model": model,
        "text": text,
        "stream": False,
        "voice_setting": {
            "voice_id": voice_id,
            "speed": speed,
            "vol": 1.0,
            "pitch": 0,
        },
        "audio_setting": {
            "sample_rate": 32000,
            "bitrate": 128000,
            "format": "mp3",
            "channel": 1,
        },
    }
    async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
        resp = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"MiniMax HTTP {resp.status_code}: {resp.text[:160]}")
    body = resp.json()
    base_resp = body.get("base_resp") or {}
    if isinstance(base_resp, dict) and base_resp.get("status_code") not in (None, 0):
        raise RuntimeError(f"MiniMax 错误 {base_resp.get('status_code')}: {base_resp.get('status_msg', '')}")
    audio_hex = str(((body.get("data") or {}).get("audio")) or "").strip()
    if not audio_hex:
        raise RuntimeError("MiniMax 未返回 audio 字段")
    audio_bytes = bytes.fromhex(audio_hex)
    if len(audio_bytes) < 512:
        raise RuntimeError("MiniMax 返回音频过短")
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    out_mp3.write_bytes(audio_bytes)
    dur = probe_audio_duration(out_mp3)
    return round(dur if dur > 0.1 else max(2.2, len(text) / 4.5), 3)


async def _synthesize_volcengine(
    text: str,
    rate: str,
    out_mp3: Path,
    cfg: Dict[str, Any],
) -> float:
    api_key = str(cfg.get("tts_api_key") or "").strip()
    app_id = str(cfg.get("tts_app_id") or "").strip()
    if not api_key:
        raise RuntimeError("未配置火山引擎 Access Token / API Key")
    if not app_id:
        raise RuntimeError("未配置火山引擎 App ID")
    endpoint = str(cfg.get("tts_endpoint") or "https://openspeech.bytedance.com/api/v1/tts").strip()
    cluster = str(cfg.get("tts_model") or "volcano_tts").strip()
    voice_type = str(cfg.get("tts_voice_id") or "zh_male_jingqiangkuaiban_moon_bigtts").strip()
    speed = _rate_to_speed(rate)

    payload = {
        "app": {
            "appid": app_id,
            "token": api_key,
            "cluster": cluster,
        },
        "user": {
            "uid": "shiliu_briefing",
        },
        "audio": {
            "voice_type": voice_type,
            "encoding": "mp3",
            "speed_ratio": speed,
            "volume_ratio": 1.0,
            "pitch_ratio": 1.0,
        },
        "request": {
            "reqid": uuid.uuid4().hex,
            "text": text,
            "text_type": "plain",
            "operation": "query",
        },
    }
    async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
        resp = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer;{api_key}", "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"火山引擎 HTTP {resp.status_code}: {resp.text[:160]}")
    body = resp.json()
    code = body.get("code")
    if code not in (None, 3000):
        raise RuntimeError(f"火山引擎错误 {code}: {body.get('message', '')}")
    data_b64 = str(body.get("data") or "").strip()
    if not data_b64:
        raise RuntimeError("火山引擎未返回音频 data")
    audio_bytes = base64.b64decode(data_b64)
    if len(audio_bytes) < 512:
        raise RuntimeError("火山引擎返回音频过短")
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    out_mp3.write_bytes(audio_bytes)
    dur = probe_audio_duration(out_mp3)
    return round(dur if dur > 0.1 else max(2.2, len(text) / 4.5), 3)


async def _synthesize_openai_compat(
    text: str,
    rate: str,
    out_mp3: Path,
    cfg: Dict[str, Any],
) -> float:
    api_key = str(cfg.get("tts_api_key") or "").strip()
    endpoint = str(cfg.get("tts_endpoint") or "").strip()
    if not api_key:
        raise RuntimeError("未配置 OpenAI 兼容 TTS API Key")
    if not endpoint:
        raise RuntimeError("未配置 OpenAI 兼容 TTS 接口地址")
    url = endpoint if endpoint.rstrip("/").endswith("/speech") else f"{endpoint.rstrip('/')}/v1/audio/speech"
    model = str(cfg.get("tts_model") or "tts-1-hd").strip()
    voice_id = str(cfg.get("tts_voice_id") or "alloy").strip()
    speed = _rate_to_speed(rate)

    payload = {
        "model": model,
        "input": text,
        "voice": voice_id,
        "response_format": "mp3",
        "speed": speed,
    }
    async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"TTS 网关 HTTP {resp.status_code}: {resp.text[:160]}")
    audio_bytes = resp.content
    if len(audio_bytes) < 512:
        raise RuntimeError("TTS 网关返回音频为空或过短")
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    out_mp3.write_bytes(audio_bytes)
    dur = probe_audio_duration(out_mp3)
    return round(dur if dur > 0.1 else max(2.2, len(text) / 4.5), 3)


async def synthesize_speech(
    text: str,
    *,
    voice: str = DEFAULT_VOICE,
    rate: str = "+0%",
    out_mp3: Path,
    studio_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[float, List[Dict[str, Any]], str, str]:
    """统一配音入口：返回 ``(duration_sec, boundaries, actual_provider, warning_msg)``。"""
    cfg = studio_cfg if studio_cfg is not None else video_studio_config.load_config()
    provider = str(cfg.get("tts_provider") or "edge").strip()
    api_key = str(cfg.get("tts_api_key") or "").strip()

    if provider != "edge" and api_key:
        try:
            if provider == "minimax":
                dur = await _synthesize_minimax(text, rate, out_mp3, cfg)
                return dur, [], "minimax", ""
            if provider == "volcengine":
                dur = await _synthesize_volcengine(text, rate, out_mp3, cfg)
                return dur, [], "volcengine", ""
            if provider == "openai_compat":
                dur = await _synthesize_openai_compat(text, rate, out_mp3, cfg)
                return dur, [], "openai_compat", ""
        except Exception as exc:  # noqa: BLE001 - 云端配音失败自动降级 Edge-TTS
            warn = f"云端配音（{provider}）降级为 Edge-TTS：{str(exc)[:140]}"
            utils.logger.warning(f"[BriefingVideoTTS] {warn}")
            dur, bounds = await _synthesize_edge_tts(text, voice, rate, out_mp3)
            return dur, bounds, "edge", warn

    dur, bounds = await _synthesize_edge_tts(text, voice, rate, out_mp3)
    return dur, bounds, "edge", ""


async def test_tts_connection() -> Dict[str, Any]:
    cfg = video_studio_config.load_config()
    provider = str(cfg.get("tts_provider") or "edge").strip()
    if provider != "edge" and not str(cfg.get("tts_api_key") or "").strip():
        return {"ok": False, "provider": provider, "message": "请先填写云端配音 API Key"}
    with tempfile.TemporaryDirectory(prefix="briefing_tts_test_") as td:
        out_mp3 = Path(td) / "test.mp3"
        try:
            dur, _bounds, actual, warn = await synthesize_speech(
                "拾流简报拟真配音测试成功。",
                voice=DEFAULT_VOICE,
                rate="+5%",
                out_mp3=out_mp3,
                studio_cfg=cfg,
            )
            size = out_mp3.stat().st_size if out_mp3.is_file() else 0
            if warn:
                return {"ok": False, "provider": actual, "message": warn, "bytes": size}
            return {
                "ok": size > 512,
                "provider": actual,
                "message": f"配音测试成功（引擎：{actual}，时长 {dur:.1f}s）",
                "bytes": size,
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "provider": provider, "message": f"配音测试失败：{exc}", "bytes": 0}
